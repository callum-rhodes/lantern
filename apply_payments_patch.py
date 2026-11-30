"""Applies the "payments + recurring payments" edits to the existing Lantern files.

Run once from the project root (the folder containing main.py):

    python apply_payments_patch.py

Every edit checks that the text it replaces appears exactly once, and nothing is written
unless all edits in a file succeed. Commit first so you can diff the result.
New files (db/payment_recurring.py, tests/test_payment_recurring.py) are copied in as-is.
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
EDITS: dict[str, list[tuple[str, str]]] = {}


def edit(path: str, old: str, new: str) -> None:
    EDITS.setdefault(path, []).append((old, new))


# --------------------------------------------------------------------------
# db/__init__.py
# --------------------------------------------------------------------------
edit("db/__init__.py",
     "shared_transactions shared transactions, balances, settlements\n",
     "shared_transactions shared transactions, balances, settlements, payments\n"
     "payment_recurring   recurring payments between users\n")

# --------------------------------------------------------------------------
# db/schema.py
# --------------------------------------------------------------------------
edit("db/schema.py",
     "    created_at   TEXT NOT NULL,\n    CHECK (from_user_id <> to_user_id)\n);",
     "    created_at   TEXT NOT NULL,\n"
     "    kind         TEXT NOT NULL DEFAULT 'settle',  -- 'settle' (clears a balance) or 'payment'\n"
     "    CHECK (from_user_id <> to_user_id)\n);")

edit("db/schema.py",
     'CREATE INDEX IF NOT EXISTS idx_shared_recurring_participants_rule\n'
     '    ON shared_recurring_participants(rule_id);\n"""',
     r'''CREATE INDEX IF NOT EXISTS idx_shared_recurring_participants_rule
    ON shared_recurring_participants(rule_id);

-- Recurring payments from one user to another. User ids are deliberately not foreign keys.
CREATE TABLE IF NOT EXISTS payment_recurring (
    id           INTEGER PRIMARY KEY,
    payer_id     INTEGER NOT NULL,
    payee_id     INTEGER NOT NULL,
    amount_cents INTEGER NOT NULL CHECK (amount_cents > 0),
    every_n      INTEGER NOT NULL DEFAULT 1,
    unit         TEXT NOT NULL CHECK (unit IN ('day', 'week', 'month')),
    start_date   TEXT NOT NULL,           -- occurrence number 0
    generated    INTEGER NOT NULL DEFAULT 0,
    active       INTEGER NOT NULL DEFAULT 1,
    last_error   TEXT,                    -- why the rule was paused, if it was
    CHECK (payer_id <> payee_id)
);
"""''')

edit("db/schema.py",
     "    # Transactions filed directly on a top-level category move to its 'Other' subcategory.",
     r'''    settlement_columns = {row["name"] for row in conn.execute("PRAGMA table_info(settlements)")}
    if "kind" not in settlement_columns:
        conn.execute("ALTER TABLE settlements ADD COLUMN kind TEXT NOT NULL DEFAULT 'settle'")

    # Transactions filed directly on a top-level category move to its 'Other' subcategory.''')

# --------------------------------------------------------------------------
# db/shared_transactions.py
# --------------------------------------------------------------------------
edit("db/shared_transactions.py",
     '"SELECT id, from_user_id, to_user_id, amount_cents, settled_by, created_at "',
     '"SELECT id, from_user_id, to_user_id, amount_cents, settled_by, created_at, kind "')

edit("db/shared_transactions.py",
     "def delete_settlement(user_id: int, settlement_id: int) -> None:",
     r'''def record_payment(
    conn: sqlite3.Connection, payer_id: int, payee_id: int, amount_cents: int, created_at: str
) -> int:
    """Insert a payment (a settlement of kind 'payment') on an open connection; return its id.

    Used by ``send_payment`` and by recurring payments (which pass the due date as
    ``created_at``). The balance changes by exactly ``amount_cents``; paying more than is
    owed simply flips it.
    """
    if not _is_int(amount_cents) or amount_cents <= 0:
        raise DataError("The amount must be greater than zero.")
    if payer_id == payee_id:
        raise DataError("You can't pay yourself.")
    known = {r["id"] for r in conn.execute(
        "SELECT id FROM users WHERE id IN (?, ?)", (payer_id, payee_id))}
    if known != {payer_id, payee_id}:
        raise DataError("That user no longer exists.")
    cur = conn.execute(
        "INSERT INTO settlements(from_user_id, to_user_id, amount_cents, settled_by, created_at, kind) "
        "VALUES (?, ?, ?, ?, ?, 'payment')",
        (payer_id, payee_id, amount_cents, payer_id, created_at),
    )
    return int(cur.lastrowid)


def send_payment(user_id: int, other_id: int, amount_cents: int) -> int:
    """Record that ``user_id`` sent ``amount_cents`` to ``other_id``; return the entry's id.

    Takes effect immediately, any positive amount. Either party can delete it later
    (``delete_settlement``), which brings the old balance back.
    """
    with connect() as conn:
        return record_payment(conn, user_id, other_id, amount_cents, _now())


def delete_settlement(user_id: int, settlement_id: int) -> None:''')

# --------------------------------------------------------------------------
# db/users.py
# --------------------------------------------------------------------------
edit("db/users.py",
     "from db import categories, shared_transactions\n",
     "from db import categories, payment_recurring, shared_transactions\n")
edit("db/users.py",
     "        shared_transactions.ensure_can_leave(conn, user_id)\n",
     "        shared_transactions.ensure_can_leave(conn, user_id)\n"
     "        payment_recurring.ensure_can_leave(conn, user_id)\n")
edit("db/users.py",
     '        conn.execute("DELETE FROM pending_transactions WHERE user_id = ?", (user_id,))\n',
     "        payment_recurring.delete_for_user(conn, user_id)  # only inactive rules get this far\n"
     '        conn.execute("DELETE FROM pending_transactions WHERE user_id = ?", (user_id,))\n')

# --------------------------------------------------------------------------
# web_app/components.py
# --------------------------------------------------------------------------
edit("web_app/components.py",
     "from db import DataError, users, settings, transactions, rates, shared_recurring\n",
     "from db import DataError, users, settings, transactions, rates, shared_recurring, payment_recurring\n")
edit("web_app/components.py",
     '    try:\n'
     '        shared_recurring.generate_due(user["id"])  # anyone in a shared rule\'s split can trigger it\n'
     '    except DataError as exc:\n'
     '        notify_error(exc)\n',
     '    # Anyone in a shared rule\'s split (or on either side of a payment rule) can trigger it.\n'
     '    for generate in (shared_recurring.generate_due, payment_recurring.generate_due):\n'
     '        try:\n'
     '            generate(user["id"])\n'
     '        except DataError as exc:\n'
     '            notify_error(exc)\n')

# --------------------------------------------------------------------------
# web_app/pages/shared.py
# --------------------------------------------------------------------------
P = "web_app/pages/shared.py"

edit(P,
     "from __future__ import annotations\n\nfrom typing import Any\n",
     "from __future__ import annotations\n\nfrom datetime import date\nfrom typing import Any\n")

edit(P,
     "from db import DataError, shared_transactions, rates\n",
     "from db import DataError, payment_recurring, shared_transactions, rates, users\n")

edit(P,
     '@ui.page("/shared")\nasync def shared_page() -> None:',
     r'''UNIT_OPTIONS = {"day": "days", "week": "weeks", "month": "months"}


def _schedule_text(rule: dict[str, Any]) -> str:
    n, unit = rule["every_n"], rule["unit"]
    if n == 1:
        return {"day": "Daily", "week": "Weekly", "month": "Monthly"}[unit]
    return f"Every {n} {UNIT_OPTIONS[unit]}"


@ui.page("/shared")
async def shared_page() -> None:''')

edit(P,
     "        balances_card.refresh()\n        balance_chart.refresh()\n        activity.refresh()\n",
     "        balances_card.refresh()\n        balance_chart.refresh()\n"
     "        recurring_card.refresh()\n        activity.refresh()\n")

edit(P,
     "    # ---- activity ",
     r'''    # ---- payments ----------------------------------------------------------------
    others = {u["id"]: u["name"] for u in users.list_users() if u["id"] != user_id}

    def _amount_cents(field: ui.number) -> int:
        """Cents from an amount box (entered in the base currency, as a positive number)."""
        if field.value is None:
            raise DataError("Please enter an amount.")
        cents = rates.amount_to_cents(field.value)
        if cents <= 0:
            raise DataError("The amount must be greater than zero.")
        return cents

    def send_payment_card() -> None:
        with ui.card().classes("w-full"):
            ui.label("Send payment").classes("text-h6")
            if not others:
                components.info_message("Add another user first (header, person icon).", "group")
                return
            ui.label(
                f"Record money you have sent to another user, in {ctx.base_currency} (your base "
                "currency). Your balance with them changes straight away. Any amount is fine: "
                "paying more than you owe leaves them owing you."
            ).classes("text-caption text-grey-7")
            with ui.row().classes("w-full items-start gap-4"):
                to = ui.select(others, value=next(iter(others)), label="Send to").classes("w-48")
                amount = ui.number(f"Amount ({ctx.base_currency})", step=0.01, format="%.2f", min=0)
                repeat = ui.switch("Make recurring")
            with ui.row().classes("items-center gap-4").bind_visibility_from(repeat, "value"):
                first = ui.input("First date", value=date.today().isoformat()).props("type=date")
                ui.label("Repeat every")
                every = ui.number(value=1, min=1, step=1, precision=0).classes("w-24")
                unit = ui.select(UNIT_OPTIONS, value="month").classes("w-32")
            ui.label("Each payment is recorded once its date has passed.") \
                .classes("text-caption text-grey-7").bind_visibility_from(repeat, "value")

            def send() -> None:
                try:
                    cents = _amount_cents(amount)
                    if repeat.value:
                        payment_recurring.add_payment_recurring(
                            user_id, to.value, (first.value or "").strip(), cents,
                            int(every.value or 0), unit.value)
                        payment_recurring.generate_due(user_id)  # a first date in the past is due now
                        message = "Recurring payment created."
                    else:
                        shared_transactions.send_payment(user_id, to.value, cents)
                        message = (f"Sent {rates.format_money(cents, ctx.base_currency)} "
                                   f"to {others[to.value]}.")
                except DataError as exc:
                    components.notify_error(exc)
                    return
                amount.value = None
                ui.notify(message, type="positive")
                refresh_all()

            ui.button(on_click=send, icon="send").bind_text_from(
                repeat, "value", lambda on: "Create recurring payment" if on else "Send payment")

    def rule_dialog(rule: dict[str, Any]) -> None:
        dialog = components.new_dialog()
        with dialog, ui.card().classes("w-96 gap-3"):
            ui.label("Edit recurring payment").classes("text-h6")
            to = ui.select(others, value=rule["payee_id"], label="Send to").classes("w-full")
            amount = ui.number(f"Amount ({ctx.base_currency})", value=rule["amount_cents"] / 100,
                               step=0.01, format="%.2f", min=0).classes("w-full")
            next_date = ui.input("Next date", value=rule["next_date"]).props("type=date") \
                .classes("w-full")
            with ui.row().classes("items-center gap-4"):
                ui.label("Repeat every")
                every = ui.number(value=rule["every_n"], min=1, step=1, precision=0).classes("w-24")
                unit = ui.select(UNIT_OPTIONS, value=rule["unit"]).classes("w-32")

            def save() -> None:
                try:
                    payment_recurring.update_payment_recurring(
                        user_id, rule["id"], to.value, (next_date.value or "").strip(),
                        _amount_cents(amount), int(every.value or 0), unit.value)
                    payment_recurring.generate_due(user_id)
                except DataError as exc:
                    components.notify_error(exc)
                    return
                dialog.close()
                refresh_all()

            with ui.row().classes("w-full justify-end"):
                ui.button("Cancel", on_click=dialog.close).props("flat")
                ui.button("Save", on_click=save)
        dialog.open()

    def toggle_rule(rule: dict[str, Any]) -> None:
        resuming = not rule["active"]
        try:
            payment_recurring.set_payment_recurring_active(user_id, rule["id"], resuming)
            if resuming:  # retry straight away so a still-broken rule says why
                payment_recurring.generate_due(user_id)
        except DataError as exc:
            components.notify_error(exc)
            return
        refresh_all()

    def delete_rule(rule: dict[str, Any]) -> None:
        def do_delete() -> None:
            payment_recurring.delete_payment_recurring(user_id, rule["id"])
            refresh_all()

        components.confirm_dialog(
            "Delete recurring payment",
            "Delete this rule? Payments it already recorded are kept.", "Delete", do_delete)

    @ui.refreshable
    def recurring_card() -> None:
        rules = payment_recurring.list_payment_recurring(user_id)
        with ui.card().classes("w-full"):
            ui.label("Recurring payments").classes("text-h6")
            if not rules:
                components.info_message(
                    "No recurring payments yet. Turn on 'Make recurring' above.", "event_repeat")
                return
            for rule in rules:
                mine = rule["payer_id"] == user_id
                if rule["active"]:
                    status = f"Next: {rule['next_date']}"
                else:
                    status = "Paused" if rule["last_error"] else "Stopped"
                with ui.row().classes("w-full items-center gap-4"):
                    with ui.column().classes("grow gap-0"):
                        ui.label(f"To {rule['payee_name']}" if mine else f"From {rule['payer_name']}") \
                            .classes("" if rule["active"] else "text-grey-6")
                        if mine and rule["last_error"]:
                            ui.label(f"Paused: {rule['last_error']}").classes("text-caption text-negative")
                    ui.label(_schedule_text(rule)).classes("w-36")
                    ui.label(status).classes("w-36")
                    ui.label(money(rule["amount_cents"])).classes(
                        f"w-28 text-right {'text-negative' if mine else 'text-positive'}")
                    if mine:
                        ui.button(icon="edit", on_click=lambda _, r=rule: rule_dialog(r)) \
                            .props("flat round dense").tooltip("Edit")
                        ui.button(icon="pause" if rule["active"] else "play_arrow",
                                  on_click=lambda _, r=rule: toggle_rule(r)) \
                            .props("flat round dense").tooltip("Stop" if rule["active"] else "Resume")
                        ui.button(icon="delete", on_click=lambda _, r=rule: delete_rule(r)) \
                            .props("flat round dense").tooltip("Delete")
                    else:
                        ui.label("").classes("w-32")  # keeps the columns lined up
            ui.label("Payments are recorded automatically once their date has passed. "
                     "Only the person paying can change a rule.").classes("text-caption text-grey-7")

    # ---- activity ''')

edit(P,
     '    def _settlement_row(item: dict[str, Any]) -> dict[str, Any]:\n'
     '        other = item["to_name"] if item["from_user_id"] == user_id else item["from_name"]\n',
     r'''    def _settlement_row(item: dict[str, Any]) -> dict[str, Any]:
        if item["kind"] == "payment":
            sender = "you" if item["from_user_id"] == user_id else item["from_name"]
            who = "You" if item["from_user_id"] == user_id else item["from_name"]
            whom = "you" if item["to_user_id"] == user_id else item["to_name"]
            return {
                "key": f"p{item['id']}", "date": item["created_at"][:10],
                "description": f"{who} paid {whom} {money(item['amount_cents'])}",
                "total": money(item["amount_cents"]), "participants": f"Sent by {sender}",
                "status": "Payment", "status_class": "text-grey-7",
                "has_details": False, "can_delete": True,
                "_sort": (item["created_at"][:10], item["created_at"], item["id"]),
            }
        other = item["to_name"] if item["from_user_id"] == user_id else item["from_name"]
''')

edit(P,
     '        if row_key.startswith("p"):\n            def do_delete() -> None:',
     '        if row_key.startswith("p"):\n'
     '            what = "payment" if item["kind"] == "payment" else "settlement"\n\n'
     '            def do_delete() -> None:')
edit(P,
     'ui.notify("Settlement deleted. The previous balance is back.", type="positive")',
     'ui.notify(f"{what.capitalize()} deleted. The previous balance is back.", type="positive")')
edit(P,
     '                "Delete settlement",\n'
     '                f"Delete this settlement of {money(item[\'amount_cents\'])}? "',
     '                f"Delete {what}",\n'
     '                f"Delete this {what} of {money(item[\'amount_cents\'])}? "')

edit(P,
     "        balances_card()\n        balance_chart()\n        activity()\n",
     "        balances_card()\n        balance_chart()\n        send_payment_card()\n"
     "        recurring_card()\n        activity()\n"
     "        for message in payment_recurring.paused_notices(user_id):\n"
     '            ui.notify(message, type="warning", close_button=True, timeout=0)\n')


def main() -> int:
    if not (ROOT / "main.py").exists():
        print("Run this from the project root (the folder containing main.py).")
        return 1
    new_texts: dict[Path, str] = {}
    for rel, edits in EDITS.items():
        path = ROOT / rel
        text = path.read_text(encoding="utf-8")
        if "payment_recurring" in text and rel != "db/__init__.py":
            print(f"{rel}: already patched? Skipping everything. Nothing was written.")
            return 1
        for old, new in edits:
            count = text.count(old)
            if count != 1:
                print(f"{rel}: expected 1 match, found {count} for:\n{old[:120]!r}\nNothing was written.")
                return 1
            text = text.replace(old, new)
        new_texts[path] = text
    for path, text in new_texts.items():
        path.write_text(text, encoding="utf-8")
        print("patched", path.relative_to(ROOT))
    print("Done. Run: pytest")
    return 0


if __name__ == "__main__":
    sys.exit(main())
