"""Read-only status helpers and settings handling for the oeleo GUI.

Nothing here imports NiceGUI, so it can be tested and reused on its own.
The GUI never runs transfers in its own process: it reads the bookkeeping
database, the transfer log and the log file, edits the config file, and
starts `oeleo run` as a separate process when asked.
"""

import json
import os
import sqlite3
import subprocess
import sys
from collections import deque
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from oeleo import config as oeleo_config

CODE_LABELS = {
    0: "waiting to be copied",
    1: "copied (re-copied if changed)",
    2: "never copy",
}

TARGETS = ("local", "ssh", "sharepoint")


# --- settings -------------------------------------------------------------


@dataclass(frozen=True)
class Field:
    """One setting shown in the settings form."""

    key: str  # key in the [oeleo] or [app] table
    label: str
    kind: str = "text"  # text, bool, number, choice
    section: str = "oeleo"
    targets: tuple[str, ...] = TARGETS  # targets for which the field is shown
    help: str = ""
    choices: tuple[str, ...] = ()

    @property
    def env_name(self) -> str:
        return oeleo_config.SECTIONS[self.section] + self.key.upper()


FIELDS: list[Field] = [
    Field("target", "Destination type", "choice", choices=TARGETS),
    Field("base_dir_from", "Source folder (on this PC)"),
    Field("filter_extension", "File extension", help="Include the dot, e.g. .res"),
    Field("db_name", "Bookkeeping database file", help="Use a full path"),
    Field("log_dir", "Log folder"),
    Field("base_dir_to", "Destination folder", targets=("local", "ssh")),
    Field(
        "share_username",
        "Share user name (optional)",
        targets=("local",),
        help="Only for a network share that needs a login; password in secrets.env",
    ),
    Field("external_host", "SSH host", targets=("ssh",), help="host or host:port"),
    Field("username", "SSH user name", targets=("ssh",)),
    Field("key_filename", "SSH key file", targets=("ssh",)),
    Field("sharepoint_url", "SharePoint URL", targets=("sharepoint",)),
    Field("sharepoint_sitename", "SharePoint site", targets=("sharepoint",)),
    Field("sharepoint_doc_library", "Document library", targets=("sharepoint",)),
    Field("sharepoint_tenant_id", "Tenant id", targets=("sharepoint",)),
    Field("sharepoint_client_id", "Client id", targets=("sharepoint",)),
    Field("verify", "Verify each copy", "bool"),
    Field("min_file_age", "Minimum file age (seconds)", "number"),
    Field("transfer_log", "Transfer log file (optional)"),
    Field("hours_sleep", "Hours between runs", "number", section="app"),
]


def config_path(path: str | Path | None = None) -> Path:
    """The config file the GUI edits: the one oeleo finds, else the user file."""
    return oeleo_config.find_config(path) or oeleo_config.user_config_path()


def load_settings(path: Path) -> oeleo_config.Config:
    if not Path(path).is_file():
        return {}
    return oeleo_config.read_config(path)


def save_settings(path: Path, values: dict[str, object]) -> Path:
    """Merge form values (keyed by env name) into the config file and write it.

    Settings that are not in the form, such as secrets added by hand, are kept.
    Empty text values remove the setting.
    """
    current = load_settings(path)
    for field in FIELDS:
        if field.env_name not in values:
            continue
        value = values[field.env_name]
        table = current.setdefault(field.section, {})
        if value is None or value == "":
            table.pop(field.key, None)
        else:
            table[field.key] = value
    current = {section: table for section, table in current.items() if table}
    return oeleo_config.write_config(current, path)


def effective_value(settings: oeleo_config.Config, env_name: str) -> str | None:
    """Value in effect for a setting: environment first, then the config file."""
    if env_name in os.environ:
        return os.environ[env_name]
    return oeleo_config.config_to_env(settings).get(env_name)


# --- status ---------------------------------------------------------------


def db_summary(db_path: str | Path | None, recent: int = 20) -> dict:
    """Counts per status code and the most recently processed files."""
    summary: dict[str, Any] = {"exists": False, "counts": {}, "total": 0, "recent": []}
    if not db_path or not Path(db_path).is_file():
        return summary
    uri = Path(db_path).resolve().as_uri() + "?mode=ro"
    with sqlite3.connect(uri, uri=True) as con:
        con.row_factory = sqlite3.Row
        try:
            counts = con.execute(
                "SELECT code, COUNT(*) AS n FROM filelist GROUP BY code"
            ).fetchall()
            rows = con.execute(
                "SELECT local_name, external_name, code, processed_date "
                "FROM filelist ORDER BY processed_date DESC LIMIT ?",
                (recent,),
            ).fetchall()
        except sqlite3.OperationalError:  # empty file or not an oeleo database
            return summary
    summary["exists"] = True
    summary["counts"] = {row["code"]: row["n"] for row in counts}
    summary["total"] = sum(summary["counts"].values())
    summary["recent"] = [dict(row) for row in rows]
    return summary


def tail_lines(path: str | Path | None, n: int = 50) -> list[str]:
    """Last ``n`` lines of a text file (empty list if it does not exist)."""
    if not path or not Path(path).is_file():
        return []
    with open(path, encoding="utf-8", errors="replace") as f:
        return [line.rstrip("\n") for line in deque(f, maxlen=n)]


def transfer_log_tail(path: str | Path | None, n: int = 20) -> list[dict]:
    """Last ``n`` entries of the JSON-lines transfer log, newest first."""
    entries = []
    for line in tail_lines(path, n):
        try:
            entries.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return list(reversed(entries))


def log_file(settings: oeleo_config.Config) -> Path | None:
    log_dir = effective_value(settings, "OELEO_LOG_DIR")
    return Path(log_dir) / "oeleo.log" if log_dir else None


# --- run now --------------------------------------------------------------


def start_task(task_name: str, timeout: float = 60) -> tuple[int, str]:
    """Start a Windows scheduled task now (the installer's `oeleo\\Run`).

    Used for "Run now" on installed PCs: the transfer then runs as the task's
    account with the protected settings, not with the rights of whoever has
    the status page open. The installer lets users start (not change) it.
    """
    result = subprocess.run(
        ["schtasks", "/Run", "/TN", task_name],
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )
    return result.returncode, (result.stdout + result.stderr).strip()


def run_once(cfg_path: Path, timeout: float = 3600) -> tuple[int, str]:
    """Run one transfer pass as a separate `oeleo run` process.

    Returns the exit code and the combined output.
    """
    cmd = [sys.executable, "-m", "oeleo.cli"]
    if Path(cfg_path).is_file():
        cmd += ["--config", str(cfg_path)]
    cmd += ["run"]
    result = subprocess.run(
        cmd, capture_output=True, text=True, timeout=timeout, check=False
    )
    return result.returncode, (result.stdout + result.stderr).strip()


# --- Windows elevation ------------------------------------------------------


def is_elevated() -> bool:
    """True when running with administrator rights on Windows."""
    if sys.platform != "win32":
        return False
    import ctypes

    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except OSError:
        return False


def can_edit_as_admin() -> bool:
    return sys.platform == "win32"


def edit_as_admin(path: Path) -> None:
    """Open the settings file in Notepad with a UAC prompt (Windows only).

    The elevated Notepad cannot be driven by other programs of the same user,
    unlike a web page served by an elevated process.
    """
    import ctypes

    ctypes.windll.shell32.ShellExecuteW(  # type: ignore[attr-defined]
        None, "runas", "notepad.exe", str(path), None, 1
    )
