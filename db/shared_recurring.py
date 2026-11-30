"""Recurring shared transactions: rules that create a normal shared transaction when due.

A rule has the same schedule as a recurring transaction (``db.recurring`` holds the date
maths) and also remembers who is in the split and what each person paid and owes
(``shared_recurring_participants``). Nothing here duplicates the shared machinery: when an
occurrence falls before today, ``generate_due`` calls
``shared_transactions.create_shared_in``. The owner's share appears at once, the
others get their usual pending item, and balances work as ever.

Anyone in a rule's split can trigger it (see ``generate_due``); the split is always created
in the owner's name, so the result doesn't depend on who opened the app first.

If creating a split fails (e.g. a participant's account was deleted) the rule is paused and
the reason kept in ``last_error``. Resuming a paused rule retries the failed date; resuming
a rule the user stopped skips the dates that passed meanwhile, like normal rules.
"""
from __future__ import annotations

import sqlite3
from datetime import date
from typing import Any

from db import recurring, shared_transactions
from db.core import DataError, all_rows, connect


def _iso(day: str) -> str:
    try:
        return date.fromisoformat(day).isoformat()
    except (TypeError, ValueError) as exc:
        raise DataError("Please enter a valid date (YYYY-MM-DD).") from exc


def _checked(
    conn: sqlite3.Connection, user_id: int, total_cents: int, category_id: int,
    participants: list[dict[str, int]],
) -> tuple[int, list[tuple[int, int, int]]]:
    """Validate a rule's money fields; return (category id to store, participant rows)."""
    rows = shared_transactions.validate_split(user_id, total_cents, participants)
    category_id = shared_transactions.expense_category(conn, user_id, category_id)
    ids = [r[0] for r in rows]
    marks = ",".join("?" * len(ids))
    known = {r["id"] for r in conn.execute(f"SELECT id FROM users WHERE id IN ({marks})", ids)}
    if known != set(ids):
        raise DataError("One of the chosen users no longer exists.")
    return category_id, rows


def _write_participants(conn: sqlite3.Connection, rule_id: int, rows: list[tuple[int, int, int]]) -> None:
    conn.execute("DELETE FROM shared_recurring_participants WHERE rule_id = ?", (rule_id,))
    conn.executemany(
        "INSERT INTO shared_recurring_participants(rule_id, user_id, paid_cents, owed_cents) "
        "VALUES (?, ?, ?, ?)",
        [(rule_id, uid, paid, owed) for uid, paid, owed in rows],
    )


def _owned(conn: sqlite3.Connection, user_id: int, rule_id: int) -> sqlite3.Row:
    row = conn.execute(
        "SELECT * FROM shared_recurring WHERE id = ? AND user_id = ?", (rule_id, user_id)
    ).fetchone()
    if row is None:
        raise DataError("Recurring transaction not found.")
    return row


def add_shared_recurring(
    user_id: int, start_date: str, total_cents: int, category_id: int, description: str,
    every_n: int, unit: str, participants: list[dict[str, int]],
) -> int:
    """Create a shared rule whose first occurrence is ``start_date``.

    ``total_cents`` is positive; ``category_id`` is the owner's expense category;
    ``participants`` are ``{'user_id', 'paid_cents', 'owed_cents'}`` rows including the owner.
    """
    with connect() as conn:
        iso = _iso(start_date)
        recurring.check_repeat(every_n, unit)
        category_id, rows = _checked(conn, user_id, total_cents, category_id, participants)
        cur = conn.execute(
            "INSERT INTO shared_recurring(user_id, description, total_cents, category_id, every_n, "
            "unit, start_date) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (user_id, (description or "").strip(), total_cents, category_id, every_n, unit, iso),
        )
        rule_id = int(cur.lastrowid)
        _write_participants(conn, rule_id, rows)
        return rule_id


def update_shared_recurring(
    user_id: int, rule_id: int, next_date: str, total_cents: int, category_id: int,
    description: str, every_n: int, unit: str, participants: list[dict[str, int]],
) -> None:
    """Change a rule. ``next_date`` becomes its next occurrence; the split is replaced.

    Whether the rule is active (or paused with a message) is left alone; resuming clears it.
    """
    with connect() as conn:
        _owned(conn, user_id, rule_id)
        iso = _iso(next_date)
        recurring.check_repeat(every_n, unit)
        category_id, rows = _checked(conn, user_id, total_cents, category_id, participants)
        conn.execute(
            "UPDATE shared_recurring SET description = ?, total_cents = ?, category_id = ?, "
            "every_n = ?, unit = ?, start_date = ?, generated = 0 WHERE id = ? AND user_id = ?",
            ((description or "").strip(), total_cents, category_id, every_n, unit, iso, rule_id, user_id),
        )
        _write_participants(conn, rule_id, rows)


def list_shared_recurring(user_id: int) -> list[dict[str, Any]]:
    """Rules shaped like ``recurring.list_recurring`` rows, so the Transactions page can show both.

    Extra keys: ``shared`` (True), ``participants`` (owner first), ``last_error``, ``total_cents``.
    ``amount_cents`` is the negated total, as for a normal expense rule.
    """
    with connect() as conn:
        rules = all_rows(conn.execute(
            "SELECT r.id, r.description, r.total_cents, r.category_id, r.every_n, r.unit, "
            "       r.start_date, r.generated, r.active, r.last_error, "
            "       c.name AS category_name, c.parent_id, p.name AS parent_name, c.kind "
            "FROM shared_recurring r JOIN categories c ON c.id = r.category_id "
            "LEFT JOIN categories p ON p.id = c.parent_id "
            "WHERE r.user_id = ? ORDER BY r.active DESC, r.description COLLATE NOCASE",
            (user_id,),
        ))
        if not rules:
            return []
        marks = ",".join("?" * len(rules))
        parts = all_rows(conn.execute(
            f"SELECT rule_id, user_id, paid_cents, owed_cents FROM shared_recurring_participants "
            f"WHERE rule_id IN ({marks}) ORDER BY id",
            [r["id"] for r in rules],
        ))
    by_rule: dict[int, list[dict[str, Any]]] = {}
    for part in parts:
        by_rule.setdefault(part.pop("rule_id"), []).append(part)
    for rule in rules:
        people = sorted(by_rule.get(rule["id"], []), key=lambda p: (p["user_id"] != user_id, p["user_id"]))
        nxt = recurring.occurrence(
            date.fromisoformat(rule["start_date"]), rule["every_n"], rule["unit"], rule["generated"])
        rule.update(shared=True, participants=people, amount_cents=-rule["total_cents"],
                    next_date=nxt.isoformat(), date=nxt.isoformat())
    return rules


def set_shared_recurring_active(user_id: int, rule_id: int, active: bool) -> None:
    """Stop or resume a rule.

    Resuming a rule that was paused by an error retries from the failed date. Resuming one the
    user stopped skips any dates that passed meanwhile. Either way the error message is cleared.
    """
    with connect() as conn:
        row = _owned(conn, user_id, rule_id)
        generated = row["generated"]
        if active and row["last_error"] is None:
            start, today = date.fromisoformat(row["start_date"]), date.today()
            while recurring.occurrence(start, row["every_n"], row["unit"], generated) < today:
                generated += 1
        conn.execute(
            "UPDATE shared_recurring SET active = ?, generated = ?, last_error = NULL WHERE id = ?",
            (1 if active else 0, generated, rule_id),
        )


def delete_shared_recurring(user_id: int, rule_id: int) -> None:
    """Delete a rule and its stored split (shared transactions already created are kept)."""
    with connect() as conn:
        _owned(conn, user_id, rule_id)
        conn.execute("DELETE FROM shared_recurring_participants WHERE rule_id = ?", (rule_id,))
        conn.execute("DELETE FROM shared_recurring WHERE id = ?", (rule_id,))


def _create_next(rule_id: int, today: date) -> bool:
    """Create the rule's next occurrence if it is due; return whether one was created.

    This is the duplicate guard. A no-op UPDATE takes SQLite's write lock before anything is
    read, so two people triggering the same rule queue up. The second then reads the progress
    the first saved and finds nothing due. The split and the progress are saved in one
    transaction, so they succeed or fail together.
    """
    with connect() as conn:
        locked = conn.execute(
            "UPDATE shared_recurring SET generated = generated WHERE id = ? AND active = 1", (rule_id,)
        ).rowcount
        if not locked:
            return False  # deleted, stopped or paused since it was looked up
        rule = conn.execute("SELECT * FROM shared_recurring WHERE id = ?", (rule_id,)).fetchone()
        due = recurring.occurrence(
            date.fromisoformat(rule["start_date"]), rule["every_n"], rule["unit"], rule["generated"])
        if due >= today:
            return False
        people = all_rows(conn.execute(
            "SELECT user_id, paid_cents, owed_cents FROM shared_recurring_participants "
            "WHERE rule_id = ? ORDER BY id", (rule_id,)))
        shared_transactions.create_shared_in(
            conn, rule["user_id"], due.isoformat(), rule["description"], rule["total_cents"],
            rule["category_id"], people)
        conn.execute("UPDATE shared_recurring SET generated = generated + 1 WHERE id = ?", (rule_id,))
        return True


def _pause(rule_id: int, message: str) -> None:
    """Pause a rule and keep the reason for the owner."""
    with connect() as conn:
        conn.execute(
            "UPDATE shared_recurring SET active = 0, last_error = ? WHERE id = ? AND active = 1",
            (message, rule_id),
        )


def generate_due(user_id: int) -> None:
    """Create a shared transaction for every occurrence dated before today.

    Covers every active rule ``user_id`` is in the split of, as owner or participant, so
    whichever of them opens the app first triggers it. Splits are always created in the
    owner's name. A rule whose split can't be created is paused with the reason in
    ``last_error`` (see ``paused_notices``). Progress is saved occurrence by occurrence, so
    a failure part-way keeps what was already created.
    """
    today = date.today()
    with connect() as conn:
        rules = all_rows(conn.execute(
            "SELECT r.id, r.start_date, r.every_n, r.unit, r.generated FROM shared_recurring r "
            "WHERE r.active = 1 AND EXISTS ("
            "  SELECT 1 FROM shared_recurring_participants p WHERE p.rule_id = r.id AND p.user_id = ?)",
            (user_id,),
        ))
    for rule in rules:
        first_due = recurring.occurrence(
            date.fromisoformat(rule["start_date"]), rule["every_n"], rule["unit"], rule["generated"])
        if first_due >= today:
            continue  # nothing due, so don't take the write lock
        try:
            while _create_next(rule["id"], today):
                pass
        except DataError as exc:
            _pause(rule["id"], str(exc))


def paused_notices(user_id: int) -> list[str]:
    """One message per rule *owned by* ``user_id`` that is paused because its split failed.

    Only the owner is told. A participant who happened to trigger the failure sees nothing.
    """
    with connect() as conn:
        rows = conn.execute(
            "SELECT description, last_error FROM shared_recurring "
            "WHERE user_id = ? AND active = 0 AND last_error IS NOT NULL "
            "ORDER BY description COLLATE NOCASE",
            (user_id,),
        ).fetchall()
    return [f"'{r['description'] or 'A shared recurring transaction'}' was paused: {r['last_error']}"
            for r in rows]