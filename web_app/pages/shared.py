"""Shared Transactions page: balances with other users, settling up, and the activity list.

* Balances card: one line per user you have shared with ("B owes you", "You owe B" or
  "All settled with B"), with a "Mark as settled" button and a confirmation dialog.
* Activity table (newest first): shared transactions and settlement entries. Shared rows
  open a details dialog and can be deleted where the rules allow (db/shared_transactions.list_shared says which);
  settlement entries can be deleted by either party.

Accepting or rejecting a share that is waiting for you happens on the Transactions page.
All money is shown in the current display currency; settling records the base-currency
amount that was on screen, and fails with "balance changed" if it has moved since.
"""
from __future__ import annotations

from datetime import date
from typing import Any

import plotly.graph_objects as go
from nicegui import app, ui

from web_app import components
from db import DataError, payment_recurring, shared_transactions, rates, users

TABLE_COLUMNS = [
    {"name": "date", "label": "Date", "field": "date", "align": "left"},
    {"name": "description", "label": "Description", "field": "description", "align": "left"},
    {"name": "total", "label": "Total", "field": "total", "align": "right"},
    {"name": "participants", "label": "Paid / owes", "field": "participants", "align": "left"},
    {"name": "status", "label": "Your status", "field": "status", "align": "left"},
    {"name": "actions", "label": "", "field": "actions", "align": "right"},
]

OWED_COLOR = "#2e9e6b"   # they owe you
OWING_COLOR = "#d1493f"  # you owe them
SETTLED_COLOR = "#f2a93b"

PARTICIPANTS_SLOT = (
    '<q-td :props="props" style="white-space: pre-line">{{ props.value }}</q-td>'
)
STATUS_SLOT = (
    '<q-td :props="props"><span :class="props.row.status_class">{{ props.value }}</span></q-td>'
)
ACTIONS_SLOT = """
<q-td :props="props" class="text-right">
  <q-btn v-if="props.row.has_details" flat round dense icon="info"
         @click="() => $parent.$emit('details', props.row)">
    <q-tooltip>Details</q-tooltip>
  </q-btn>
  <q-btn v-if="props.row.can_delete" flat round dense icon="delete"
         @click="() => $parent.$emit('delete', props.row)">
    <q-tooltip>Delete</q-tooltip>
  </q-btn>
</q-td>
"""


UNIT_OPTIONS = {"day": "days", "week": "weeks", "month": "months"}


def _schedule_text(rule: dict[str, Any]) -> str:
    n, unit = rule["every_n"], rule["unit"]
    if n == 1:
        return {"day": "Daily", "week": "Weekly", "month": "Monthly"}[unit]
    return f"Every {n} {UNIT_OPTIONS[unit]}"


@ui.page("/shared")
async def shared_page() -> None:
    """Render the Shared Transactions page."""
    ctx = await components.build_layout("Shared Balances")
    if ctx is None:
        return
    user_id = ctx.user["id"]
    money = ctx.display.money
    items: dict[str, dict[str, Any]] = {}  # rows currently in the table, by key

    def refresh_all() -> None:
        balances_card.refresh()
        balance_chart.refresh()
        recurring_card.refresh()
        activity.refresh()

    # ---- balances ----------------------------------------------------------------
    def settle_dialog(balance: dict[str, Any]) -> None:
        cents, name = balance["cents"], balance["name"]
        amount = money(abs(cents))
        sentence = f"{name} owes you {amount}" if cents > 0 else f"You owe {name} {amount}"
        dialog = components.new_dialog()
        with dialog, ui.card().classes("w-96 gap-3"):
            ui.label("Mark as settled").classes("text-h6")
            ui.label(
                f"{sentence}. Mark it as settled? This records a settlement of {amount} "
                f"between you and {name}. Either of you can delete it later, which brings "
                "the old balance back."
            )
            if ctx.display.code != ctx.base_currency:
                ui.label(f"Recorded as {rates.format_money(abs(cents), ctx.base_currency)}.") \
                    .classes("text-caption text-grey-7")

            def confirm() -> None:
                try:
                    shared_transactions.settle_balance(user_id, balance["user_id"], cents)
                except DataError as exc:
                    components.notify_error(exc)  # e.g. "balance changed": show the new amount
                    dialog.close()
                    refresh_all()
                    return
                dialog.close()
                ui.notify(f"Settled with {name}.", type="positive")
                refresh_all()

            with ui.row().classes("w-full justify-end"):
                ui.button("Cancel", on_click=dialog.close).props("flat")
                ui.button("Mark as settled", on_click=confirm)
        dialog.open()

    @ui.refreshable
    def balances_card() -> None:
        balances = shared_transactions.shared_balances(user_id)
        with ui.card().classes("w-full"):
            ui.label("Balances").classes("text-h6")
            if not balances:
                components.info_message(
                    "Nothing shared yet. Turn on 'Share with other users' when adding a transaction.",
                    "group")
                return
            for balance in balances:
                cents, name = balance["cents"], balance["name"]
                with ui.row().classes("w-full items-center gap-4"):
                    if cents > 0:
                        ui.label(f"{name} owes you {money(cents)}").classes("grow text-positive")
                    elif cents < 0:
                        ui.label(f"You owe {name} {money(-cents)}").classes("grow text-negative")
                    else:
                        ui.label(f"All settled with {name}").classes("grow text-grey-7")
                    if cents != 0:
                        ui.button("Mark as settled", icon="done_all",
                                  on_click=lambda _, b=balance: settle_dialog(b)).props("flat")
            ui.label("Balances include shares that are still waiting to be accepted.") \
                .classes("text-caption text-grey-7")

    @ui.refreshable
    def balance_chart() -> None:
        balances = shared_transactions.shared_balances(user_id)
        if not balances:
            return
        names = [b["name"] for b in balances]
        values = [ctx.display.major(b["cents"]) for b in balances]
        colours = [OWED_COLOR if b["cents"] > 0 else OWING_COLOR if b["cents"] < 0 else SETTLED_COLOR
                   for b in balances]
        fig = go.Figure(go.Bar(
            x=values, y=names, orientation="h", marker_color=colours,
            text=[money(b["cents"]) if b["cents"] < 0 else money(b["cents"], show_plus=True)
                  for b in balances],
            textposition="outside", cliponaxis=False,
            hovertemplate="%{y}: %{x:+,.2f}<extra></extra>",
        ))
        dark = bool(app.storage.user.get("dark_mode", True))
        fig.add_vline(x=0, line_width=1, line_color="#757575")
        # Symmetric range so zero is always in the middle (padded so the labels fit).
        limit = max((abs(v) for v in values), default=0) * 1.35 or 1.0
        fig.update_layout(
            template="plotly_dark" if dark else "plotly_white",
            paper_bgcolor="rgba(0,0,0,0)", plot_bgcolor="rgba(0,0,0,0)",
            height=max(180, 55 * len(balances) + 90),
            margin={"l": 20, "r": 20, "t": 10, "b": 40},
            xaxis_title=f"Balance ({ctx.display.code})",
            yaxis={"autorange": "reversed"},  # same order as the Balances card
            xaxis={"title": f"Balance ({ctx.display.code})",
                   "range": [-limit, limit],
                   "zeroline": False},
            showlegend=False,
        )
        with ui.card().classes("w-full"):
            ui.label("Balance chart").classes("text-h6")
            ui.label("Green (+) means they owe you, red (−) means you owe them.") \
                .classes("text-caption text-grey-7")
            ui.plotly(fig).classes("w-full")

    # ---- payments ----------------------------------------------------------------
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
                description = ui.input("Description (optional)").props("maxlength=200").classes("w-64")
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
                            int(every.value or 0), unit.value, description.value or "")
                        payment_recurring.generate_due(user_id)  # a first date in the past is due now
                        message = "Recurring payment created."
                    else:
                        shared_transactions.send_payment(user_id, to.value, cents, description.value or "")
                        message = (f"Sent {rates.format_money(cents, ctx.base_currency)} "
                                   f"to {others[to.value]}.")
                except DataError as exc:
                    components.notify_error(exc)
                    return
                amount.value = None
                description.value = ""
                repeat.value = False  # back to a one-off payment; hides the repeat fields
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
            description = ui.input("Description (optional)", value=rule["description"]) \
                .props("maxlength=200").classes("w-full")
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
                        _amount_cents(amount), int(every.value or 0), unit.value, description.value or "")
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
                        if rule["description"]:
                            ui.label(rule["description"]).classes("text-caption text-grey-7")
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

    # ---- activity ----------------------------------------------------------------
    def _people_text(item: dict[str, Any]) -> str:
        lines = []
        for p in item["participants"]:
            who = "You" if p["user_id"] == user_id else p["name"]
            lines.append(f"{who}: paid {money(p['paid_cents'])}, owes {money(p['owed_cents'])}")
        return "\n".join(lines)

    def _status(item: dict[str, Any]) -> tuple[str, str]:
        if item["my_status"] == "rejected":
            who = "you" if item["rejected_by"] == user_id else item["rejected_by_name"]
            return f"Rejected by {who}", "text-negative"
        if item["my_status"] == "pending":
            return "Pending", "text-orange-8"
        return "Accepted", "text-positive"

    def _shared_row(item: dict[str, Any]) -> dict[str, Any]:
        status, status_class = _status(item)
        return {
            "key": f"s{item['id']}", "date": item["date"],
            "description": item["description"] or "(no description)",
            "total": money(item["total_cents"]), "participants": _people_text(item),
            "status": status, "status_class": status_class,
            "has_details": True, "can_delete": item["can_delete"],
            "_sort": (item["date"], item["created_at"], item["id"]),
        }

    def _settlement_row(item: dict[str, Any]) -> dict[str, Any]:
        if item["kind"] == "payment":
            sender = "you" if item["from_user_id"] == user_id else item["from_name"]
            who = "You" if item["from_user_id"] == user_id else item["from_name"]
            whom = "you" if item["to_user_id"] == user_id else item["to_name"]
            return {
                "key": f"p{item['id']}", "date": item["created_at"][:10],
                "description": f"{who} paid {whom} {money(item['amount_cents'])}"
                               + (f": {item['description']}" if item["description"] else ""),
                "total": money(item["amount_cents"]), "participants": f"Sent by {sender}",
                "status": "Payment", "status_class": "text-grey-7",
                "has_details": False, "can_delete": True,
                "_sort": (item["created_at"][:10], item["created_at"], item["id"]),
            }
        other = item["to_name"] if item["from_user_id"] == user_id else item["from_name"]
        by = "you" if item["settled_by"] == user_id else item["settled_by_name"]
        return {
            "key": f"p{item['id']}", "date": item["created_at"][:10],
            "description": f"You and {other} settled {money(item['amount_cents'])}",
            "total": money(item["amount_cents"]), "participants": f"Marked as settled by {by}",
            "status": "Settled", "status_class": "text-grey-7",
            "has_details": False, "can_delete": True,
            "_sort": (item["created_at"][:10], item["created_at"], item["id"]),
        }

    def show_details(item: dict[str, Any]) -> None:
        status_word = {"pending": "Pending", "accepted": "Accepted"}
        rows = [{
            "who": "You" if p["user_id"] == user_id else p["name"],
            "paid": money(p["paid_cents"]), "owes": money(p["owed_cents"]),
            "status": "Cancelled" if item["status"] == "rejected" else status_word[p["status"]],
        } for p in item["participants"]]
        dialog = components.new_dialog()
        with dialog, ui.card().classes("w-full max-w-2xl gap-2"):
            ui.label(item["description"] or "(no description)").classes("text-h6")
            ui.label(f"{item['date']} · total {money(item['total_cents'])} · "
                     f"created by {'you' if item['creator_id'] == user_id else item['creator_name']}") \
                .classes("text-caption text-grey-7")
            if item["status"] == "rejected":
                who = "you" if item["rejected_by"] == user_id else item["rejected_by_name"]
                ui.label(f"Rejected by {who}. The split was cancelled and every personal copy "
                         "was removed. It doesn't count in balances.").classes("text-negative")
            elif item["my_status"] == "pending":
                with ui.row().classes("items-center gap-1"):
                    ui.label("Waiting for you.")
                    ui.link("Accept or reject it on the Transactions page", "/transactions")
            ui.table(
                columns=[
                    {"name": "who", "label": "Person", "field": "who", "align": "left"},
                    {"name": "paid", "label": "Paid", "field": "paid", "align": "right"},
                    {"name": "owes", "label": "Owes", "field": "owes", "align": "right"},
                    {"name": "status", "label": "Status", "field": "status", "align": "left"},
                ],
                rows=rows, row_key="who",
            ).props("flat bordered dense hide-bottom").classes("w-full")
            with ui.row().classes("w-full justify-end"):
                ui.button("Close", on_click=dialog.close).props("flat")
        dialog.open()

    def delete_item(row_key: str) -> None:
        item = items.get(row_key)
        if item is None:
            return
        if row_key.startswith("p"):
            what = "payment" if item["kind"] == "payment" else "settlement"

            def do_delete() -> None:
                shared_transactions.delete_settlement(user_id, item["id"])
                ui.notify(f"{what.capitalize()} deleted. The previous balance is back.", type="positive")
                refresh_all()

            components.confirm_dialog(
                f"Delete {what}",
                f"Delete this {what} of {money(item['amount_cents'])}? "
                "The balance between you goes back to what it was before.",
                "Delete", do_delete)
            return

        def do_delete_shared() -> None:
            shared_transactions.delete_shared(user_id, item["id"])
            ui.notify("Deleted.", type="positive")
            refresh_all()

        if item["status"] == "rejected":
            text = "Remove this rejected record? It disappears for everyone in the split."
        else:
            text = ("Delete this shared transaction for everyone? Every personal copy is removed, "
                    "no record is kept, and the balances change.")
        components.confirm_dialog("Delete shared transaction", text, "Delete", do_delete_shared)

    @ui.refreshable
    def activity() -> None:
        shared = shared_transactions.list_shared(user_id)
        settlements = shared_transactions.list_settlements(user_id)
        items.clear()
        items.update({f"s{s['id']}": s for s in shared})
        items.update({f"p{p['id']}": p for p in settlements})
        ui.label("Activity").classes("text-h6")
        if not items:
            components.info_message("No shared transactions or settlements yet.", "receipt_long")
            return
        if any(s["my_status"] == "pending" for s in shared):
            with ui.row().classes("items-center gap-1 text-grey-7"):
                ui.label("Items marked Pending are waiting for you on the")
                ui.link("Transactions page", "/transactions")
        rows = [_shared_row(s) for s in shared] + [_settlement_row(p) for p in settlements]
        rows.sort(key=lambda r: r["_sort"], reverse=True)
        for row in rows:
            row.pop("_sort")
        table = ui.table(columns=TABLE_COLUMNS, rows=rows, row_key="key", pagination=15)
        table.props("flat bordered").classes("w-full")
        table.add_slot("body-cell-participants", PARTICIPANTS_SLOT)
        table.add_slot("body-cell-status", STATUS_SLOT)
        table.add_slot("body-cell-actions", ACTIONS_SLOT)
        table.on("details", lambda e: show_details(items[e.args["key"]]))
        table.on("delete", lambda e: delete_item(e.args["key"]))

    with components.content():
        ui.label("Shared Transactions").classes("text-h5")
        balances_card()
        balance_chart()
        send_payment_card()
        recurring_card()
        activity()
        for message in payment_recurring.paused_notices(user_id):
            ui.notify(message, type="warning", close_button=True, timeout=0)
