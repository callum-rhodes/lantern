"""Recurring rules and pending items (db/recurring.py)."""
from __future__ import annotations

from datetime import date

import pytest

from db import recurring, transactions
from helpers import days_ago, raises


@pytest.fixture
def groceries(me, category_id) -> int:
    return category_id(me, "Groceries", "Food")


def make_rule(me, category, ago=3, every=1, unit="day", cents=-1000, description="Gym") -> int:
    return recurring.add_recurring(me, days_ago(ago), cents, category, description, every, unit)


# ---- date arithmetic ----------------------------------------------------

def test_add_months_clamps_to_month_end() -> None:
    assert recurring._add_months(date(2027, 1, 31), 1) == date(2027, 2, 28)
    assert recurring._add_months(date(2028, 1, 31), 1) == date(2028, 2, 29)
    assert recurring._add_months(date(2026, 12, 15), 1) == date(2027, 1, 15)
    assert recurring._add_months(date(2026, 3, 10), 12) == date(2027, 3, 10)


def test_occurrences_are_computed_from_the_start() -> None:
    start = date(2027, 1, 31)
    assert [recurring.occurrence(start, 1, "month", i) for i in range(3)] == \
        [date(2027, 1, 31), date(2027, 2, 28), date(2027, 3, 31)]
    assert recurring.occurrence(start, 3, "day", 2) == date(2027, 2, 6)
    assert recurring.occurrence(start, 2, "week", 1) == date(2027, 2, 14)


# ---- creating and listing -----------------------------------------------

def test_add_recurring_validation(me, groceries) -> None:
    day = days_ago(1)
    raises(recurring.add_recurring, me, day, -100, groceries, "x", 0, "day", contains="whole number")
    raises(recurring.add_recurring, me, day, -100, groceries, "x", "2", "day", contains="whole number")
    raises(recurring.add_recurring, me, day, -100, groceries, "x", 1, "year", contains="days, weeks or months")
    raises(recurring.add_recurring, me, "bad", -100, groceries, "x", 1, "day", contains="valid date")
    raises(recurring.add_recurring, me, day, 100, groceries, "x", 1, "day", contains="Income categories")
    assert recurring.list_recurring(me) == []


def test_top_level_category_uses_other(me, category_id) -> None:
    make_rule(me, category_id(me, "Food"))
    rule = recurring.list_recurring(me)[0]
    assert (rule["parent_name"], rule["category_name"]) == ("Food", "Other")


def test_list_recurring_order_and_next_date(me, groceries) -> None:
    make_rule(me, groceries, description="B")
    a = make_rule(me, groceries, ago=-5, description="A")
    recurring.set_recurring_active(me, a, False)
    rules = recurring.list_recurring(me)
    assert [r["description"] for r in rules] == ["B", "A"]                    # active first
    assert rules[0]["next_date"] == rules[0]["date"] == days_ago(3)
    assert rules[1]["active"] == 0


def test_update_recurring(me, groceries, abc) -> None:
    rule_id = make_rule(me, groceries)
    recurring.generate_pending(me)
    recurring.update_recurring(me, rule_id, days_ago(-5), -2000, groceries, "Bigger", 2, "week")
    rule = recurring.list_recurring(me)[0]
    assert (rule["description"], rule["amount_cents"], rule["every_n"], rule["unit"]) == \
        ("Bigger", -2000, 2, "week")
    assert rule["next_date"] == days_ago(-5) and rule["generated"] == 0
    assert len(recurring.list_pending(me)) == 4                               # pending items untouched
    raises(recurring.update_recurring, me, 99999, days_ago(1), -1, groceries, "x", 1, "day", contains="not found")
    raises(recurring.update_recurring, me, rule_id, days_ago(1), -1, groceries, "x", 0, "day", contains="whole number")


# ---- generating pending items -------------------------------------------

def test_generate_pending(me, groceries) -> None:
    make_rule(me, groceries, ago=3)
    assert recurring.generate_pending(me) == 4
    pending = recurring.list_pending(me)
    assert [p["due_date"] for p in pending] == [days_ago(3), days_ago(2), days_ago(1), days_ago(0)]
    assert pending[0]["description"] == "Gym" and pending[0]["amount_cents"] == -1000
    assert recurring.generate_pending(me) == 0                                # nothing new
    rule = recurring.list_recurring(me)[0]
    assert rule["generated"] == 4 and rule["next_date"] == days_ago(-1)


def test_generate_pending_weekly_inactive_and_future(me, groceries) -> None:
    make_rule(me, groceries, ago=15, every=1, unit="week", description="weekly")
    stopped = make_rule(me, groceries, ago=3, description="stopped")
    make_rule(me, groceries, ago=-2, description="future")
    recurring.set_recurring_active(me, stopped, False)
    assert recurring.generate_pending(me) == 3                                # -15, -8, -1 days
    assert {p["description"] for p in recurring.list_pending(me)} == {"weekly"}


def test_stop_and_resume_skips_missed_dates(me, groceries) -> None:
    rule_id = make_rule(me, groceries, ago=5)
    recurring.set_recurring_active(me, rule_id, False)
    assert recurring.generate_pending(me) == 0
    recurring.set_recurring_active(me, rule_id, True)
    rule = recurring.list_recurring(me)[0]
    assert rule["active"] == 1 and rule["generated"] == 6 and rule["next_date"] == days_ago(-1)
    assert recurring.generate_pending(me) == 0
    raises(recurring.set_recurring_active, me, 99999, True, contains="not found")


# ---- accepting, rejecting, deleting -------------------------------------

def test_accept_pending(me, groceries) -> None:
    make_rule(me, groceries, ago=2)
    recurring.generate_pending(me)
    first, second, third = recurring.list_pending(me)
    recurring.accept_pending(me, first["id"])
    recurring.accept_pending(me, second["id"], amount_cents=-1500)           # bill came in different
    recurring.accept_pending(me, third["id"])
    txns = transactions.list_transactions(me)
    assert [(t["date"], t["amount_cents"]) for t in txns] == [(days_ago(0), -1000), (days_ago(1), -1500), (days_ago(2), -1000)]
    assert recurring.list_pending(me) == []
    raises(recurring.accept_pending, me, first["id"], contains="no longer exists")


def test_accept_pending_rejects_a_bad_override(me, groceries, abc) -> None:
    make_rule(me, groceries, ago=1)
    recurring.generate_pending(me)
    item = recurring.list_pending(me)[0]
    raises(recurring.accept_pending, me, item["id"], 1500, contains="Income categories")
    assert len(recurring.list_pending(me)) == 2 and transactions.transaction_count(me) == 0
    other = abc[1]
    raises(recurring.accept_pending, other, item["id"], contains="no longer exists")


def test_reject_pending(me, groceries, abc) -> None:
    make_rule(me, groceries, ago=2)
    recurring.generate_pending(me)
    first = recurring.list_pending(me)[0]
    recurring.reject_pending(abc[1], first["id"])                             # someone else: no effect
    assert len(recurring.list_pending(me)) == 3
    recurring.reject_pending(me, first["id"])
    assert len(recurring.list_pending(me)) == 2
    assert transactions.transaction_count(me) == 0


def test_delete_recurring_keeps_accepted_transactions(me, groceries) -> None:
    rule_id = make_rule(me, groceries, ago=2)
    recurring.generate_pending(me)
    recurring.accept_pending(me, recurring.list_pending(me)[0]["id"])
    recurring.delete_recurring(me, rule_id)
    assert recurring.list_recurring(me) == [] and recurring.list_pending(me) == []
    assert transactions.transaction_count(me) == 1
    raises(recurring.delete_recurring, me, rule_id, contains="not found")
