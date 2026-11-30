"""Backup files and restore (db/backups.py)."""
from __future__ import annotations

import os
import sqlite3
from types import SimpleNamespace

import pytest

from db import backups, settings, transactions, users
from helpers import raises


def count(path, table: str) -> int:
    conn = sqlite3.connect(path)
    try:
        return conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
    finally:
        conn.close()


def test_backup_dir_is_created(tmp_path) -> None:
    folder = backups.get_backup_dir()
    assert folder == tmp_path / "backups" and folder.is_dir()


def test_create_backup(me) -> None:
    name = backups.create_backup()
    assert name.startswith("lantern-") and name.endswith(".db")
    assert count(backups.get_backup_dir() / name, "users") == 1
    other = backups.create_backup("custom")
    assert other.startswith("custom-")


def test_two_backups_in_the_same_second_get_different_names(me) -> None:
    names = {backups.create_backup() for _ in range(3)}
    assert len(names) == 3


def test_list_backups_newest_first_and_ignores_strangers(me) -> None:
    older, newer = backups.create_backup("a"), backups.create_backup("b")
    folder = backups.get_backup_dir()
    os.utime(folder / older, (1_000_000, 1_000_000))
    (folder / "bad$name.db").write_bytes(b"")
    (folder / "notes.txt").write_text("hi")
    listed = backups.list_backups()
    assert [item["name"] for item in listed] == [newer, older]
    assert listed[0]["size"] > 0 and listed[0]["modified"] > listed[1]["modified"]


def test_resolve_backup_only_accepts_plain_names(me) -> None:
    name = backups.create_backup()
    assert backups.resolve_backup(name).name == name
    for bad in ("../x.db", "missing.db", "bad$name.db", "sub/x.db", name + ".txt"):
        raises(backups.resolve_backup, bad, contains="no longer exists")


def test_check_backup_file(me, tmp_path) -> None:
    good = backups.get_backup_dir() / backups.create_backup()
    assert backups.check_backup_file(good) == {"users": 1, "transactions": 0}

    junk = tmp_path / "junk.db"
    junk.write_text("this is plainly not a sqlite database " * 10)
    raises(backups.check_backup_file, junk, contains="not a valid database")

    raises(backups.check_backup_file, tmp_path / "missing.db", contains="not a valid database")

    foreign = tmp_path / "foreign.db"
    conn = sqlite3.connect(foreign)
    conn.execute("CREATE TABLE other (x)")
    conn.commit()
    conn.close()
    raises(backups.check_backup_file, foreign, contains="not a Finance Tracker backup")


def test_check_backup_file_detects_damage(monkeypatch, tmp_path) -> None:
    class DamagedConnection:
        def execute(self, sql):
            if "sqlite_master" in sql:
                return [(name,) for name in backups.REQUIRED_TABLES]
            return SimpleNamespace(fetchone=lambda: ("row 1 is broken",))

        def close(self) -> None:
            pass

    monkeypatch.setattr(backups.sqlite3, "connect", lambda *a, **k: DamagedConnection())
    raises(backups.check_backup_file, tmp_path / "x.db", contains="damaged")


def test_copy_failure_is_a_data_error(tmp_path) -> None:
    raises(backups._copy_database, tmp_path / "missing.db", tmp_path / "out.db", contains="Copying")


def test_import_backup_file(me, tmp_path) -> None:
    source = backups.get_backup_dir() / backups.create_backup()
    uploaded = tmp_path / "upload.tmp"
    uploaded.write_bytes(source.read_bytes())
    assert backups.import_backup_file(uploaded, "a$b.db") == "uploaded-a_b.db"
    assert not uploaded.exists()
    uploaded.write_bytes(source.read_bytes())
    assert backups.import_backup_file(uploaded, "a$b.db") == "uploaded-a_b-2.db"
    uploaded.write_bytes(source.read_bytes())
    assert backups.import_backup_file(uploaded, "") == "uploaded-backup.db"


def test_import_rejects_invalid_files_and_cleans_up(tmp_path) -> None:
    uploaded = tmp_path / "upload.tmp"
    uploaded.write_text("not a database at all " * 20)
    raises(backups.import_backup_file, uploaded, "x.db", contains="not a valid database")
    assert not uploaded.exists()


def test_restore_replaces_data_but_keeps_the_browser_secret(me) -> None:
    settings.set_setting("storage_secret", "live-secret")
    name = backups.create_backup()
    users.add_user("Later", "pass1234")
    settings.set_setting("storage_secret", "newer-secret")
    safety = backups.restore_backup(name)
    assert [u["name"] for u in users.list_users()] == ["Me"]
    assert settings.get_setting("storage_secret") == "newer-secret"
    assert safety.startswith("pre-restore-") and (backups.get_backup_dir() / safety).exists()
    # The safety copy holds the data from before the restore, so the restore can be undone.
    assert count(backups.get_backup_dir() / safety, "users") == 2


def test_restore_unknown_backup(me) -> None:
    raises(backups.restore_backup, "missing.db", contains="no longer exists")


def test_delete_backup(me) -> None:
    name = backups.create_backup()
    backups.delete_backup(name)
    assert backups.list_backups() == []
    raises(backups.delete_backup, name, contains="no longer exists")
