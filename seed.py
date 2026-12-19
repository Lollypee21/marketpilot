"""MarketPilot demo data for the hackathon submission and live demo.

SAFE: backs up marketpilot.db first (one-time), then writes a clean sample
dataset with realistic names and figures. No real personal data.
Run in the folder that contains app.py:   python seed.py
"""
import os, shutil
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import db
import pilot

LAGOS = ZoneInfo('Africa/Lagos')
TODAY = datetime.now(LAGOS).date()

def at(days, h, m):
    return (TODAY + timedelta(days=days)).isoformat() + f'T{h:02d}:{m:02d}:00'

def run(d, when, tag):
    prev = pilot.process(d, when=when)
    pilot.process(d, 'seed-' + tag, prev, when)
    head = [l for l in prev.splitlines() if not l.startswith('Date:')]
    print('  ok  ' + (head[0] if head else prev))

def main():
    if not os.path.exists('marketpilot.db'):
        print('marketpilot.db not found. Run this in the inner folder (the one with app.py).')
        return
    bak = 'marketpilot_before_demo_seed.db'
    if not os.path.exists(bak):
        shutil.copy('marketpilot.db', bak)
        print('Backup saved as ' + bak + ' (your own data is safe in there)')
    with db.conn() as c:
        pilot.ensure_schema(c)
        for t in ('pilot_receipts', 'adjustments', 'expenses', 'purchases', 'payments', 'sales', 'products'):
            try: c.execute(f'DELETE FROM {t}')
            except Exception: pass
    print('Seeding demo data (sample trader: Mama Aisha’s shop)...')

    # ---- two days ago: opening stock ----
    run(dict(action='create', name='Eggs', unit='crate', qty=20, cost='4000', price='5200', pack=None), at(-2, 8, 30), 'p1')
    run(dict(action='create', name='Rice', unit='bag', qty=5, cost='78000', price='88000', pack=None), at(-2, 8, 35), 'p2')
    run(dict(action='create', name='Indomie', unit='carton', qty=15, cost='8000', price='9500', pack=12), at(-2, 8, 40), 'p3')
    run(dict(action='create', name='Milk', unit='carton', qty=10, cost='4700', price='5000', pack=12), at(-2, 8, 45), 'p4')
    run(dict(action='create', name='Garri', unit='paint', qty=12, cost='3500', price='4500', pack=None), at(-2, 8, 50), 'p5')
    run(dict(action='expense', amount='2500', category='transport', note='transport to market'), at(-2, 12, 10), 'e1')
    run(dict(action='sale', items=[dict(product='Eggs', qty=3, price='5200', unit=None)],
             customer='', paid=None, due=None), at(-2, 12, 15), 's1')
    run(dict(action='sale', items=[dict(product='Rice', qty=2, price='88000', unit=None)],
             customer='Mama Blessing', paid='0', due=pilot.parse_day('yesterday')), at(-2, 15, 45), 's2')

    # ---- yesterday: trading, spoilage, part payment ----
    run(dict(action='sale', items=[dict(product='Indomie', qty=5, price='9500', unit=None)],
             customer='', paid=None, due=None), at(-1, 9, 20), 's3')
    run(dict(action='sale', items=[dict(product='Milk', qty=3, price='550', unit='piece')],
             customer='', paid=None, due=None), at(-1, 10, 5), 's4')
    run(dict(action='adjust', product='Eggs', qty=2, reason='damaged', unit=None), at(-1, 11, 0), 'a1')
    run(dict(action='expense', amount='3000', category='transport', note='transport'), at(-1, 13, 30), 'e2')
    run(dict(action='expense', amount='1500', category='communication', note='recharge card'), at(-1, 16, 0), 'e3')
    run(dict(action='repayment', customer='Mama Blessing', amount='50000'), at(-1, 17, 20), 'r1')

    # ---- today ----
    run(dict(action='restock', product='Eggs', qty=10, cost='4100', price=None, unit=None), at(0, 8, 15), 'b1')
    run(dict(action='sale', items=[dict(product='Eggs', qty=4, price='5200', unit=None)],
             customer='', paid=None, due=None), at(0, 9, 30), 's5')
    run(dict(action='sale', items=[dict(product='Milk', qty=2, price='5000', unit=None),
                                   dict(product='Indomie', qty=6, price='900', unit='piece')],
             customer='', paid=None, due=None), at(0, 10, 5), 's6')
    run(dict(action='sale', items=[dict(product='Garri', qty=3, price='4500', unit=None)],
             customer='Uncle Bode', paid='0', due=(TODAY + timedelta(days=3)).isoformat()), at(0, 11, 0), 's7')
    run(dict(action='expense', amount='3000', category='transport', note='transport'), at(0, 12, 30), 'e4')
    run(dict(action='expense', amount='1500', category='other', note='ice block for the shop'), at(0, 13, 0), 'e5')

    print()
    print('Done! Restart the app, then try:')
    print('  “How much profit did I make today?”')
    print('  “Who should pay me today?”')
    print('  “What got damaged this week?”')
    print('  “I sold 2 crates of eggs and 3 bags of rice to Tunde on credit, he will pay tomorrow”')
    print()
    print('Your own data is backed up in ' + bak + '.')

if __name__ == '__main__':
    main()
