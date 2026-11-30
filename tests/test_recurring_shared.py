"""Tests for recurring shared rules (db/shared_recurring.py)."""
from __future__ import annotations

from datetime import date, timedelta

import pytest

from db import DataError, core, shared_recurring, shared_transactions, transactions, users


def cat(user_id: int, name: str) -> int:
    with core.connect() as conn:
        return conn.execute(
            "SELECT id FROM categories WHERE user_id = ? AND name = ? AND parent_id IS NOT NULL",
            (user_id, name),
        ).fetchone()["id"]


def people(a: int, b: int) -> list[dict[str, int]]:
    return [{"user_id": a, "paid_cents": 4000, "owed_cents": 2000},
            {"user_id": b, "paid_cents": 0, "owed_cents": 2000}]


def days_ago(n: int) -> str:
    return (date.today() - timedelta(days=n)).isoformat()


def test_due_rule_creates_splits(abc) -> None:
    a, b, _ = abc
    shared_recurring.add_shared_recurring(a, days_ago(2), 4000, cat(a, "Groceries"), "Internet", 1, "day", people(a, b))
    shared_recurring.generate_due(a)
    assert [t["amount_cents"] for t in transactions.list_transactions(a)] == [-2000, -2000]  # one per missed date
    assert len(shared_transactions.list_shared_pending(b)) == 2
    shared_recurring.generate_due(a)                                  # nothing new
    assert len(transactions.list_transactions(a)) == 2
    rule = shared_recurring.list_shared_recurring(a)[0]
    assert rule["next_date"] == date.today().isoformat() and rule["participants"][0]["user_id"] == a


def test_participant_can_trigger_and_nothing_doubles(abc) -> None:
    a, b, _ = abc
    shared_recurring.add_shared_recurring(a, days_ago(1), 4000, cat(a, "Groceries"), "Internet", 1, "month", people(a, b))
    shared_recurring.generate_due(b)                                  # Bob opens the app first
    assert [t["amount_cents"] for t in transactions.list_transactions(a)] == [-2000]  # made in Alice's name
    assert transactions.list_transactions(b) == []                    # Bob's share is pending
    assert len(shared_transactions.list_shared_pending(b)) == 1
    shared_recurring.generate_due(a)
    shared_recurring.generate_due(b)
    assert len(transactions.list_transactions(a)) == 1                # no duplicates
    assert len(shared_transactions.list_shared_pending(b)) == 1


def test_failure_pauses_then_resume_retries(abc) -> None:
    a, b, c = abc
    rule_id = shared_recurring.add_shared_recurring(
        a, days_ago(1), 4000, cat(a, "Groceries"), "Internet", 1, "day", people(a, b))
    users.delete_user(b)
    shared_recurring.generate_due(a)
    notices = shared_recurring.paused_notices(a)
    assert len(notices) == 1 and "no longer exists" in notices[0]
    rule = shared_recurring.list_shared_recurring(a)[0]
    assert rule["active"] == 0 and "no longer exists" in rule["last_error"]
    assert transactions.list_transactions(a) == []
    shared_recurring.update_shared_recurring(
        a, rule_id, days_ago(1), 4000, cat(a, "Groceries"), "Internet", 1, "day", people(a, c))
    shared_recurring.set_shared_recurring_active(a, rule_id, True)    # retries the failed date
    shared_recurring.generate_due(a)
    assert shared_recurring.paused_notices(a) == []
    assert len(transactions.list_transactions(a)) == 1


def test_only_the_owner_is_told_about_a_pause(abc) -> None:
    a, b, c = abc
    trio = [{"user_id": a, "paid_cents": 4000, "owed_cents": 1334},
            {"user_id": b, "paid_cents": 0, "owed_cents": 1333},
            {"user_id": c, "paid_cents": 0, "owed_cents": 1333}]
    shared_recurring.add_shared_recurring(a, days_ago(1), 4000, cat(a, "Groceries"), "Internet", 1, "day", trio)
    users.delete_user(c)
    shared_recurring.generate_due(b)                                  # Bob triggers the failure
    assert shared_recurring.paused_notices(b) == []
    assert len(shared_recurring.paused_notices(a)) == 1


def test_validation(abc) -> None:
    a, b, _ = abc
    g = cat(a, "Groceries")
    with pytest.raises(DataError, match="(?i)expense"):
        shared_recurring.add_shared_recurring(a, days_ago(1), 4000, cat(a, "Salary"), "x", 1, "month", people(a, b))
    with pytest.raises(DataError, match="(?i)part of"):
        shared_recurring.add_shared_recurring(a, days_ago(1), 4000, g, "x", 1, "month", people(b, a)[:1] + people(b, 99999)[1:])
    with pytest.raises(DataError, match="(?i)paid"):
        shared_recurring.add_shared_recurring(a, days_ago(1), 5000, g, "x", 1, "month", people(a, b))