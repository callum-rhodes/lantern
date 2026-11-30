"""Entry point (main.py) and the small helpers in web_app/components.py."""
from __future__ import annotations

import sys
from types import SimpleNamespace

import pytest

import main as app_main
from db import rates, settings, users
from web_app import components


# ---- components ---------------------------------------------------------

def test_amount_class() -> None:
    assert components.amount_class(100) == "text-positive"
    assert components.amount_class(0) == "text-positive"
    assert components.amount_class(-1) == "text-negative"


def test_page_context_exposes_the_base_currency() -> None:
    status = rates.RateStatus(base="EUR", rates={"EUR": 1.0})
    ctx = components.PageContext(user={"id": 1}, display=None, status=status)
    assert ctx.base_currency == "EUR"


# ---- storage secret -----------------------------------------------------

def test_storage_secret_sources(monkeypatch) -> None:
    monkeypatch.setenv("LANTERN_STORAGE_SECRET", "from-env")
    assert app_main.get_storage_secret() == "from-env"
    monkeypatch.delenv("LANTERN_STORAGE_SECRET")
    generated = app_main.get_storage_secret()
    assert len(generated) == 64 and settings.get_setting("storage_secret") == generated
    assert app_main.get_storage_secret() == generated                          # stable across restarts


# ---- password reset -----------------------------------------------------

def feed_passwords(monkeypatch, *answers: str) -> None:
    replies = iter(answers)
    monkeypatch.setattr("getpass.getpass", lambda prompt="": next(replies))


def test_reset_password(monkeypatch, capsys) -> None:
    uid = users.add_user("Bob", "oldpass")
    feed_passwords(monkeypatch, "newpass", "newpass")
    app_main.reset_password(" bob ")
    assert users.verify_password(uid, "newpass") and "Password updated for 'Bob'" in capsys.readouterr().out


def test_reset_password_errors(monkeypatch) -> None:
    users.add_user("Bob", "oldpass")
    with pytest.raises(SystemExit, match="No user called 'Zed'"):
        app_main.reset_password("Zed")
    feed_passwords(monkeypatch, "newpass", "different")
    with pytest.raises(SystemExit, match="didn't match"):
        app_main.reset_password("Bob")
    feed_passwords(monkeypatch, "abc", "abc")
    with pytest.raises(SystemExit, match="at least"):
        app_main.reset_password("Bob")


# ---- network address and arguments -------------------------------------

class FakeSocket:
    failing = False

    def __init__(self, *args, **kwargs) -> None:
        pass

    def __enter__(self):
        return self

    def __exit__(self, *exc) -> bool:
        return False

    def connect(self, address) -> None:
        if self.failing:
            raise OSError("no network")

    def getsockname(self):
        return ("192.168.1.5", 1234)


def test_lan_address(monkeypatch) -> None:
    fake = SimpleNamespace(socket=FakeSocket, AF_INET=2, SOCK_DGRAM=2)
    monkeypatch.setattr(app_main, "socket", fake)
    assert app_main.lan_address() == "192.168.1.5"
    monkeypatch.setattr(FakeSocket, "failing", True)
    assert app_main.lan_address() is None


def test_parse_args(monkeypatch) -> None:
    monkeypatch.setattr(sys, "argv", ["main.py"])
    monkeypatch.setenv("LANTERN_PORT", "9100")
    args = app_main.parse_args()
    assert (args.port, args.seed_demo, args.reset_password) == (9100, False, None)
    monkeypatch.setattr(sys, "argv", ["main.py", "--port", "9000", "--seed-demo", "--reset-password", "Al"])
    args = app_main.parse_args()
    assert (args.port, args.seed_demo, args.reset_password) == (9000, True, "Al")


# ---- main() -------------------------------------------------------------

@pytest.fixture
def server(monkeypatch) -> dict:
    """Replace ``ui.run`` so ``main()`` can run without starting a web server."""
    calls: dict = {}
    monkeypatch.setattr(app_main, "ui", SimpleNamespace(run=lambda **kwargs: calls.update(kwargs)))
    monkeypatch.setattr(app_main, "lan_address", lambda: "192.168.1.5")
    return calls


def test_main_starts_the_server(monkeypatch, server) -> None:
    monkeypatch.setattr(sys, "argv", ["main.py", "--port", "9999"])
    app_main.main()
    assert server["port"] == 9999 and server["host"] == "0.0.0.0" and server["reload"] is False
    assert server["title"] == app_main.APP_TITLE and server["storage_secret"]


def test_main_can_seed_demo_data(monkeypatch, server) -> None:
    monkeypatch.setattr(sys, "argv", ["main.py", "--seed-demo"])
    app_main.main()
    assert settings.is_base_currency_set() and [u["name"] for u in users.list_users()] == ["Demo"]


def test_main_reset_password_exits_before_serving(monkeypatch, server) -> None:
    seen = []
    monkeypatch.setattr(app_main, "reset_password", seen.append)
    monkeypatch.setattr(sys, "argv", ["main.py", "--reset-password", "Bob"])
    app_main.main()
    assert seen == ["Bob"] and server == {}
