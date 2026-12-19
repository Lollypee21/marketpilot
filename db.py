"""SQLite data layer for MarketPilot."""
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timedelta

import pandas as pd

DB_PATH = "marketpilot.db"


@contextmanager
def conn():
    c = sqlite3.connect(DB_PATH)
    c.row_factory = sqlite3.Row
    try:
        yield c
        c.commit()
    finally:
        c.close()


def init_db():
    with conn() as c:
        c.executescript(
            """
            CREATE TABLE IF NOT EXISTS products (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT UNIQUE NOT NULL,
                price REAL NOT NULL DEFAULT 0,
                stock INTEGER NOT NULL DEFAULT 0,
                low_stock_threshold INTEGER NOT NULL DEFAULT 5
            );
            CREATE TABLE IF NOT EXISTS sales (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                ts TEXT NOT NULL,
                product_id INTEGER NOT NULL REFERENCES products(id),
                qty INTEGER NOT NULL,
                unit_price REAL NOT NULL,
                total REAL NOT NULL,
                amount_paid REAL NOT NULL,
                customer TEXT NOT NULL DEFAULT ''
            );
            CREATE TABLE IF NOT EXISTS payments (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                ts TEXT NOT NULL,
                customer TEXT NOT NULL,
                amount REAL NOT NULL
            );
            """
        )


def _now():
    return datetime.now().isoformat(timespec="seconds")


# ---------- products / inventory ----------
def get_products() -> pd.DataFrame:
    with conn() as c:
        return pd.read_sql_query(
            "SELECT id, name, price, stock, low_stock_threshold FROM products ORDER BY name", c
        )


def add_product(name, price, stock, threshold):
    with conn() as c:
        c.execute(
            "INSERT INTO products (name, price, stock, low_stock_threshold) VALUES (?,?,?,?)",
            (name.strip(), price, stock, threshold),
        )


def update_products(df: pd.DataFrame):
    with conn() as c:
        for r in df.itertuples():
            c.execute(
                "UPDATE products SET price=?, stock=?, low_stock_threshold=? WHERE id=?",
                (float(r.price), int(r.stock), int(r.low_stock_threshold), int(r.id)),
            )


def restock(product_id, qty):
    with conn() as c:
        c.execute("UPDATE products SET stock = stock + ? WHERE id=?", (qty, product_id))


def low_stock() -> pd.DataFrame:
    with conn() as c:
        return pd.read_sql_query(
            "SELECT name, stock, low_stock_threshold FROM products "
            "WHERE stock <= low_stock_threshold ORDER BY stock",
            c,
        )


# ---------- sales ----------
def record_basket(lines, customer: str, paid_total: float):
    """lines: list of (product_name, qty). Raises ValueError on bad input."""
    customer = (customer or "").strip()
    with conn() as c:
        items, grand = [], 0.0
        for name, qty in lines:
            row = c.execute("SELECT * FROM products WHERE name=?", (name,)).fetchone()
            if row is None:
                raise ValueError(f"Unknown product: {name}")
            qty = int(qty)
            if qty < 1:
                raise ValueError(f"Quantity for {name} must be at least 1")
            if row["stock"] < qty:
                raise ValueError(f"Only {row['stock']} {name} left in stock (you tried {qty})")
            total = qty * row["price"]
            items.append((row, qty, total))
            grand += total
        if paid_total < grand and not customer:
            raise ValueError("Enter the customer's name when a sale is not fully paid.")
        remaining = paid_total
        for row, qty, total in items:
            paid = min(remaining, total)
            remaining -= paid
            c.execute(
                "INSERT INTO sales (ts, product_id, qty, unit_price, total, amount_paid, customer) "
                "VALUES (?,?,?,?,?,?,?)",
                (_now(), row["id"], qty, row["price"], total, paid, customer),
            )
            c.execute("UPDATE products SET stock = stock - ? WHERE id=?", (qty, row["id"]))
    return grand


def sales_df(days: int | None = None) -> pd.DataFrame:
    q = (
        "SELECT s.ts, p.name AS product, s.qty, s.unit_price, s.total, s.amount_paid, s.customer "
        "FROM sales s JOIN products p ON p.id = s.product_id"
    )
    params = ()
    if days is not None:
        q += " WHERE s.ts >= ?"
        params = ((datetime.now() - timedelta(days=days)).isoformat(),)
    q += " ORDER BY s.ts DESC"
    with conn() as c:
        df = pd.read_sql_query(q, c, params=params)
    df["ts"] = pd.to_datetime(df["ts"])
    return df


# ---------- debtors ----------
def debtors() -> pd.DataFrame:
    with conn() as c:
        owed = pd.read_sql_query(
            "SELECT customer, SUM(total - amount_paid) AS owed FROM sales "
            "WHERE customer <> '' GROUP BY customer",
            c,
        )
        paid = pd.read_sql_query(
            "SELECT customer, SUM(amount) AS repaid FROM payments GROUP BY customer", c
        )
    df = owed.merge(paid, on="customer", how="left").fillna({"repaid": 0})
    df["balance"] = (df["owed"] - df["repaid"]).round(2)
    return df[df["balance"] > 0.001][["customer", "owed", "repaid", "balance"]].sort_values(
        "balance", ascending=False
    )


def record_payment(customer, amount):
    with conn() as c:
        c.execute(
            "INSERT INTO payments (ts, customer, amount) VALUES (?,?,?)", (_now(), customer, amount)
        )


def payments_df() -> pd.DataFrame:
    with conn() as c:
        return pd.read_sql_query(
            "SELECT ts, customer, amount FROM payments ORDER BY ts DESC", c
        )
