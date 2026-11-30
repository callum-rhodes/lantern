"""Per-browser state (web_app/state.py). NiceGUI's storage is replaced by a plain dict."""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from db import DataError, rates, users
from helpers import raises
from web_app import state


@pytest.fixture
def storage(monkeypatch) -> dict:
    store: dict = {}
    monkeypatch.setattr(state, "app", SimpleNamespace(storage=SimpleNamespace(user=store)))
    monkeypatch.setattr(state, "_failures", {})
    return store


@pytest.fixture
def al() -> int:
    return users.add_user("Al", "pass1234")


def test_login_session_lifecycle(storage, al) -> None:
    assert state.get_current_user() is None
    state.log_in(al)
    assert state.get_current_user()["name"] == "Al"
    state.log_out()
    assert state.get_current_user() is None and storage[state.USER_KEY] == al   # login card preselects them


def test_stale_or_unknown_logins_are_rejected(storage, al) -> None:
    state.log_in(al)
    users.set_password(al, "newpass")                                           # changes the session token
    assert state.get_current_user() is None
    storage[state.USER_KEY] = 999
    assert state.get_current_user() is None
    storage[state.USER_KEY] = al
    storage[state.AUTH_KEY] = "forged"
    assert state.get_current_user() is None


def test_try_login(storage, al) -> None:
    raises(state.try_login, al, "wrong", contains="Wrong password")
    state.try_login(al, "pass1234")
    assert state.get_current_user()["id"] == al


def test_lockout_after_repeated_failures_then_expiry(storage, al, monkeypatch) -> None:
    clock = [1000.0]
    monkeypatch.setattr(state, "time", SimpleNamespace(monotonic=lambda: clock[0]))
    for _ in range(state.MAX_FAILURES):
        raises(state.try_login, al, "wrong", contains="Wrong password")
    raises(state.try_login, al, "pass1234", contains="Too many wrong passwords")   # even the right one
    assert state.get_current_user() is None
    clock[0] += state.LOCKOUT_SECONDS + 1
    state.try_login(al, "pass1234")
    assert state.get_current_user() is not None and al not in state._failures


def test_display_formatting() -> None:
    gbp, usd = state.Display("GBP"), state.Display("USD", 1.25)
    assert gbp.money(123456) == "£1,234.56" and gbp.money(500, show_plus=True) == "+£5.00"
    assert usd.money(1000) == "$12.50" and usd.major(1000) == 12.5


def test_display_currency_choice(storage) -> None:
    status = rates.RateStatus(base="GBP", rates={"GBP": 1.0, "USD": 1.25})
    assert state.get_display(status) == state.Display("GBP", 1.0)               # nothing chosen yet
    state.set_display_currency("usd")
    assert storage[state.CURRENCY_KEY] == "USD"
    assert state.get_display(status) == state.Display("USD", 1.25)
    state.set_display_currency("XXX")                                           # no rate: falls back to base
    assert state.get_display(status) == state.Display("GBP", 1.0)
