"""Demo data (db/demo.py) and schema upgrades (db/schema.py)."""
from __future__ import annotations

import sqlite3
from datetime import date

from db import categories, core, demo, schema, transactions, users


# ---- demo ---------------------------------------------------------------

def sequence(user_id: int) -> list[tuple]:
    return [(t["date"], t["amount_cents"], t["description"]) for t in transactions.list_transactions(user_id)]


def test_seed_demo_user_creates_plausible_data() -> None:
    uid = demo.seed_demo_user(years=1, seed=1)
    assert users.get_user(uid)["name"] == "Demo"
    rows = transactions.list_transactions(uid)
    assert rows and max(t["date"] for t in rows) <= date.today().isoformat()
    assert all((t["kind"] == "income") == (t["amount_cents"] > 0) for t in rows)
    assert any(t["category_name"] == "Salary" for t in rows)


def test_seed_demo_user_is_idempotent_and_reuses_existing_users() -> None:
    first = demo.seed_demo_user(years=1, seed=1)
    count = transactions.transaction_count(first)
    assert demo.seed_demo_user(years=1, seed=2) == first
    assert transactions.transaction_count(first) == count
    existing = users.add_user("Pre", "pass1234")
    assert demo.seed_demo_user("Pre", years=1, seed=1) == existing
    assert transactions.transaction_count(existing) > 0


def test_same_seed_gives_the_same_data() -> None:
    a = demo.seed_demo_user("A", years=1, seed=42)
    b = demo.seed_demo_user("B", years=1, seed=42)
    assert sequence(a) == sequence(b)


def test_ensure_category_creates_missing_pairs() -> None:
    uid = users.add_user("Al", "pass1234")
    with core.connect() as conn:
        created = demo._ensure_category(conn, uid, "Newtop", "Newsub", "expense")
        assert demo._ensure_category(conn, uid, "newtop", "NEWSUB", "expense") == created
        existing = demo._ensure_category(conn, uid, "Food", "Groceries", "expense")
    assert categories.get_category(uid, created)["parent_name"] == "Newtop"
    assert categories.get_category(uid, existing)["name"] == "Groceries"


# ---- schema -------------------------------------------------------------

def test_init_db_is_idempotent(database) -> None:
    schema.init_db()
    schema.init_db()
    conn = sqlite3.connect(database)
    try:
        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        assert conn.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
    finally:
        conn.close()
    assert {"users", "categories", "transactions", "settings", "exchange_rates", "recurring",
            "pending_transactions", "shared_transactions", "shared_participants", "settlements"} <= tables


def test_migration_of_an_old_database(tmp_path, monkeypatch) -> None:
    old = tmp_path / "old.db"
    conn = sqlite3.connect(old)
    conn.executescript("""
        CREATE TABLE users (id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE);
        CREATE TABLE categories (id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL, name TEXT NOT NULL,
                                 parent_id INTEGER, kind TEXT NOT NULL);
        CREATE TABLE transactions (id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL, date TEXT NOT NULL,
                                   amount_cents INTEGER NOT NULL, category_id INTEGER NOT NULL,
                                   description TEXT NOT NULL DEFAULT '');
        INSERT INTO users VALUES (1, 'Old');
        INSERT INTO categories VALUES (1, 1, 'Zed', NULL, 'expense'), (2, 1, 'Alpha', NULL, 'expense'),
                                      (3, 1, 'Sub', 1, 'expense');
        INSERT INTO transactions VALUES (1, 1, '2026-01-01', -500, 1, 'filed on a top-level category');
    """)
    conn.commit()
    conn.close()
    monkeypatch.setenv("LANTERN_DB_PATH", str(old))
    schema.init_db()
    with core.connect() as c:
        assert "password_hash" in {r["name"] for r in c.execute("PRAGMA table_info(users)")}
        order = {r["name"]: r["sort_order"] for r in c.execute(
            "SELECT name, sort_order FROM categories WHERE parent_id IS NULL")}
        assert order == {"Alpha": 1, "Zed": 2}                      # numbered alphabetically
        moved = c.execute(
            "SELECT c.name, p.name AS parent FROM transactions t JOIN categories c ON c.id = t.category_id "
            "LEFT JOIN categories p ON p.id = c.parent_id").fetchone()
        assert (moved["name"], moved["parent"]) == ("Other", "Zed")
    schema.init_db()                                                # running it again changes nothing
