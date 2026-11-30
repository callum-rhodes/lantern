"""CSV export builders (web_app/pages/export.py)."""
from __future__ import annotations

import csv
import io
from types import SimpleNamespace

import pytest

from db import transactions
from web_app.pages import export


def parse(text: str) -> list[list[str]]:
    return list(csv.reader(io.StringIO(text)))


@pytest.fixture
def filled(me, category_id) -> int:
    add = transactions.add_transaction
    add(me, "2025-02-05", -5000, category_id(me, "Groceries", "Food"), "weekly shop")
    add(me, "2025-01-10", -2000, category_id(me, "Eating out", "Food"), "lunch")
    add(me, "2026-01-02", 100000, category_id(me, "Salary", "Income"), "pay")
    return me


def test_money() -> None:
    assert export._money(-1250, 1.0) == "-12.50"
    assert export._money(5000, 2.0) == "100.00"


def test_transactions_csv(filled) -> None:
    rows = parse(export.transactions_csv(filled, 1.0))
    assert rows[0] == ["Date", "Description", "Category", "Subcategory", "Type", "Amount"]
    assert rows[1:] == [
        ["2025-01-10", "lunch", "Food", "Eating out", "expense", "-20.00"],
        ["2025-02-05", "weekly shop", "Food", "Groceries", "expense", "-50.00"],
        ["2026-01-02", "pay", "Income", "Salary", "income", "1000.00"],
    ]
    assert parse(export.transactions_csv(filled, 2.0))[1][-1] == "-40.00"


def test_totals_csv_by_subcategory(filled) -> None:
    rows = parse(export.totals_csv(filled, "subcategory", 1.0))
    assert len(rows[0]) == 2 + 24 + 1 and rows[0][2] == "Jan 2025" and rows[0][-2] == "Dec 2026"
    assert [r[:2] for r in rows[1:]] == [
        ["expense", "Food > Groceries"], ["expense", "Food > Eating out"], ["expense", "Total"],
        ["income", "Income > Salary"], ["income", "Total"]]
    groceries = rows[1]
    assert groceries[2] == "0.00" and groceries[3] == "50.00" and groceries[-1] == "50.00"
    assert rows[3][-1] == "70.00"                                               # expense total
    assert rows[4][14] == "1000.00"                                             # Jan 2026


def test_totals_csv_by_category_and_with_a_rate(filled) -> None:
    rows = parse(export.totals_csv(filled, "category", 1.0))
    assert [r[:2] for r in rows[1:]] == [["expense", "Food"], ["expense", "Total"],
                                         ["income", "Income"], ["income", "Total"]]
    assert rows[1][-1] == "70.00"
    assert parse(export.totals_csv(filled, "category", 2.0))[1][-1] == "140.00"


def test_totals_csv_without_data(me) -> None:
    assert parse(export.totals_csv(me, "category", 1.0)) == [["Type", "Category", "Total"]]


def test_download_adds_a_byte_order_mark(monkeypatch) -> None:
    sent = {}
    monkeypatch.setattr(export.ui, "download",
                        SimpleNamespace(content=lambda data, name, mime: sent.update(data=data, name=name, mime=mime)))
    export._download("Date\n2026-01-01\n", "x.csv")
    assert sent["data"].startswith(b"\xef\xbb\xbf") and sent["name"] == "x.csv" and sent["mime"] == "text/csv"
