"""Recurring payments: rules that record a payment from one user to another when due.

A rule has the same schedule as a recurring transaction (``db.recurring`` holds the date
maths): a start date and an "every N days/weeks/months" interval. When an occurrence falls
before today, ``generate_due`` records a payment (a settlement of kind 'payment', see
``shared_transactions.record_payment``). It is dated on the occurrence's due date, so
backfilled payments show on the right day. There is no approval step.

The payer owns the rule: only they can edit, stop or delete it. The payee can see it.
Either of them opening the app triggers it (see ``generate_due``); the payment is always
recorded as sent by the payer, so the result doesn't depend on who opened the app first.

If a payment can't be recorded (e.g. the payee's account has gone) the rule is paused and
the reason kept in ``last_error``. Resuming a paused rule retries the failed date; resuming
a rule the user stopped skips the dates that passed meanwhile, like normal rules.

User ids are deliberately not foreign keys here, like the other shared tables. Deleting a
user is refused while a rule they are in is active; their inactive rules are removed.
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


def _check(conn: sqlite3.Connection, payer_id: int, payee_id: int, amount_cents: int) -> None:
    """Validate a rule's money fields. Raises ``DataError``."""
    if not isinstance(amount_cents, int) or isinstance(amount_cents, bool) or amount_cents <= 0:
        raise DataError("The amount must be greater than zero.")
    if payer_id == payee_id:
        raise DataError("You can't pay yourself.")
    if conn.execute("SELECT 1 FROM users WHERE id = ?", (payee_id,)).fetchone() is None:
        raise DataError("That user no longer exists.")


def _owned(conn: sqlite3.Connection, user_id: int, rule_id: int) -> sqlite3.Row:
    row = conn.execute(
        "SELECT * FROM payment_recurring WHERE id = ? AND payer_id = ?", (rule_id, user_id)
    ).fetchone()
    if row is None:
        raise DataError("Recurring payment not found.")
    return row


def add_payment_recurring(
    user_id: int, payee_id: int, start_date: str, amount_cents: int, every_n: int, unit: str,
    description: str = "",
) -> int:
    """Create a rule paying ``payee_id`` ``amount_cents`` (positive, base currency) from ``start_date``.

    ``description`` is optional; every payment the rule records carries it.
    """
    with connect() as conn:
        iso = _iso(start_date)
        recurring.check_repeat(every_n, unit)
        _check(conn, user_id, payee_id, amount_cents)
        text = shared_transactions.payment_description(description)
        cur = conn.execute(
            "INSERT INTO payment_recurring(payer_id, payee_id, amount_cents, every_n, unit, start_date, "
            "description) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (user_id, payee_id, amount_cents, every_n, unit, iso, text),
        )
        return int(cur.lastrowid)


def update_payment_recurring(
    user_id: int, rule_id: int, payee_id: int, next_date: str, amount_cents: int,
    every_n: int, unit: str, description: str | None = None,
) -> None:
    """Change a rule. ``next_date`` becomes its next occurrence.

    ``description=None`` keeps the current description; any string (even empty) replaces it.
    Whether the rule is active (or paused with a message) is left alone; resuming clears it.
    """
    with connect() as conn:
        row = _owned(conn, user_id, rule_id)
        iso = _iso(next_date)
        recurring.check_repeat(every_n, unit)
        _check(conn, user_id, payee_id, amount_cents)
        text = row["description"] if description is None else shared_transactions.payment_description(description)
        conn.execute(
            "UPDATE payment_recurring SET payee_id = ?, amount_cents = ?, every_n = ?, unit = ?, "
            "start_date = ?, description = ?, generated = 0 WHERE id = ? AND payer_id = ?",
            (payee_id, amount_cents, every_n, unit, iso, text, rule_id, user_id),
        )


def list_payment_recurring(user_id: int) -> list[dict[str, Any]]:
    """Rules where the user is payer or payee, the user's own (outgoing) ones first.

    Each row has ``payer_name``, ``payee_name``, ``next_date`` and ``description``.
    """
    with connect() as conn:
        rules = all_rows(conn.execute(
            "SELECT id, payer_id, payee_id, amount_cents, every_n, unit, start_date, generated, "
            "       active, last_error, description "
            "FROM payment_recurring WHERE payer_id = ? OR payee_id = ?",
            (user_id, user_id),
        ))
        names = shared_transactions._names(
            conn, [uid for r in rules for uid in (r["payer_id"], r["payee_id"])])
    for rule in rules:
        nxt = recurring.occurrence(
            date.fromisoformat(rule["start_date"]), rule["every_n"], rule["unit"], rule["generated"])
        rule.update(next_date=nxt.isoformat(), payer_name=names[rule["payer_id"]],
                    payee_name=names[rule["payee_id"]])
    rules.sort(key=lambda r: (r["payer_id"] != user_id, not r["active"], r["id"]))
    return rules


def set_payment_recurring_active(user_id: int, rule_id: int, active: bool) -> None:
    """Stop or resume a rule (payer only).

    Resuming a rule that was paused by an error retries from the failed date. Resuming one the
    user stopped skips any dates that passed meanwhile. Either way the error message is cleared.
    """
    with connect() as conn:
        row = _owned(conn, user_id, rule_id)
        generated = row["generated"]
        if active and row["last_error"] is None:
            start, today = date.fromisoformat(row["start_date"]), date.today()
            while recurring.occurrence(start, row["every_n"], row["unit"], generated) <= today:
                generated += 1
        conn.execute(
            "UPDATE payment_recurring SET active = ?, generated = ?, last_error = NULL WHERE id = ?",
            (1 if active else 0, generated, rule_id),
        )


def delete_payment_recurring(user_id: int, rule_id: int) -> None:
    """Delete a rule (payer only). Payments it already recorded are kept."""
    with connect() as conn:
        _owned(conn, user_id, rule_id)
        conn.execute("DELETE FROM payment_recurring WHERE id = ?", (rule_id,))


def _create_next(rule_id: int, today: date) -> bool:
    """Record the rule's next occurrence if it is due; return whether one was recorded.

    Same duplicate guard as ``shared_recurring``: a no-op UPDATE takes SQLite's write lock
    before anything is read, so two people triggering the same rule queue up and the second
    finds nothing due. The payment and the progress are saved in one transaction.
    """
    with connect() as conn:
        locked = conn.execute(
            "UPDATE payment_recurring SET generated = generated WHERE id = ? AND active = 1", (rule_id,)
        ).rowcount
        if not locked:
            return False  # deleted, stopped or paused since it was looked up
        rule = conn.execute("SELECT * FROM payment_recurring WHERE id = ?", (rule_id,)).fetchone()
        due = recurring.occurrence(
            date.fromisoformat(rule["start_date"]), rule["every_n"], rule["unit"], rule["generated"])
        if due > today:
            return False
        shared_transactions.record_payment(
            conn, rule["payer_id"], rule["payee_id"], rule["amount_cents"],
            f"{due.isoformat()}T00:00:00+00:00", rule["description"])
        conn.execute("UPDATE payment_recurring SET generated = generated + 1 WHERE id = ?", (rule_id,))
        return True


def _pause(rule_id: int, message: str) -> None:
    with connect() as conn:
        conn.execute(
            "UPDATE payment_recurring SET active = 0, last_error = ? WHERE id = ? AND active = 1",
            (message, rule_id),
        )


def generate_due(user_id: int) -> None:
    """Record a payment for every occurrence dated before today.

    Covers every active rule ``user_id`` is in, as payer or payee. A rule whose payment can't
    be recorded is paused with the reason in ``last_error`` (see ``paused_notices``). Progress
    is saved occurrence by occurrence, so a failure part-way keeps what was already recorded.
    """
    today = date.today()
    with connect() as conn:
        rules = all_rows(conn.execute(
            "SELECT id, start_date, every_n, unit, generated FROM payment_recurring "
            "WHERE active = 1 AND (payer_id = ? OR payee_id = ?)",
            (user_id, user_id),
        ))
    for rule in rules:
        first_due = recurring.occurrence(
            date.fromisoformat(rule["start_date"]), rule["every_n"], rule["unit"], rule["generated"])
        if first_due > today:
            continue  # nothing due, so don't take the write lock
        try:
            while _create_next(rule["id"], today):
                pass
        except DataError as exc:
            _pause(rule["id"], str(exc))


def paused_notices(user_id: int) -> list[str]:
    """One message per rule *paid by* ``user_id`` that is paused because a payment failed."""
    with connect() as conn:
        rows = all_rows(conn.execute(
            "SELECT payee_id, last_error FROM payment_recurring "
            "WHERE payer_id = ? AND active = 0 AND last_error IS NOT NULL ORDER BY id",
            (user_id,),
        ))
        names = shared_transactions._names(conn, [r["payee_id"] for r in rows])
    return [f"The recurring payment to {names[r['payee_id']]} was paused: {r['last_error']}"
            for r in rows]


# --------------------------------------------------------------------------
# Used by users.delete_user
# --------------------------------------------------------------------------

def ensure_can_leave(conn: sqlite3.Connection, user_id: int) -> None:
    """Refuse while an active recurring payment to or from the user exists."""
    if conn.execute(
        "SELECT 1 FROM payment_recurring WHERE active = 1 AND (payer_id = ? OR payee_id = ?)",
        (user_id, user_id),
    ).fetchone():
        raise DataError(
            "You can't delete your account while a recurring payment to or from you is active. "
            "Stop it first.")


def delete_for_user(conn: sqlite3.Connection, user_id: int) -> None:
    """Remove every (inactive) rule the user is in."""
    conn.execute("DELETE FROM payment_recurring WHERE payer_id = ? OR payee_id = ?", (user_id, user_id))
