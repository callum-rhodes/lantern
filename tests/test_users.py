"""Users and passwords (db/users.py)."""
from __future__ import annotations

import pytest

from db import categories, core, recurring, transactions, users
from helpers import TODAY, days_ago, raises


def test_hash_and_check() -> None:
    stored = users.hash_password("secret")
    assert stored.startswith("scrypt$")
    assert stored != users.hash_password("secret")            # salted
    assert users._check_hash("secret", stored)
    assert not users._check_hash("wrong", stored)


def test_check_hash_rejects_malformed_values() -> None:
    stored = users.hash_password("secret")
    assert not users._check_hash("secret", "garbage")
    assert not users._check_hash("secret", "scrypt$zz$00")     # salt is not hex
    assert not users._check_hash("secret", stored.replace("scrypt", "other", 1))


def test_password_validation() -> None:
    raises(users._validate_password, "abc", contains="at least")
    raises(users._validate_password, None, contains="at least")
    assert users._validate_password("abcd") == "abcd"


def test_first_ids_start_at_one() -> None:
    assert users.add_user("A", "pass1234") == 1
    assert users.add_user("B", "pass1234") == 2


def test_add_user_seeds_default_categories() -> None:
    uid = users.add_user("  Zoe  ", "pass1234")
    assert users.get_user(uid)["name"] == "Zoe"
    tops = categories.list_top_level(uid)
    assert {t["name"] for t in tops} == {name for name, _, _ in categories.DEFAULT_CATEGORIES}
    assert all(t["children"] for t in tops)


def test_add_user_validation() -> None:
    raises(users.add_user, "", "pass1234", contains="name")
    raises(users.add_user, None, "pass1234", contains="name")
    raises(users.add_user, "Al", "abc", contains="at least")
    users.add_user("Al", "pass1234")
    raises(users.add_user, "Al", "pass1234", contains="already exists")


def test_set_and_verify_password() -> None:
    uid = users.add_user("Al", "pass1234")
    assert users.verify_password(uid, "pass1234")
    assert not users.verify_password(uid, "nope")
    assert not users.verify_password(uid, "")
    users.set_password(uid, "newpass")
    assert users.verify_password(uid, "newpass") and not users.verify_password(uid, "pass1234")
    raises(users.set_password, uid, "abc", contains="at least")
    raises(users.set_password, 999, "newpass", contains="not found")
    assert not users.verify_password(999, "newpass")


def test_user_without_password() -> None:
    with core.connect() as conn:
        uid = users.create_user(conn, "NoPass")
    assert not users.verify_password(uid, "anything")
    assert users.session_token(uid) is None
    assert not users.get_user(uid)["has_password"]


def test_session_token_changes_with_password() -> None:
    uid = users.add_user("Al", "pass1234")
    first = users.session_token(uid)
    assert first and first == users.session_token(uid)
    users.set_password(uid, "newpass")
    assert users.session_token(uid) != first
    assert users.session_token(999) is None


def test_list_and_get_users() -> None:
    for name in ("bob", "Alice", "carol"):
        users.add_user(name, "pass1234")
    listed = users.list_users()
    assert [u["name"] for u in listed] == ["Alice", "bob", "carol"]
    assert all(u["has_password"] and "password_hash" not in u for u in listed)
    assert users.get_user(listed[0]["id"])["name"] == "Alice"
    assert users.get_user(999) is None


def test_delete_user_removes_everything(abc, category_id) -> None:
    a, b, _ = abc
    groceries = category_id(a, "Groceries", "Food")
    transactions.add_transaction(a, TODAY, -500, groceries, "x")
    recurring.add_recurring(a, days_ago(3), -500, groceries, "rent", 1, "day")
    recurring.generate_pending(a)
    users.delete_user(a)
    with core.connect() as conn:
        for table in ("transactions", "recurring", "pending_transactions", "categories"):
            count = conn.execute(f"SELECT COUNT(*) FROM {table} WHERE user_id = ?", (a,)).fetchone()[0]
            assert count == 0, table
        assert conn.execute("SELECT COUNT(*) FROM categories WHERE user_id = ?", (b,)).fetchone()[0] > 0
    assert users.get_user(a) is None


def test_delete_user_errors_and_last_user() -> None:
    raises(users.delete_user, 999, contains="not found")
    uid = users.add_user("Only", "pass1234")
    users.delete_user(uid)
    assert users.list_users() == []
