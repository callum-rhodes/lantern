"""Connection handling (db/core.py) and settings (db/settings.py)."""
from __future__ import annotations

import pytest

from db import DataError, core, settings
from helpers import raises


# ---- core ---------------------------------------------------------------

def test_db_path_env_override(tmp_path, monkeypatch) -> None:
    target = tmp_path / "x.db"
    monkeypatch.setenv("LANTERN_DB_PATH", str(target))
    assert core.get_db_path() == target


def test_db_path_default(monkeypatch) -> None:
    monkeypatch.delenv("LANTERN_DB_PATH", raising=False)
    assert core.get_db_path() == core.DEFAULT_DB_PATH
    assert core.DEFAULT_DB_PATH.name == "lantern.db"


def test_connect_creates_parent_folders(tmp_path, monkeypatch) -> None:
    target = tmp_path / "a" / "b" / "x.db"
    monkeypatch.setenv("LANTERN_DB_PATH", str(target))
    with core.connect() as conn:
        conn.execute("CREATE TABLE t (x)")
    assert target.exists()


def test_connect_commits_on_success() -> None:
    with core.connect() as conn:
        conn.execute("INSERT INTO settings(key, value) VALUES ('k', 'v')")
    assert settings.get_setting("k") == "v"


def test_connect_rolls_back_on_unexpected_errors() -> None:
    with pytest.raises(RuntimeError):
        with core.connect() as conn:
            conn.execute("INSERT INTO settings(key, value) VALUES ('k', 'v')")
            raise RuntimeError("boom")
    assert settings.get_setting("k") is None


def test_integrity_error_becomes_data_error() -> None:
    settings.set_setting("k", "v")
    with pytest.raises(DataError, match="conflicts"):
        with core.connect() as conn:
            conn.execute("INSERT INTO settings(key, value) VALUES ('k', 'other')")


def test_other_sqlite_errors_become_data_errors() -> None:
    with pytest.raises(DataError, match="database error"):
        with core.connect() as conn:
            conn.execute("SELECT * FROM no_such_table")


def test_row_helpers() -> None:
    settings.set_setting("a", "1")
    settings.set_setting("b", "2")
    with core.connect() as conn:
        rows = core.all_rows(conn.execute("SELECT key, value FROM settings ORDER BY key"))
        one = core.one_row(conn.execute("SELECT key FROM settings WHERE key = 'a'"))
        none = core.one_row(conn.execute("SELECT key FROM settings WHERE key = 'zz'"))
    assert rows == [{"key": "a", "value": "1"}, {"key": "b", "value": "2"}]
    assert one == {"key": "a"}
    assert none is None


# ---- settings -----------------------------------------------------------

def test_get_and_set_setting() -> None:
    assert settings.get_setting("missing") is None
    assert settings.get_setting("missing", "fallback") == "fallback"
    settings.set_setting("colour", "blue")
    assert settings.get_setting("colour") == "blue"
    settings.set_setting("colour", "red")            # upsert
    assert settings.get_setting("colour") == "red"


def test_base_currency_lifecycle() -> None:
    assert settings.is_base_currency_set() is False
    assert settings.get_base_currency() == settings.DEFAULT_BASE_CURRENCY == "GBP"
    settings.set_base_currency(" usd ")
    assert settings.is_base_currency_set() is True
    assert settings.get_base_currency() == "USD"


@pytest.mark.parametrize("bad", ["", "US", "USDD", "12A", None])
def test_base_currency_must_be_three_letters(bad) -> None:
    raises(settings.set_base_currency, bad, contains="three letters")
    assert settings.is_base_currency_set() is False
