"""Smoke test for the updated app.py — executes it with stubbed modules against a real sqlite DB."""
import os, sys, types, sqlite3, contextlib
BASE = os.path.dirname(os.path.abspath(__file__))

fails = []
def check(label, cond, extra=''):
    print(('PASS  ' if cond else 'FAIL  ') + label + (f'  {extra}' if extra and not cond else ''))
    if not cond: fails.append(label)

class El:
    def __init__(self, rec, menu=None):
        self.rec = rec
        self.menu = menu
    def __enter__(self): return self
    def __exit__(self, *a): return False
    def radio(self, *a, **k): return self.menu
    def title(self, *a, **k): pass
    def divider(self): pass
    def number_input(self, label='', **k):
        if 'Amount' in label: return 2500.0
        return 3
    def selectbox(self, label='', options=None, **k):
        opts = list(options) if options is not None else ['x']
        return opts[0] if opts else 'x'
    def text_input(self, label='', *a, **k):
        if 'Currency' in label: return '₦'
        return 'okada fare'
    def form_submit_button(self, label='', **k): return True
    def button(self, *a, **k): return False
    def metric(self, *a, **k): self.rec.append(('metric', a))
    def subheader(self, *a, **k): pass
    def header(self, *a, **k): pass
    def dataframe(self, *a, **k): pass
    def caption(self, *a, **k): pass
    def warning(self, *a, **k): pass
    def error(self, *a, **k): pass
    def info(self, *a, **k): pass
    def success(self, *a, **k): pass
    def bar_chart(self, *a, **k): pass
    def line_chart(self, *a, **k): pass
    def markdown(self, *a, **k): pass

class MockSt(types.ModuleType):
    def __init__(self, menu, rec):
        super().__init__('streamlit')
        self.rec = rec
        self.sidebar = El(rec, menu)
        self.session_state = {}
    def set_page_config(self, **k): pass
    def radio(self, *a, **k): return self.sidebar.menu
    def title(self, *a, **k): pass
    def divider(self): pass
    def form(self, *a, **k): return El(self.rec)
    def expander(self, *a, **k): return El(self.rec)
    def columns(self, spec): return [El(self.rec) for _ in range(spec if isinstance(spec, int) else len(spec))]
    def text_input(self, label='', *a, **k): return self.sidebar.text_input(label, *a, **k)
    def number_input(self, label='', **k): return self.sidebar.number_input(label, **k)
    def selectbox(self, label='', options=None, **k): return self.sidebar.selectbox(label, options, **k)
    def form_submit_button(self, label='', **k): return True
    def button(self, *a, **k): return False
    def header(self, *a, **k): self.rec.append(('header', a))
    def subheader(self, *a, **k): pass
    def dataframe(self, df, **k): self.rec.append(('df', df))
    def metric(self, *a, **k): self.rec.append(('metric', a))
    def info(self, *a, **k): self.rec.append(('info', a))
    def success(self, *a, **k): self.rec.append(('success', a))
    def warning(self, *a, **k): self.rec.append(('warning', a))
    def error(self, *a, **k): self.rec.append(('error', a))
    def caption(self, *a, **k): self.rec.append(('caption', a))
    def markdown(self, *a, **k): pass
    def line_chart(self, *a, **k): pass
    def bar_chart(self, *a, **k): pass

def exec_app(menu):
    src = open(os.path.join(BASE, 'app.py'), encoding='utf-8').read()
    con = sqlite3.connect(':memory:')
    con.row_factory = sqlite3.Row
    con.executescript('''
        CREATE TABLE products(id INTEGER PRIMARY KEY, name TEXT, unit TEXT, price REAL, stock INTEGER, reorder INTEGER);
        INSERT INTO products(name,unit,price,stock,reorder) VALUES('Eggs','crate',5000,10,5);
    ''')
    dbmod = types.ModuleType('db')
    @contextlib.contextmanager
    def conn():
        try:
            yield con
            con.commit()
        except Exception:
            con.rollback()
            raise
    dbmod.conn = conn
    dbmod.init_db = lambda: None
    import pandas as pd
    dbmod.get_products = lambda: pd.DataFrame([dict(r) for r in con.execute('SELECT * FROM products')])
    dbmod.sales_df = lambda *a, **k: pd.DataFrame({
        'ts': pd.Series(dtype='datetime64[ns]'), 'total': pd.Series(dtype=float),
        'amount_paid': pd.Series(dtype=float), 'product': pd.Series(dtype=str), 'qty': pd.Series(dtype=int)})
    dbmod.low_stock = lambda: pd.DataFrame(columns=['name', 'stock'])
    dbmod.debtors = lambda: pd.DataFrame(columns=['customer', 'balance'])
    dbmod.payments_df = lambda: pd.DataFrame()
    rec = []
    stmod = MockSt(menu, rec)
    dot = types.ModuleType('dotenv')
    dot.load_dotenv = lambda *a, **k: None
    stubs = {'streamlit': stmod, 'db': dbmod, 'voice': types.ModuleType('voice'), 'pilot': types.ModuleType('pilot'), 'dotenv': dot}
    old = {k: sys.modules.get(k) for k in stubs}
    sys.modules.update(stubs)
    try:
        g = {'__name__': '__main__', '__file__': os.path.join(BASE, 'app.py')}
        exec(compile(src, 'app.py', 'exec'), g)
    finally:
        for k, v in old.items():
            if v is None: sys.modules.pop(k, None)
            else: sys.modules[k] = v
    return con, rec

# expenses page
con, rec = exec_app('Expenses')
row = con.execute('SELECT * FROM expenses').fetchone()
check('expenses page saves row', row is not None and abs(row['amount'] - 2500) < 0.01 and row['category'] == 'transport' and row['note'] == 'okada fare', str(dict(row) if row else None))
check('expenses page shows table + total', any(r[0] == 'df' and len(r[1]) == 1 for r in rec) and any(r[0] == 'metric' and '2,500.00' in str(r[1]) for r in rec))

# damages page
con, rec = exec_app('Damages')
adj = con.execute('SELECT * FROM adjustments').fetchone()
stock = con.execute("SELECT stock FROM products WHERE name='Eggs'").fetchone()[0]
check('damages page records adjustment', adj is not None and adj['qty'] == 3 and adj['reason'] == 'damaged', str(dict(adj) if adj else None))
check('damages page updates stock 10→7', stock == 7, str(stock))
check('damages page shows log', any(r[0] == 'df' and len(r[1]) == 1 for r in rec))

# dashboard still works (user's original page untouched)
con, rec = exec_app('Dashboard')
check('dashboard still runs', any(r[0] == 'header' and 'Dashboard' in str(r[1]) for r in rec))

# debtors still works
con, rec = exec_app('Debtors')
check('debtors still runs', any(r[0] == 'success' or r[0] == 'header' for r in rec))

# source-level: menu + dispatch wiring
src = open(os.path.join(BASE, 'app.py'), encoding='utf-8').read()
check('menu lists both pages', '"Expenses", "Damages"' in src or "'Expenses', 'Damages'" in src)
check('dispatch wired', '"Expenses": expenses, "Damages": damages' in src)
check('money helper used on new pages', 'money(df["Amount"].sum())' in src)
check('no use_container_width in new code', 'use_container_width' not in src)

# auto-backup + redesigned dashboard
_c = sqlite3.connect(os.path.join(BASE, 'marketpilot.db')); _c.execute('CREATE TABLE IF NOT EXISTS t(x)'); _c.commit(); _c.close()
con, rec = exec_app('Dashboard')
import glob as _g
check('auto-backup copies database daily', bool(_g.glob(os.path.join(BASE, 'backups', 'marketpilot_*.db'))), 'backups folder empty')
check('new dashboard has charts + metrics', any(r[0] == 'header' and 'Business Dashboard' in str(r[1]) for r in rec) and sum(1 for r in rec if r[0] == 'metric') >= 4, str([r for r in rec if r[0] == 'metric']))
check('dashboard handles empty sales safely', not any(r[0] == 'error' for r in rec), str([r for r in rec if r[0] == 'error']))

print()
print('FAILED: ' + ', '.join(fails) if fails else 'ALL TESTS PASSED')
sys.exit(1 if fails else 0)
