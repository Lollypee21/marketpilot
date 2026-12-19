import hashlib, re, uuid
from datetime import datetime, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo
import streamlit as st
import db, voice

LAGOS = ZoneInfo('Africa/Lagos')

def now():
    return datetime.now(LAGOS).replace(tzinfo=None).isoformat(timespec='seconds')

def when_fmt(ts):
    return datetime.fromisoformat(ts).strftime('%a %d %b %Y, %H:%M')

def day_fmt(ts):
    return datetime.fromisoformat(ts).strftime('%a %d %b %Y')

def time_fmt(ts):
    return datetime.fromisoformat(ts).strftime('%H:%M')

def short_fmt(ts):
    return datetime.fromisoformat(ts).strftime('%d %b %Y')

def cents(x):
    n = Decimal(str(x)) * 100
    if not n.is_finite() or not 0 <= n <= 10**14 or n != int(n):
        raise ValueError('Check the amount and decimal places.')
    return int(n)

def qty(n):
    if type(n) != int or not 0 < n <= 10**8:
        raise ValueError('Use a positive whole quantity.')
    return n

def cash(n):
    return f'₦{n/100:,.2f}'

def cashf(x):
    return f'₦{float(x):,.2f}'

def fmtq(x):
    f = float(x)
    return str(int(f)) if f == int(f) else f'{f:g}'

def per_unit(total, q):
    return str((Decimal(str(total)) / q).quantize(Decimal('0.01')))

def fmt_df(df):
    df = df.copy()
    for col in ('owed', 'repaid', 'balance', 'price', 'avg cost'):
        if col in df.columns:
            df[col] = [f'₦{float(v):,.2f}' if v is not None and v == v else '—' for v in df[col]]
    return df

def insert_product(c, values):
    info = list(c.execute('PRAGMA table_info(products)'))
    cols = []; vals = []
    for col in info:
        cid, cname, ctype, notnull, dflt, pk = col
        if pk: continue
        if cname in values:
            v = values[cname]
        elif dflt is not None:
            continue
        elif notnull:
            v = 0 if re.search(r'INT|REAL|FLOA|DOUB|NUM', ctype or '', re.I) else ''
        else:
            continue
        cols.append(cname); vals.append(v)
    cur = c.execute(f"INSERT INTO products({','.join(cols)}) VALUES({','.join(['?']*len(cols))})", vals)
    return cur.lastrowid

def ensure_schema(c):
    c.execute('CREATE TABLE IF NOT EXISTS pilot_receipts(token TEXT PRIMARY KEY)')
    c.execute('CREATE TABLE IF NOT EXISTS purchases(ts TEXT, product_id INTEGER, qty INTEGER)')
    c.execute('CREATE TABLE IF NOT EXISTS expenses(ts TEXT, category TEXT, amount REAL, note TEXT)')
    c.execute('CREATE TABLE IF NOT EXISTS adjustments(ts TEXT, product_id INTEGER, qty INTEGER, reason TEXT)')
    for stmt in ('ALTER TABLE products ADD COLUMN unit TEXT',
                 'ALTER TABLE purchases ADD COLUMN unit_cost REAL',
                 'ALTER TABLE products ADD COLUMN avg_cost REAL',
                 'ALTER TABLE sales ADD COLUMN unit_cost REAL',
                 'ALTER TABLE products ADD COLUMN pack_size INTEGER',
                 'ALTER TABLE sales ADD COLUMN unit TEXT',
                 'ALTER TABLE sales ADD COLUMN due_date TEXT',
                 'ALTER TABLE purchases ADD COLUMN unit TEXT',
                 'ALTER TABLE purchases ADD COLUMN stock_qty REAL',
                 'ALTER TABLE adjustments ADD COLUMN unit TEXT',
                 'ALTER TABLE adjustments ADD COLUMN stock_qty REAL'):
        try: c.execute(stmt)
        except Exception: pass

def canon(u):
    u = (u or '').strip().lower()
    if u.endswith('s') and not u.endswith('ss') and u not in ('kg',): u = u[:-1]
    return u

def conv(nat_unit, prod_unit, pack):
    """Stock units per 1 natural unit. piece→carton with pack 12 → 1/12."""
    u = canon(nat_unit); pu = canon(prod_unit or 'unit')
    if not u or u == pu or u == 'unit' or not pu or pu == 'unit': return 1.0
    if u == 'piece':
        if pu == 'piece': return 1.0
        if pack and int(pack) > 1: return 1.0 / int(pack)
        raise ValueError(f'How many pieces make one {pu} of this product? Answer that first, or sell in whole {pu}s.')
    if u == 'dozen':
        if pu == 'piece': return 12.0
        if pack and int(pack) > 1: return 12.0 / int(pack)
        raise ValueError(f'How many pieces make one {pu} of this product? Answer that first, or sell in whole {pu}s.')
    if pu == 'piece':
        raise ValueError(f'Sell this product in pieces (say “3 pieces of …”) — I do not know how many pieces make a {u} here.')
    raise ValueError(f'That unit does not match this product (tracked in {pu}s). Say it in {pu}s or pieces.')

def prod_info(name):
    with db.conn() as c:
        ensure_schema(c)
        r = c.execute('SELECT * FROM products WHERE name=?', (name,)).fetchone()
    return dict(r) if r else None

def items_of(d):
    return d['items'] if 'items' in d else [dict(product=d['product'], qty=d['qty'],
                                                 cost=d.get('cost'), price=d.get('price'), unit=d.get('unit'))]

def process(d, token=None, expected=None, when=None):
    when = when or now()
    with db.conn() as c:
        c.execute('BEGIN IMMEDIATE')
        ensure_schema(c)
        if token:
            if c.execute('SELECT 1 FROM pilot_receipts WHERE token=?', (token,)).fetchone():
                raise ValueError('This transaction was already saved.')
            c.execute('INSERT INTO pilot_receipts VALUES (?)', (token,))
        def product(name):
            r = c.execute('SELECT * FROM products WHERE name=?', (name,)).fetchone()
            if not r: raise ValueError('Use an exact inventory product name.')
            return r
        a = d['action']
        lines = ['Date: ' + when_fmt(when)]
        if a == 'sale':
            rows = []; total = 0; used = {}
            for i in d['items']:
                r = product(i['product']); q = qty(i['qty'])
                fac = conv(i.get('unit'), r['unit'], r['pack_size'])
                take = q * fac
                p_nat = cents(r['price'] * fac if i.get('price') is None else i['price'])
                if not p_nat: raise ValueError('Provide a positive price.')
                name = r['name']; used[name] = used.get(name, 0.0) + take
                if used[name] > r['stock'] + 1e-9: raise ValueError(f"Only {r['stock']} {name} available.")
                line_total = q * p_nat
                total += line_total
                ac = (r['avg_cost'] * fac) if r['avg_cost'] is not None else None
                u = i.get('unit') if i.get('unit') and canon(i['unit']) != canon(r['unit']) else None
                rows.append((r['id'], q, p_nat, ac, u, take))
                disp = f"{name}: {q}" + (f" {i.get('unit')}" if i.get('unit') else '') + f" × {cash(p_nat)} = {cash(line_total)}"
                lines.append(disp)
                if fac != 1: lines.append(f'  (= {fmtq(take)} {canon(r["unit"])} taken from stock)')
            who = (d.get('customer') or '').strip()
            paid = total if d.get('paid') is None else cents(d['paid'])
            if not total or paid > total: raise ValueError('Check the basket and amount paid.')
            if paid < total and not who: raise ValueError('Who owes the balance?')
            lines.append(f"Customer: {who or 'Walk-in'} | Total {cash(total)} | Paid {cash(paid)} | Due {cash(total-paid)}")
            if d.get('due'):
                lines.append('Payment due ' + day_fmt(d['due']))
            if token:
                for pid, q, p, ac, unit, take in rows:
                    part = min(paid, q * p); paid -= part
                    c.execute('INSERT INTO sales(ts,product_id,qty,unit_price,total,amount_paid,customer,unit_cost,unit,due_date) VALUES(?,?,?,?,?,?,?,?,?,?)',
                              (when, pid, q, p/100, q*p/100, part/100, who, ac, unit, d.get('due')))
                    c.execute('UPDATE products SET stock=stock-? WHERE id=?', (take, pid))
        elif a == 'restock':
            its = items_of(d)
            rows = []
            for i in its:
                r = product(i['product']); q = qty(i['qty'])
                fac = conv(i.get('unit'), r['unit'], r['pack_size'])
                add = q * fac
                cost = cents(i['cost']) if i.get('cost') is not None else None
                price = cents(i['price']) if i.get('price') is not None else None
                lbl = f"{r['name']}" + (f" {i.get('unit')}" if i.get('unit') else '')
                if len(its) == 1:
                    lines.append(f"Restock • {r['name']}: {fmtq(r['stock'])} → {fmtq(r['stock']+add)}")
                else:
                    lines.append(f"Restock • {lbl}: {fmtq(r['stock'])} → {fmtq(r['stock']+add)}")
                if cost is not None: lines.append(f"Cost {cash(cost)} each • total {cash(cost*q)}")
                else: lines.append('Cost not recorded')
                if price is not None: lines.append(f"New selling price {cash(price)} each")
                if fac != 1: lines.append(f'  (= {fmtq(add)} {canon(r["unit"])} added to stock)')
                rows.append((r['id'], q, cost/100 if cost is not None else None, add,
                             i.get('unit') if i.get('unit') and canon(i['unit']) != canon(r['unit']) else None, price, r))
            if token:
                for pid, q, uc, add, unit, price, r in rows:
                    c.execute('INSERT INTO purchases(ts,product_id,qty,unit_cost,unit,stock_qty) VALUES(?,?,?,?,?,?)',
                              (when, pid, q, uc, unit, add))
                    a2 = c.execute('SELECT SUM(qty*unit_cost), SUM(COALESCE(stock_qty,qty)) FROM purchases WHERE product_id=? AND unit_cost IS NOT NULL', (pid,)).fetchone()
                    avg = (a2[0]/a2[1]) if a2[1] else r['avg_cost']
                    if price is not None:
                        c.execute('UPDATE products SET stock=stock+?, avg_cost=?, price=? WHERE id=?', (add, avg, price/100, pid))
                    else:
                        c.execute('UPDATE products SET stock=stock+?, avg_cost=? WHERE id=?', (add, avg, pid))
        elif a == 'adjust':
            r = product(d['product']); q = qty(d['qty']); reason = (d.get('reason') or 'adjustment').strip()
            fac = conv(d.get('unit'), r['unit'], r['pack_size'])
            take = q * fac
            if take > r['stock'] + 1e-9: raise ValueError(f"Only {r['stock']} {r['name']} in stock.")
            lbl = f"{r['name']}" + (f" {d.get('unit')}" if d.get('unit') else '')
            lines.append(f"Adjustment • {lbl}: {fmtq(r['stock'])} → {fmtq(r['stock']-take)} • {reason}")
            if fac != 1: lines.append(f'  (= {fmtq(take)} {canon(r["unit"])} removed from stock)')
            if token:
                c.execute('UPDATE products SET stock=stock-? WHERE id=?', (take, r['id']))
                c.execute('INSERT INTO adjustments(ts,product_id,qty,reason,unit,stock_qty) VALUES(?,?,?,?,?,?)',
                          (when, r['id'], q, reason,
                           d.get('unit') if d.get('unit') and canon(d['unit']) != canon(r['unit']) else None, take))
        elif a == 'expense':
            amt = cents(d['amount']); cat = (d.get('category') or 'other').strip(); note = (d.get('note') or '').strip()
            if amt <= 0: raise ValueError('Enter a positive amount.')
            lines.append(f"Expense • {cat} • {cash(amt)}" + (f" • {note}" if note else ''))
            if token:
                c.execute('INSERT INTO expenses(ts,category,amount,note) VALUES(?,?,?,?)', (when, cat, amt/100, note))
        elif a == 'create':
            name = (d.get('name') or '').strip(); unit = (d.get('unit') or 'unit').strip()
            q = d['qty']; cost = cents(d['cost']) if d.get('cost') is not None else None
            price = cents(d.get('price') or 0)
            pack = d.get('pack')
            if type(q) != int or not 0 <= q <= 10**8: raise ValueError('Use a whole quantity.')
            if not name: raise ValueError('Check the product name.')
            if price <= 0: raise ValueError('Enter the selling price.')
            if c.execute('SELECT 1 FROM products WHERE name=? COLLATE NOCASE', (name,)).fetchone():
                raise ValueError(f'{name} already exists in your inventory.')
            if cost is not None:
                lines.append(f"New product • {name} ({unit})")
                lines.append(f"Add {q} at cost {cash(cost)} each • selling {cash(price)} each")
                lines.append(f"Potential gross profit per {unit}: {cash(price-cost)}")
            else:
                lines.append(f"New product • {name} ({unit})")
                lines.append(f"Add {q} • selling {cash(price)} each")
            if pack and int(pack) > 1:
                lines.append(f'Pack size: {int(pack)} pieces per {unit}')
            if token:
                pid = insert_product(c, dict(name=name, unit=unit, price=price/100, stock=q,
                                             avg_cost=cost/100 if cost is not None else None,
                                             pack_size=int(pack) if pack and int(pack) > 1 else 1))
                if q:
                    c.execute('INSERT INTO purchases(ts,product_id,qty,unit_cost,unit,stock_qty) VALUES(?,?,?,?,?,?)',
                              (when, pid, q, cost/100 if cost is not None else None, None, q))
        elif a == 'repayment':
            who = d['customer'].strip(); amt = cents(d['amount'])
            balance = sum(cents(t)-cents(p) for t, p in c.execute('SELECT total,amount_paid FROM sales WHERE customer=?', (who,))) \
                      - sum(cents(r[0]) for r in c.execute('SELECT amount FROM payments WHERE customer=?', (who,)))
            if not who or not 0 < amt <= balance:
                raise ValueError('Check the debtor name and outstanding balance.')
            lines.append(f'{who} repays {cash(amt)} • Remaining {cash(balance-amt)}')
            if token:
                c.execute('INSERT INTO payments(ts,customer,amount) VALUES(?,?,?)', (when, who, amt/100))
        elif a == 'due':
            who = d['customer'].strip(); due = d['due']
            balance = sum(cents(t)-cents(p) for t, p in c.execute('SELECT total,amount_paid FROM sales WHERE customer=?', (who,))) \
                      - sum(cents(r[0]) for r in c.execute('SELECT amount FROM payments WHERE customer=?', (who,)))
            if not who or balance <= 0:
                raise ValueError('Check the debtor name — no outstanding balance to remind about.')
            lines.append(f"Payment due • {who} — {day_fmt(due)} • outstanding {cash(balance)}")
            if token:
                c.execute('UPDATE sales SET due_date=? WHERE customer=? AND amount_paid < total', (due, who))
        else:
            raise ValueError('Unsupported operation.')
        preview = '\n'.join(lines)
        if token and preview != expected:
            raise ValueError('Details changed. Cancel and prepare again.')
        return preview

MN = 'january february march april may june july august september october november december'.split()
WD = 'monday tuesday wednesday thursday friday saturday sunday'.split()

def parse_day(s):
    s = s.strip().lower()
    today = datetime.fromisoformat(now()).date()
    if s == 'yesterday': return (today - timedelta(days=1)).isoformat()
    if s == 'today': return today.isoformat()
    if s == 'tomorrow': return (today + timedelta(days=1)).isoformat()
    if s in ('next week', 'next week monday'): return (today + timedelta(days=7)).isoformat()
    if s in WD:
        delta = (WD.index(s) - today.weekday()) % 7
        return (today + timedelta(days=delta)).isoformat()
    m = re.fullmatch(r'(\d{1,2})(?:st|nd|rd|th)?\s+([a-z]+)(?:\s+(\d{4}))?', s)
    if m:
        n, mon, y = int(m[1]), m[2], int(m[3]) if m[3] else today.year
        mi = next((i+1 for i, x in enumerate(MN) if x.startswith(mon) and len(mon) >= 3), 0)
        if mi:
            try: return datetime(y, mi, n).date().isoformat()
            except ValueError: pass
    m = re.fullmatch(r'(\d{1,2})[/-](\d{1,2})[/-](\d{2,4})', s)
    if m:
        n, mo, y = int(m[1]), int(m[2]), int(m[3]); y = 2000 + y if y < 100 else y
        try: return datetime(y, mo, n).date().isoformat()
        except ValueError: pass
    m = re.fullmatch(r'(\d{4})-(\d{2})-(\d{2})', s)
    if m:
        try: return datetime(int(m[1]), int(m[2]), int(m[3])).date().isoformat()
        except ValueError: pass
    raise ValueError('Give me a date like “17 December”, “17/12/2026”, “tomorrow” or “yesterday”.')

def parse_due(s):
    s = re.sub(r'^(?:by |on |in |before |from |next )', '', s.strip().lower()).strip()
    if s == 'week': s = 'next week'
    return parse_day(s)

def parse_span(t):
    if re.search(r'\bweek\b', t):
        _d = datetime.fromisoformat(now()).date()
        monday = (_d - timedelta(days=_d.weekday())).isoformat()
        return monday, 'week'
    m = re.search(r'\bon ([a-z0-9/ -]+)$', t)
    if m:
        try: return parse_day(m[1].strip()), 'day'
        except ValueError: pass
    if 'yesterday' in t.split():
        return (datetime.fromisoformat(now()).date() - timedelta(days=1)).isoformat(), 'day'
    return now()[:10], 'day'

def profit_lines(c, d0, d1):
    rev = cogs = 0.0; unknown = 0
    for tot, uc, q in c.execute('SELECT total,unit_cost,qty FROM sales WHERE substr(ts,1,10) BETWEEN ? AND ?', (d0, d1)):
        rev += float(tot)
        if uc is not None: cogs += float(uc) * q
        else: unknown += 1
    exp = float(c.execute('SELECT COALESCE(sum(amount),0) FROM expenses WHERE substr(ts,1,10) BETWEEN ? AND ?', (d0, d1)).fetchone()[0])
    if not (rev or exp): return []
    gross = rev - cogs
    net = gross - exp
    out = [f'Revenue {cashf(rev)} | Cost of goods {cashf(cogs)} | Gross profit {cashf(gross)}',
           f'Expenses {cashf(exp)} | Net profit {cashf(net)}']
    if unknown: out.append(f'Note: {unknown} sale(s) have no recorded cost, so real profit may be lower.')
    return out

def due_lines(c):
    """Open customer balances with their next due date, soonest first."""
    bal = {}
    for who, t, p in c.execute("SELECT customer,total,amount_paid FROM sales WHERE customer<>''"):
        bal[who] = bal.get(who, 0) + cents(t) - cents(p)
    for who, a in c.execute("SELECT customer,amount FROM payments WHERE customer<>''"):
        bal[who] = bal.get(who, 0) - cents(a)
    due = {}
    for who, dd in c.execute("SELECT customer,min(due_date) FROM sales WHERE customer<>'' AND due_date IS NOT NULL AND amount_paid < total GROUP BY customer"):
        due[who] = dd
    rows = [(who, amt, due.get(who)) for who, amt in bal.items() if amt > 0]
    rows.sort(key=lambda r: (r[2] or '9999', r[0]))
    return rows

def report(topic, day=None, span='day'):
    today = now()[:10]
    d0 = (day or today) if span != 'week' else (day or today)
    d1 = today if span == 'week' else d0
    if topic in ('today', 'day', 'profit', 'expenses', 'damage', 'remind'):
        with db.conn() as c:
            ensure_schema(c)
            rng = (d0, d1)
            sales = c.execute("SELECT sales.ts,products.name,qty,unit_price,total,amount_paid,customer,sales.unit FROM sales JOIN products ON products.id=sales.product_id WHERE substr(sales.ts,1,10) BETWEEN ? AND ? ORDER BY sales.ts", rng).fetchall()
            pays = c.execute("SELECT ts,customer,amount FROM payments WHERE substr(ts,1,10) BETWEEN ? AND ? ORDER BY ts", rng).fetchall()
            buys = c.execute("SELECT purchases.ts,products.name,qty,unit_cost,purchases.unit FROM purchases JOIN products ON products.id=purchases.product_id WHERE substr(purchases.ts,1,10) BETWEEN ? AND ? ORDER BY purchases.ts", rng).fetchall()
            exps = c.execute("SELECT ts,category,amount,note FROM expenses WHERE substr(ts,1,10) BETWEEN ? AND ? ORDER BY ts", rng).fetchall()
            adjs = c.execute("SELECT adjustments.ts,products.name,qty,reason,adjustments.unit,adjustments.stock_qty FROM adjustments JOIN products ON products.id=adjustments.product_id WHERE substr(adjustments.ts,1,10) BETWEEN ? AND ? ORDER BY adjustments.ts", rng).fetchall()
            span_lbl = f'{day_fmt(d0)} to {day_fmt(d1)}' if span == 'week' else day_fmt(d0)
            if topic == 'remind':
                rows = due_lines(c)
                head = 'Payment reminders · ' + day_fmt(today)
                if not rows: return head + '\nNo one is owing you money. 🎉'
                out = [head]
                for who, amt, dd in rows:
                    if dd and dd < today: out.append(f'⚠ OVERDUE · {who} · {cash(amt)} · was due {day_fmt(dd)}')
                    elif dd == today: out.append(f'• {who} · {cash(amt)} · due today')
                    elif dd: out.append(f'• {who} · {cash(amt)} · due {day_fmt(dd)}')
                    else: out.append(f'• {who} · {cash(amt)} · no date set')
                return '\n'.join(out)
            if topic == 'expenses':
                head = 'Expenses · ' + span_lbl
                if not exps: return head + '\nNo expenses recorded.'
                out = [head]; tot = 0; cats = {}
                for r in exps:
                    amt = cents(r[2]); tot += amt; cats[r[1]] = cats.get(r[1], 0) + amt
                    out.append(f"{time_fmt(r[0])} · {r[1]} · {cash(amt)}" + (f" · {r[3]}" if r[3] else ''))
                out.append(f'Total {cash(tot)}')
                out.append(' | '.join(f'{k} {cash(v)}' for k, v in sorted(cats.items())))
                return '\n'.join(out)
            if topic == 'damage':
                head = 'Damage & losses · ' + span_lbl
                if not adjs: return head + '\nNo damaged or lost items recorded.'
                out = [head]; units = 0; value = 0.0; anyval = False
                for r in adjs:
                    out.append(f"{time_fmt(r[0])} · {r[1]} −{r[2]}" + (f" {r[4]}" if r[4] else '') + f" · {r[3]}")
                    units += r[2]
                    ac = c.execute('SELECT avg_cost FROM products WHERE name=?', (r[1],)).fetchone()
                    if ac and ac[0] is not None:
                        anyval = True; value += float(ac[0]) * (r[5] if r[5] is not None else r[2])
                out.append(f'Total {units} item(s) lost')
                if anyval: out.append(f'Estimated value {cashf(value)}')
                return '\n'.join(out)
            if topic == 'profit':
                head = 'Profit · ' + span_lbl
                pl = profit_lines(c, d0, d1)
                if not pl: return head + '\nNo sales or expenses recorded for this period.'
                out = [head] + pl
                cats = {}
                for r in exps: cats[r[1]] = cats.get(r[1], 0) + cents(r[2])
                if cats: out.append('Spent on: ' + ' | '.join(f'{k} {cash(v)}' for k, v in sorted(cats.items())))
                return '\n'.join(out)
            head = ('Today · ' + span_lbl) if topic == 'today' else ('Business on ' + span_lbl)
            if not (sales or pays or buys or exps or adjs):
                return head + '\nNothing recorded on this date.'
            out = [head]
            if sales:
                tot = sum(cents(r[4]) for r in sales); col = sum(cents(r[5]) for r in sales)
                out.append(f'Sales {cash(tot)} | Collected {cash(col)} | On credit {cash(tot-col)}')
                for r in sales:
                    u = (' ' + r[7]) if r[7] else ''
                    out.append(f"{time_fmt(r[0])} · {r[1]} × {r[2]}{u} @ {cash(cents(r[3]))} = {cash(cents(r[4]))} · {r[6] or 'Walk-in'} · paid {cash(cents(r[5]))}")
            if buys:
                out.append('Purchases')
                for r in buys:
                    u = (' ' + r[4]) if r[4] else ''
                    out.append(f"{time_fmt(r[0])} · {r[1]} +{r[2]}{u}" + (f" · cost {cashf(r[3])} each" if r[3] is not None else ''))
            if exps:
                out.append('Expenses')
                for r in exps:
                    out.append(f"{time_fmt(r[0])} · {r[1]} {cashf(r[2])}" + (f" · {r[3]}" if r[3] else ''))
            if adjs:
                out.append('Adjustments')
                for r in adjs:
                    out.append(f"{time_fmt(r[0])} · {r[1]} −{r[2]}" + (f" {r[4]}" if r[4] else '') + f" · {r[3]}")
            if pays:
                out.append('Repayments')
                for r in pays:
                    out.append(f"{time_fmt(r[0])} · {r[1]} paid {cash(cents(r[2]))}")
            money = (sum(cents(r[5]) for r in sales) if sales else 0) + (sum(cents(r[2]) for r in pays) if pays else 0)
            out.append(f'Total money received {cash(money)}')
            dl = [(w, a, dd) for w, a, dd in due_lines(c) if dd and dd <= today]
            if dl:
                out.append('Debt due')
                for w, a, dd in dl:
                    out.append(f"⚠ {w} owes {cash(a)} · due {day_fmt(dd)}")
            out.extend(profit_lines(c, d0, d1))
            return '\n'.join(out)
    if topic == 'history':
        with db.conn() as c:
            ensure_schema(c)
            rows = []
            for r in c.execute("SELECT sales.ts,products.name,qty,unit_price,total,amount_paid,customer,sales.unit FROM sales JOIN products ON products.id=sales.product_id"):
                u = (' ' + r[7]) if r[7] else ''
                rows.append((r[0], f"SALE · {r[1]} × {r[2]}{u} @ {cash(cents(r[3]))} = {cash(cents(r[4]))} · {r[6] or 'Walk-in'} · paid {cash(cents(r[5]))}"))
            for r in c.execute('SELECT ts,customer,amount FROM payments'):
                rows.append((r[0], f"REPAYMENT · {r[1]} paid {cash(cents(r[2]))}"))
            for r in c.execute("SELECT purchases.ts,products.name,qty,unit_cost,purchases.unit FROM purchases JOIN products ON products.id=purchases.product_id"):
                u = (' ' + r[4]) if r[4] else ''
                rows.append((r[0], f"PURCHASE · {r[1]} +{r[2]}{u}" + (f" · cost {cashf(r[3])} each" if r[3] is not None else '')))
            for r in c.execute('SELECT ts,category,amount,note FROM expenses'):
                rows.append((r[0], f"EXPENSE · {r[1]} · {cash(cents(r[2]))}" + (f" · {r[3]}" if r[3] else '')))
            for r in c.execute("SELECT adjustments.ts,products.name,qty,reason,adjustments.unit FROM adjustments JOIN products ON products.id=adjustments.product_id"):
                u = (' ' + r[4]) if r[4] else ''
                rows.append((r[0], f"ADJUST · {r[1]} −{r[2]}{u} · {r[3]}"))
        rows.sort(key=lambda x: x[0], reverse=True)
        if not rows: return 'No transactions recorded yet.'
        return 'Recent transactions (Lagos time, newest first)\n' + '\n'.join(short_fmt(ts) + ' ' + time_fmt(ts) + ' · ' + txt for ts, txt in rows[:12])
    if topic == 'debt':
        df = db.debtors()
        if not len(df): return 'No one is owing you money.'
        with db.conn() as c:
            act = {}
            for who, ts in c.execute('SELECT customer,max(ts) FROM sales GROUP BY customer'):
                if who: act[who] = max(act.get(who, ''), ts or '')
            for who, ts in c.execute('SELECT customer,max(ts) FROM payments GROUP BY customer'):
                if who: act[who] = max(act.get(who, ''), ts or '')
            dued = dict(c.execute("SELECT customer,min(due_date) FROM sales WHERE customer<>'' AND due_date IS NOT NULL AND amount_paid < total GROUP BY customer").fetchall())
        df = df.copy()
        df['last activity'] = [short_fmt(act[x]) if act.get(x) else '—' for x in df['customer']]
        df['due date'] = [short_fmt(dued[x]) if dued.get(x) else '—' for x in df['customer']]
        return fmt_df(df).to_string(index=False)
    df = {'low': db.low_stock, 'stock': db.get_products}[topic]()
    if not len(df): return 'No matching records.'
    with db.conn() as c:
        ensure_schema(c)
        last = dict(c.execute('SELECT name,max(ts) FROM purchases JOIN products ON products.id=purchases.product_id GROUP BY name').fetchall())
        costs = dict(c.execute('SELECT name,avg_cost FROM products').fetchall())
    df = df.copy()
    df['last added'] = [short_fmt(last[x]) if last.get(x) else '—' for x in df['name']]
    df['avg cost'] = [costs.get(x) for x in df['name']]
    return fmt_df(df).to_string(index=False)

WORDS = 'zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen twenty'.split()
NUM = r'(?:\d+|an|a|' + '|'.join(WORDS) + r')'
M = r'(?:₦|#|ngn)?\s*((?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d{1,2})?k?)(?: naira)?'
NAME = r"[a-z][a-z'-]*(?: [a-z][a-z'-]*)?"
def amount(v): return str(Decimal(v.rstrip('k').replace(',', '')) * (1000 if v.endswith('k') else 1))
_WNUM = {'zero':0,'one':1,'two':2,'three':3,'four':4,'five':5,'six':6,'seven':7,'eight':8,'nine':9,'ten':10,
         'eleven':11,'twelve':12,'thirteen':13,'fourteen':14,'fifteen':15,'sixteen':16,'seventeen':17,
         'eighteen':18,'nineteen':19,'twenty':20,'thirty':30,'forty':40,'fifty':50,'sixty':60,'seventy':70,
         'eighty':80,'ninety':90}
def _words2num(ws):
    total = cur = 0
    for sub in ws:
        if sub in _WNUM: cur += _WNUM[sub]
        elif sub == 'hundred' and cur: cur *= 100
        elif sub == 'thousand' and cur: total += cur * 1000; cur = 0
        else: return None
    return total + cur if (total or cur) else None

_NW = r'(?:zero|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|thirteen|fourteen|fifteen|sixteen|seventeen|eighteen|nineteen|twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety|hundred|thousand)'
NUMSEQ = r'\b(' + _NW + r'(?:-' + _NW + r')*(?: ' + _NW + r'(?:-' + _NW + r')*)*)\b'
def spell_amounts(t):
    def repl(m):
        n = _words2num(m.group(1).replace('-', ' ').split())
        return str(n) if n is not None else m.group(1)
    return re.sub(NUMSEQ, repl, t)
def parse_qty(q): return 1 if q in ('a', 'an') else (int(q) if q.isdigit() else WORDS.index(q))
def matchname(n, names):
    found = [x for x in names if x.strip().casefold() == n.casefold()]
    if len(found) > 1: raise ValueError('Multiple matches. Check the names in your records.')
    return found[0] if found else None

UNITS = (r'crates?|bags?|cartons?|packs?|packets?|boxes?|bottles?|pieces?|tins?|rolls?|meals?'
         r'|sachets?|cups?|plates?|bunches?|tubes?|slices?|kegs?|gallons?|litres?|liters?'
         r'|cans?|sticks?|blocks?|pairs?|sets?|tubs?|bowls?|dozens?|kg')
UNIT_RE = re.compile(r'(' + UNITS + r')(?: of)? ')
LEAD = (r'(?:(?:please|kindly|hey|so|okay|ok|um|eh) '
        r'|(?:can (?:you|i)(?: please)?|could you|will you|would you) '
        r'|(?:give me|show me|hand me|give|let me see|let me have|find me|tell me about|see my|check my) '
        r'|(?:i meant|i mean|actually|sorry|i said|no i said|correction) )+')

def norm(t):
    t = ' '.join(t.split()).strip(' .!?\'"“”‘’')
    t = re.sub(r',(?= )', '', t)
    while True:
        n = re.sub(LEAD, '', t)
        if n == t: break
        t = n.strip()
    words = t.split(); out = []; i = 0
    while i < len(words):
        if out and words[i] == out[-1]: i += 1; continue
        if len(out) >= 2 and words[i:i+2] == out[-2:]: i += 2; continue
        out.append(words[i]); i += 1
    return ' '.join(out)

def lev(a, b):
    if abs(len(a) - len(b)) > 2: return 9
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
    return prev[-1]

def near(w, targets):
    return any(lev(w, tg) <= (2 if len(tg) >= 5 else 1) for tg in targets)

GREET = ('Hello! I am MarketPilot, your business assistant. I can help you record sales, '
         'restock your inventory, track who is owing you, record repayments and check how '
         'your business is doing today. What would you like me to do?')
MISSING = '“{0}” is not in your inventory yet. I can create it for you — say “I bought 5 {0}” with your quantity. Or add it on the Inventory page.'
DRAFT_READY = 'Your draft is ready below. Please check the details — nothing has been saved yet.'
FALLBACK = 'Sorry, I did not quite get that. Try “Sold 2 Eggs at 5000 each”, “I bought 5 crates of Eggs”, “Ade paid me 2000”, “I spent 3000 on transport”, “Sales today” or “Transaction history”.'
SKIPWORDS = r'(?:skip|no|dont know|do not know|unknown|not sure|pass|later|no idea)'

def product_lookup(tail, products):
    unit = UNIT_RE.match(tail)
    name_guess = (tail[unit.end():] if unit else tail).strip()
    unit_guess = unit.group(1) if unit else None
    if unit_guess and unit_guess.endswith('s') and not unit_guess.endswith('ss'): unit_guess = unit_guess[:-1]
    product = matchname(tail, products)
    if not product and unit: product = matchname(name_guess, products)
    return product, name_guess, unit_guess

def item_from_seg(seg, products, sale):
    """Parse one 'NUM unit name (at X each)' segment into an item dict."""
    m = re.fullmatch('(' + NUM + r') (?:more )?(.+)', seg.strip())
    if not m: raise ValueError('no-item')
    q = parse_qty(m.group(1)); rest = m.group(2)
    price = cost = None
    p = re.search(' at ' + M + '(?: each)?$', rest)
    f = re.search(r' for ' + M + '$', rest)
    if sale:
        if p: price = amount(p.group(1)); rest = rest[:p.start()]
        elif f: price = per_unit(amount(f.group(1)), q); rest = rest[:f.start()]
    else:
        if p: cost = amount(p.group(1)); rest = rest[:p.start()]
        elif f: cost = per_unit(amount(f.group(1)), q); rest = rest[:f.start()]
    product, name_guess, unit_guess = product_lookup(rest, products)
    if not product: raise ValueError('no-item')
    if sale: return dict(product=product, qty=q, price=price, unit=unit_guess)
    return dict(product=product, qty=q, cost=cost, price=price, unit=unit_guess)

DUE_RE = re.compile(r'(?:,? ?(?:and )?)?(?:(?:he|she|they|[a-z]+) )?'
                    r'(?:will |would |should |shall |is going to |going to |goes to )?'
                    r'(?:pay|pay back|settle|clear)(?: me)?(?: back)? '
                    r'(?:by |on |in |before |from |next )?(.+)$')

def strip_due(tail):
    m = DUE_RE.search(tail)
    if not m: return tail, None
    try: return tail[:m.start()].rstrip(' ,'), parse_due(m.group(1))
    except ValueError: return tail[:m.start()].rstrip(' ,'), None

CATS = [('transport', r'transport|transportation|fare|okada|keke|bus|bike|uber|taxi|waybill|delivery'),
        ('rent', r'rent|landlord'),
        ('utilities', r'electricity|electric|power|light|prepaid|meter'),
        ('fuel', r'fuel|diesel|petrol|gas|generator'),
        ('food', r'food|feeding|lunch|breakfast|dinner|drink|water'),
        ('staff', r'salary|salaries|wage|wages|staff|labour|labor|worker'),
        ('communication', r'airtime|recharge|data|phone|call|internet'),
        ('maintenance', r'repair|maintenance|fix|service'),
        ('packaging', r'packag|nylon|container|label'),
        ('tax', r'tax|levy|fee|permit|ticket')]

def expense_cat(note):
    for cat, pat in CATS:
        if re.search(pat, note): return cat
    return 'other'

def loose(t):
    words = t.split()
    def hit(targets): return any(near(w, targets) for w in words)
    if hit(['owe', 'owes', 'owing', 'debt', 'debts', 'debtor', 'debtors']) or ('who' in words and 'money' in words):
        return dict(action='report', topic='debt')
    if hit(['remind', 'reminder', 'reminders']):
        return dict(action='report', topic='remind')
    if hit(['history', 'transactions', 'transaction']):
        return dict(action='report', topic='history')
    if (hit(['today', 'daily']) or 'so far' in t) and hit(['sale', 'sales', 'sold', 'sell', 'income', 'made', 'money']):
        return dict(action='report', topic='today')
    if ('did' in words or 'done' in words or 'made' in words) and hit(['sold', 'sell', 'sales', 'bought', 'buy']):
        return dict(action='report', topic='history')
    if hit(['low', 'restock', 'restocking']):
        return dict(action='report', topic='low')
    if hit(['inventory', 'stock', 'stocks', 'products', 'goods']) or any(w in ('left', 'remain', 'remaining') for w in words):
        return dict(action='report', topic='stock')
    return None

def local(text, products, debtors):
    t = spell_amounts(norm(text.lower()))
    sell_hint = None
    if re.search(r'\b(?:buy|bought|restock(?:ed)?|received|receive|add(?:ed)?)\b', t) and re.search(r'\bsell(?:ing)?(?![a-z])', t):
        ms = re.search(r'(?:[,.;]| and)?\s*(?:i\s+)?(?:will\s+|shall\s+|wanna\s+|want\s+to\s+)?sell(?:ing)?(?![a-z])(?:\s+\w+){0,6}?\s*(?:at\s+|for\s+|is\s+)?' + M + r'(?:\s+each)?$', t)
        if ms:
            sell_hint = amount(ms.group(1))
            t = t[:ms.start()].rstrip(' .,')
    if re.fullmatch(r'(?:(?:hello|hi|hey|good morning|good afternoon|good evening|good day|how far|how you dey|how are you|marketpilot) ?)+', t):
        return GREET
    if re.search(r'\bprofits?\b|\bearnings\b|how much (?:have i|did i) (?:made|make|earn)', t):
        date, span = parse_span(t)
        return dict(action='report', topic='profit', date=date, span=span)
    if re.search(r'\bexpenses?\b|\bexpenditure\b|\bspending\b|how much (?:have i|did i) spend|what did i spend|money (?:i|have i) spent', t):
        date, span = parse_span(t)
        return dict(action='report', topic='expenses', date=date, span=span)
    for topic, pattern in [('today', r"today|today'?s sales|sales today|how much (?:have i sold|did i sell|i don sell) today|daily summary"),
                           ('low', r"low stock|what should i restock|what products are running low"),
                           ('stock', r"inventory|stock|what products do i have in stock|check stock|my inventory"),
                           ('debt', r"debts?|debtors?|who (?:is )?(?:still )?(?:owing me|owes me)(?: money)?|who (?:still )?dey owe me(?: money)?"),
                           ('remind', r"payment reminders?|reminders?|who (?:should|must|need(?:s)? to|will) pay(?: me)?(?: back)?(?: today|tomorrow)?|who has(?:n'?t| not) paid(?: me)?|who is due(?: today)?|debt due"),
                           ('history', r"(?:transaction |sales |recent |last |full )*history|(?:transaction |sales )?records|recent transactions|last transactions|transactions")]:
        if re.fullmatch('(?:show (?:me )?)?(?:my |the |our )?(?:' + pattern + ')', t):
            return dict(action='report', topic=topic)
    m = re.fullmatch(r'(?:show (?:me )?)?(?:my )?(?:sales|what did i sell|what i sold|how much did i sell|how much have i sold|transactions|purchases) (?:on |for )?(.+)', t)
    if m:
        dd = parse_day(m[1])
        if dd == now()[:10]: return dict(action='report', topic='today', date=dd)
        return dict(action='report', topic='day', date=dd)
    m = re.fullmatch('(' + NAME + r') (?:don pay|paid|repaid)(?: me)? ' + M + '(?: today)?', t)
    if m:
        who = matchname(m[1], debtors)
        if not who: raise ValueError('Check the name under Debtors. No matching outstanding balance.')
        return dict(action='repayment', customer=who, amount=amount(m[2]))
    m = re.fullmatch('(' + NAME + r') (?:will|would|shall|should|is going to|going to|goes to|wants? to) pay(?: me)?(?: back)? (?:by |on |in |before |from |next )?(.+)', t)
    if m:
        who = matchname(m[1], debtors) or m[1].title()
        try: due = parse_due(m.group(2))
        except ValueError:
            raise ValueError('When will they pay? Say “tomorrow”, “friday” or “25 December”.')
        return dict(action='due', customer=who, due=due)
    m = re.fullmatch(r'(?:i )?(?:just )?(?:spent|spend|paid) ' + M + r' (?:on|for) (.+)', t)
    if m:
        note = m.group(2).strip()
        return dict(action='expense', amount=amount(m.group(1)), category=expense_cat(note), note=note)
    m = re.fullmatch(r'(?:i )?(?:just )?(lost|damaged|spoilt|spoiled|threw away) (' + NUM + r') (?:more )?(.+)', t)
    if m:
        verb, q, tail = m.groups()
        reason = 'lost' if verb == 'lost' else 'damaged' if 'damag' in verb else 'spoiled'
        product, name_guess, unit_guess = product_lookup(tail, products)
        if not product: raise ValueError(MISSING.format(name_guess.title()))
        return dict(action='adjust', product=product, qty=parse_qty(q), reason=reason, unit=unit_guess)
    m = re.fullmatch('(' + NUM + r') (?:more )?(.+?) (?:got |was |were )?(damaged|spoilt|spoiled|stolen|lost|expired|missing|bad)', t)
    if m:
        q, tail, reason = m.groups()
        reason = {'spoilt': 'spoiled', 'bad': 'spoiled'}.get(reason, reason)
        product, name_guess, unit_guess = product_lookup(tail, products)
        if not product: raise ValueError(MISSING.format(name_guess.title()))
        return dict(action='adjust', product=product, qty=parse_qty(q), reason=reason, unit=unit_guess)
    if re.search(r'\bdamag\w*|\bwaste\b', t):
        date, span = parse_span(t)
        return dict(action='report', topic='damage', date=date, span=span)
    m = re.fullmatch(r'(?:i (?:just )?)?(?:want(?:ed)? to |need(?:ed)? to )?(sold|sell|buy|bought|received|receive|restock|restocked|add) (?:some|a few|several|plenty of|plenty) (?:more )?(.+)', t)
    if m:
        verb, tail = m.groups()
        sale = verb in ('sold', 'sell')
        cost = None; new_price = sell_hint
        if not sale:
            fp = re.search(r' for ' + M + '$', tail)
            pp = re.search(' at ' + M + '(?: each)?$', tail)
            if pp: cost = amount(pp.group(1)); tail = tail[:pp.start()]
            elif fp: cost = per_unit(amount(fp.group(1)), 1); tail = tail[:fp.start()]
        product, name_guess, unit_guess = product_lookup(tail, products)
        if not product:
            if sale: raise ValueError(MISSING.format(name_guess.title()))
            return dict(action='create', name=name_guess.title(), unit=unit_guess, qty=1, cost=cost, price=new_price, pack=None)
        return dict(action='sale', items=[dict(product=product, qty=1, price=None, unit=unit_guess)], customer='', paid=None, due=None) if sale \
            else dict(action='restock', product=product, qty=1, cost=cost, price=new_price, unit=unit_guess)
    m = re.fullmatch(r'(?:i (?:just )?)?(?:want(?:ed)? to |need(?:ed)? to )?(sold|sell|buy|bought|received|receive|restock|restocked|add) (' + NUM + r') (?:more )?(.+)', t)
    if m:
        verb, q_raw, tail = m.groups(); q = parse_qty(q_raw)
        sale = verb in ('sold', 'sell')
        # ---- multi-item: "2 eggs and 3 bags of rice ..." ----
        if re.search(r'(?: and |, )' + NUM + r'\b', tail):
            body, due = strip_due(tail)
            paid = None; who = ''
            if sale:
                payment = re.search(r' (?:and )?(?:(?:he|she|they) )?(?:only )?paid(?: me)? ' + M + '$', body)
                if payment: paid = amount(payment.group(1)); body = body[:payment.start()]
                elif body.endswith(' on credit'): paid = 0; body = body[:-10]
                elif body.endswith(' paid in full'): body = body[:-13]
            for _ in range(2):
                cust = re.search(' to (' + NAME + r')$', body)
                if cust and not re.search(r'\b(and|on|at|for|paid|will|pay)\b', cust[1]): who = cust[1]; body = body[:cust.start()]
            segs = [s for s in re.split(r'(?:,? and |, )', q_raw + ' ' + body) if s.strip()]
            if len(segs) >= 2:
                try:
                    items = [item_from_seg(s, products, sale) for s in segs]
                except ValueError as e:
                    if str(e) != 'no-item': raise
                    items = None
                if items:
                    if sale:
                        if who: who = matchname(who, debtors) or who.title()
                        return dict(action='sale', items=items, customer=who, paid=paid, due=due)
                    return dict(action='restock', items=items)
        paid = None; who = ''; price = None; cost = None; new_price = sell_hint
        tail, due = strip_due(tail)
        if sale:
            payment = re.search(r' (?:and )?(?:(?:he|she|they) )?(?:only )?paid(?: me)? ' + M + '$', tail)
            if payment: paid = amount(payment.group(1)); tail = tail[:payment.start()]
            elif tail.endswith(' on credit'): paid = 0; tail = tail[:-10]
            elif tail.endswith(' paid in full'): tail = tail[:-13]
            def strip_price(t):
                p = re.search(' at ' + M + '(?: each)?$', t)
                if p: return t[:p.start()], amount(p.group(1))
                f = re.search(r' for ' + M + '$', t)
                if f: return t[:f.start()], per_unit(amount(f.group(1)), q)
                return t, None
            tail, price = strip_price(tail)
            customer = re.search(' to (' + NAME + r')$', tail)
            if customer and not re.search(r'\b(and|on|at|for|paid|will|pay)\b', customer[1]): who = customer[1]; tail = tail[:customer.start()]
            tail, price2 = strip_price(tail)
            if price2 is not None: price = price2
            if not who:
                customer = re.search(' to (' + NAME + r')$', tail)
                if customer and not re.search(r'\b(and|on|at|for|paid|will|pay)\b', customer[1]): who = customer[1]; tail = tail[:customer.start()]
            product, name_guess, unit_guess = product_lookup(tail, products)
            if not product: raise ValueError(MISSING.format(name_guess.title()))
            if who: who = matchname(who, debtors) or who.title()
            return dict(action='sale', items=[dict(product=product, qty=q, price=price, unit=unit_guess)], customer=who, paid=paid, due=due)
        sp = re.search(r' (?:and |,)(?:i )?(?:will )?sell(?:ing)?(?: price)? (?:at |for )?' + M + '(?: each)?$', tail)
        if sp: new_price = amount(sp.group(1)); tail = tail[:sp.start()]
        f = re.search(r' for ' + M + '$', tail)
        p = re.search(' at ' + M + '(?: each)?$', tail)
        if p: cost = amount(p.group(1)); tail = tail[:p.start()]
        elif f: cost = per_unit(amount(f.group(1)), q); tail = tail[:f.start()]
        product, name_guess, unit_guess = product_lookup(tail, products)
        if not product:
            return dict(action='create', name=name_guess.title(), unit=unit_guess, qty=q, cost=cost, price=new_price, pack=None)
        return dict(action='restock', product=product, qty=q, cost=cost, price=new_price, unit=unit_guess)
    return loose(t)

# ---------------- follow-up questions ----------------
NOT_ANSWER = object()

def next_question(d):
    """Return dict(field, idx, prompt) for the first missing detail, or None."""
    asked = d.get('_asked') or []
    def pack_q(idx, name, unit):
        u = canon(unit or 'unit')
        return dict(field='pack', idx=idx,
                    prompt=f'How many pieces make one {u} of {name}? I need that to convert pieces and {u}s.')
    if d['action'] == 'create':
        u = d.get('unit') or 'unit'
        if not d.get('price') and ('price', 0) not in asked:
            return dict(field='price', idx=0,
                        prompt=f'What will you sell each {u} of {d["name"]} for? (In naira.)')
        if d.get('cost') is None and ('cost', 0) not in asked:
            return dict(field='cost', idx=0,
                        prompt=f'How much did each {u} cost? (Say “skip” to record it without a cost.)')
        return None
    if d['action'] in ('sale', 'restock', 'adjust'):
        for idx, it in enumerate(items_of(d)):
            p = prod_info(it['product'])
            if p and it.get('unit') and p.get('unit') and canon(it['unit']) != canon(p['unit']):
                if canon(it['unit']) in ('piece', 'dozen') and (not p.get('pack_size') or int(p['pack_size']) <= 1):
                    return pack_q(idx, it['product'], p.get('unit'))
            if d['action'] == 'restock' and it.get('cost') is None and ('cost', idx) not in asked:
                unit_lbl = it.get('unit') or canon(p.get('unit') if p else 'unit') or 'unit'
                return dict(field='cost', idx=idx,
                            prompt=f'How much did each {unit_lbl} cost? (Say “skip” to record it without a cost.)')
    return None

def parse_answer(field, text):
    t = spell_amounts(norm(text.lower()))
    if field in ('cost', 'price'):
        if re.fullmatch(SKIPWORDS, t): return None
        t2 = re.sub(r'^(?:each \w+ |per \w+ |each |per |cost |price |it (?:was|is|cost|costs) |that (?:was|is) |the (?:cost|price)(?: was| is)? |about |is |was )+', '', t)
        m = re.fullmatch(M + r'(?:\s*(?:each|per (?:a |\w+)|naira))?', t2)
        if m: return amount(m.group(1))
        return NOT_ANSWER
    if field == 'pack':
        if re.fullmatch(SKIPWORDS, t):
            raise ValueError('I really need this one — how many pieces make one of those? (A whole number like 12.)')
        m = re.fullmatch('(' + NUM + r')(?:\s*(?:pieces?|pcs?|in (?:a|each|one) \w+))?$', t)
        if m:
            n = parse_qty(m.group(1))
            if n >= 2: return n
        return NOT_ANSWER
    return NOT_ANSWER

def fill_answer(d, q, val):
    field, idx = q['field'], q.get('idx', 0)
    if field == 'price':
        d['price'] = val
    elif field == 'cost':
        if 'items' in d: d['items'][idx]['cost'] = val
        elif d['action'] == 'restock': d['cost'] = val
        else: d['cost'] = val
    elif field == 'pack':
        with db.conn() as c:
            ensure_schema(c)
            name = items_of(d)[idx]['product']
            c.execute('UPDATE products SET pack_size=? WHERE name=?', (int(val), name))
    d.setdefault('_asked', []).append((field, idx))

def validate(d):
    a = d['action']
    if a == 'sale':
        if not d.get('items'): raise ValueError('Provide at least one item.')
        if d.get('paid') is not None: cents(d['paid'])
        for i in d['items']:
            qty(i['qty']); i['product']
            if i.get('price') is not None: cents(i['price'])
        if not isinstance(d.get('customer') or '', str): raise TypeError
    elif a == 'restock':
        for i in items_of(d):
            qty(i['qty'])
            if i.get('cost') is not None: cents(i['cost'])
            if i.get('price') is not None: cents(i['price'])
    elif a == 'adjust':
        qty(d['qty'])
        if not isinstance(d.get('reason') or '', str): raise TypeError
    elif a == 'expense':
        cents(d['amount'])
        if not isinstance(d.get('note') or '', str): raise TypeError
    elif a == 'create':
        if type(d.get('qty')) != int or not 0 <= d['qty'] <= 10**8: raise ValueError('Use a whole quantity.')
        cents(d.get('price') or 0)
        if d.get('cost') is not None: cents(d['cost'])
        if not isinstance(d.get('name') or '', str): raise TypeError
    elif a == 'repayment':
        if not isinstance(d.get('customer') or '', str): raise TypeError
        cents(d['amount'])
    elif a == 'due':
        if not isinstance(d.get('customer') or '', str): raise TypeError
        parse_day(d['due'])
    else:
        raise TypeError

def turn(text, ask, products, debtors):
    """One conversation turn → (reply, ask_state, pending). Pure logic; render() wires it up."""
    d = None
    if ask:
        try:
            ans = parse_answer(ask['field'], text)
        except ValueError as e:
            return (str(e), ask, None)
        if ans is not NOT_ANSWER:
            dd = ask['d']
            try:
                if ask['field'] in ('cost', 'price') and ans is not None:
                    cents(ans)
                fill_answer(dd, ask, ans)
            except ValueError as e:
                return (str(e), ask, None)
            ack = 'No problem — recorded without a cost. ' if ans is None and ask['field'] == 'cost' else \
                  ('Great, ' if ask['field'] == 'pack' else 'Noted. ')
            q = next_question(dd)
            if q:
                return (ack + q['prompt'], dict(d=dd, field=q['field'], idx=q['idx'], prompt=q['prompt'],
                                                when=ask['when'], token=ask['token'], source=ask['source']), None)
            try:
                validate(dd)
            except Exception as e:
                return (str(e) if isinstance(e, ValueError) else 'Check the draft below.', None, None)
            return (ack + DRAFT_READY, None, (dd, ask['token'], ask['source'], ask['when']))
        # not an answer — maybe a fresh command
        try:
            d = local(text, products, debtors)
        except ValueError as e:
            return (str(e), ask, None)
        if d is None:
            return ('Sorry, I did not catch that. ' + ask.get('prompt', 'Please answer the question.'), ask, None)
        if isinstance(d, str):
            return (d, ask, None)
        # a real command → it supersedes the question
    else:
        try:
            d = local(text, products, debtors)
        except ValueError as e:
            return (str(e), None, None)
        if isinstance(d, str):
            return (d, None, None)
        if d is None:
            return (FALLBACK, None, None)
    if d['action'] == 'report':
        return (report(d['topic'], d.get('date'), d.get('span', 'day')), None, None)
    q = next_question(d)
    if q:
        return (q['prompt'], dict(d=d, field=q['field'], idx=q['idx'], prompt=q['prompt'], when=now(),
                                  token=uuid.uuid4().hex, source=text), None)
    try:
        validate(d)
    except Exception as e:
        return (str(e) if isinstance(e, ValueError) else 'Check your records and try again.', None, None)
    return (DRAFT_READY, None, (d, uuid.uuid4().hex, text, now()))

# ---------------- UI ----------------
def render(api_key):
    st.header('MarketPilot assistant')
    st.caption('Local first · ₦ · Lagos time')
    s = st.session_state
    history = s.setdefault('pilot_chat', [])
    if st.button('Clear conversation and cancel draft'):
        for k in ('pilot_chat', 'pilot_pending', 'pilot_ask', 'pilot_text', 'pilot_hash', 'pilot_audio'):
            s.pop(k, None)
        st.rerun()
    for role, text in history:
        st.chat_message(role).text(text)
    if s.get('pilot_ask') and not s.get('pilot_pending'):
        st.info('💬 ' + s.pilot_ask.get('last_q', 'A question is waiting — answer it below, or say something new to start over.'))
    if 'pilot_pending' in s:
        d, token, source, when = s.pilot_pending
        st.subheader('Review ' + d['action'])
        st.text(source)
        if st.button('Cancel draft'):
            del s.pilot_pending; st.rerun()
        if d['action'] == 'sale':
            for idx, item in enumerate(d['items']):
                p = item['product']
                st.text(p + (f" ({item.get('unit')})" if item.get('unit') else ''))
                item['qty'] = int(st.number_input('Quantity', min_value=1, value=int(item['qty']), key=token+str(idx)+'qty'))
                item['price'] = st.number_input('Unit price (₦ · 0 = use inventory price)', min_value=0.0,
                                                value=float(item.get('price') or 0), key=token+str(idx)+'price') or None
            d['customer'] = st.text_input('Customer (required for credit)', d.get('customer') or '', key=token+'who')
            initial = d['paid']
            mode = st.radio('Payment', ['Paid in full', 'On credit', 'Part payment'],
                            index=0 if initial is None else 1 if cents(initial) == 0 else 2, key=token+'mode')
            d = dict(d, paid=None if mode == 'Paid in full' else 0 if mode == 'On credit'
                     else st.number_input('Paid now (₦)', min_value=0., value=float(initial or 0), key=token+'amt'))
            if mode == 'Part payment' and not d['paid']:
                st.info('Enter amount received.'); return
            due_in = st.text_input('Payment due date (optional: “tomorrow”, “friday”, “25 December”)',
                                   d.get('due') or '', key=token+'due')
            if due_in.strip():
                try: d['due'] = parse_due(due_in)
                except ValueError: st.warning('Date not understood — leave empty or try “tomorrow”.')
        elif d['action'] == 'restock':
            its = items_of(d)
            for idx, item in enumerate(its):
                st.text(item['product'] + (f" ({item.get('unit')})" if item.get('unit') else ''))
                item['qty'] = int(st.number_input('Quantity', min_value=1, value=int(item['qty']), key=token+str(idx)+'qty'))
                item['cost'] = st.number_input('Cost per unit (₦ · optional)', min_value=0.0,
                                               value=float(item.get('cost') or 0), key=token+str(idx)+'cost') or None
                item['price'] = st.number_input('New selling price (₦ · 0 = keep current)', min_value=0.0,
                                                value=float(item.get('price') or 0), key=token+str(idx)+'price') or None
            if 'items' in d:
                d['items'] = its
            else:
                d['qty'], d['cost'], d['price'] = its[0]['qty'], its[0]['cost'], its[0]['price']
        elif d['action'] == 'create':
            st.text(f"{d['name']} ({d['unit']}) · new product")
            d['qty'] = int(st.number_input('Starting quantity', min_value=0, value=int(d.get('qty') or 0), key=token+'qty'))
            d['cost'] = st.number_input('Cost per unit (₦ · optional)', min_value=0.0,
                                        value=float(d.get('cost') or 0), key=token+'cost') or None
            price_in = st.number_input('Selling price per unit (₦)', min_value=0.0,
                                       value=float(d.get('price') or 0), key=token+'price')
            if not price_in:
                st.info('Enter the selling price to continue.'); return
            d['price'] = price_in
            d['pack'] = int(st.number_input(f'Pieces per {d["unit"]} (1 = never sell pieces)', min_value=1,
                                            value=int(d.get('pack') or 1), key=token+'pack'))
        elif d['action'] == 'adjust':
            st.text(f"{d['product']} · {d.get('reason', '')}")
            d['qty'] = int(st.number_input('Quantity', min_value=1, value=int(d['qty']), key=token+'qty'))
        elif d['action'] == 'expense':
            st.text(f"{d.get('category', 'other')} · {d.get('note', '')}")
        elif d['action'] == 'due':
            st.text(f"{d['customer']} · payment due {day_fmt(d['due'])}")
        try:
            preview = process(d, when=when)
        except ValueError as e:
            st.warning(str(e)); return
        except Exception as e:
            st.error('Cannot prepare this draft. Cancel and check your records.')
            st.caption('Detail: ' + str(e)); return
        st.code(preview, language=None)
        if st.button('Confirm ' + d['action'], key=token+hashlib.sha256(preview.encode()).hexdigest(), type='primary'):
            try:
                process(d, token, preview, when)
            except ValueError as e:
                st.warning(str(e)); return
            except Exception as e:
                st.error('Nothing was saved. Please try again.')
                st.caption('Detail: ' + str(e)); return
            del s.pilot_pending
            history.append(('assistant', 'Saved. ✅\n' + preview))
            st.rerun()
        return
    st.caption('Try “I sold 2 crates of eggs and 3 bags of rice to Ade on credit”, “I bought 10 crates of eggs” (I will ask the cost), “I sold 3 pieces of Indomie at 800 each”, “Who should pay me today?”, “How much profit did I make today?” or “Transaction history”.')

    def handle(text):
        try:
            products = db.get_products().name.tolist(); debtors = db.debtors().customer.tolist()
            ask = s.get('pilot_ask')
            reply, ask_state, pending = turn(text, ask, products, debtors)
            if ask_state:
                ask_state['last_q'] = reply
                s.pilot_ask = ask_state
            else:
                s.pop('pilot_ask', None)
            if pending:
                s.pilot_pending = pending
            history.extend([('user', text), ('assistant', reply)])
        except Exception as e:
            history.extend([('user', text), ('assistant', 'Something went wrong and nothing was saved. Please try again. Detail: ' + str(e))])
        st.rerun()

    audio = st.audio_input('Speak a transaction')
    if audio:
        data = audio.getvalue(); h = hashlib.sha256(data).hexdigest()
        if s.get('pilot_hash') != h:
            try:
                with st.spinner('Transcribing…'):
                    said = voice.transcribe(data, api_key)
                s.pilot_hash = h
            except Exception:
                said = None
                st.error('Transcription failed. Check AssemblyAI or type below.')
            if said and said.strip():
                handle(said.strip())
            elif said is not None:
                st.warning('I could not hear any words. Please try again or type below.')
    with st.form('pilot_send', clear_on_submit=True):
        text = st.text_input('Type a command and press Enter', placeholder='e.g. I bought 20 cartons of Indomie at 8000 each')
        send = st.form_submit_button('Ask MarketPilot')
    if send and text.strip():
        handle(text.strip())
