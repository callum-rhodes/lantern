"""Overview aggregations (db/reports.py)."""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from db import reports, transactions


@pytest.fixture
def data(me, category_id) -> SimpleNamespace:
    groceries = category_id(me, "Groceries", "Food")
    eating = category_id(me, "Eating out", "Food")
    salary = category_id(me, "Salary", "Income")
    add = transactions.add_transaction
    add(me, "2025-01-15", 300000, salary, "pay")
    add(me, "2025-01-10", -5000, groceries, "a")
    add(me, "2025-01-20", -2000, eating, "b")
    add(me, "2025-02-05", -3000, groceries, "c")
    add(me, "2026-03-01", 100000, salary, "pay")
    add(me, "2026-03-02", -1000, groceries, "d")
    return SimpleNamespace(me=me, food=category_id(me, "Food"), income=category_id(me, "Income"),
                           groceries=groceries)


def test_year_bounds_and_labels() -> None:
    assert reports._year_bounds(2025) == ("2025-01-01", "2026-01-01")
    assert reports._label_sql("category") == "COALESCE(p.name, c.name)"
    assert "||" in reports._label_sql("subcategory")
    with pytest.raises(ValueError):
        reports._label_sql("nonsense")


def test_available_years(data, abc) -> None:
    assert reports.available_years(data.me) == [2025, 2026]
    assert reports.available_years(abc[1]) == []


def test_period_summary(data) -> None:
    year = reports.period_summary(data.me, 2025)
    assert year == {"income": 300000, "expenses": 10000, "net": 290000, "savings_rate": 290000 / 300000}
    assert reports.period_summary(data.me, None)["expenses"] == 11000
    assert reports.period_summary(data.me, 2030) == {"income": 0, "expenses": 0, "net": 0, "savings_rate": None}


def test_period_summary_category_filter(data) -> None:
    food = reports.period_summary(data.me, 2025, data.food)
    assert (food["income"], food["expenses"], food["savings_rate"]) == (0, 10000, None)
    income = reports.period_summary(data.me, 2025, data.income)
    assert (income["income"], income["expenses"], income["savings_rate"]) == (300000, 0, 1.0)


def test_monthly_by_category(data) -> None:
    rolled = reports.monthly_by_category(data.me, 2025, "expense")
    assert rolled == [{"month": "2025-01", "label": "Food", "cents": 7000},
                      {"month": "2025-02", "label": "Food", "cents": 3000}]
    detailed = reports.monthly_by_category(data.me, 2025, "expense", level="subcategory")
    assert [(r["month"], r["label"], r["cents"]) for r in detailed] == [
        ("2025-01", "Food > Eating out", 2000), ("2025-01", "Food > Groceries", 5000),
        ("2025-02", "Food > Groceries", 3000)]
    income = reports.monthly_by_category(data.me, 2025, "income")
    assert income == [{"month": "2025-01", "label": "Income", "cents": 300000}]
    only = reports.monthly_by_category(data.me, 2025, "expense", "subcategory", data.groceries)
    assert [r["label"] for r in only] == ["Food > Groceries"] * 2
    with pytest.raises(ValueError):
        reports.monthly_by_category(data.me, 2025, "bogus")


def test_yearly_by_category(data) -> None:
    rows = reports.yearly_by_category(data.me, "expense")
    assert rows == [{"month": "2025", "label": "Food", "cents": 10000},
                    {"month": "2026", "label": "Food", "cents": 1000}]
    detailed = reports.yearly_by_category(data.me, "expense", "subcategory", data.food)
    assert {r["label"] for r in detailed} == {"Food > Groceries", "Food > Eating out"}
    with pytest.raises(ValueError):
        reports.yearly_by_category(data.me, "bogus")


def test_monthly_income_expense(data) -> None:
    assert reports.monthly_income_expense(data.me, 2025) == [
        {"month": "2025-01", "income": 300000, "expenses": 7000},
        {"month": "2025-02", "income": 0, "expenses": 3000}]
    assert reports.monthly_income_expense(data.me, 2025, data.groceries) == [
        {"month": "2025-01", "income": 0, "expenses": 5000},
        {"month": "2025-02", "income": 0, "expenses": 3000}]
    assert reports.monthly_income_expense(data.me, 2030) == []


def test_yearly_totals(data) -> None:
    assert reports.yearly_totals(data.me) == [
        {"year": 2025, "income": 300000, "expenses": 10000},
        {"year": 2026, "income": 100000, "expenses": 1000}]
    assert reports.yearly_totals(data.me, data.income)[0]["expenses"] == 0
