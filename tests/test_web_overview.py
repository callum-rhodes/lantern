"""Pure helpers and figure builders on the Overview page (web_app/pages/overview.py).

The NiceGUI widgets (_summary_cards, _month_table, the page itself) need a running page and are
not covered here.
"""
from __future__ import annotations

from datetime import date
from types import SimpleNamespace

import pytest

from web_app import state
from web_app.pages import overview

DISPLAY = state.Display("GBP")
KEYS = [f"2026-{m:02d}" for m in range(1, 13)]


class FakeDate(date):
    @classmethod
    def today(cls):
        return cls(2026, 11, 15)


@pytest.fixture
def dark_storage(monkeypatch) -> dict:
    store: dict = {}
    monkeypatch.setattr(overview, "app", SimpleNamespace(storage=SimpleNamespace(user=store)))
    return store


# ---- data helpers -------------------------------------------------------

def test_periods() -> None:
    assert overview._periods(overview.ALL_YEARS, [2024, 2026]) == (["2024", "2025", "2026"],) * 2
    keys, labels = overview._periods(2026, [2026])
    assert keys == KEYS and labels == overview.MONTH_NAMES and labels[0] == "Jan" and len(labels) == 12


def test_pivot_orders_biggest_first_then_by_name() -> None:
    rows = [{"month": "m1", "label": "B", "cents": 5}, {"month": "m1", "label": "A", "cents": 5},
            {"month": "m1", "label": "C", "cents": 9}, {"month": "m2", "label": "A", "cents": 1}]
    pivot = overview._pivot(rows)
    assert list(pivot) == ["C", "A", "B"] and pivot["A"] == {"m1": 5, "m2": 1}


def test_in_category_order() -> None:
    options = {1: "Food", 2: "Food > Groceries", 3: "Home"}
    pivot = {"Home": {}, "Unknown": {}, "Food > Groceries": {}, "Food": {}}
    assert list(overview._in_category_order(pivot, options)) == ["Food", "Food > Groceries", "Home", "Unknown"]


def test_completed_months(monkeypatch) -> None:
    monkeypatch.setattr(overview, "date", FakeDate)
    assert overview._completed_months(2026, [2026]) == KEYS[:10]               # up to October
    all_years = overview._completed_months(overview.ALL_YEARS, [2025, 2026])
    assert all_years[0] == "2025-01" and all_years[-1] == "2026-10" and len(all_years) == 22
    assert overview._completed_months(2027, [2027]) == []


def test_averages() -> None:
    cats = [{"month": "2026-01", "label": "Food", "cents": 1000}, {"month": "2026-02", "label": "Food", "cents": 3000},
            {"month": "2026-03", "label": "Food", "cents": 500}]
    ie = [{"month": "2026-01", "income": 10000, "expenses": 1000},
          {"month": "2026-02", "income": 10000, "expenses": 3000}]
    result = overview._averages(cats, ie, ["2026-01", "2026-02"])
    assert result == {"cats": {"Food": 2000.0}, "income": 10000.0, "expenses": 2000.0, "net": 8000.0}
    earlier = overview._averages(cats, ie, ["2025-11", "2026-01", "2026-02"])    # months before the data are ignored
    assert earlier["expenses"] == 2000.0
    assert overview._averages(cats, [], ["2026-01"]) is None
    assert overview._averages(cats, ie, ["2025-12"]) is None


def test_row_colours() -> None:
    white, green, red = "rgb(255, 255, 255)", "rgb(99, 190, 123)", "rgb(248, 105, 107)"
    assert overview._row_colours([], False) == []
    assert overview._row_colours([5, 5, 5], False) == [white] * 3
    assert overview._row_colours([0, 10], False) == [green, red]                # low spending is good
    assert overview._row_colours([0, 10], True) == [red, green]                 # high income is good
    assert overview._row_colours([0, 5, 10], False)[1] == white


# ---- figures ------------------------------------------------------------

def test_monthly_figure(dark_storage) -> None:
    pivot = {"Food": {"2026-01": 1000}, "Home": {"2026-02": 2000}}
    periods = (KEYS, overview.MONTH_NAMES)
    fig = overview._monthly_figure(pivot, periods, DISPLAY)
    assert [t.name for t in fig.data] == ["Food", "Home"]
    assert list(fig.data[0].y)[:2] == [10.0, 0.0] and fig.layout.barmode == "stack"
    averages = {"expenses": 500.0, "income": 700.0, "net": 0.0, "cats": {}}
    with_avg = overview._monthly_figure(pivot, periods, DISPLAY, averages)
    assert with_avg.data[-1].name == "Avg expenses / month" and with_avg.data[-1].y[0] == 5.0
    income = overview._monthly_figure(pivot, periods, DISPLAY, averages, kind="income")
    assert income.data[-1].name == "Avg income / month" and income.data[-1].y[0] == 7.0
    yearly = overview._monthly_figure(pivot, periods, DISPLAY, averages, all_years=True)
    assert yearly.data[-1].name == "Avg expenses / year" and yearly.data[-1].y[0] == 60.0


def test_average_line_is_skipped_without_data(dark_storage) -> None:
    fig = overview._monthly_figure({"Food": {"2026-01": 1}}, (KEYS, overview.MONTH_NAMES), DISPLAY,
                                   {"expenses": None, "income": None, "net": None, "cats": {}})
    assert len(fig.data) == 1


def test_income_expense_figure(dark_storage) -> None:
    rows = [{"month": "2026-01", "income": 1000, "expenses": 400}]
    periods = (KEYS, overview.MONTH_NAMES)
    fig = overview._income_expense_figure(rows, periods, DISPLAY)
    assert [t.name for t in fig.data] == ["Income", "Expenses", "Net"]
    assert fig.data[2].y[0] == 6.0 and fig.data[0].y[1] == 0.0
    averages = {"net": 100.0, "income": 0, "expenses": 0, "cats": {}}
    assert overview._income_expense_figure(rows, periods, DISPLAY, averages).data[-1].name == "Avg net / month"
    assert overview._income_expense_figure(rows, periods, DISPLAY, averages, True).data[-1].name == "Avg net / year"


def test_pie_merges_small_slices(dark_storage) -> None:
    pivot = {"A": {"m": 9700}, "B": {"m": 100}, "C": {"m": 100}, "D": {"m": 100}, "Gone": {"m": 0}}
    fig = overview._pie_figure(pivot, DISPLAY)
    assert list(fig.data[0].labels) == ["A", "Other"] and list(fig.data[0].values) == [97.0, 3.0]
    single = overview._pie_figure({"A": {"m": 9900}, "B": {"m": 100}}, DISPLAY)  # one small slice stays itself
    assert list(single.data[0].labels) == ["A", "B"]


def test_theme_follows_dark_mode(dark_storage) -> None:
    dark_storage["dark_mode"] = False
    light = overview._style(overview.go.Figure(), DISPLAY)
    dark_storage["dark_mode"] = True
    dark = overview._style(overview.go.Figure(), DISPLAY)
    assert light.layout.template != dark.layout.template
    assert dark.layout.yaxis.title.text == "Amount (GBP)"
