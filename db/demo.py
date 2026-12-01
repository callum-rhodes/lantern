"""Demo data: a user with a few years of random but plausible transactions."""
from __future__ import annotations

import calendar
import logging
import random
import sqlite3
from collections.abc import Callable, Iterator
import os
import secrets
from datetime import date, timedelta
from pathlib import Path

from db import (categories, core, payment_recurring, rates, recurring, schema,
                settings, shared_recurring, shared_transactions, users)
from db.core import connect

log = logging.getLogger(__name__)

# (category, subcategory, min per month, max per month, min cents, max cents)
_DEMO_EXPENSES: list[tuple[str, str, int, int, int, int]] = [
    ("Home", "Rent/Mortgage", 1, 1, 8000, 14000),
    ("Food", "Groceries", 6, 10, 1500, 9000),
    ("Food", "Eating out", 2, 6, 800, 6000),
    ("Transport", "Fuel", 1, 3, 3000, 7000),
    ("Transport", "Public transport", 3, 8, 250, 2500),
    ("Leisure", "Events", 1, 4, 500, 4000),
    ("Holiday", "Other", 0, 1, 20000, 120000),
    ("Health", "Medical", 0, 1, 1000, 8000),
    ("Health", "Fitness", 1, 1, 3000, 3500),
    ("Shopping", "Clothing", 0, 2, 2000, 9000),
    ("Shopping", "Other", 0, 2, 1000, 8000),
]

_DEMO_DESCRIPTIONS: dict[str, list[str]] = {
    "Groceries": ["Tesco", "Sainsbury's", "Aldi", "Co-op"],
    "Eating out": ["Lunch", "Dinner out", "Coffee", "Takeaway"],
    "Fuel": ["Petrol", "Petrol station"],
    "Public transport": ["Train ticket", "Bus fare", "Tube top-up"],
    "Events": ["Cinema", "Streaming", "Concert"],
}


def _ensure_category(
    conn: sqlite3.Connection, user_id: int, top_name: str, sub_name: str, kind: str
) -> int:
    """Find or create a category/subcategory pair and return the subcategory id."""
    top = conn.execute(
        "SELECT id FROM categories WHERE user_id = ? AND parent_id IS NULL "
        "AND name = ? COLLATE NOCASE",
        (user_id, top_name),
    ).fetchone()
    top_id = top["id"] if top else categories.insert_category(conn, user_id, top_name, None, kind)
    sub = conn.execute(
        "SELECT id FROM categories WHERE user_id = ? AND parent_id = ? "
        "AND name = ? COLLATE NOCASE",
        (user_id, top_id, sub_name),
    ).fetchone()
    return sub["id"] if sub else categories.insert_category(conn, user_id, sub_name, top_id, kind)


def _demo_rows(
    rng: random.Random, user_id: int, years: int, category_id: Callable[[str, str, str], int]
) -> Iterator[tuple[int, str, int, int, str]]:
    """Yield random but plausible transaction rows for the last ``years`` years."""
    today = date.today()
    total_months = years * 12
    first_index = today.year * 12 + (today.month - 1) - (total_months - 1)
    for i in range(total_months):
        year, month0 = divmod(first_index + i, 12)
        month = month0 + 1
        last_day = calendar.monthrange(year, month)[1]

        def on(day: int) -> date:
            return date(year, month, min(day, last_day))

        # Fixed monthly items: salary (slowly rising), rent, occasional extra income.
        items: list[tuple[date, int, str, str, str, str]] = [
            (on(25), 260000 + i * 800, "Income", "Salary", "income", "Salary"),
            (on(1), -95000, "Home", "Rent/Mortgage", "expense", "Rent"),
        ]
        if rng.random() < 0.15:
            items.append((on(rng.randint(1, 28)), rng.randint(5000, 30000),
                          "Income", "Other", "income", "Side income"))
        for top, sub, lo_n, hi_n, lo_c, hi_c in _DEMO_EXPENSES:
            for _ in range(rng.randint(lo_n, hi_n)):
                text = rng.choice(_DEMO_DESCRIPTIONS.get(sub, [sub]))
                items.append((on(rng.randint(1, 28)), -rng.randint(lo_c, hi_c),
                              top, sub, "expense", text))
        for tx_date, cents, top, sub, kind, text in items:
            if tx_date <= today:
                yield user_id, tx_date.isoformat(), cents, category_id(top, sub, kind), text


def seed_demo_user(name: str = "Demo", years: int = 3, seed: int | None = None) -> int:
    """Create a demo user (if missing) with random transactions; return the user id.

    Does nothing if that user already has transactions, so it is safe to re-run.
    """
    rng = random.Random(seed)
    with connect() as conn:
        row = conn.execute("SELECT id FROM users WHERE name = ?", (name,)).fetchone()
        user_id = row["id"] if row else users.create_user(conn, name)
        if conn.execute(
            "SELECT 1 FROM transactions WHERE user_id = ? LIMIT 1", (user_id,)
        ).fetchone():
            return user_id

        cache: dict[tuple[str, str], int] = {}

        def category_id(top: str, sub: str, kind: str) -> int:
            if (top, sub) not in cache:
                cache[(top, sub)] = _ensure_category(conn, user_id, top, sub, kind)
            return cache[(top, sub)]

        rows = list(_demo_rows(rng, user_id, years, category_id))
        conn.executemany(
            "INSERT INTO transactions(user_id, date, amount_cents, category_id, description) "
            "VALUES (?, ?, ?, ?, ?)",
            rows,
        )
        log.info("Seeded %d demo transactions for user '%s'", len(rows), name)
    return user_id

# --------------------------------------------------------------------------
# Standalone demo database (separate file, rebuilt on demand)
# --------------------------------------------------------------------------

DEMO_DB_NAME = "lantern-demo.db"
DEMO_BASE_CURRENCY = "GBP"


def demo_db_path() -> Path:
    """The demo database file, next to the real one (``LANTERN_DEMO_DB_PATH`` overrides)."""
    override = os.environ.get("LANTERN_DEMO_DB_PATH")
    return Path(override) if override else core.get_main_db_path().parent / DEMO_DB_NAME


def demo_exists() -> bool:
    return demo_db_path().is_file()


def _cat(user_id: int, top: str, sub: str) -> int:
    """Id of one of the user's (default) expense subcategories."""
    with connect() as conn:
        return _ensure_category(conn, user_id, top, sub, "expense")


def seed_demo_scenario(seed: int | None = None, years: int = 3) -> int:
    """Fill the current database with the full demo story; return Demo's user id.

    Demo has years of ordinary transactions. Sam shares expenses with Demo: accepted,
    pending (both directions) and rejected splits, a part-payment, and one rule of each
    recurring kind. Everything is dated relative to today. Net result: Sam owes Demo 23.20.
    Does nothing if Sam already exists, so it is safe to re-run.
    """
    demo_id = seed_demo_user("Demo", years=years, seed=seed)
    if any(u["name"] == "Sam" for u in users.list_users()):
        return demo_id
    users.set_password(demo_id, secrets.token_urlsafe(16))  # sessions need a password hash
    sam_id = users.add_user("Sam", secrets.token_urlsafe(16))

    today = date.today()

    def ago(days: int) -> str:
        return (today - timedelta(days=days)).isoformat()

    def split(creator: int, day: str, text: str, total: int, category: int,
              rows: list[tuple[int, int, int]]) -> int:
        return shared_transactions.create_shared_transaction(
            creator, day, text, total, category,
            [{"user_id": u, "paid_cents": p, "owed_cents": o} for u, p, o in rows])

    # Shared transactions in every state.
    s1 = split(demo_id, ago(35), "Weekly shop", 6240, _cat(demo_id, "Food", "Groceries"),
               [(demo_id, 6240, 3120), (sam_id, 0, 3120)])
    shared_transactions.accept_shared(sam_id, s1, _cat(sam_id, "Food", "Groceries"))
    s2 = split(sam_id, ago(21), "Dinner out", 9000, _cat(sam_id, "Food", "Eating out"),
               [(sam_id, 9000, 4000), (demo_id, 0, 5000)])
    shared_transactions.accept_shared(demo_id, s2, _cat(demo_id, "Food", "Eating out"))
    s3 = split(demo_id, ago(14), "Takeaway", 3000, _cat(demo_id, "Food", "Eating out"),
               [(demo_id, 3000, 1500), (sam_id, 0, 1500)])
    shared_transactions.reject_shared(sam_id, s3)                 # shows as 'Rejected'
    split(demo_id, ago(9), "Electricity bill", 12000, _cat(demo_id, "Home", "Gas/Electric"),
          [(demo_id, 12000, 6000), (sam_id, 0, 6000)])            # still pending for Sam
    split(sam_id, ago(4), "Cinema tickets", 2800, _cat(sam_id, "Leisure", "Events"),
          [(sam_id, 2800, 1400), (demo_id, 0, 1400)])             # pending for Demo to accept

    # A part-payment from Sam, dated in the past.
    with connect() as conn:
        shared_transactions.record_payment(
            conn, sam_id, demo_id, 1000, f"{ago(12)}T12:00:00+00:00", "Towards the shop")

    # One rule of each recurring kind, each already due a couple of times.
    one_month_ago = recurring.occurrence(today, 1, "month", -1)
    recurring.add_recurring(
        demo_id, (one_month_ago - timedelta(days=3)).isoformat(), -999,
        _cat(demo_id, "Leisure", "Subscriptions"), "Streaming subscription", 1, "month")
    recurring.generate_pending(demo_id)                           # 2 items to review

    shared_recurring.add_shared_recurring(
        demo_id, (one_month_ago - timedelta(days=5)).isoformat(), 3600,
        _cat(demo_id, "Home", "Internet"), "Internet", 1, "month",
        [{"user_id": demo_id, "paid_cents": 3600, "owed_cents": 1800},
         {"user_id": sam_id, "paid_cents": 0, "owed_cents": 1800}])
    shared_recurring.generate_due(demo_id)                        # 2 splits, pending for Sam

    payment_recurring.add_payment_recurring(
        sam_id, demo_id, (one_month_ago - timedelta(days=10)).isoformat(), 1500,
        1, "month", "Towards bills")
    payment_recurring.generate_due(demo_id)                       # 2 payments backfilled
    return demo_id


def rebuild_demo_database(seed: int | None = None) -> int:
    """Delete and recreate the demo database; return Demo's user id.

    Only ever touches the demo file. Cached exchange rates are copied over from the real
    database (when it uses the same base currency) so the demo works offline.
    """
    with core.use_path(core.get_main_db_path()):
        cached, fetched_at = rates.load_rates(DEMO_BASE_CURRENCY)
    path = demo_db_path()
    for suffix in ("", "-wal", "-shm", "-journal"):
        Path(f"{path}{suffix}").unlink(missing_ok=True)
    with core.use_path(path):
        schema.init_db()
        settings.set_base_currency(DEMO_BASE_CURRENCY)
        if cached:
            rates.save_rates(DEMO_BASE_CURRENCY, cached, fetched_at)
        return seed_demo_scenario(seed)
