"""Payments between users and recurring payments (db/payment_recurring.py, send_payment)."""
from __future__ import annotations

import sqlite3

import pytest

from db import core, payment_recurring, schema, shared_transactions, users
from helpers import TODAY, days_ago, raises


def cat(user_id: int, name: str) -> int:
    with core.connect() as conn:
        return conn.execute(
            "SELECT id FROM categories WHERE user_id = ? AND name = ? AND parent_id IS NOT NULL",
            (user_id, name),
        ).fetchone()["id"]


def balance(me: int, other: int) -> int:
    return next((b["cents"] for b in shared_transactions.shared_balances(me) if b["user_id"] == other), 0)


def a_owes_b_2000(a: int, b: int) -> None:
    """Bob paid a 40.00 dinner and split it evenly, so Alice owes Bob 20.00."""
    shared_transactions.create_shared_transaction(
        b, TODAY, "Dinner", 4000, cat(b, "Groceries"),
        [{"user_id": b, "paid_cents": 4000, "owed_cents": 2000},
         {"user_id": a, "paid_cents": 0, "owed_cents": 2000}])


def make_rule(a: int, b: int, ago: int = 3, every: int = 1, unit: str = "day", cents: int = 1000) -> int:
    return payment_recurring.add_payment_recurring(a, b, days_ago(ago), cents, every, unit)


# ---- one-off payments ---------------------------------------------------

def test_partial_payment_updates_the_balance(abc) -> None:
    a, b, _ = abc
    a_owes_b_2000(a, b)
    assert balance(a, b) == -2000
    first = shared_transactions.send_payment(a, b, 500)
    assert balance(a, b) == -1500 and balance(b, a) == 1500
    entry = shared_transactions.list_settlements(b)[0]
    assert (entry["kind"], entry["from_user_id"], entry["to_user_id"], entry["amount_cents"]) == \
        ("payment", a, b, 500)
    assert entry["settled_by"] == a
    shared_transactions.send_payment(a, b, 3000)                 # overpaying flips the balance
    assert balance(a, b) == 1500
    shared_transactions.delete_settlement(b, first)              # either party can delete it
    assert balance(a, b) == 1000


def test_payment_with_no_history_is_a_loan(abc) -> None:
    a, b, _ = abc
    shared_transactions.send_payment(a, b, 2500)
    assert balance(a, b) == 2500 and balance(b, a) == -2500


def test_full_settlement_keeps_its_own_kind(abc) -> None:
    a, b, _ = abc
    a_owes_b_2000(a, b)
    shared_transactions.settle_balance(a, b, -2000)
    assert shared_transactions.list_settlements(a)[0]["kind"] == "settle"


def test_payment_validation(abc) -> None:
    a, b, _ = abc
    for bad in (0, -5, True, "5", 1.5):
        raises(shared_transactions.send_payment, a, b, bad, contains="greater than zero")
    raises(shared_transactions.send_payment, a, a, 100, contains="yourself")
    raises(shared_transactions.send_payment, a, 99999, 100, contains="no longer exists")
    assert shared_transactions.list_settlements(a) == []


# ---- creating and listing rules ----------------------------------------

def test_add_validation(abc) -> None:
    a, b, _ = abc
    day = days_ago(1)
    add = payment_recurring.add_payment_recurring
    raises(add, a, a, day, 1000, 1, "day", contains="yourself")
    raises(add, a, b, day, 0, 1, "day", contains="greater than zero")
    raises(add, a, 99999, day, 1000, 1, "day", contains="no longer exists")
    raises(add, a, b, "bad", 1000, 1, "day", contains="valid date")
    raises(add, a, b, day, 1000, 0, "day", contains="whole number")
    raises(add, a, b, day, 1000, 1, "year", contains="days, weeks or months")
    assert payment_recurring.list_payment_recurring(a) == []


def test_list_shows_both_sides_outgoing_first(abc) -> None:
    a, b, c = abc
    incoming = make_rule(b, a)
    outgoing = make_rule(a, c)
    rules = payment_recurring.list_payment_recurring(a)
    assert [r["id"] for r in rules] == [outgoing, incoming]
    assert (rules[0]["payee_name"], rules[1]["payer_name"]) == ("Cara", "Bob")
    assert rules[0]["next_date"] == days_ago(3)
    assert [r["id"] for r in payment_recurring.list_payment_recurring(c)] == [outgoing]


def test_update_is_payer_only(abc) -> None:
    a, b, c = abc
    rule_id = make_rule(a, b)
    payment_recurring.update_payment_recurring(a, rule_id, c, days_ago(-5), 2000, 2, "week")
    rule = payment_recurring.list_payment_recurring(a)[0]
    assert (rule["payee_id"], rule["amount_cents"], rule["every_n"], rule["unit"]) == (c, 2000, 2, "week")
    assert rule["next_date"] == days_ago(-5) and rule["generated"] == 0
    raises(payment_recurring.update_payment_recurring, b, rule_id, a, days_ago(1), 100, 1, "day",
           contains="not found")
    raises(payment_recurring.update_payment_recurring, a, rule_id, a, days_ago(1), 100, 1, "day",
           contains="yourself")


# ---- generating payments ------------------------------------------------

def test_due_rule_records_payments_on_their_due_dates(abc) -> None:
    a, b, _ = abc
    make_rule(a, b, ago=2)
    payment_recurring.generate_due(a)
    entries = shared_transactions.list_settlements(a)
    assert [e["created_at"][:10] for e in entries] == [days_ago(0), days_ago(1), days_ago(2)]
    assert all(e["kind"] == "payment" and e["from_user_id"] == a and e["settled_by"] == a
               for e in entries)
    assert balance(a, b) == 3000
    payment_recurring.generate_due(a)                            # nothing new
    assert len(shared_transactions.list_settlements(a)) == 3
    assert payment_recurring.list_payment_recurring(a)[0]["next_date"] == days_ago(-1)


def test_payee_can_trigger_and_nothing_doubles(abc) -> None:
    a, b, _ = abc
    make_rule(a, b, ago=1, unit="month")
    payment_recurring.generate_due(b)                            # Bob opens the app first
    entry = shared_transactions.list_settlements(b)[0]
    assert (entry["from_user_id"], entry["settled_by"]) == (a, a)
    payment_recurring.generate_due(a)
    payment_recurring.generate_due(b)
    assert len(shared_transactions.list_settlements(a)) == 1


def test_future_and_stopped_rules_record_nothing(abc) -> None:
    a, b, _ = abc
    make_rule(a, b, ago=-3)
    stopped = make_rule(a, b, ago=3)
    payment_recurring.set_payment_recurring_active(a, stopped, False)
    payment_recurring.generate_due(a)
    assert shared_transactions.list_settlements(a) == []


def test_stop_and_resume_skips_missed_dates(abc) -> None:
    a, b, _ = abc
    rule_id = make_rule(a, b, ago=5)
    payment_recurring.set_payment_recurring_active(a, rule_id, False)
    payment_recurring.set_payment_recurring_active(a, rule_id, True)
    rule = payment_recurring.list_payment_recurring(a)[0]
    assert rule["active"] == 1 and rule["generated"] == 6 and rule["next_date"] == days_ago(-1)
    payment_recurring.generate_due(a)
    assert shared_transactions.list_settlements(a) == []
    raises(payment_recurring.set_payment_recurring_active, b, rule_id, False, contains="not found")


def test_delete_keeps_recorded_payments(abc) -> None:
    a, b, _ = abc
    rule_id = make_rule(a, b, ago=2)
    payment_recurring.generate_due(a)
    raises(payment_recurring.delete_payment_recurring, b, rule_id, contains="not found")
    payment_recurring.delete_payment_recurring(a, rule_id)
    assert payment_recurring.list_payment_recurring(a) == []
    assert len(shared_transactions.list_settlements(a)) == 3
    raises(payment_recurring.delete_payment_recurring, a, rule_id, contains="not found")


def test_failure_pauses_then_resume_retries(abc) -> None:
    a, b, _ = abc
    rule_id = make_rule(a, b, ago=0)
    with core.connect() as conn:                                  # simulate the payee's account going
        conn.execute("UPDATE payment_recurring SET payee_id = 99999 WHERE id = ?", (rule_id,))
    payment_recurring.generate_due(a)
    notices = payment_recurring.paused_notices(a)
    assert len(notices) == 1 and "no longer exists" in notices[0]
    assert payment_recurring.paused_notices(b) == []
    rule = payment_recurring.list_payment_recurring(a)[0]
    assert rule["active"] == 0 and "no longer exists" in rule["last_error"]
    assert shared_transactions.list_settlements(a) == []
    payment_recurring.update_payment_recurring(a, rule_id, b, days_ago(0), 1000, 1, "day")
    payment_recurring.set_payment_recurring_active(a, rule_id, True)   # retries the failed date
    payment_recurring.generate_due(a)
    assert payment_recurring.paused_notices(a) == []
    assert len(shared_transactions.list_settlements(a)) == 1


# ---- deleting users and upgrading old databases -------------------------

def test_active_rule_blocks_account_deletion_inactive_ones_go(abc) -> None:
    a, b, _ = abc
    rule_id = make_rule(a, b)
    raises(users.delete_user, b, contains="recurring payment")
    raises(users.delete_user, a, contains="recurring payment")
    payment_recurring.set_payment_recurring_active(a, rule_id, False)
    users.delete_user(b)
    assert payment_recurring.list_payment_recurring(a) == []


def test_settlements_table_gets_a_kind_column(tmp_path, monkeypatch) -> None:
    old = tmp_path / "old_settlements.db"
    conn = sqlite3.connect(old)
    conn.executescript("""
        CREATE TABLE settlements (id INTEGER PRIMARY KEY, from_user_id INTEGER NOT NULL,
            to_user_id INTEGER NOT NULL, amount_cents INTEGER NOT NULL, settled_by INTEGER NOT NULL,
            created_at TEXT NOT NULL);
        INSERT INTO settlements VALUES (1, 2, 1, 500, 1, '2026-01-01T00:00:00+00:00');
    """)
    conn.commit()
    conn.close()
    monkeypatch.setenv("LANTERN_DB_PATH", str(old))
    schema.init_db()
    with core.connect() as c:
        assert c.execute("SELECT kind FROM settlements WHERE id = 1").fetchone()["kind"] == "settle"
    schema.init_db()                                              # running it again changes nothing
