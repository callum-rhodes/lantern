"""Categories and subcategories (db/categories.py)."""
from __future__ import annotations

import pytest

from db import DataError, categories, core, recurring, transactions
from helpers import TODAY, days_ago, raises


def sub_names(user: int, parent: int) -> list[str]:
    return [c["name"] for c in categories.list_subcategories(user, parent)]


def top_names(user: int, kind: str) -> list[str]:
    return [c["name"] for c in categories.list_top_level(user, kind)]


# ---- helpers ------------------------------------------------------------

def test_is_other() -> None:
    assert categories.is_other({"parent_id": 1, "name": " other "})
    assert categories.is_other({"parent_id": 1, "name": "OTHER"})
    assert not categories.is_other({"parent_id": None, "name": "Other"})
    assert not categories.is_other({"parent_id": 1, "name": "Groceries"})


def test_new_categories_go_after_their_siblings(me) -> None:
    categories.add_category(me, "Zzz", None, "expense")
    categories.add_category(me, "Aaa", None, "expense")
    assert top_names(me, "expense")[-2:] == ["Zzz", "Aaa"]


def test_resolve_and_ensure_other(me, category_id) -> None:
    cars = categories.add_category(me, "Cars", None, "expense")
    groceries = category_id(me, "Groceries", "Food")
    with core.connect() as conn:
        assert categories._other_id(conn, me, cars) is None
        other = categories.ensure_other(conn, me, cars, "expense")
        assert categories.ensure_other(conn, me, cars, "expense") == other
        assert categories.resolve_category(conn, me, cars) == other
        assert categories.resolve_category(conn, me, groceries) == groceries
        assert categories.resolve_category(conn, me, 99999) == 99999


def test_category_clause() -> None:
    assert categories.category_clause(None) == ("", [])
    sql, params = categories.category_clause(7)
    assert "c.parent_id" in sql and params == [7, 7]


# ---- reading ------------------------------------------------------------

def test_get_category(abc, category_id) -> None:
    a, b, _ = abc
    groceries = category_id(a, "Groceries", "Food")
    cat = categories.get_category(a, groceries)
    assert cat["name"] == "Groceries" and cat["parent_name"] == "Food"
    assert categories.get_category(b, groceries) is None        # someone else's
    assert categories.get_category(a, 99999) is None


def test_list_categories_order(me) -> None:
    rows = categories.list_categories(me)
    assert rows[0]["name"] == "Home" and rows[0]["parent_id"] is None
    home_children = [r["name"] for r in rows if r["parent_name"] == "Home"]
    assert home_children[0] == "Rent/Mortgage" and home_children[-1] == "Other"
    kinds = [r["kind"] for r in rows if r["parent_id"] is None]
    assert kinds == ["expense"] * 10 + ["income"]


def test_tree_and_top_level_and_subcategories(me, category_id) -> None:
    tree = categories.get_category_tree(me)
    assert len(tree) == len(categories.DEFAULT_CATEGORIES)
    food = next(t for t in tree if t["name"] == "Food")
    assert [c["name"] for c in food["children"]] == ["Groceries", "Eating out", "Pub/Bar/Cafe", "Other"]
    assert top_names(me, "income") == ["Income"]
    assert len(categories.list_top_level(me)) == 11
    assert sub_names(me, category_id(me, "Food"))[-1] == "Other"


def test_category_options(me, category_id) -> None:
    food, groceries = category_id(me, "Food"), category_id(me, "Groceries", "Food")
    options = categories.category_options(me)
    assert options[food] == "Food" and options[groceries] == "Food > Groceries"
    income = categories.category_options(me, kind="income")
    assert income and all(label.startswith("Income") for label in income.values())
    without_top = categories.category_options(me, exclude_id=food)
    assert "Food" not in without_top.values() and "Food > Groceries" not in without_top.values()
    without_sub = categories.category_options(me, exclude_id=groceries)
    assert "Food" in without_sub.values() and "Food > Groceries" not in without_sub.values()


# ---- adding and renaming ------------------------------------------------

def test_add_category_rules(me, category_id) -> None:
    home = category_id(me, "Home")
    raises(categories.add_category, me, "   ", contains="name")
    raises(categories.add_category, me, "X", None, "bad", contains="income or expense")
    raises(categories.add_category, me, "X", contains="income or expense")
    raises(categories.add_category, me, "X", 99999, contains="no longer exists")
    raises(categories.add_category, me, "food", None, "expense", contains="already exists")
    sub = categories.add_category(me, "Garden", parent_id=home, kind="income")   # kind is inherited
    assert categories.get_category(me, sub)["kind"] == "expense"
    raises(categories.add_category, me, "Deeper", sub, contains="two levels")
    raises(categories.add_category, me, "garden", home, contains="already exists")


def test_rename_category(me, category_id) -> None:
    food, groceries = category_id(me, "Food"), category_id(me, "Groceries", "Food")
    other = category_id(me, "Other", "Food")
    categories.rename_category(me, groceries, " Supermarkets ")
    assert categories.get_category(me, groceries)["name"] == "Supermarkets"
    raises(categories.rename_category, me, groceries, "", contains="name")
    raises(categories.rename_category, me, 99999, "X", contains="not found")
    raises(categories.rename_category, me, other, "Misc", contains="built in")
    raises(categories.rename_category, me, groceries, "other", contains="reserved")
    raises(categories.rename_category, me, groceries, "eating OUT", contains="already exists")
    categories.rename_category(me, food, "Meals")
    assert categories.get_category(me, food)["name"] == "Meals"


# ---- reordering ---------------------------------------------------------

def test_move_subcategories(me, category_id) -> None:
    food = category_id(me, "Food")
    eating, groceries = category_id(me, "Eating out", "Food"), category_id(me, "Groceries", "Food")
    pub = category_id(me, "Pub/Bar/Cafe", "Food")
    assert categories.move_category(me, eating, -1) is True
    assert sub_names(me, food) == ["Eating out", "Groceries", "Pub/Bar/Cafe", "Other"]
    assert categories.move_category(me, eating, -1) is False          # already first
    assert categories.move_category(me, pub, 1) is False              # nothing moves below Other
    assert categories.move_category(me, groceries, 1) is True
    assert sub_names(me, food) == ["Eating out", "Pub/Bar/Cafe", "Groceries", "Other"]


def test_move_top_level_and_errors(me, category_id) -> None:
    food = category_id(me, "Food")
    assert categories.move_category(me, food, -1) is True
    assert top_names(me, "expense")[:3] == ["Home", "Food", "Transport"]
    other = category_id(me, "Other", "Food")
    raises(categories.move_category, me, other, -1, contains="bottom")
    raises(categories.move_category, me, 99999, 1, contains="not found")
    with pytest.raises(ValueError):
        categories.move_category(me, food, 0)


# ---- usage and deleting -------------------------------------------------

def test_category_usage(me, category_id) -> None:
    food, groceries = category_id(me, "Food"), category_id(me, "Groceries", "Food")
    assert categories.category_usage(me, food) == {"transactions": 0, "subcategories": 3}
    transactions.add_transaction(me, TODAY, -500, groceries)
    transactions.add_transaction(me, TODAY, -500, food)               # filed under Food > Other
    assert categories.category_usage(me, groceries) == {"transactions": 1, "subcategories": 0}
    assert categories.category_usage(me, food) == {"transactions": 1, "subcategories": 3}


def test_delete_category_rules(me, category_id) -> None:
    food, other = category_id(me, "Food"), category_id(me, "Other", "Food")
    raises(categories.delete_category, me, 99999, contains="not found")
    raises(categories.delete_category, me, other, contains="built in")
    raises(categories.delete_category, me, food, contains="subcategories")


def test_delete_unused_category_with_and_without_other(me) -> None:
    plain = categories.add_category(me, "Plain", None, "expense")
    categories.delete_category(me, plain)
    assert categories.get_category(me, plain) is None
    with_other = categories.add_category(me, "WithOther", None, "expense")
    with core.connect() as conn:
        other = categories.ensure_other(conn, me, with_other, "expense")
    categories.delete_category(me, with_other)
    assert categories.get_category(me, with_other) is None and categories.get_category(me, other) is None


def test_delete_category_moves_transactions_and_rules(me, category_id) -> None:
    groceries = category_id(me, "Groceries", "Food")
    cars = categories.add_category(me, "Cars", None, "expense")
    transactions.add_transaction(me, TODAY, -500, cars, "mot")        # creates Cars > Other
    recurring.add_recurring(me, days_ago(3), -100, cars, "wash", 1, "day")
    recurring.generate_pending(me)
    raises(categories.delete_category, me, cars, contains="transaction(s)")
    raises(categories.delete_category, me, cars, cars, contains="different category")
    raises(categories.delete_category, me, cars, 99999, contains="different category")
    raises(categories.delete_category, me, cars, category_id(me, "Salary", "Income"), contains="same kind")
    categories.delete_category(me, cars, reassign_to=groceries)
    assert categories.get_category(me, cars) is None
    assert [t["category_name"] for t in transactions.list_transactions(me)] == ["Groceries"]
    assert recurring.list_recurring(me)[0]["category_name"] == "Groceries"
    assert {p["category_name"] for p in recurring.list_pending(me)} == {"Groceries"}


def test_delete_subcategory_with_top_level_target(me, category_id) -> None:
    groceries, home = category_id(me, "Groceries", "Food"), category_id(me, "Home")
    transactions.add_transaction(me, TODAY, -500, groceries)
    categories.delete_category(me, groceries, reassign_to=home)       # top-level -> its Other
    moved = transactions.list_transactions(me)[0]
    assert (moved["parent_name"], moved["category_name"]) == ("Home", "Other")
