"""Transactions page: add, filter, edit and delete transactions.

Amounts are typed in the base currency as positive numbers; the Income/Expense
toggle decides the sign that is stored. The table shows amounts converted to
the current display currency.
"""
from __future__ import annotations

from datetime import date
from typing import Any

from nicegui import ui

from web_app import components, shared_ui
from db import DataError, transactions, categories, recurring, shared_recurring, users, rates

# Quasar templates for the table. They only add the colour and the buttons;
# the buttons send "edit"/"delete" events that are handled in Python below.
AMOUNT_SLOT = (
    '<q-td :props="props" class="text-right">'
    '<span :class="props.row.amount_class">{{ props.value }}</span></q-td>'
)
DESCRIPTION_SLOT = """
<q-td :props="props">
  <q-icon v-if="props.row.shared" name="group" size="xs" class="q-mr-xs">
    <q-tooltip>Shared transaction</q-tooltip>
  </q-icon>
  {{ props.value }}
</q-td>
"""
ACTIONS_SLOT = """
<q-td :props="props" class="text-right">
  <span>
    <q-btn flat round dense icon="edit" :disable="props.row.shared"
           @click="() => $parent.$emit('edit', props.row)" />
    <q-btn flat round dense icon="delete" :disable="props.row.shared"
           @click="() => $parent.$emit('delete', props.row)" />
    <q-tooltip v-if="props.row.shared">Shared: change it on the Shared Transactions page</q-tooltip>
  </span>
</q-td>
"""

TABLE_COLUMNS = [
    {"name": "date", "label": "Date", "field": "date", "align": "left", "sortable": True},
    {"name": "description", "label": "Description", "field": "description", "align": "left"},
    {"name": "category", "label": "Category", "field": "category", "align": "left"},
    {"name": "amount", "label": "Amount", "field": "amount", "align": "right"},
    {"name": "actions", "label": "", "field": "actions", "align": "right"},
]

UNIT_OPTIONS = {"day": "days", "week": "weeks", "month": "months"}


def _schedule_text(rule: dict[str, Any]) -> str:
    n, unit = rule["every_n"], rule["unit"]
    if n == 1:
        return {"day": "Daily", "week": "Weekly", "month": "Monthly"}[unit]
    return f"Every {n} {UNIT_OPTIONS[unit]}"


def _category_label(txn: dict[str, Any]) -> str:
    """'Food > Groceries', or just 'Food > Other' when no subcategory is used."""
    if txn["parent_name"]:
        return f"{txn['parent_name']} > {txn['category_name']}"
    return txn["category_name"]


class TransactionForm:
    """The input fields for one transaction, used for both adding and editing."""

    def __init__(self, user_id: int, currency: str, initial: dict[str, Any] | None = None) -> None:
        self.user_id = user_id
        kind, top_id, sub_id = "expense", None, None
        day, amount, description = date.today().isoformat(), None, ""
        if initial:
            kind = initial["kind"]
            top_id = initial["parent_id"] or initial["category_id"]
            sub_id = initial["category_id"] if initial["parent_id"] else None
            day, description = initial["date"], initial["description"]
            amount = abs(initial["amount_cents"]) / 100

        with ui.row().classes("w-full items-start gap-4"):
            self.date = ui.input("Date", value=day).props("type=date")
            self.kind = ui.toggle(
                {"expense": "Expense", "income": "Income"}, value=kind,
                on_change=self._on_kind_change,
            )
            self.amount = ui.number(f"Amount ({currency})", value=amount, step=0.01, format="%.2f")
            self.category = ui.select(
                self._top_options(kind), value=top_id, label="Category",
                on_change=self._on_category_change,
            ).classes("w-48")
            self.subcategory = ui.select(
                self._sub_options(top_id), value=sub_id, label="Subcategory (default: Other)",
                clearable=True,
            ).classes("w-52")
            self.description = ui.input("Description", value=description).classes("grow")

    def _top_options(self, kind: str) -> dict[int, str]:
        """Top-level categories of the chosen type."""
        return {c["id"]: c["name"] for c in categories.list_top_level(self.user_id, kind)}

    def _sub_options(self, top_id: int | None) -> dict[int, str]:
        """Subcategories of the chosen category."""
        if top_id is None:
            return {}
        return {c["id"]: c["name"] for c in categories.list_subcategories(self.user_id, top_id)}

    def _on_kind_change(self, event: Any) -> None:
        self.category.set_options(self._top_options(event.value), value=None)
        self.subcategory.set_options({}, value=None)

    def _on_category_change(self, event: Any) -> None:
        self.subcategory.set_options(self._sub_options(event.value), value=None)

    def read(self) -> tuple[str, int, int, str]:
        """Validate the fields; return (date, signed cents, category id, description).

        Raises ``db.DataError`` with a friendly message if something is wrong.
        """
        day = (self.date.value or "").strip()
        try:
            date.fromisoformat(day)
        except ValueError as exc:
            raise DataError("Please pick a valid date.") from exc
        if self.amount.value is None:
            raise DataError("Please enter an amount.")
        cents = rates.amount_to_cents(self.amount.value)
        if cents <= 0:
            raise DataError("The amount must be greater than zero.")
        if self.category.value is None:
            raise DataError("Please choose a category.")
        category_id = self.subcategory.value or self.category.value
        signed = cents if self.kind.value == "income" else -cents
        return day, signed, category_id, (self.description.value or "").strip()

    def clear(self) -> None:
        """Reset amount and description, keeping date and category for quick repeat entry."""
        self.amount.value = None
        self.description.value = ""


@ui.page("/transactions")
async def transactions_page() -> None:
    """Render the transactions page."""
    ctx = await components.build_layout("Transactions")
    if ctx is None:
        return
    user_id = ctx.user["id"]
    shown: dict[int, dict[str, Any]] = {}  # transactions currently in the table, by id

    def notify_paused(messages: list[str]) -> None:
        for message in messages:
            ui.notify(message, type="warning", close_button=True, timeout=0)

    try:
        recurring.generate_pending(user_id)
    except DataError as exc:
        components.notify_error(exc)
    notify_paused(shared_recurring.paused_notices(user_id))

    @ui.refreshable
    def transaction_table() -> None:
        txns = transactions.list_transactions(
            user_id,
            date_from=date_from.value or None,
            date_to=date_to.value or None,
            category_id=category_filter.value,
            search=search.value,
        )
        shown.clear()
        shown.update({t["id"]: t for t in txns})

        if not txns:
            if transactions.transaction_count(user_id) == 0:
                components.info_message("No transactions yet. Add your first one above.", "receipt_long")
            else:
                components.info_message("No transactions match the filters.", "filter_alt_off")
            return

        net = sum(t["amount_cents"] for t in txns)
        ui.label(f"{len(txns)} transaction(s), net {ctx.display.money(net)}").classes("text-grey-7")
        rows = [
            {
                "id": t["id"],
                "date": t["date"],
                "description": t["description"],
                "category": _category_label(t),
                "amount": ctx.display.money(t["amount_cents"]),
                "amount_class": components.amount_class(t["amount_cents"]),
                "shared": t["shared_id"] is not None,
            }
            for t in txns
        ]
        table = ui.table(columns=TABLE_COLUMNS, rows=rows, row_key="id", pagination=15)
        table.props("flat bordered").classes("w-full")
        table.add_slot("body-cell-amount", AMOUNT_SLOT)
        table.add_slot("body-cell-description", DESCRIPTION_SLOT)
        table.add_slot("body-cell-actions", ACTIONS_SLOT)
        table.on("edit", lambda e: edit_transaction(e.args["id"]))
        table.on("delete", lambda e: delete_transaction(e.args["id"]))

    def add_transaction() -> None:
        try:
            tx_date, cents, category_id, description = form.read()
            transactions.add_transaction(user_id, tx_date, cents, category_id, description)
        except DataError as exc:
            components.notify_error(exc)
            return
        ui.notify("Transaction added.", type="positive")
        form.clear()
        transaction_table.refresh()

    def edit_transaction(transaction_id: int) -> None:
        txn = shown.get(transaction_id)
        if txn is None:
            return
        if txn["shared_id"] is not None:
            ui.notify("Shared transactions are managed on the Shared Transactions page.", type="warning")
            return
        dialog = components.new_dialog()
        with dialog, ui.card().classes("w-full max-w-5xl"):
            ui.label("Edit transaction").classes("text-h6")
            edit_form = TransactionForm(user_id, ctx.base_currency, txn)

            def save() -> None:
                try:
                    tx_date, cents, category_id, description = edit_form.read()
                    transactions.update_transaction(user_id, transaction_id, tx_date, cents, category_id, description)
                except DataError as exc:
                    components.notify_error(exc)
                    return
                dialog.close()
                ui.notify("Transaction updated.", type="positive")
                transaction_table.refresh()

            with ui.row().classes("w-full justify-end"):
                ui.button("Cancel", on_click=dialog.close).props("flat")
                ui.button("Save", on_click=save)
        dialog.open()

    def delete_transaction(transaction_id: int) -> None:
        txn = shown.get(transaction_id)
        if txn is None:
            return
        if txn["shared_id"] is not None:
            ui.notify("Shared transactions are managed on the Shared Transactions page.", type="warning")
            return
        
        def delete() -> None:
            transactions.delete_transaction(user_id, transaction_id)
            ui.notify("Transaction deleted.", type="positive")
            transaction_table.refresh()

        text = f"Delete the {ctx.display.money(txn['amount_cents'])} transaction on {txn['date']}?"
        components.confirm_dialog("Delete transaction", text, "Delete", delete)

    def clear_filters() -> None:
        date_from.value = None
        date_to.value = None
        category_filter.value = None
        search.value = ""

    # Shared transactions
    def update_add_button() -> None:
        """The button says what it will do, from the share and recurring switches."""
        if repeat.value and share.value:
            text, icon = "Set up recurring split…", "call_split"
        elif repeat.value:
            text, icon = "Create recurring transaction", "event_repeat"
        elif share.value:
            text, icon = "Set up split…", "call_split"
        else:
            text, icon = "Add transaction", "add"
        add_button.set_text(text)
        add_button.props(f"icon={icon}")

    def on_share_toggle(event: Any) -> None:
        """While sharing, only expenses make sense, and the button opens the split dialog."""
        if event.value:
            form.kind.value = "expense"
            form.kind.disable()
        else:
            form.kind.enable()
        update_add_button()

    def on_repeat_toggle(event: Any) -> None:
        """Recurring mode: the date becomes the first date and the repeat fields show."""
        form.date.props('label="First date"' if event.value else 'label="Date"')
        update_add_button()

    def rule_created() -> None:
        """After a rule is saved: clear the form, switch the toggles off and refresh the lists."""
        form.clear()
        repeat.value = False
        share.value = False
        recurring_list.refresh()
        pending_list.refresh()
        transaction_table.refresh()

    def create_rule(day: str, cents: int, category_id: int, description: str, n: int) -> None:
        """The add card's button in recurring mode: a plain rule, or a shared one via the split dialog."""
        unit_value = repeat_unit.value
        if not share.value:
            if save_plain_rule(None, day, cents, category_id, description, n, unit_value):
                rule_created()
            return

        def persist(participants: list[dict[str, int]]) -> None:
            """Runs from the split dialog; a DataError keeps that dialog open."""
            save_shared_rule(None, day, abs(cents), category_id, description, n, unit_value, participants)
            rule_created()
            notify_paused(shared_recurring.paused_notices(user_id))

        shared_ui.open_split_rule_dialog(
            ctx, {"date": day, "description": description, "total": abs(cents) / 100}, None, persist)

    def add_or_share() -> None:
        if not share.value and not repeat.value:
            add_transaction()
            return
        try:
            tx_date, cents, category_id, description = form.read()
            n = int(repeat_every.value or 0)
        except DataError as exc:
            components.notify_error(exc)
            return
        if repeat.value:
            create_rule(tx_date, cents, category_id, description, n)
            return
        shared_ui.open_split_dialog(
            ctx,
            {"date": tx_date, "description": description, "total": abs(cents) / 100,
             "category_id": category_id},
            on_saved=shared_saved,
        )

    def shared_saved() -> None:
        form.clear()
        share.value = False  # back to a normal add; on_share_toggle restores the form
        transaction_table.refresh()

    def on_shared_change() -> None:
        """After accepting or rejecting a share: refresh the card and the table."""
        shared_pending_list.refresh()
        transaction_table.refresh()

    @ui.refreshable
    def shared_pending_list() -> None:
        shared_ui.pending_shared_card(ctx, on_shared_change)

    # Recurring input gubbins
    pending_inputs: dict[int, Any] = {}  # amount box per pending item, by id

    def _pending_cents(item: dict[str, Any]) -> int:
        """Signed cents from the item's amount box (typed positive, sign follows the type)."""
        field = pending_inputs.get(item["id"])
        if field is None or field.value is None:
            raise DataError("Please enter an amount.")
        cents = rates.amount_to_cents(field.value)
        if cents <= 0:
            raise DataError("The amount must be greater than zero.")
        return cents if item["kind"] == "income" else -cents

    @ui.refreshable
    def pending_list() -> None:
        pending_inputs.clear()
        items = recurring.list_pending(user_id)
        if not items:
            return
        with ui.card().classes("w-full"):
            with ui.row().classes("w-full items-center justify-between"):
                ui.label(f"Recurring transactions awaiting review ({len(items)})") \
                    .classes("text-subtitle1 text-bold")
                ui.button("Accept all", icon="done_all", on_click=accept_all).props("flat")
            ui.label(
                f"Change an amount before accepting if it came in different "
                f"(entered in {ctx.base_currency}, your base currency)."
            ).classes("text-caption text-grey-7")
            for p in items:
                with ui.row().classes("w-full items-center gap-4"):
                    ui.label(p["due_date"]).classes("w-24")
                    ui.label(p["description"] or "(no description)").classes("grow")
                    ui.label(_category_label(p)).classes("w-56")
                    pending_inputs[p["id"]] = ui.number(
                        value=abs(p["amount_cents"]) / 100, step=0.01, format="%.2f",
                        label=f"{p['kind'].title()} ({ctx.base_currency})",
                    ).classes("w-36")
                    ui.button(icon="check", on_click=lambda _, item=p: review(item, True)) \
                        .props("flat round dense color=positive").tooltip("Accept")
                    ui.button(icon="close", on_click=lambda _, item=p: review(item, False)) \
                        .props("flat round dense color=negative").tooltip("Reject")

    def review(item: dict[str, Any], accept: bool) -> None:
        try:
            if accept:
                recurring.accept_pending(user_id, item["id"], _pending_cents(item))
            else:
                recurring.reject_pending(user_id, item["id"])
        except DataError as exc:
            components.notify_error(exc)
            return
        pending_list.refresh()
        if accept:
            transaction_table.refresh()

    def accept_all() -> None:
        try:
            for item in recurring.list_pending(user_id):
                recurring.accept_pending(user_id, item["id"], _pending_cents(item))
        except DataError as exc:
            components.notify_error(exc)  # stops at the first problem; earlier ones are accepted
        pending_list.refresh()
        transaction_table.refresh()

    @ui.refreshable
    def recurring_list() -> None:
        rules = [*recurring.list_recurring(user_id), *shared_recurring.list_shared_recurring(user_id)]
        if not rules:
            components.info_message("No recurring transactions yet.", "event_repeat")
            return
        rules.sort(key=lambda r: (not r["active"], (r["description"] or "").casefold()))
        for r in rules:
            with ui.row().classes("w-full items-center gap-4"):
                with ui.column().classes("grow gap-0"):
                    with ui.row().classes("items-center gap-1"):
                        if r.get("shared"):
                            ui.icon("group", size="xs").tooltip("Shared with other users")
                        ui.label(r["description"] or _category_label(r)).classes(
                            "" if r["active"] else "text-grey-6")
                    if r.get("last_error"):
                        ui.label(f"Paused: {r['last_error']}").classes("text-caption text-negative")
                ui.label(_schedule_text(r)).classes("w-36")
                ui.label(f"Next: {r['next_date']}" if r["active"]
                         else ("Paused" if r.get("last_error") else "Stopped")).classes("w-36")
                ui.label(ctx.display.money(r["amount_cents"])).classes(
                    f"w-28 text-right {components.amount_class(r['amount_cents'])}")
                ui.button(icon="edit", on_click=lambda _, rule=r: recurring_dialog(rule)) \
                    .props("flat round dense").tooltip("Edit")
                ui.button(icon="pause" if r["active"] else "play_arrow",
                          on_click=lambda _, rule=r: toggle_rule(rule)) \
                    .props("flat round dense").tooltip("Stop" if r["active"] else "Resume")
                ui.button(icon="delete", on_click=lambda _, rule=r: delete_rule(rule)) \
                    .props("flat round dense").tooltip("Delete")
    def save_plain_rule(rule: dict[str, Any] | None, day: str, cents: int, category_id: int,
                        description: str, n: int, unit_value: str) -> bool:
        """Create (rule is None) or update a plain recurring rule; False if it was refused."""
        try:
            if rule:
                recurring.update_recurring(user_id, rule["id"], day, cents, category_id,
                                           description, n, unit_value)
            else:
                recurring.add_recurring(user_id, day, cents, category_id, description, n, unit_value)
            recurring.generate_pending(user_id)
        except DataError as exc:
            components.notify_error(exc)
            return False
        return True

    def save_shared_rule(rule: dict[str, Any] | None, day: str, total: int, category_id: int,
                         description: str, n: int, unit_value: str,
                         participants: list[dict[str, int]]) -> None:
        """Create or update a shared rule. A DataError from saving propagates (the split dialog
        shows it and stays open); one from generating the first splits is only reported."""
        if rule:
            shared_recurring.update_shared_recurring(
                user_id, rule["id"], day, total, category_id, description, n, unit_value, participants)
        else:
            shared_recurring.add_shared_recurring(
                user_id, day, total, category_id, description, n, unit_value, participants)
        try:
            shared_recurring.generate_due(user_id)
        except DataError as exc:
            components.notify_error(exc)  # the rule is saved; only generating failed

    def toggle_rule(rule: dict[str, Any]) -> None:
        resuming = not rule["active"]
        try:
            if rule.get("shared"):
                shared_recurring.set_shared_recurring_active(user_id, rule["id"], resuming)
                if resuming:  # retry straight away so a still-broken rule says why
                    shared_recurring.generate_due(user_id)
                    notify_paused(shared_recurring.paused_notices(user_id))
            else:
                recurring.set_recurring_active(user_id, rule["id"], resuming)
        except DataError as exc:
            components.notify_error(exc)
            return
        recurring_list.refresh()
        transaction_table.refresh()

    def delete_rule(rule: dict[str, Any]) -> None:
        def delete() -> None:
            if rule.get("shared"):
                shared_recurring.delete_shared_recurring(user_id, rule["id"])
            else:
                recurring.delete_recurring(user_id, rule["id"])
            recurring_list.refresh()
            pending_list.refresh()

        text = ("Delete this shared rule? Shared transactions it already created are kept."
                if rule.get("shared") else
                "Delete this rule and its pending items? Transactions you already accepted are kept.")
        components.confirm_dialog("Delete recurring transaction", text, "Delete", delete)

    def recurring_dialog(rule: dict[str, Any] | None = None) -> None:
        is_shared = bool(rule and rule.get("shared"))
        dialog = components.new_dialog()
        with dialog, ui.card().classes("w-full max-w-5xl"):
            ui.label("Edit recurring transaction" if rule else "New recurring transaction") \
                .classes("text-h6")
            rform = TransactionForm(user_id, ctx.base_currency, rule)
            rform.date.props('label="' + ("Next date" if rule else "First date") + '"')
            with ui.row().classes("items-center gap-4"):
                ui.label("Repeat every")
                every = ui.number(value=rule["every_n"] if rule else 1, min=1, step=1,
                                  precision=0).classes("w-24")
                unit = ui.select(UNIT_OPTIONS, value=rule["unit"] if rule else "month").classes("w-32")

            def on_rule_share(event: Any) -> None:
                """Only expenses can be shared."""
                if event.value:
                    rform.kind.value = "expense"
                    rform.kind.disable()
                else:
                    rform.kind.enable()

            share_rule = ui.switch("Share with other users", value=is_shared, on_change=on_rule_share)
            if is_shared:
                rform.kind.disable()
            if rule:
                share_rule.set_enabled(False)
                share_rule.tooltip("To change whether a rule is shared, delete it and create a new one.")
            elif len(users.list_users()) < 2:
                share_rule.set_enabled(False)
                share_rule.tooltip("Add another user first (header, person icon).")
            ui.label("It appears in the pending list at the top once a date has passed. "
                     "Shared rules create the split automatically instead.") \
                .classes("text-caption text-grey-7")

            def finish() -> None:
                dialog.close()
                recurring_list.refresh()
                pending_list.refresh()
                transaction_table.refresh()

            def persist_plain(day: str, cents: int, category_id: int, description: str, n: int) -> None:
                if save_plain_rule(rule, day, cents, category_id, description, n, unit.value):
                    finish()

            def persist_shared(day: str, total: int, category_id: int, description: str, n: int,
                               participants: list[dict[str, int]]) -> None:
                """Runs from the split dialog; a DataError keeps that dialog open."""
                save_shared_rule(rule, day, total, category_id, description, n, unit.value, participants)
                finish()
                notify_paused(shared_recurring.paused_notices(user_id))

            def save() -> None:
                try:
                    day, cents, category_id, description = rform.read()
                    n = int(every.value or 0)
                except DataError as exc:
                    components.notify_error(exc)
                    return
                if not share_rule.value:
                    persist_plain(day, cents, category_id, description, n)
                    return
                shared_ui.open_split_rule_dialog(
                    ctx,
                    {"date": day, "description": description, "total": abs(cents) / 100},
                    rule["participants"] if is_shared else None,
                    lambda participants: persist_shared(
                        day, abs(cents), category_id, description, n, participants),
                )

            with ui.row().classes("w-full justify-end"):
                ui.button("Cancel", on_click=dialog.close).props("flat")
                ui.button("Save", on_click=save)
        dialog.open()

    with components.content():
        ui.label("Transactions").classes("text-h5")
        shared_pending_list()
        pending_list()

        with ui.card().classes("w-full"):
            ui.label("Add a transaction").classes("text-subtitle1 text-bold")
            form = TransactionForm(user_id, ctx.base_currency)
            form.description.on("keydown.enter", add_or_share)
            if ctx.display.code != ctx.base_currency:
                ui.label(
                    f"Amounts are entered in {ctx.base_currency}, your base currency. "
                    f"The table below shows {ctx.display.code}."
                ).classes("text-caption text-grey-7")
            share = ui.switch("Share with other users", on_change=on_share_toggle)
            if len(users.list_users()) < 2:
                share.set_enabled(False)
                share.tooltip("Add another user first (header, person icon).")
            repeat = ui.switch("Make recurring", on_change=on_repeat_toggle)
            with ui.row().classes("items-center gap-4").bind_visibility_from(repeat, "value"):
                ui.label("Repeat every")
                repeat_every = ui.number(value=1, min=1, step=1, precision=0).classes("w-24")
                repeat_unit = ui.select(UNIT_OPTIONS, value="month").classes("w-32")
            ui.label("Each occurrence appears in the review list once its date has passed.") \
                .classes("text-caption text-grey-7").bind_visibility_from(repeat, "value")
            add_button = ui.button("Add transaction", icon="add", on_click=add_or_share)

        with ui.expansion("Recurring transactions", icon="event_repeat", value=True).classes("w-full") \
                .props("header-class=text-subtitle1"):
            with ui.card().classes("w-full"):
                ui.label("Create a rule with 'Make recurring' in the form above.") \
                    .classes("text-caption text-grey-7")
                recurring_list()

        with ui.card().classes("w-full"):
            ui.label("Filters").classes("text-subtitle1 text-bold")
            with ui.row().classes("w-full items-center gap-4"):
                date_from = ui.input("From", on_change=lambda: transaction_table.refresh())
                date_from.props("type=date clearable")
                date_to = ui.input("To", on_change=lambda: transaction_table.refresh())
                date_to.props("type=date clearable")
                category_filter = ui.select(
                    categories.category_options(user_id), label="Category", clearable=True, with_input=True,
                    on_change=lambda: transaction_table.refresh(),
                ).classes("w-56")
                search = ui.input("Search description", on_change=lambda: transaction_table.refresh())
                search.props("clearable debounce=300").classes("grow")
                ui.button("Clear", icon="filter_alt_off", on_click=clear_filters).props("flat")

        transaction_table()
