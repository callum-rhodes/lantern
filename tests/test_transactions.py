"""Transactions and the CSV-import helpers (db/transactions.py)."""
from __future__ import annotations

from db import DataError, core, transactions
from helpers import TODAY, raises
import pytest


@pytest.fixture
def groceries(me, category_id) -> int:
    return category_id(me, "Groceries", "Food")


def test_add_transaction_normalises_and_strips(me, groceries) -> None:
    tid = transactions.add_transaction(me, "20260105", -1250, groceries, "  Tesco  ")
    txn = transactions.list_transactions(me)[0]
    assert txn["id"] == tid and txn["date"] == "2026-01-05" and txn["description"] == "Tesco"
    assert txn["amount_cents"] == -1250 and txn["parent_name"] == "Food" and txn["shared_id"] is None


def test_add_to_top_level_category_uses_other(me, category_id) -> None:
    transactions.add_transaction(me, TODAY, -100, category_id(me, "Food"))
    txn = transactions.list_transactions(me)[0]
    assert (txn["parent_name"], txn["category_name"]) == ("Food", "Other")


def test_validation(me, groceries, category_id) -> None:
    salary = category_id(me, "Salary", "Income")
    raises(transactions.add_transaction, me, "nope", -100, groceries, contains="valid date")
    raises(transactions.add_transaction, me, None, -100, groceries, contains="valid date")
    raises(transactions.add_transaction, me, TODAY, 0, groceries, contains="non-zero")
    raises(transactions.add_transaction, me, TODAY, 12.5, groceries, contains="non-zero")
    raises(transactions.add_transaction, me, TODAY, -100, 99999, contains="valid category")
    raises(transactions.add_transaction, me, TODAY, 100, groceries, contains="Income categories")
    raises(transactions.add_transaction, me, TODAY, -100, salary, contains="Income categories")
    assert transactions.transaction_count(me) == 0


def test_update_transaction(abc, category_id) -> None:
    a, b, _ = abc
    groceries, eating = category_id(a, "Groceries", "Food"), category_id(a, "Eating out", "Food")
    tid = transactions.add_transaction(a, TODAY, -100, groceries, "old")
    transactions.update_transaction(a, tid, "2026-02-02", -250, eating, " new ")
    txn = transactions.list_transactions(a)[0]
    assert (txn["date"], txn["amount_cents"], txn["category_name"], txn["description"]) == \
        ("2026-02-02", -250, "Eating out", "new")
    raises(transactions.update_transaction, a, tid, "bad", -250, eating, contains="valid date")
    assert transactions.list_transactions(a)[0]["amount_cents"] == -250      # unchanged
    raises(transactions.update_transaction, a, 99999, TODAY, -1, eating, contains="not found")
    raises(transactions.update_transaction, b, tid, TODAY, -1, category_id(b, "Groceries", "Food"),
           contains="not found")                                              # not Bob's


def test_delete_transaction(abc, category_id) -> None:
    a, b, _ = abc
    tid = transactions.add_transaction(a, TODAY, -100, category_id(a, "Groceries", "Food"))
    raises(transactions.delete_transaction, b, tid, contains="not found")
    transactions.delete_transaction(a, tid)
    assert transactions.transaction_count(a) == 0
    raises(transactions.delete_transaction, a, tid, contains="not found")


def test_list_ordering_and_date_filters(me, groceries) -> None:
    for day in ("2026-01-10", "2026-01-20", "2026-01-20", "2026-02-01"):
        transactions.add_transaction(me, day, -100, groceries, day)
    listed = transactions.list_transactions(me)
    assert [t["date"] for t in listed] == ["2026-02-01", "2026-01-20", "2026-01-20", "2026-01-10"]
    assert listed[1]["id"] > listed[2]["id"]                                  # same day: newest id first
    assert len(transactions.list_transactions(me, date_from="2026-01-20")) == 3
    assert len(transactions.list_transactions(me, date_to="2026-01-20")) == 3
    assert len(transactions.list_transactions(me, date_from="2026-01-11", date_to="2026-01-31")) == 2


def test_category_filter_includes_subcategories(me, category_id, groceries) -> None:
    gas = category_id(me, "Gas/Electric", "Home")
    transactions.add_transaction(me, TODAY, -100, groceries, "food")
    transactions.add_transaction(me, TODAY, -100, gas, "bills")
    by_top = transactions.list_transactions(me, category_id=category_id(me, "Food"))
    assert [t["description"] for t in by_top] == ["food"]
    by_sub = transactions.list_transactions(me, category_id=gas)
    assert [t["description"] for t in by_sub] == ["bills"]


def test_search_is_literal(me, groceries) -> None:
    for text in ("50% off", "500 off", "a_b", "axb"):
        transactions.add_transaction(me, TODAY, -100, groceries, text)
    found = lambda s: [t["description"] for t in transactions.list_transactions(me, search=s)]
    assert found("50%") == ["50% off"]
    assert found("a_b") == ["a_b"]
    assert found("OFF") == ["500 off", "50% off"]                              # case-insensitive
    assert len(found("   ")) == 4 and len(found(None)) == 4                    # blank search ignored


def test_users_only_see_their_own(abc, category_id) -> None:
    a, b, _ = abc
    transactions.add_transaction(a, TODAY, -100, category_id(a, "Groceries", "Food"))
    assert transactions.transaction_count(a) == 1 and transactions.transaction_count(b) == 0
    assert transactions.list_transactions(b) == []


def test_description_category_map(me, category_id, groceries) -> None:
    eating = category_id(me, "Eating out", "Food")
    salary = category_id(me, "Salary", "Income")
    for _ in range(2):
        transactions.add_transaction(me, TODAY, -100, groceries, "Tesco")
    transactions.add_transaction(me, TODAY, -100, eating, " TESCO ")
    transactions.add_transaction(me, TODAY, -100, eating, "")                  # blank: ignored
    transactions.add_transaction(me, TODAY, 100, salary, "Tesco")
    mapping = transactions.description_category_map(me)
    assert mapping[("tesco", "expense")] == groceries                          # most used wins
    assert mapping[("tesco", "income")] == salary
    assert not any(key[0] == "" for key in mapping)


def test_existing_keys_and_other_map(me, groceries, category_id) -> None:
    transactions.add_transaction(me, "2026-01-05", -100, groceries)
    transactions.add_transaction(me, "2026-03-05", -200, groceries)
    assert transactions.existing_keys(me, "2026-01-01", "2026-01-31") == {("2026-01-05", -100, groceries)}
    food = category_id(me, "Food")
    assert transactions.other_subcategory_map(me)[food] == category_id(me, "Other", "Food")


def test_import_transactions(me, groceries, category_id) -> None:
    food = category_id(me, "Food")
    rows = [("2026-01-05", -100, groceries, " a "), ("2026-01-05", -100, groceries, "b"),
            ("2026-01-06", -300, food, "top level")]
    assert transactions.import_transactions(me, rows) == {"added": 3, "skipped": 0}
    # Duplicates are checked against what existed before, so rows inside the file never clash.
    again = transactions.import_transactions(me, rows + [("2026-01-07", -50, groceries, "new")],
                                             skip_duplicates=True)
    assert again == {"added": 1, "skipped": 3}
    assert transactions.import_transactions(me, [], skip_duplicates=True) == {"added": 0, "skipped": 0}
    assert transactions.transaction_count(me) == 4
    other = [t for t in transactions.list_transactions(me) if t["description"] == "top level"][0]
    assert other["category_name"] == "Other"


def test_import_is_all_or_nothing(me, groceries) -> None:
    rows = [("2026-01-05", -100, groceries, "ok"), ("bad-date", -100, groceries, "broken")]
    raises(transactions.import_transactions, me, rows, contains="valid date")
    assert transactions.transaction_count(me) == 0
