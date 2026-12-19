import os, shutil
from datetime import datetime
from zoneinfo import ZoneInfo

import pandas as pd
import streamlit as st

import db
import voice
import pilot

st.set_page_config(page_title="MarketPilot", page_icon="🧭", layout="wide")

st.markdown("""
<style>
.block-container {padding-top: 2.2rem; padding-bottom: 2rem;}
header[data-testid="stHeader"] {background: transparent !important; backdrop-filter: none !important; box-shadow: none !important;}
.mp-hero {
  background: linear-gradient(135deg, #0B1F3A 0%, #008751 140%);
  color: #fff; border-radius: 18px; padding: 18px 22px; margin: 0 0 1.2rem 0;
  display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap; gap: 10px;
  box-shadow: 0 8px 24px rgba(11,31,58,0.18);
}
.mp-title {font-size: 1.55rem; font-weight: 800; letter-spacing: 0.2px; color: #ffffff;}
.mp-tag {opacity: 0.92; font-size: 0.95rem; color: #e6f4ee;}
.mp-pill {
  background: rgba(255,255,255,0.16); border: 1px solid rgba(255,255,255,0.35);
  border-radius: 999px; padding: 8px 16px; font-size: 0.85rem; font-weight: 600;
}
[data-testid="stMetric"] {
  background: #ffffff; border: 1px solid #E4E9F0; border-top: 4px solid #008751;
  border-radius: 14px; padding: 14px 16px; box-shadow: 0 2px 10px rgba(11,31,58,0.06);
}
[data-testid="stMetricLabel"] {color: #55607A;}
[data-testid="stMetricValue"] {color: #0B1F3A; font-weight: 800; font-size: 1.35rem;}
h1, h2, h3 {font-weight: 750;}
.stButton > button, .stFormSubmitButton > button {
  background: #008751; color: #fff; border: none; border-radius: 12px;
  font-weight: 650; padding: 0.55rem 1.3rem; transition: 0.15s ease;
}
.stButton > button:hover, .stFormSubmitButton > button:hover {
  background: #00693F; color: #fff;
}
details {border: 1px solid rgba(120,130,150,0.28); border-radius: 12px;}
[data-testid="stDataFrame"], [data-testid="stTable"] {
  border: 1px solid #E4E9F0; border-radius: 12px; overflow: hidden;
}
@media (max-width: 700px) {
  .block-container {padding: 0.7rem; padding-top: 3.2rem;}
  .mp-hero {display: block; padding: 14px 16px;}
  .mp-title {font-size: 1.25rem; margin-bottom: 2px;}
  .mp-tag {font-size: 0.85rem;}
  [data-testid="stMetric"] {padding: 10px 12px;}
  .stButton > button, .stFormSubmitButton > button {width: 100%; padding: 0.75rem;}
}
</style>
<div class="mp-hero">
  <div>
    <div class="mp-title">🧭 MarketPilot</div>
    <div class="mp-tag">Voice-powered bookkeeping — speak it, it is recorded.</div>
  </div>
</div>
""", unsafe_allow_html=True)


def _auto_backup():
    try:
        base = os.path.dirname(os.path.abspath(__file__))
        src = os.path.join(base, 'marketpilot.db')
        if not os.path.exists(src):
            return
        bdir = os.path.join(base, 'backups')
        os.makedirs(bdir, exist_ok=True)
        dest = os.path.join(bdir, 'marketpilot_' + datetime.now(ZoneInfo('Africa/Lagos')).strftime('%Y-%m-%d') + '.db')
        if not os.path.exists(dest):
            shutil.copy2(src, dest)
        olds = sorted(f for f in os.listdir(bdir) if f.startswith('marketpilot_') and f.endswith('.db'))
        for f in olds[:-7]:
            os.remove(os.path.join(bdir, f))
    except Exception:
        pass

_auto_backup()
db.init_db()


def _ensure_demo_data():
    try:
        with db.conn() as c:
            n = c.execute("SELECT COUNT(*) FROM products").fetchone()[0]
            try:
                s = c.execute("SELECT COUNT(*) FROM sales").fetchone()[0]
            except Exception:
                s = 0
        if n == 0 and s == 0:
            import seed
            seed.main()
    except Exception:
        pass

_ensure_demo_data()


from dotenv import load_dotenv
from pathlib import Path
load_dotenv(Path(__file__).with_name('.env'), override=True, interpolate=False)
api_key = os.getenv('ASSEMBLYAI_API_KEY', '').strip()


with st.sidebar:
    st.title("🧭 MarketPilot")
    page = st.radio("Menu", ["AI Assistant", "Dashboard", "Record sale", "Inventory", "Debtors", "Expenses", "Damages"])
    st.divider()
    cur = st.text_input("Currency symbol", "₦")

money = lambda x: f"{cur}{x:,.2f}"


def _fmt_dates(df):
    try:
        df = df.copy()
        for col in df.columns:
            if str(col).lower() in ('date', 'ts', 'when'):
                df[col] = pd.to_datetime(df[col], errors='coerce').dt.strftime('%d %b %Y, %H:%M')
        return df
    except Exception:
        return df


def now_ts():
    return datetime.now(ZoneInfo("Africa/Lagos")).replace(tzinfo=None).isoformat(timespec="seconds")


# ------------------------------------------------------------ Dashboard
def dashboard():
    st.header("📊 Business Dashboard")
    rng = st.radio("Range", ["7 days", "30 days"], horizontal=True)
    days = 7 if str(rng).startswith("7") else 30
    week = db.sales_df(days=days)
    today = week[week["ts"].dt.date == pd.Timestamp.now().date()] if not week.empty else week
    low = db.low_stock()
    owed_df = db.debtors()
    owed = owed_df["balance"].sum() if len(owed_df) else 0

    daystr = pd.Timestamp.now().strftime("%Y-%m-%d")
    profit_today = 0
    top_debt = []
    with db.conn() as c:
        try:
            gross = c.execute(
                "SELECT SUM(s.qty*(s.unit_price - COALESCE(s.unit_cost, COALESCE(p.avg_cost, 0)))) "
                "FROM sales s JOIN products p ON p.id = s.product_id WHERE s.ts LIKE ?",
                (daystr + "%",)).fetchone()[0] or 0
            exp = c.execute("SELECT SUM(amount) FROM expenses WHERE ts LIKE ?",
                            (daystr + "%",)).fetchone()[0] or 0
            profit_today = gross - exp
        except Exception:
            profit_today = 0
        try:
            top_debt = c.execute(
                "SELECT COALESCE(NULLIF(TRIM(customer),''),'Walk-in') AS who, SUM(total-amount_paid) AS bal "
                "FROM sales WHERE total > amount_paid GROUP BY who ORDER BY bal DESC LIMIT 5").fetchall()
        except Exception:
            top_debt = []

    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Sales today", money(today["total"].sum() if len(today) else 0))
    c2.metric("Cash collected today", money(today["amount_paid"].sum() if len(today) else 0))
    c3.metric("Profit today (net)", money(profit_today))
    c4.metric("Owed to you", money(owed))
    if len(low):
        st.warning("Running low: " + ", ".join(f"{r.name} ({r.stock} left)" for r in low.itertuples()))

    left, right = st.columns(2)
    with left:
        st.subheader(f"Sales trend ({rng})")
        if week.empty:
            st.caption("No sales yet — record one with the AI Assistant.")
        else:
            st.line_chart(week.groupby(week["ts"].dt.date)["total"].sum(), height=260)
    with right:
        st.subheader(f"Top products by revenue ({rng})")
        if week.empty:
            st.caption("No sales yet.")
        else:
            st.bar_chart(week.groupby("product")["total"].sum().sort_values(ascending=False), height=260)

    l2, r2 = st.columns(2)
    with l2:
        st.subheader("Debts overview")
        if top_debt:
            st.bar_chart(pd.Series({str(w): float(b) for w, b in top_debt}), height=240)
        else:
            st.caption("No outstanding debts. 🎉")
    with r2:
        st.subheader("Recent sales")
        st.dataframe(db.sales_df().head(12), width="stretch", hide_index=True)


# ------------------------------------------------------------ Record sale
def record_sale():
    st.header("Record sale")
    products = db.get_products()
    if products.empty:
        st.info("Add some products in Inventory first.")
        return
    names = products["name"].tolist()
    prices = dict(zip(products["name"], products["price"]))

    ss = st.session_state
    ss.setdefault("draft_v", 0)
    ss.setdefault("draft_lines", pd.DataFrame({"product": pd.Series(dtype=str), "qty": pd.Series(dtype=int)}))

    st.subheader("1. Speak it (optional)")
    st.caption('Try: "Sold 3 rice and 2 beans to Ade on credit"')
    audio = st.audio_input("Tap to record")
    if audio is not None and st.button("Transcribe", type="primary"):
        try:
            with st.spinner("Transcribing with AssemblyAI..."):
                if not api_key: raise ValueError('Set ASSEMBLYAI_API_KEY in .env first.')
                text = voice.transcribe(audio.getvalue(), api_key)
            ss["transcript"] = text
            parsed = voice.parse_sale(text, names)
            ss["draft_lines"] = pd.DataFrame(parsed["lines"], columns=["product", "qty"])
            ss["customer"] = parsed["customer"]
            ss["status"] = "On credit" if parsed["credit"] else "Paid in full"
            ss["draft_v"] += 1
        except Exception as e:
            st.error("Transcription failed. Check AssemblyAI configuration in .env and your connection.")
    if ss.get("transcript"):
        st.info(f"Heard: “{ss['transcript']}”")

    st.subheader("2. Check and confirm")
    lines = st.data_editor(
        ss["draft_lines"],
        key=f"editor_{ss['draft_v']}",
        num_rows="dynamic",
        width="stretch",
        column_config={
            "product": st.column_config.SelectboxColumn("Product", options=names, required=True),
            "qty": st.column_config.NumberColumn("Qty", min_value=1, step=1, default=1),
        },
    )
    valid = lines.dropna(subset=["product", "qty"])
    total = sum(prices[p] * q for p, q in zip(valid["product"], valid["qty"]))
    st.metric("Total", money(total))

    customer = st.text_input("Customer name (needed for credit)", key="customer")
    status = st.radio(
        "Payment", ["Paid in full", "On credit", "Part payment"], horizontal=True, key="status"
    )
    paid = total
    if status == "On credit":
        paid = 0.0
    elif status == "Part payment":
        paid = st.number_input("Amount paid now", min_value=0.0, max_value=float(total) or 0.0, step=100.0)

    if st.button("Save sale", type="primary", disabled=valid.empty):
        try:
            grand = db.record_basket(list(zip(valid["product"], valid["qty"])), customer, paid)
            st.success(f"Saved sale of {money(grand)}. Stock updated.")
            ss["draft_lines"] = ss["draft_lines"].iloc[0:0]
            ss["draft_v"] += 1
            ss.pop("transcript", None)
        except ValueError as e:
            st.error(str(e))


# ------------------------------------------------------------ Inventory
def inventory():
    st.header("Inventory")
    with st.expander("➕ Add a product"):
        with st.form("add_product", clear_on_submit=True):
            name = st.text_input("Name")
            c1, c2, c3 = st.columns(3)
            price = c1.number_input("Price", min_value=0.0, step=50.0)
            stock = c2.number_input("Opening stock", min_value=0, step=1)
            thr = c3.number_input("Low-stock alert at", min_value=0, value=5, step=1)
            if st.form_submit_button("Add") and name.strip():
                try:
                    db.add_product(name, price, int(stock), int(thr))
                    st.rerun()
                except Exception:
                    st.error("That product already exists.")

    products = db.get_products()
    if products.empty:
        st.info("No products yet.")
        return
    low = db.low_stock()
    if len(low):
        st.warning("Low stock: " + ", ".join(low["name"]))
    st.caption("Edit price, stock or alert level directly in the table, then save.")
    edited = st.data_editor(
        products,
        hide_index=True,
        width="stretch",
        disabled=["id", "name"],
        column_config={"id": None},
    )
    if st.button("Save changes"):
        db.update_products(edited)
        st.success("Inventory updated.")
        st.rerun()

    st.subheader("Restock")
    c1, c2, c3 = st.columns([3, 2, 1])
    item = c1.selectbox("Product", products["name"])
    qty = c2.number_input("Quantity received", min_value=1, step=1)
    if c3.button("Add stock"):
        db.restock(int(products.loc[products["name"] == item, "id"].iloc[0]), int(qty))
        st.rerun()


# ------------------------------------------------------------ Debtors
def debtors():
    st.header("Debtors")
    d = db.debtors()
    if d.empty:
        st.success("Nobody owes you anything 🎉")
    else:
        st.metric("Total owed", money(d["balance"].sum()))
        st.dataframe(d, hide_index=True, width="stretch")
        st.subheader("Record a repayment")
        c1, c2, c3 = st.columns([3, 2, 1])
        who = c1.selectbox("Customer", d["customer"])
        owed = float(d.loc[d["customer"] == who, "balance"].iloc[0])
        amt = c2.number_input("Amount paid", min_value=0.0, max_value=owed, value=owed, step=100.0)
        if c3.button("Save payment") and amt > 0:
            db.record_payment(who, amt)
            st.rerun()
    with st.expander("Repayment history"):
        st.dataframe(_fmt_dates(db.payments_df()), hide_index=True, width="stretch")
    with st.expander("Payment reminders"):
        try:
            with db.conn() as c:
                rows = [tuple(r) for r in c.execute("SELECT customer, min(due_date) FROM sales WHERE customer<>'' AND due_date IS NOT NULL AND amount_paid < total GROUP BY customer ORDER BY min(due_date)").fetchall()]
            if rows:
                for who, dd in rows:
                    st.caption(f"⏰ {who} — due {dd}")
            else:
                st.caption('No payment dates set. Tell the assistant: "Ade will pay tomorrow".')
        except Exception:
            st.caption('No payment dates yet.')


# ------------------------------------------------------------ Expenses
def expenses():
    st.header("Expenses")
    with db.conn() as c:
        c.execute("CREATE TABLE IF NOT EXISTS expenses(ts TEXT, category TEXT, amount REAL, note TEXT)")
    with st.expander("➕ Add an expense"):
        with st.form("add_expense", clear_on_submit=True):
            c1, c2 = st.columns(2)
            amount = c1.number_input("Amount", min_value=0.0, step=100.0)
            cat = c2.selectbox("Category", ["transport", "rent", "utilities", "fuel", "food", "staff", "communication", "maintenance", "packaging", "tax", "other"])
            note = st.text_input("Note (optional)")
            if st.form_submit_button("Save") and amount > 0:
                with db.conn() as c:
                    c.execute("INSERT INTO expenses(ts,category,amount,note) VALUES(?,?,?,?)", (now_ts(), cat, float(amount), note.strip()))
                st.success("Expense saved. It shows in the table below and the assistant can see it too.")
    with db.conn() as c:
        rows = [tuple(r) for r in c.execute("SELECT ts, category, amount, note FROM expenses ORDER BY ts DESC").fetchall()]
    df = pd.DataFrame(rows, columns=["Date", "Category", "Amount", "Note"])
    if df.empty:
        st.info('No expenses recorded yet. You can also tell the assistant: "I spent 3000 on transport".')
    else:
        st.metric("Total expenses", money(df["Amount"].sum()))
        st.dataframe(_fmt_dates(df), hide_index=True, width="stretch")


# ------------------------------------------------------------ Damages
def damages():
    st.header("Damaged and lost stock")
    with db.conn() as c:
        c.execute("CREATE TABLE IF NOT EXISTS adjustments(ts TEXT, product_id INTEGER, qty INTEGER, reason TEXT)")
    products = db.get_products()
    with st.expander("➕ Record damaged / lost stock"):
        if products.empty:
            st.info("Add some products in Inventory first.")
        else:
            with st.form("add_damage", clear_on_submit=True):
                c1, c2, c3 = st.columns([2, 1, 2])
                item = c1.selectbox("Product", products["name"])
                qty = c2.number_input("Quantity", min_value=1, step=1)
                reason = c3.selectbox("Reason", ["damaged", "spoiled", "lost", "stolen", "expired", "missing"])
                if st.form_submit_button("Record"):
                    row = products.loc[products["name"] == item].iloc[0]
                    stock = int(row["stock"])
                    if int(qty) > stock:
                        st.error(f"Only {stock} {item} in stock.")
                    else:
                        with db.conn() as c:
                            c.execute("UPDATE products SET stock=stock-? WHERE id=?", (int(qty), int(row["id"])))
                            c.execute("INSERT INTO adjustments(ts,product_id,qty,reason) VALUES(?,?,?,?)", (now_ts(), int(row["id"]), int(qty), reason))
                        st.success(f"Recorded: {int(qty)} {item} ({reason}). Stock updated.")
    with db.conn() as c:
        rows = [tuple(r) for r in c.execute("SELECT a.ts, p.name, a.qty, a.reason FROM adjustments a JOIN products p ON p.id=a.product_id ORDER BY a.ts DESC").fetchall()]
    df = pd.DataFrame(rows, columns=["Date", "Product", "Qty", "Reason"])
    if df.empty:
        st.info('No damaged or lost items yet. You can also tell the assistant: "5 crates of eggs got damaged".')
    else:
        st.dataframe(_fmt_dates(df), hide_index=True, width="stretch")
        st.caption(f"{int(df['Qty'].sum())} item(s) recorded in total.")


{"AI Assistant": lambda: pilot.render(api_key), "Dashboard": dashboard, "Record sale": record_sale, "Inventory": inventory, "Debtors": debtors, "Expenses": expenses, "Damages": damages}[page]()
