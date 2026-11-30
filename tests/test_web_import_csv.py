"""CSV import helpers (web_app/pages/import_csv.py)."""
from __future__ import annotations

import pytest

from db import DataError, transactions
from helpers import TODAY, raises
from web_app.pages import import_csv


# ---- parsing ------------------------------------------------------------

def test_norm() -> None:
    assert import_csv._norm("  Hello   WORLD ") == "hello world"
    assert import_csv._norm(None) == ""


def test_parse_csv_basic_bom_and_delimiters() -> None:
    headers, rows = import_csv.parse_csv(b"\xef\xbb\xbfDate,Amount\n2026-01-01,5\n2026-01-02,6\n")
    assert headers == ["Date", "Amount"] and rows[1] == {"Date": "2026-01-02", "Amount": "6"}
    headers, rows = import_csv.parse_csv(b"Date;Amount;Description\n01/01/2026;5.00;Tesco\n02/01/2026;6.00;Aldi\n")
    assert headers == ["Date", "Amount", "Description"] and rows[0]["Description"] == "Tesco"


def test_parse_csv_falls_back_to_cp1252() -> None:
    _, rows = import_csv.parse_csv("Date,Description\n2026-01-01,Café\n".encode("cp1252"))
    assert rows[0]["Description"] == "Café"


def test_parse_csv_skips_blank_rows_and_names_blank_headers() -> None:
    headers, rows = import_csv.parse_csv(b"Date,,Amount\n2026-01-01,x,5\n\n,,\n")
    assert headers == ["Date", "Column 2", "Amount"] and len(rows) == 1


def test_parse_csv_needs_data() -> None:
    raises(import_csv.parse_csv, b"Date,Amount\n", contains="header row")
    raises(import_csv.parse_csv, b"", contains="header row")


def test_guess_column() -> None:
    assert import_csv._guess_column(["Transaction Date", "Amt"], "date") == "Transaction Date"
    assert import_csv._guess_column(["Value (GBP)", "Narrative"], "amount") == "Value (GBP)"
    assert import_csv._guess_column(["Value (GBP)", "Narrative"], "description") == "Narrative"
    assert import_csv._guess_column(["Date"], "category") is None


@pytest.mark.parametrize("sample, expected", [
    (["2026-03-31"], "%Y-%m-%d"), (["31/03/2026"], "%d/%m/%Y"), (["31-03-2026"], "%d-%m-%Y"),
    (["31/03/26"], "%d/%m/%y"), (["03/31/2026"], "%m/%d/%Y"), (["31 Mar 2026"], "%d %b %Y"),
    (["01/02/2026", "13/02/2026"], "%d/%m/%Y"), (["garbage"], "%d/%m/%Y"),
])
def test_guess_date_format(sample, expected) -> None:
    assert import_csv._guess_date_format(sample) == expected


@pytest.mark.parametrize("text, cents", [
    ("£1,234.50", 123450), ("(12.50)", -1250), ("-12,50", -1250), ("12,50", 1250),
    ("1,234", 123400), ("+5", 500), ("£-5.00", -500), (" 7.00 ", 700), ("0.00", 0),
])
def test_parse_amount(text, cents) -> None:
    assert import_csv._parse_amount(text) == cents


@pytest.mark.parametrize("bad", ["", "-", "n/a", None])
def test_parse_amount_rejects_junk(bad) -> None:
    raises(import_csv._parse_amount, bad, contains="no amount")


@pytest.mark.xfail(strict=True, reason="a European amount with both separators is read as 1.2345")
def test_parse_amount_european_thousands_and_decimal_comma() -> None:
    assert import_csv._parse_amount("1.234,50") == 123450


# ---- matching and preparing rows ---------------------------------------

@pytest.fixture
def history(me, category_id) -> dict:
    groceries, eating = category_id(me, "Groceries", "Food"), category_id(me, "Eating out", "Food")
    transactions.add_transaction(me, TODAY, -100, groceries, "Tesco")
    transactions.add_transaction(me, TODAY, -100, eating, "Tesco Express")
    transactions.add_transaction(me, TODAY, -100, eating, "Tea")
    return {"groceries": groceries, "eating": eating, "salary": category_id(me, "Salary", "Income"),
            "food": category_id(me, "Food")}


def test_matcher_by_description(me, history) -> None:
    matcher = import_csv.Matcher(me)
    assert matcher.find("tesco", "expense") == history["groceries"]               # exact
    assert matcher.find("TESCO STORES 3214", "expense") == history["groceries"]   # known text inside
    assert matcher.find("TESCO EXPRESS 12", "expense") == history["eating"]       # longest known text wins
    assert matcher.find("Tesco", "income") is None                                # other kind
    assert matcher.find("", "expense") is None
    assert matcher.find("Tea time", "expense") is None                            # known text under 4 chars
    assert matcher.find("tea", "expense") == history["eating"]                    # ...but exact still works
    assert matcher.find("Nothing known", "expense") is None


def test_matcher_by_csv_category(me, history) -> None:
    matcher = import_csv.Matcher(me)
    assert matcher.find("", "expense", "Food > Groceries") == history["groceries"]
    assert matcher.find("", "expense", "groceries") == history["groceries"]
    assert matcher.find("", "expense", "Food") == history["food"]
    assert matcher.find("", "expense", "Other") is None                           # ambiguous: never matched alone
    assert matcher.find("", "income", "Income > Salary") == history["salary"]
    assert matcher.find("Tesco", "expense", "Unknown") == history["groceries"]    # falls back to the description


def test_prepare_rows(me, history) -> None:
    csv_rows = [
        {"Date": "31/03/2026", "Amount": "-12.50", "Description": "Tesco", "Category": ""},
        {"Date": "bad", "Amount": "-1", "Description": "x", "Category": ""},
        {"Date": "01/04/2026", "Amount": "abc", "Description": "x", "Category": ""},
        {"Date": "02/04/2026", "Amount": "0.00", "Description": "x", "Category": ""},
        {"Date": "03/04/2026", "Amount": "100", "Description": "Pay", "Category": "Income > Salary"},
    ]
    rows, problems = import_csv.prepare_rows(me, csv_rows, "Date", "Amount", "Description", "Category",
                                             "%d/%m/%Y", False)
    assert problems == ["Line 3: unreadable date 'bad'", "Line 4: unreadable amount 'abc'",
                        "Line 5: zero amount"]
    first, last = rows
    assert (first.line, first.date, first.cents, first.kind) == (2, "2026-03-31", -1250, "expense")
    assert first.category_id == history["groceries"]
    assert (last.line, last.kind, last.category_id) == (6, "income", history["salary"])


def test_prepare_rows_flip_sign_and_optional_columns(me) -> None:
    rows, problems = import_csv.prepare_rows(
        me, [{"D": "2026-01-05", "A": "-12.50"}], "D", "A", "", "", "%Y-%m-%d", True)
    assert problems == []
    assert (rows[0].cents, rows[0].kind, rows[0].description, rows[0].category_id) == (1250, "income", "", None)
