"""Full regression + P1 suite for pilot.py — mocked streamlit/voice/db, in-memory SQLite."""
import os, sys, types, sqlite3, contextlib, importlib
BASE = os.path.dirname(os.path.abspath(__file__))
from datetime import datetime, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

con = sqlite3.connect(':memory:')
con.row_factory = sqlite3.Row
con.executescript('''
CREATE TABLE products(id INTEGER PRIMARY KEY, name TEXT, unit TEXT, price REAL, stock INTEGER);
CREATE TABLE sales(ts TEXT, product_id INTEGER, qty INTEGER, unit_price REAL, total REAL, amount_paid REAL, customer TEXT);
CREATE TABLE payments(ts TEXT, customer TEXT, amount REAL);
INSERT INTO products(name,unit,price,stock) VALUES('Eggs','crate',5000,11);
INSERT INTO products(name,unit,price,stock) VALUES('Rice','bag',70000,4);
''')

import pandas as pd

dbmod = types.ModuleType('db')

@contextlib.contextmanager
def _conn():
    try:
        yield con
        con.commit()
    except Exception:
        con.rollback()
        raise

def get_products():
    return pd.read_sql('SELECT * FROM products', con)

def debtors():
    rows = con.execute('SELECT customer, sum(total) owed, sum(amount_paid) repaid FROM sales WHERE customer<>"" GROUP BY customer').fetchall()
    out = [{'customer': r['customer'], 'owed': r['owed'], 'repaid': r['repaid'], 'balance': (r['owed'] or 0) - (r['repaid'] or 0)} for r in rows]
    for r in con.execute('SELECT customer, sum(amount) amt FROM payments GROUP BY customer'):
        for o in out:
            if o['customer'] == r['customer']:
                o['repaid'] += r['amt'] or 0
                o['balance'] -= r['amt'] or 0
    return pd.DataFrame(out, columns=['customer', 'owed', 'repaid', 'balance'])

def low_stock():
    df = get_products()
    return df[df.stock <= 2].reset_index(drop=True)

dbmod.conn = _conn
dbmod.get_products = get_products
dbmod.debtors = debtors
dbmod.low_stock = low_stock
sys.modules['db'] = dbmod

voicemod = types.ModuleType('voice')
voicemod.transcribe = lambda *a, **k: ''
sys.modules['voice'] = voicemod
sys.modules['streamlit'] = types.ModuleType('streamlit')

sys.path.insert(0, BASE)
import pilot
importlib.reload(pilot)

pilot.now = lambda: '2026-12-18T12:00:00'  # frozen clock: these tests are date-proof
TODAY = '2026-12-18'
fails = []
def check(label, cond, extra=''):
    print(('PASS  ' if cond else 'FAIL  ') + label + (f'  {extra}' if extra and not cond else ''))
    if not cond: fails.append(label)

# ---------- 1. greeting ----------
g = pilot.local('hello, good morning', ['Eggs', 'Rice'], [])
check('greeting mentions MarketPilot', isinstance(g, str) and 'MarketPilot' in g and 'Hello' in g)
check('greeting has no Local prefix', isinstance(g, str) and 'Local' not in g)

# ---------- 2. restock (no cost) ----------
d = pilot.local('I bought 5 crates of eggs', ['Eggs', 'Rice'], [])
check('buy parsed as restock', d == dict(action='restock', product='Eggs', qty=5, cost=None, price=None, unit='crate'), str(d))
W = '2026-12-18T10:00:00'
prev = pilot.process(d, when=W)
check('restock preview has Date line', prev.startswith('Date: Fri 18 Dec 2026, 10:00'), prev)
check('restock preview shows stock change', '11 → 16' in prev, prev)
check('restock preview says cost not recorded', 'Cost not recorded' in prev, prev)
pilot.process(d, 'tok1', prev, W)
stock = con.execute("SELECT stock FROM products WHERE name='Eggs'").fetchone()[0]
check('stock updated 11→16', stock == 16, str(stock))
prow = con.execute("SELECT ts,qty,unit_cost FROM purchases").fetchone()
check('purchase row carries date', prow is not None and prow['ts'] == W and prow['qty'] == 5)

# ---------- 3. sale full payment ----------
d = pilot.local('Sold 2 Eggs at 5000 each', ['Eggs', 'Rice'], [])
check('sale parsed', d['action'] == 'sale' and d['items'][0]['qty'] == 2 and d['items'][0]['price'].startswith('5000'), str(d))
W2 = '2026-12-18T11:30:00'
prev = pilot.process(d, when=W2)
check('sale preview has Date line', prev.startswith('Date: Fri 18 Dec 2026, 11:30'), prev)
check('sale preview total 10k', '₦10,000.00' in prev, prev)
pilot.process(d, 'tok2', prev, W2)
stock = con.execute("SELECT stock FROM products WHERE name='Eggs'").fetchone()[0]
check('stock after sale 16→14', stock == 14, str(stock))

# ---------- 4. credit sale + customer/price order fix ----------
d = pilot.local('I sold 3 eggs to Ade on credit', ['Eggs', 'Rice'], [])
check('credit sale parsed', d['action'] == 'sale' and d['customer'] == 'Ade' and d['paid'] == 0, str(d))
d = pilot.local('Sold 2 eggs at 5000 each to Ade on credit', ['Eggs', 'Rice'], [])
check('price before customer parsed', d['action'] == 'sale' and d['customer'] == 'Ade' and d['items'][0]['price'].startswith('5000'), str(d))
d = pilot.local('I sold 3 eggs to Ade on credit', ['Eggs', 'Rice'], [])
W3 = '2026-12-18T12:00:00'
prev = pilot.process(d, when=W3)
pilot.process(d, 'tok3', prev, W3)
bal = con.execute("SELECT sum(total)-sum(amount_paid) FROM sales WHERE customer='Ade'").fetchone()[0]
check('Ade owes 15k (3 x 5k)', abs(bal - 15000) < 0.01, str(bal))

# ---------- 5. repayment + duplicate protection ----------
d = pilot.local('Ade paid me 2000', ['Eggs', 'Rice'], ['Ade'])
check('repayment parsed', d == dict(action='repayment', customer='Ade', amount='2000'), str(d))
W4 = '2026-12-18T13:45:00'
prev = pilot.process(d, when=W4)
check('repayment preview has Date line', prev.startswith('Date: Fri 18 Dec 2026, 13:45'), prev)
pilot.process(d, 'tok4', prev, W4)
try:
    pilot.process(d, 'tok4', prev, W4)
    check('duplicate token blocked', False)
except ValueError:
    check('duplicate token blocked', True)

# ---------- 6. reports (pre-P1 state) ----------
rep = pilot.report('today')
check('today report shows date', rep.startswith('Today · Fri 18 Dec 2026'), rep.split(chr(10))[0])
check('today report shows times', '11:30' in rep and '12:00' in rep, rep)
check('today report totals', 'Sales ₦25,000.00' in rep, rep)
check('today report money received incl repayment', 'Total money received ₦12,000.00' in rep, rep)
rep = pilot.report('day', pilot.parse_day('17 december'))
check('empty day report', 'Nothing recorded on this date' in rep and '17 Dec 2026' in rep, rep)
rep = pilot.report('day', pilot.parse_day('yesterday'))
check('yesterday empty report', 'Nothing recorded' in rep, rep)
rep = pilot.report('history')
check('history has SALE entries', 'SALE · Eggs × 2' in rep, rep)
check('history has PURCHASE entries', 'PURCHASE · Eggs +5' in rep, rep)
check('history has REPAYMENT entries', 'REPAYMENT · Ade paid ₦2,000.00' in rep, rep)
check('history has dates', '18 Dec 2026 11:30' in rep, rep)
rep = pilot.report('stock')
check('stock report has last added column', 'last added' in rep, rep)
check('stock report shows purchase date', '18 Dec 2026' in rep, rep)
check('stock report has avg cost column', 'avg cost' in rep, rep)
rep = pilot.report('debt')
check('debt report has last activity column', 'last activity' in rep, rep)
check('debt money formatted', '₦15,000.00' in rep and '15000.0' not in rep, rep)

# ---------- 7. dates ----------
check('parse_day 17 december', pilot.parse_day('17 december') == '2026-12-17')
check('parse_day 17/12/2026', pilot.parse_day('17/12/2026') == '2026-12-17')
check('parse_day 2026-12-17', pilot.parse_day('2026-12-17') == '2026-12-17')
check('parse_day 1st jan 2027', pilot.parse_day('1st january 2027') == '2027-01-01')
try:
    pilot.parse_day('banana')
    check('bad date rejected', False)
except ValueError:
    check('bad date rejected', True)
d = pilot.local('what did i sell on 17 december', ['Eggs'], ['Ade'])
check('day query routed', d == dict(action='report', topic='day', date='2026-12-17'), str(d))
d = pilot.local('sales yesterday', ['Eggs'], ['Ade'])
check('yesterday routed to day', d.get('topic') == 'day', str(d))
d = pilot.local('transaction history', ['Eggs'], ['Ade'])
check('history query routed', d == dict(action='report', topic='history'), str(d))
d = pilot.local('who is owing me money', ['Eggs'], ['Ade'])
check('debt query routed', d == dict(action='report', topic='debt'), str(d))

# ---------- 8. source checks ----------
src = open(os.path.join(BASE, 'pilot.py'), encoding='utf-8').read()
check('no Gemini toggle', 'toggle' not in src.lower() and 'GEMINI' not in src)
check('no Local prefix', "'Local'" not in src and 'Local ·' not in src)
check('no cloud function', 'def cloud' not in src and 'google' not in src)
check('voice transcription kept', 'voice.transcribe' in src)
check('no Transcribe button', 'Transcribe' not in src)
check('auto transcribe on recording', 's.pilot_hash = h' in src)
check('single-line Enter input', 'st.text_input' in src and 'st.text_area' not in src)

# ---------- 9. quantities + product handling ----------
d = pilot.local('i sold a crate of eggs', ['Eggs', 'Rice'], [])
check('a/an quantity = 1', d['action'] == 'sale' and d['items'][0]['qty'] == 1, str(d))
try:
    pilot.local('i sold a bottle of coke', ['Eggs', 'Rice'], [])
    check('sale of unknown product names itself', False)
except ValueError as e:
    check('sale of unknown product names itself', 'Coke' in str(e) and 'inventory' in str(e).lower(), str(e))

# ---------- 10. phone robustness ----------
for phrase, topic in [('Give me my my transaction history.', 'history'),
                      ('Give me transaction history.', 'history'),
                      ('Who is owing me owing me money?', 'debt'),
                      ('Who os owing me', 'debt'),
                      ('Who is Owen Mills?', 'debt'),
                      ('Who is going?', 'debt'),
                      ('Sales today', 'today')]:
    d = pilot.local(phrase, ['Eggs'], ['Ade'])
    check('robust: ' + phrase, d == dict(action='report', topic=topic), str(d))
d = pilot.local('Winds, Owyhee!', ['Eggs'], ['Ade'])
check('garbage stays fallback', d is None, str(d))
d = pilot.local('I meant i bought 1 roll of bournvita', ['Eggs'], [])
check('correction → create Bournvita', d['action'] == 'create' and d['name'] == 'Bournvita' and d['unit'] == 'roll', str(d))
d = pilot.local('I bought 1 meal of barfeta', ['Eggs'], [])
check('meal-of → create Barfeta', d['action'] == 'create' and d['name'] == 'Barfeta' and d['unit'] == 'meal', str(d))
d = pilot.local('I bought some Coca-Cola', ['Eggs'], [])
check('some → create Coca-Cola qty 1', d['action'] == 'create' and d['name'] == 'Coca-Cola' and d['qty'] == 1, str(d))
d = pilot.local('I bought five packs of cocacola', ['Eggs'], [])
check('five packs → create Cocacola', d['action'] == 'create' and d['name'] == 'Cocacola' and d['unit'] == 'pack' and d['qty'] == 5, str(d))
d = pilot.local('i bought 2 noodles', ['Eggs'], [])
check('2 noodles → create Noodles', d['action'] == 'create' and d['name'] == 'Noodles' and d['qty'] == 2, str(d))
d = pilot.local('I bought some Eggs', ['Eggs'], [])
check('some known product → restock qty 1', d == dict(action='restock', product='Eggs', qty=1, cost=None, price=None, unit=None), str(d))
d = pilot.local('i want to buy 5 eggs', ['Eggs'], [])
check('want to buy parsed', d == dict(action='restock', product='Eggs', qty=5, cost=None, price=None, unit=None), str(d))

# ================= P1 =================
# ---------- 11. purchase cost tracking ----------
d = pilot.local('I bought 5 crates of eggs at 4000 each', ['Eggs', 'Rice'], [])
check('cost per unit parsed', d['action'] == 'restock' and Decimal(d['cost']) == 4000 and d['qty'] == 5, str(d))
W5 = '2026-12-18T14:00:00'
prev = pilot.process(d, when=W5)
check('cost in preview', 'Cost ₦4,000.00 each • total ₦20,000.00' in prev, prev)
pilot.process(d, 'tokA', prev, W5)
r = con.execute("SELECT stock,avg_cost FROM products WHERE name='Eggs'").fetchone()
check('stock 11→16 and avg_cost 4000', r['stock'] == 16 and abs(r['avg_cost'] - 4000) < 0.01, str(dict(r)))
uc = con.execute("SELECT unit_cost FROM purchases WHERE unit_cost IS NOT NULL").fetchone()['unit_cost']
check('purchase stores unit_cost', abs(uc - 4000) < 0.01, str(uc))

d = pilot.local('I bought 5 crates of eggs for 30000', ['Eggs', 'Rice'], [])
check('total cost → per unit 6000', d['action'] == 'restock' and Decimal(d['cost']) == Decimal('6000.00'), str(d))
W6 = '2026-12-18T14:30:00'
prev = pilot.process(d, when=W6)
pilot.process(d, 'tokB', prev, W6)
r = con.execute("SELECT stock,avg_cost FROM products WHERE name='Eggs'").fetchone()
check('moving avg cost 5000', r['stock'] == 21 and abs(r['avg_cost'] - 5000) < 0.01, str(dict(r)))

d = pilot.local('Sold 2 eggs at 6000 each', ['Eggs', 'Rice'], [])
W7 = '2026-12-18T15:00:00'
prev = pilot.process(d, when=W7)
pilot.process(d, 'tokC', prev, W7)
uc = con.execute("SELECT unit_cost FROM sales WHERE unit_cost IS NOT NULL").fetchone()['unit_cost']
check('sale snapshots cost 5000', abs(uc - 5000) < 0.01, str(uc))
r = con.execute("SELECT stock FROM products WHERE name='Eggs'").fetchone()['stock']
check('stock 21→19 after sale', r == 19, str(r))

d = pilot.local('I bought 2 crates of eggs at 3000 each and sell at 7000', ['Eggs', 'Rice'], [])
check('sell-at price update parsed', d['action'] == 'restock' and Decimal(d['cost']) == 3000 and Decimal(d['price']) == 7000, str(d))

# ---------- 12. expenses ----------
d = pilot.local('I spent 3000 on transport', ['Eggs'], [])
check('expense transport', d == dict(action='expense', amount='3000', category='transport', note='transport'), str(d))
d = pilot.local('i spent 15k on shop rent', ['Eggs'], [])
check('expense 15k rent', d['action'] == 'expense' and Decimal(d['amount']) == 15000 and d['category'] == 'rent', str(d))
d = pilot.local('spent 2000 for electricity', ['Eggs'], [])
check('expense electricity→utilities', d['action'] == 'expense' and d['category'] == 'utilities', str(d))
d = pilot.local('I paid 5000 for diesel', ['Eggs'], [])
check('expense diesel→fuel', d['action'] == 'expense' and d['category'] == 'fuel', str(d))
d = pilot.local('I spent 1000 on provisions', ['Eggs'], [])
check('expense fallback other', d['action'] == 'expense' and d['category'] == 'other' and d['note'] == 'provisions', str(d))
for i, (phrase, w) in enumerate([('I spent 3000 on transport', '2026-12-18T16:00:00'),
                                 ('i spent 15k on shop rent', '2026-12-18T16:01:00'),
                                 ('spent 2000 for electricity', '2026-12-18T16:02:00'),
                                 ('I paid 5000 for diesel', '2026-12-18T16:03:00'),
                                 ('I spent 1000 on provisions', '2026-12-18T16:04:00')]):
    dd = pilot.local(phrase, ['Eggs'], [])
    prev = pilot.process(dd, when=w)
    pilot.process(dd, 'tokE' + str(i), prev, w)
tot = con.execute('SELECT sum(amount) FROM expenses').fetchone()[0]
check('expenses committed total 26000', abs(tot - 26000) < 0.01, str(tot))

# ---------- 13. damaged / lost stock ----------
d = pilot.local('5 crates of eggs got damaged', ['Eggs', 'Rice'], [])
check('got damaged parsed', d == dict(action='adjust', product='Eggs', qty=5, reason='damaged', unit='crate'), str(d))
d = pilot.local('I lost 2 crates of eggs', ['Eggs', 'Rice'], [])
check('lost parsed', d == dict(action='adjust', product='Eggs', qty=2, reason='lost', unit='crate'), str(d))
d = pilot.local('3 bags of rice got stolen', ['Eggs', 'Rice'], [])
check('stolen parsed', d == dict(action='adjust', product='Rice', qty=3, reason='stolen', unit='bag'), str(d))
d = pilot.local('2 bags of rice expired', ['Eggs', 'Rice'], [])
check('expired parsed', d['action'] == 'adjust' and d['reason'] == 'expired', str(d))
for i, (phrase, w) in enumerate([('5 crates of eggs got damaged', '2026-12-18T17:00:00'),
                                 ('I lost 2 crates of eggs', '2026-12-18T17:01:00'),
                                 ('3 bags of rice got stolen', '2026-12-18T17:02:00')]):
    dd = pilot.local(phrase, ['Eggs', 'Rice'], [])
    prev = pilot.process(dd, when=w)
    check('adjust in preview', 'Adjustment •' in prev and '→' in prev, prev)
    pilot.process(dd, 'tokJ' + str(i), prev, w)
r = con.execute("SELECT stock FROM products WHERE name='Eggs'").fetchone()['stock']
check('eggs 19→12 after damage+loss', r == 12, str(r))
r = con.execute("SELECT stock FROM products WHERE name='Rice'").fetchone()['stock']
check('rice 4→1 after stolen', r == 1, str(r))
row = con.execute("SELECT qty,reason FROM adjustments ORDER BY ts LIMIT 1").fetchone()
check('adjustment recorded with reason', row['qty'] == 5 and row['reason'] == 'damaged', str(dict(row)))
dd = pilot.local('I lost 9 bags of rice', ['Eggs', 'Rice'], [])
try:
    pilot.process(dd, 'tokX', pilot.process(dd), '2026-12-18T17:03:00')
    check('adjust beyond stock blocked', False)
except ValueError as e:
    check('adjust beyond stock blocked', 'Only 1' in str(e), str(e))

# ---------- 14. new product creation ----------
d = pilot.local('I bought 20 cartons of Indomie at 8000 each and sell at 9500', ['Eggs', 'Rice'], [])
check('create parsed with cost+price', d == dict(action='create', name='Indomie', unit='carton', qty=20, cost='8000', price='9500', pack=None), str(d))
W8 = '2026-12-18T18:00:00'
prev = pilot.process(d, when=W8)
check('create preview shows profit', 'Potential gross profit per carton: ₦1,500.00' in prev, prev)
pilot.process(d, 'tokM', prev, W8)
r = con.execute("SELECT * FROM products WHERE name='Indomie'").fetchone()
check('product created', r is not None and r['unit'] == 'carton' and abs(r['price'] - 9500) < 0.01 and r['stock'] == 20 and abs(r['avg_cost'] - 8000) < 0.01, str(dict(r) if r else None))
p = con.execute("SELECT qty,unit_cost FROM purchases WHERE product_id=?", (r['id'],)).fetchone()
check('purchase recorded for new product', p['qty'] == 20 and abs(p['unit_cost'] - 8000) < 0.01, str(dict(p)))
bad = dict(action='create', name='TestProd', unit='unit', qty=1, cost=None, price=0)
try:
    pilot.process(bad, 'tokN', pilot.process(bad), '2026-12-18T18:01:00')
    check('create without price blocked', False)
except ValueError as e:
    check('create without price blocked', 'selling price' in str(e), str(e))
dup = dict(action='create', name='Eggs', unit='crate', qty=1, cost=None, price=100)
try:
    pilot.process(dup, 'tokO', pilot.process(dup), '2026-12-18T18:02:00')
    check('duplicate product blocked', False)
except ValueError as e:
    check('duplicate product blocked', 'already exists' in str(e), str(e))

# ---------- 15. profit + expense reports ----------
rep = pilot.report('profit')
print('--- profit report ---'); print(rep)
check('profit: revenue 37k', 'Revenue ₦37,000.00' in rep, rep)
check('profit: cogs 10k', 'Cost of goods ₦10,000.00' in rep, rep)
check('profit: gross 27k', 'Gross profit ₦27,000.00' in rep, rep)
check('profit: net 1k', 'Expenses ₦26,000.00 | Net profit ₦1,000.00' in rep, rep)
check('profit: unknown-cost note', '2 sale(s) have no recorded cost' in rep, rep)
check('profit: spent-on breakdown', 'rent ₦15,000.00' in rep, rep)
rep = pilot.report('expenses')
print('--- expenses report ---'); print(rep)
check('expenses total 26k', 'Total ₦26,000.00' in rep, rep)
check('expenses by category', 'transport ₦3,000.00' in rep and 'fuel ₦5,000.00' in rep, rep)
check('expenses line has note', 'provisions' in rep, rep)
rep = pilot.report('today')
print('--- today report ---'); print(rep)
check('today sales line updated', 'Sales ₦37,000.00 | Collected ₦22,000.00 | On credit ₦15,000.00' in rep, rep)
check('today money received 24k', 'Total money received ₦24,000.00' in rep, rep)
check('today has Expenses section', '\nExpenses\n' in rep, rep)
check('today has Adjustments section', '\nAdjustments\n' in rep, rep)
check('today adjust line', 'Eggs −5 · damaged' in rep, rep)
check('today expense line', 'transport ₦3,000.00' in rep, rep)
check('today purchase cost shown', 'cost ₦4,000.00 each' in rep, rep)
check('today profit block', 'Gross profit ₦27,000.00' in rep and 'Net profit ₦1,000.00' in rep, rep)
rep = pilot.report('history')
check('history has EXPENSE', 'EXPENSE · transport · ₦3,000.00' in rep, rep)
check('history has ADJUST', 'ADJUST · Eggs −5 · damaged' in rep, rep)
check('history purchase shows cost', 'PURCHASE · Indomie +20 · cost ₦8,000.00 each' in rep, rep)
rep = pilot.report('stock')
check('stock shows avg cost values', '₦8,000.00' in rep and 'avg cost' in rep, rep)
rep = pilot.report('profit', None, 'week')
check('week profit spans week', 'Profit ·' in rep and 'to' in rep, rep.split(chr(10))[0])

# ---------- 16. routing ----------
d = pilot.local('How much profit did I make today?', ['Eggs'], [])
check('profit question routed', d['action'] == 'report' and d['topic'] == 'profit' and d['span'] == 'day' and d['date'] == TODAY, str(d))
d = pilot.local('show my expenses this week', ['Eggs'], [])
check('expenses week routed', d['action'] == 'report' and d['topic'] == 'expenses' and d['span'] == 'week', str(d))
d = pilot.local('expenses on 17 december', ['Eggs'], [])
check('expenses on date routed', d['action'] == 'report' and d['topic'] == 'expenses' and d['date'] == '2026-12-17', str(d))
d = pilot.local('profit this week', ['Eggs'], [])
check('profit week routed', d['action'] == 'report' and d['topic'] == 'profit' and d['span'] == 'week', str(d))
d = pilot.local('how much have i made today', ['Eggs'], [])
check('made today → profit', d['action'] == 'report' and d['topic'] == 'profit', str(d))

# ---------- 17. schema-tolerant create + damage report ----------
con2 = sqlite3.connect(':memory:')
con2.row_factory = sqlite3.Row
con2.execute('CREATE TABLE products(id INTEGER PRIMARY KEY, name TEXT NOT NULL, unit TEXT NOT NULL, price REAL NOT NULL, stock INTEGER NOT NULL, category TEXT NOT NULL, reorder INTEGER NOT NULL, note TEXT)')
pid = pilot.insert_product(con2.cursor(), dict(name='Fanta', unit='crate', price=2500.0, stock=3, avg_cost=2000.0))
row = con2.execute('SELECT * FROM products').fetchone()
check('create fills unknown NOT NULL cols', pid == 1 and row['name'] == 'Fanta' and row['category'] == '' and row['reorder'] == 0 and row['note'] is None, str(dict(row)))
d = pilot.local('what got damaged today', ['Eggs'], [])
check('damage query routed', d['action'] == 'report' and d['topic'] == 'damage', str(d))
d = pilot.local('show my damages this week', ['Eggs'], [])
check('damages week routed', d['topic'] == 'damage' and d['span'] == 'week', str(d))
d = pilot.local('5 crates of eggs got damaged', ['Eggs', 'Rice'], [])
check('adjust not stolen by damage report', d['action'] == 'adjust', str(d))
d = pilot.local('I lost 2 crates of eggs', ['Eggs', 'Rice'], [])
check('lost still adjust not report', d['action'] == 'adjust', str(d))
rep = pilot.report('damage')
print('--- damage report ---'); print(rep)
check('damage report lists losses', 'Eggs −5 · damaged' in rep and 'Eggs −2 · lost' in rep, rep)
check('damage report totals', 'Total 10 item(s) lost' in rep, rep)
check('damage report estimates value', 'Estimated value ₦35,000.00' in rep, rep)
rep = pilot.report('damage', None, 'week')
check('damage week report header', rep.startswith('Damage & losses ·'), rep.split(chr(10))[0])
rep = pilot.report('damage', '2026-12-17')
check('damage empty day', 'No damaged or lost items' in rep, rep)

# ================= P2 =================
# ---------- 18. multi-item messages ----------
from datetime import datetime as _dt
_T = lambda h, m: f'2026-12-18T{h:02d}:{m:02d}:00'
d = pilot.local('I sold 2 crates of eggs and 3 bags of rice to Ade on credit', ['Eggs', 'Rice'], ['Ade'])
check('multi sale parsed', d['action'] == 'sale' and len(d['items']) == 2 and d['customer'] == 'Ade' and d['paid'] == 0 and d['due'] is None, str(d))
check('multi sale items', d['items'][0]['product'] == 'Eggs' and d['items'][0]['qty'] == 2 and d['items'][1]['product'] == 'Rice' and d['items'][1]['qty'] == 3, str(d['items']))
try:
    pilot.process(d, 'tokP1', pilot.process(d), _T(19, 0))
    check('multi sale stock-checked', False)
except ValueError as e:
    check('multi sale stock-checked', 'Only 1 Rice' in str(e), str(e))

d = pilot.local('I bought 5 crates of eggs at 4000 each and 4 bags of rice at 72000 each', ['Eggs', 'Rice'], [])
check('multi purchase parsed', d['action'] == 'restock' and len(d['items']) == 2 and d['items'][0]['product'] == 'Eggs', str(d))
check('multi purchase per-item cost', d['items'][0]['cost'] == '4000' and d['items'][1]['cost'] == '72000' and d['items'][0]['unit'] == 'crate', str(d['items']))
prev = pilot.process(d, when=_T(19, 1))
check('multi purchase preview lists both', 'Restock • Eggs' in prev and 'Restock • Rice' in prev and 'Cost ₦4,000.00 each' in prev and 'Cost ₦72,000.00 each' in prev, prev)
pilot.process(d, 'tokP2', prev, _T(19, 1))
for nm, was in (('Eggs', 12), ('Rice', 1)):
    now_stock = con.execute('SELECT stock FROM products WHERE name=?', (nm,)).fetchone()[0]
    check(f'multi purchase stock {nm} +', now_stock == was + (5 if nm == 'Eggs' else 4), f'{was} -> {now_stock}')

TOMORROW = '2026-12-19'
d = pilot.local('I sold 2 crates of eggs and 3 bags of rice to Ade on credit, he will pay tomorrow', ['Eggs', 'Rice'], ['Ade'])
check('multi sale with due date', d['action'] == 'sale' and d['due'] == TOMORROW and d['paid'] == 0, str(d))
bal_before = con.execute("SELECT COALESCE(sum(total),0) FROM sales WHERE customer='Ade'").fetchone()[0]
prev = pilot.process(d, when=_T(19, 2))
check('multi sale preview totals', '₦220,000.00' in prev and 'Payment due' in prev, prev)
pilot.process(d, 'tokP3', prev, _T(19, 2))
bal_after = con.execute("SELECT COALESCE(sum(total),0) FROM sales WHERE customer='Ade'").fetchone()[0]
check('multi sale booked 220k to Ade', abs((bal_after - bal_before) - 220000) < 0.01, f'{bal_before} -> {bal_after}')
rows = con.execute("SELECT due_date FROM sales WHERE customer='Ade' AND due_date IS NOT NULL").fetchall()
check('due dates stored on sale rows', len(rows) >= 2 and all(r[0] == TOMORROW for r in rows), str([dict(r) for r in rows]))
try:
    pilot.local('I sold 2 eggs and a bottle of coke to Ade', ['Eggs', 'Rice'], ['Ade'])
    check('multi with unknown product stays helpful', False)
except ValueError as e:
    check('multi with unknown product stays helpful', 'Coke' in str(e), str(e))

# ---------- 19. follow-up questions ----------
reply, ask, pend = pilot.turn('I bought 10 crates of eggs', None, ['Eggs', 'Rice'], ['Ade'])
check('cost question asked', ask is not None and ask['field'] == 'cost' and 'How much did each crate cost' in reply, reply)
check('nothing pending while asking', pend is None)
reply, ask, pend = pilot.turn('4000 each', ask, ['Eggs', 'Rice'], ['Ade'])
check('answer fills cost → draft', pend is not None and ask is None and pend[0]['cost'] == '4000', str(pend))
check('draft ready wording kept', 'nothing has been saved yet' in reply, reply)
d = pend[0]; prev = pilot.process(d, when=pend[3]); pilot.process(d, pend[1], prev, pend[3])
r = con.execute("SELECT stock,avg_cost FROM products WHERE name='Eggs'").fetchone()
check('answered restock committed', r['stock'] == 25 and abs(r['avg_cost'] - 4400) < 0.01, str(dict(r)))

reply, ask, pend = pilot.turn('i bought 2 noodles', None, ['Eggs', 'Rice'], ['Ade'])
check('create asks selling price', ask and ask['field'] == 'price' and 'What will you sell each unit of Noodles for' in reply, reply)
reply, ask, pend = pilot.turn('900', ask, ['Eggs', 'Rice'], ['Ade'])
check('price answer → cost question', ask and ask['field'] == 'cost' and 'How much did each unit cost' in reply, reply)
reply, ask, pend = pilot.turn('skip', ask, ['Eggs', 'Rice'], ['Ade'])
check('skip cost → draft', pend is not None and pend[0]['cost'] is None and pend[0]['price'] == '900', str(pend))

reply, ask, pend = pilot.turn('I bought 5 crates of rice', None, ['Eggs', 'Rice'], ['Ade'])
check('second question state starts', ask and ask['field'] == 'cost', reply)
reply2, ask2, pend2 = pilot.turn('I spent 3000 on transport', ask, ['Eggs', 'Rice'], ['Ade'])
check('new command supersedes question', pend2 is not None and pend2[0]['action'] == 'expense' and ask2 is None, str(pend2))
reply, ask, pend = pilot.turn('it was 4500', None, ['Eggs', 'Rice'], ['Ade'])
check('bare answer with no question falls back', pend is None and ask is None, reply)

# ---------- 20. unit conversion ----------
d = pilot.local('I bought 12 cartons of Milk at 4800 each and sell at 5500', ['Eggs', 'Rice'], [])
check('create milk parsed', d['action'] == 'create' and d['name'] == 'Milk' and d['pack'] is None and Decimal(d['cost']) == 4800, str(d))
prev = pilot.process(d, when=_T(19, 20)); pilot.process(d, 'tokU1', prev, _T(19, 20))
reply, ask, pend = pilot.turn('i sold 3 pieces of milk at 800 each', None, ['Eggs', 'Rice', 'Milk'], ['Ade'])
check('piece sale asks pack size', ask and ask['field'] == 'pack' and 'How many pieces make one carton of Milk' in reply, reply)
reply, ask, pend = pilot.turn('12', ask, ['Eggs', 'Rice', 'Milk'], ['Ade'])
check('pack answer → draft', pend is not None and pend[0]['action'] == 'sale', str(pend))
check('pack size remembered on product', con.execute("SELECT pack_size FROM products WHERE name='Milk'").fetchone()[0] == 12)
d = pend[0]; prev = pilot.process(d, when=pend[3])
check('piece sale shows conversion', 'Milk: 3 piece' in prev and '0.25 carton' in prev, prev)
pilot.process(d, pend[1], prev, pend[3])
r = con.execute("SELECT stock FROM products WHERE name='Milk'").fetchone()[0]
check('stock 12→11.75 (3 pieces of 12)', abs(r - 11.75) < 1e-9, str(r))
row = con.execute("SELECT qty,unit,unit_price,total,unit_cost FROM sales WHERE unit='piece'").fetchone()
check('sale row in natural units', row['qty'] == 3 and row['unit'] == 'piece' and abs(row['unit_price'] - 800) < 0.01 and abs(row['total'] - 2400) < 0.01, str(dict(row)))
check('cost snapshot per piece 400', abs(row['unit_cost'] - 400) < 0.01, str(row['unit_cost']))

d = pilot.local('i sold 1 dozen of milk at 9000 each', ['Eggs', 'Rice', 'Milk'], [])
check('dozen parsed', d['action'] == 'sale' and d['items'][0]['unit'] == 'dozen', str(d))
prev = pilot.process(d, when=_T(19, 21)); pilot.process(d, 'tokU2', prev, _T(19, 21))
r = con.execute("SELECT stock FROM products WHERE name='Milk'").fetchone()[0]
check('dozen = full carton 11.75→10.75', abs(r - 10.75) < 1e-9, str(r))

d = pilot.local('I bought 24 pieces of milk at 350 each', ['Eggs', 'Rice', 'Milk'], [])
check('piece purchase parsed', d['action'] == 'restock' and d['unit'] == 'piece' and d['cost'] == '350', str(d))
prev = pilot.process(d, when=_T(19, 22))
check('piece purchase shows conversion', '2 carton' in prev and '₦8,400.00' in prev, prev)
pilot.process(d, 'tokU3', prev, _T(19, 22))
r = con.execute("SELECT stock,avg_cost FROM products WHERE name='Milk'").fetchone()
check('stock 10.75→12.75 (24 pieces = 2 cartons)', abs(r['stock'] - 12.75) < 1e-9, str(r['stock']))
check('avg cost in stock units', abs(r['avg_cost'] - 66000/14) < 0.01, str(r['avg_cost']))

d = pilot.local('I lost 6 pieces of milk', ['Eggs', 'Rice', 'Milk'], [])
check('piece loss parsed', d['action'] == 'adjust' and d['qty'] == 6 and d['unit'] == 'piece', str(d))
prev = pilot.process(d, when=_T(19, 23))
check('loss converts to 0.5 carton', '0.5 carton' in prev, prev)
pilot.process(d, 'tokU4', prev, _T(19, 23))
r = con.execute("SELECT stock FROM products WHERE name='Milk'").fetchone()[0]
check('stock 12.75→12.25 after piece loss', abs(r - 12.25) < 1e-9, str(r))
rep = pilot.report('damage')
exp_val = 7*4400 + 3*72000 + 0.5*(66000/14)
check('damage report shows piece loss', 'Milk −6 piece · lost' in rep, rep)
check('damage value counts fractions', f'Estimated value ₦{exp_val:,.2f}' in rep, rep)

# ---------- 21. debt due dates & reminders ----------
d = pilot.local('I sold 2 crates of eggs at 5000 each to Tunde on credit, he will pay tomorrow', ['Eggs', 'Rice'], [])
check('due parsed on credit sale', d['action'] == 'sale' and d['customer'] == 'Tunde' and d['paid'] == 0 and d['due'] == TOMORROW, str(d))
prev = pilot.process(d, when=_T(19, 30))
check('sale preview shows due date', 'Payment due' in prev and 'Customer: Tunde' in prev, prev)
pilot.process(d, 'tokD1', prev, _T(19, 30))
row = con.execute("SELECT due_date,total FROM sales WHERE customer='Tunde'").fetchone()
check('due date stored', row['due_date'] == TOMORROW and abs(row['total'] - 10000) < 0.01, str(dict(row)))

d = pilot.local('Tunde will pay next week', ['Eggs', 'Rice'], ['Tunde', 'Ade'])
check('standalone due parsed', d['action'] == 'due' and d['customer'] == 'Tunde', str(d))
prev = pilot.process(d, when=_T(19, 31))
check('due preview shows outstanding', 'Tunde' in prev and '₦10,000.00' in prev, prev)
pilot.process(d, 'tokD2', prev, _T(19, 31))
dd = con.execute("SELECT due_date FROM sales WHERE customer='Tunde'").fetchone()[0]
check('standalone due updates rows', dd == (_dt.fromisoformat(pilot.now()).date() + timedelta(days=7)).isoformat(), dd)

d = pilot.local('who should pay me today', ['Eggs', 'Rice'], ['Tunde', 'Ade'])
check('reminders routed', d == dict(action='report', topic='remind'), str(d))
d = pilot.local('payment reminders', ['Eggs', 'Rice'], ['Tunde', 'Ade'])
check('payment reminders routed', d == dict(action='report', topic='remind'), str(d))
d = pilot.local('who has not paid me', ['Eggs', 'Rice'], ['Tunde', 'Ade'])
check('who has not paid routed', d == dict(action='report', topic='remind'), str(d))
rep = pilot.report('remind')
print('--- reminders ---'); print(rep)
check('remind lists Tunde with balance', 'Tunde' in rep and '₦10,000.00' in rep, rep)
check('remind shows due date line', 'due' in rep, rep)
due_d = dict(action='due', customer='Tunde', due='2026-12-17')
prev = pilot.process(due_d, when=_T(19, 32))
pilot.process(due_d, 'tokD3', prev, _T(19, 32))
rep = pilot.report('remind')
check('overdue flagged', '⚠ OVERDUE · Tunde' in rep and 'was due' in rep, rep)
rep = pilot.report('today')
check('today report has Debt due section', 'Debt due' in rep and 'Tunde owes ₦10,000.00' in rep, rep)
rep = pilot.report('debt')
check('debt report shows due date column', 'due date' in rep, rep)

# ---------- 22. friendlier conversation ----------
check('greeting unchanged', pilot.local('hello', ['Eggs'], []) == pilot.GREET)
reply, ask, pend = pilot.turn('Winds, Owyhee!', None, ['Eggs'], [])
check('fallback friendly with examples', 'Sorry, I did not quite get that' in reply and 'Sold 2 Eggs' in reply, reply)
reply, ask, pend = pilot.turn('I bought 5 crates of eggs', None, ['Eggs'], [])
check('question prompt polite with skip hint', ask and reply.startswith('How much did each crate cost') and 'skip' in reply.lower(), reply)
reply, ask, pend = pilot.turn('skip', ask, ['Eggs'], [])
check('skip answered warmly', pend is not None and 'No problem' in reply and 'nothing has been saved yet' in reply, reply)
src2 = open(os.path.join(BASE, 'pilot.py'), encoding='utf-8').read()
check('unit checkbox removed', 'no conversion' not in src2 and 'quantities match my inventory units' not in src2)

# ---------- 23. live-bug regressions (found on the user's PC, 18 Dec night) ----------
# products table WITHOUT a unit column — the real app's schema
con3 = sqlite3.connect(':memory:')
con3.row_factory = sqlite3.Row
con3.executescript('''
CREATE TABLE products(id INTEGER PRIMARY KEY, name TEXT, price REAL, stock INTEGER);
CREATE TABLE sales(ts TEXT, product_id INTEGER, qty INTEGER, unit_price REAL, total REAL, amount_paid REAL, customer TEXT);
CREATE TABLE payments(ts TEXT, customer TEXT, amount REAL);
INSERT INTO products(name,price,stock) VALUES('Eggs',5000,10);
''')
@contextlib.contextmanager
def _conn3():
    try:
        yield con3
        con3.commit()
    except Exception:
        con3.rollback(); raise
_old_conn = dbmod.conn
dbmod.conn = _conn3
d = pilot.local('I bought 5 crates of eggs at 4000 each', ['Eggs'], [])
prev = pilot.process(d, when=_T(20, 0))
pilot.process(d, 'tokR1', prev, _T(20, 0))
r = con3.execute('SELECT stock,avg_cost FROM products').fetchone()
check('restock works on unit-less schema', r['stock'] == 15 and abs(r['avg_cost'] - 4000) < 0.01, str(dict(r)))
d = pilot.local('Sold 2 eggs at 5000 each', ['Eggs'], [])
prev = pilot.process(d, when=_T(20, 1))
pilot.process(d, 'tokR2', prev, _T(20, 1))
r = con3.execute('SELECT stock FROM products').fetchone()[0]
check('sale works on unit-less schema', r == 13, str(r))
dbmod.conn = _old_conn

# natural answers to the cost question
reply, ask, pend = pilot.turn('I bought 10 crates of eggs', None, ['Eggs'], [])
reply, ask, pend = pilot.turn('each crate cost #4000', ask, ['Eggs'], [])
check('natural cost answer understood', pend is not None and pend[0]['cost'] == '4000', reply)
reply, ask, pend = pilot.turn('I bought 4 crates of eggs', None, ['Eggs'], [])
check('cost question restarts', ask and 'How much did each crate cost' in reply, reply)
reply, ask, pend = pilot.turn('huh what?', ask, ['Eggs'], [])
check('question survives gibberish', ask is not None and 'How much did each crate cost' in reply, reply)
reply, ask, pend = pilot.turn('#4000 each', ask, ['Eggs'], [])
check('answer after gibberish works', pend is not None and pend[0]['cost'] == '4000', reply)

# stray quotes and bad due phrases must not destroy the message
d = pilot.local('I sold 2 crates of eggs and 3 bags of rice to Ade on credit, he will pay tomorrow"', ['Eggs', 'Rice'], [])
check('trailing quote tolerated', d['action'] == 'sale' and len(d['items']) == 2 and d['due'] == TOMORROW and d['paid'] == 0, str(d))
d = pilot.local('I sold 2 crates of eggs and 3 bags of rice to Ade on credit, he will pay next month', ['Eggs', 'Rice'], [])
check('unparsable due phrase keeps the sale', d['action'] == 'sale' and len(d['items']) == 2 and d['due'] is None and d['customer'] == 'Ade', str(d))

# ---------- 24. phone live bugs (19 Dec) ----------
d = pilot.local('I bought a bag of rice for #50,000 and I will sell a bag of rice for #55,000', ['Eggs'], [])
check('combined buy+sell creates product', d['action'] == 'create' and d['name'] == 'Rice', str(d))
check('combined buy+sell cost', abs(float(d['cost']) - 50000) < 0.01, str(d))
check('combined buy+sell price', d['price'] == '55000', str(d))
d = pilot.local('I bought 2 bags of rice at 50000 and I will sell for 55000', ['Rice'], [])
check('combined restock cost+price filled', d['action'] == 'restock' and d['cost'] == '50000' and d['price'] == '55000', str(d))
d = pilot.local('I bought a bag of rice for 50000. I will sell, I will sell for 55000', ['Eggs'], [])
check('punctuated sell clause parsed', d['action'] == 'create' and abs(float(d['cost']) - 50000) < 0.01 and abs(float(d['price']) - 55000) < 0.01, str(d))
d = pilot.local('I bought a bag of milk for 2500 and I will sell for 3200', ['Eggs'], [])
check('combined create no question needed', d['action'] == 'create' and abs(float(d['cost']) - 2500) < 0.01 and abs(float(d['price']) - 3200) < 0.01
      and pilot.next_question(d) is None, str(d))
check('four thousand answer', pilot.parse_answer('cost', 'four thousand') == '4000', str(pilot.parse_answer('cost', 'four thousand')))
check('four thousand naira answer', pilot.parse_answer('cost', 'Four thousand naira.') == '4000', str(pilot.parse_answer('cost', 'Four thousand naira.')))
check('twenty five thousand answer', pilot.parse_answer('price', 'twenty five thousand') == '25000', str(pilot.parse_answer('price', 'twenty five thousand')))
check('fifty-five thousand hyphen', pilot.parse_answer('cost', 'fifty-five thousand') == '55000', str(pilot.parse_answer('cost', 'fifty-five thousand')))
check('one thousand five hundred answer', pilot.parse_answer('cost', 'one thousand five hundred') == '1500', str(pilot.parse_answer('cost', 'one thousand five hundred')))
check('digit answer unchanged', pilot.parse_answer('cost', '#4000') == '4000')
check('skip still works', pilot.parse_answer('cost', 'skip') is None)
d = pilot.local('I bought two bags of rice', ['Rice'], [])
check('word quantity parsed', d['action'] == 'restock' and d['qty'] == 2, str(d))
d = pilot.local('I sold 2 crates of eggs to Ade on credit, he will pay tomorrow', ['Eggs'], ['Ade'])
check('sell clause no sale regression', d['action'] == 'sale' and d['items'][0]['product'] == 'Eggs' and d['customer'] == 'Ade', str(d))
d = pilot.local('Ade paid me twenty thousand', ['Eggs'], ['Ade'])
check('word amount repayment', d['action'] == 'repayment' and d['amount'] == '20000', str(d))
d = pilot.local('I bought a bag of rice for #50,000 and selling price is #55,000', ['Eggs'], [])
check('selling price is form', d['action'] == 'create' and abs(float(d['price']) - 55000) < 0.01 and abs(float(d['cost']) - 50000) < 0.01, str(d))

print()
print('FAILED: ' + ', '.join(fails) if fails else 'ALL TESTS PASSED')
sys.exit(1 if fails else 0)
