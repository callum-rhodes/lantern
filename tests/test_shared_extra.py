"""Extra shared-transaction tests: validation, corrupt data and ordering."""
from __future__ import annotations

import pytest

from db import core, shared_transactions, users
from helpers import TODAY, raises


def groceries(user_id: int, category_id) -> int:
    return category_id(user_id, "Groceries", "Food")


def make(a, b, category, **overrides) -> int:
    args = dict(creator_id=a, tx_date=TODAY, description="Dinner", total_cents=5000, category_id=category,
                participants=[{"user_id": a, "paid_cents": 5000, "owed_cents": 2500},
                              {"user_id": b, "paid_cents": 0, "owed_cents": 2500}])
    args.update(overrides)
    return shared_transactions.create_shared_transaction(**args)


def test_create_validation(abc, category_id) -> None:
    a, b, _ = abc
    g = groceries(a, category_id)
    raises(make, a, b, g, tx_date="nope", contains="valid date")
    raises(make, a, b, g, tx_date=None, contains="valid date")
    for bad_total in (0, -1, True, "5000"):
        raises(make, a, b, g, total_cents=bad_total, contains="greater than zero")
    raises(make, a, b, g, participants=None, contains="at least two")
    raises(make, a, b, g, participants=[{"user_id": a}], contains="needs a user")
    raises(make, a, b, g, participants=["not a dict"], contains="needs a user")
    raises(make, a, b, g, participants=[{"user_id": a, "paid_cents": -1, "owed_cents": 5001},
                                        {"user_id": b, "paid_cents": 5001, "owed_cents": 0}],
           contains="zero or more")
    raises(make, a, b, g, participants=[{"user_id": "1", "paid_cents": 5000, "owed_cents": 2500},
                                        {"user_id": b, "paid_cents": 0, "owed_cents": 2500}],
           contains="zero or more")


def test_balances_are_sorted_by_name_and_listing_is_empty_for_newcomers(abc, category_id) -> None:
    a, b, c = abc
    g = groceries(a, category_id)
    make(a, c, g, participants=[{"user_id": a, "paid_cents": 5000, "owed_cents": 2500},
                                {"user_id": c, "paid_cents": 0, "owed_cents": 2500}])
    make(a, b, g)
    assert [x["name"] for x in shared_transactions.shared_balances(a)] == ["Bob", "Cara"]
    assert shared_transactions.list_shared_pending(a) == []
    assert shared_transactions.list_shared(users.add_user("Dan", "pass1234")) == []
    assert shared_transactions.shared_balances(users.add_user("Eve", "pass1234")) == []


def test_pending_items_carry_the_creator_name(abc, category_id) -> None:
    a, b, _ = abc
    make(a, b, groceries(a, category_id))
    item = shared_transactions.list_shared_pending(b)[0]
    assert item["creator_name"] == "Alice" and item["owed_cents"] == 2500 and item["total_cents"] == 5000


def test_settlement_listing_has_names(abc, category_id) -> None:
    a, b, _ = abc
    make(a, b, groceries(a, category_id))
    shared_transactions.settle_balance(a, b, 2500)
    entry = shared_transactions.list_settlements(a)[0]
    assert (entry["from_name"], entry["to_name"], entry["settled_by_name"]) == ("Bob", "Alice", "Alice")


def test_corrupt_records_are_reported(abc) -> None:
    a, b, _ = abc
    with core.connect() as conn:
        conn.execute("INSERT INTO shared_transactions(id, creator_id, date, description, total_cents, status, created_at) "
                     "VALUES (1, ?, '2026-01-01', 'x', 100, 'active', 't')", (a,))
        conn.execute("INSERT INTO shared_participants(shared_id, user_id, paid_cents, owed_cents, status) "
                     "VALUES (1, ?, 100, 0, 'accepted'), (1, ?, 0, 50, 'accepted')", (a, b))
    raises(shared_transactions.shared_balances, a, contains="does not add up")


def test_rejector_can_clear_the_record(abc, category_id) -> None:
    a, b, _ = abc
    sid = make(a, b, groceries(a, category_id))
    shared_transactions.reject_shared(b, sid)
    assert shared_transactions.list_shared(b)[0]["can_delete"] is True
    shared_transactions.delete_shared(b, sid)
    assert shared_transactions.list_shared(a) == []
