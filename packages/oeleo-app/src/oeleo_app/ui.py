"""NiceGUI page: transfer status, settings, and a "Run now" button."""

import hmac
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import Any

from nicegui import run, ui

from oeleo_app import status

REFRESH_SECONDS = 10


def build_root(
    cfg_path: Path, token: str | None = None, run_task: str | None = None
) -> Callable[[], None]:
    """Return the root page function for ``ui.run`` (one call per browser tab).

    With ``run_task``, "Run now" starts that Windows scheduled task instead of
    running `oeleo run` itself (see status.start_task).

    With a ``token``, the page only opens for URLs that carry ``?token=<token>``.
    The page has no login, and other users of the same PC can reach
    127.0.0.1, so the token keeps them from changing settings or starting runs.
    """

    def root() -> None:
        ui.page_title("oeleo")
        if token is not None:
            given = ui.context.client.request.query_params.get("token", "")
            if not hmac.compare_digest(given, token):
                ui.label(
                    "Open the oeleo status page from the Start menu or with the "
                    "oeleo-app command."
                ).mark("token-required")
                return
        with ui.header().classes("items-center"):
            ui.label("oeleo").classes("text-h6")
            ui.label(f"config: {cfg_path}").classes("text-caption")
        with ui.tabs() as tabs:
            status_tab = ui.tab("Status")
            settings_tab = ui.tab("Settings")
        with ui.tab_panels(tabs, value=status_tab).classes("w-full"):
            with ui.tab_panel(status_tab):
                _status_panel(cfg_path, run_task)
            with ui.tab_panel(settings_tab):
                _settings_panel(cfg_path)

    return root


def _status_panel(cfg_path: Path, run_task: str | None = None) -> None:
    @ui.refreshable
    def content() -> None:
        settings = status.load_settings(cfg_path)
        db_path = status.effective_value(settings, "OELEO_DB_NAME")
        summary = status.db_summary(db_path)

        ui.label(f"Updated {datetime.now():%H:%M:%S}").classes("text-caption")
        if not summary["exists"]:
            ui.label(
                f"No bookkeeping database yet ({db_path or 'OELEO_DB_NAME not set'}). "
                "It is created on the first run."
            ).mark("no-db")
        else:
            with ui.row():
                for code, label in status.CODE_LABELS.items():
                    with ui.card():
                        ui.label(str(summary["counts"].get(code, 0))).classes("text-h5")
                        ui.label(label)
            ui.table(
                title="Recently processed files",
                columns=[
                    {
                        "name": "local_name",
                        "label": "File",
                        "field": "local_name",
                        "align": "left",
                    },
                    {"name": "code", "label": "Status", "field": "code"},
                    {
                        "name": "processed_date",
                        "label": "Processed",
                        "field": "processed_date",
                    },
                ],
                rows=[
                    {**row, "code": status.CODE_LABELS.get(row["code"], row["code"])}
                    for row in summary["recent"]
                ],
                row_key="local_name",
            ).classes("w-full").mark("recent-table")

        transfers = status.transfer_log_tail(
            status.effective_value(settings, "OELEO_TRANSFER_LOG")
        )
        if transfers:
            ui.table(
                title="Transfer log (newest first)",
                columns=[
                    {"name": "time", "label": "Time", "field": "time", "align": "left"},
                    {
                        "name": "source",
                        "label": "Source",
                        "field": "source",
                        "align": "left",
                    },
                    {
                        "name": "destination",
                        "label": "Destination",
                        "field": "destination",
                        "align": "left",
                    },
                ],
                rows=transfers,
                row_key="time",
            ).classes("w-full")

        lines = status.tail_lines(status.log_file(settings), 30)
        if lines:
            ui.label("Log file (last 30 lines)").classes("text-subtitle2")
            ui.code("\n".join(lines), language="text").classes("w-full")

    async def run_now() -> None:
        button.disable()
        try:
            if run_task:
                code, output = await run.io_bound(status.start_task, run_task)
            else:
                ui.notify("Running one transfer pass...")
                code, output = await run.io_bound(status.run_once, cfg_path)
        finally:
            button.enable()
        if code == 0 and run_task:
            ui.notify(
                "Started the scheduled transfer. The status updates when it is done.",
                type="positive",
            )
        elif code == 0:
            ui.notify("Run finished", type="positive")
        else:
            ui.notify(
                f"Run failed (exit code {code}): {output[-300:]}",
                type="negative",
                multi_line=True,
            )
        content.refresh()

    with ui.row():
        button = ui.button("Run now", on_click=run_now).mark("run-now")
        ui.button("Refresh", on_click=content.refresh)
    content()
    ui.timer(REFRESH_SECONDS, content.refresh)


def _settings_panel(cfg_path: Path) -> None:
    settings = status.load_settings(cfg_path)
    current = {}
    for section, table in settings.items():
        for key, value in table.items():
            current[f"{section}.{key}"] = value

    inputs = {}
    target_select = None
    for field in status.FIELDS:
        value = current.get(f"{field.section}.{field.key}")
        element: Any
        if field.kind == "choice":
            element = ui.select(
                list(field.choices), label=field.label, value=value or field.choices[0]
            )
            target_select = element
        elif field.kind == "bool":
            element = ui.switch(
                field.label, value=True if value is None else bool(value)
            )
        elif field.kind == "number":
            element = ui.number(
                field.label, value=None if value is None else float(str(value))
            )
        else:
            element = ui.input(field.label, value="" if value is None else str(value))
        if field.help:
            element.props(f'hint="{field.help}"')
        element.classes("w-96").mark(field.env_name)
        inputs[field] = element

    def update_visibility() -> None:
        target = target_select.value if target_select else "local"
        for field, element in inputs.items():
            element.set_visibility(target in field.targets)

    if target_select:
        target_select.on_value_change(lambda _: update_visibility())
    update_visibility()

    def save() -> None:
        values = {}
        for field, element in inputs.items():
            value = element.value
            if (
                field.kind == "number"
                and value is not None
                and float(value).is_integer()
            ):
                value = int(value)
            values[field.env_name] = value
        try:
            path = status.save_settings(cfg_path, values)
        except PermissionError:
            hint = (
                " Use 'Edit as administrator'."
                if status.can_edit_as_admin()
                else " Ask an administrator to edit it."
            )
            ui.notify(
                f"No permission to change {cfg_path}: these settings are used by "
                "the scheduled task and only administrators may change them." + hint,
                type="negative",
                multi_line=True,
            )
            return
        ui.notify(f"Saved to {path}", type="positive")

    ui.label(
        "Passwords and client secrets are not edited here: keep them in the "
        "environment or a protected .env file."
    ).classes("text-caption")
    with ui.row():
        ui.button("Save", on_click=save).mark("save")
        if status.can_edit_as_admin():
            ui.button(
                "Edit as administrator",
                on_click=lambda: status.edit_as_admin(cfg_path),
            ).props("outline").mark("edit-as-admin")
