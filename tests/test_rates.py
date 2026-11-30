"""Exchange rates and money helpers (db/rates.py). The network is always faked."""
from __future__ import annotations

import asyncio
import time
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import httpx
import pytest

from db import DataError, rates
from helpers import raises


@pytest.fixture(autouse=True)
def reset_failure_clock(monkeypatch) -> None:
    monkeypatch.setattr(rates, "_last_failed_attempt", None)


def hours_ago(hours: float) -> str:
    return (datetime.now(timezone.utc) - timedelta(hours=hours)).isoformat(timespec="seconds")


class Fetcher:
    """Stand-in for ``rates._fetch_remote`` that records its calls."""

    def __init__(self, result=None, error=None) -> None:
        self.result, self.error, self.calls = result or {"USD": 1.25, "EUR": 1.15}, error, []

    def __call__(self, base: str):
        self.calls.append(base)
        if self.error:
            raise self.error
        return self.result


# ---- cache table --------------------------------------------------------

def test_save_and_load_rates() -> None:
    assert rates.load_rates("GBP") == ({}, None)
    stamp = rates.save_rates("GBP", {"USD": 1.25, "EUR": 1.15})
    loaded, fetched_at = rates.load_rates("GBP")
    assert loaded == {"USD": 1.25, "EUR": 1.15} and fetched_at == stamp
    rates.save_rates("GBP", {"JPY": 190.0}, fetched_at="2026-01-01T00:00:00+00:00")   # replaces
    assert rates.load_rates("GBP") == ({"JPY": 190.0}, "2026-01-01T00:00:00+00:00")
    assert rates.load_rates("USD") == ({}, None)


def test_rate_status_currencies() -> None:
    status = rates.RateStatus(base="GBP", rates={"USD": 1.2, "GBP": 1.0, "EUR": 1.1})
    assert status.currencies == ["GBP", "EUR", "USD"]
    assert rates.effective_currency(status, "usd") == "USD"
    assert rates.effective_currency(status, "XXX") == "GBP"
    assert rates.effective_currency(status, None) == "GBP"
    assert rates.rate_for(status, "eur") == 1.1


# ---- staleness and formatting -------------------------------------------

def test_is_stale() -> None:
    assert rates._is_stale(None) and rates._is_stale("") and rates._is_stale("garbage")
    assert rates._is_stale(hours_ago(25))
    assert not rates._is_stale(hours_ago(1))
    naive_now = datetime.now(timezone.utc).replace(tzinfo=None).isoformat()
    assert not rates._is_stale(naive_now)                                  # naive means UTC


def test_format_fetched_at() -> None:
    assert rates.format_fetched_at(None) == "never"
    assert rates.format_fetched_at("2026-11-21T16:19:00+00:00") == "21 Nov 2026 16:19 UTC"
    assert rates.format_fetched_at("2026-11-21T17:19:00+01:00") == "21 Nov 2026 16:19 UTC"
    assert rates.format_fetched_at("garbage") == "garbage"


# ---- money helpers ------------------------------------------------------

@pytest.mark.parametrize("value, expected", [
    ("12.50", 1250), ("1,234.50", 123450), (12.345, 1235), (5, 500), (Decimal("0.005"), 1),
    ("-12.50", -1250), ("  7 ", 700),
])
def test_amount_to_cents(value, expected) -> None:
    assert rates.amount_to_cents(value) == expected


@pytest.mark.parametrize("bad", ["abc", "", "nan", "inf", "-Infinity"])
def test_amount_to_cents_rejects_non_numbers(bad) -> None:
    raises(rates.amount_to_cents, bad, contains="number")


def test_to_major_and_format_money() -> None:
    assert rates.to_major(1234) == 12.34
    assert rates.to_major(1234, 1.5) == 18.51
    assert rates.format_money(123450, "GBP") == "£1,234.50"
    assert rates.format_money(-1200, "gbp") == "-£12.00"
    assert rates.format_money(500, "GBP", show_plus=True) == "+£5.00"
    assert rates.format_money(0, "GBP", show_plus=True) == "£0.00"
    assert rates.format_money(1200, "CHF") == "CHF 12.00"
    assert rates.format_money(100, "XYZ") == "XYZ 1.00"
    assert rates.format_money(1000, "USD", rate=1.25) == "$12.50"


# ---- fetching -----------------------------------------------------------

class FakeResponse:
    def __init__(self, payload) -> None:
        self.payload = payload

    def raise_for_status(self) -> None:
        pass

    def json(self):
        return self.payload


def test_fetch_remote_cleans_the_response(monkeypatch) -> None:
    seen = {}

    def fake_get(url, **kwargs):
        seen.update(url=url, **kwargs)
        return FakeResponse({"rates": {"usd": 1.2, "eur": 0, "jpy": "150"}})

    monkeypatch.setattr(rates.httpx, "get", fake_get)
    assert rates._fetch_remote("GBP") == {"USD": 1.2, "JPY": 150.0}
    assert seen["url"] == rates.API_URL and seen["params"] == {"from": "GBP"}


def test_fetch_remote_without_rates_is_an_error(monkeypatch) -> None:
    monkeypatch.setattr(rates.httpx, "get", lambda *a, **k: FakeResponse({"rates": {"x": 0}}))
    with pytest.raises(ValueError, match="no rates"):
        rates._fetch_remote("GBP")


# ---- ensure_rates -------------------------------------------------------

def test_ensure_rates_fetches_into_an_empty_cache(monkeypatch) -> None:
    fetch = Fetcher()
    monkeypatch.setattr(rates, "_fetch_remote", fetch)
    status = rates.ensure_rates("gbp")
    assert fetch.calls == ["GBP"] and status.base == "GBP" and status.warning is None
    assert status.rates == {"USD": 1.25, "EUR": 1.15, "GBP": 1.0}
    assert rates.load_rates("GBP")[0] == {"USD": 1.25, "EUR": 1.15}
    assert status.fetched_at is not None


def test_ensure_rates_uses_the_base_currency_setting(monkeypatch) -> None:
    from db import settings
    settings.set_base_currency("EUR")
    monkeypatch.setattr(rates, "_fetch_remote", Fetcher())
    assert rates.ensure_rates().base == "EUR"


def test_fresh_cache_is_not_refetched(monkeypatch) -> None:
    rates.save_rates("GBP", {"USD": 1.3})
    fetch = Fetcher()
    monkeypatch.setattr(rates, "_fetch_remote", fetch)
    status = rates.ensure_rates("GBP")
    assert fetch.calls == [] and status.rates["USD"] == 1.3 and status.warning is None


def test_force_refetches(monkeypatch) -> None:
    rates.save_rates("GBP", {"USD": 1.3})
    fetch = Fetcher(result={"USD": 9.9})
    monkeypatch.setattr(rates, "_fetch_remote", fetch)
    assert rates.ensure_rates("GBP", force=True).rates["USD"] == 9.9
    assert len(fetch.calls) == 1


def test_failure_with_empty_cache(monkeypatch) -> None:
    monkeypatch.setattr(rates, "_fetch_remote", Fetcher(error=httpx.ConnectError("offline")))
    status = rates.ensure_rates("GBP")
    assert status.rates == {"GBP": 1.0} and "unavailable" in status.warning
    assert rates._last_failed_attempt is not None


def test_failure_with_stale_cache_keeps_old_rates(monkeypatch) -> None:
    rates.save_rates("GBP", {"USD": 1.3}, fetched_at=hours_ago(48))
    monkeypatch.setattr(rates, "_fetch_remote", Fetcher(error=ValueError("bad json")))
    status = rates.ensure_rates("GBP")
    assert status.rates["USD"] == 1.3 and "Could not update" in status.warning


def test_recent_failure_is_not_retried(monkeypatch) -> None:
    rates.save_rates("GBP", {"USD": 1.3}, fetched_at=hours_ago(48))
    fetch = Fetcher()
    monkeypatch.setattr(rates, "_fetch_remote", fetch)
    monkeypatch.setattr(rates, "_last_failed_attempt", time.monotonic())
    status = rates.ensure_rates("GBP")
    assert fetch.calls == [] and status.warning is not None


def test_cache_write_failure_does_not_lose_fresh_rates(monkeypatch) -> None:
    monkeypatch.setattr(rates, "_fetch_remote", Fetcher())

    def broken(*args, **kwargs):
        raise DataError("disk full")

    monkeypatch.setattr(rates, "save_rates", broken)
    status = rates.ensure_rates("GBP")
    assert status.rates["USD"] == 1.25 and status.warning is None and status.fetched_at


def test_ensure_rates_async(monkeypatch) -> None:
    monkeypatch.setattr(rates, "_fetch_remote", Fetcher())
    status = asyncio.run(rates.ensure_rates_async("GBP"))
    assert status.rates["EUR"] == 1.15
