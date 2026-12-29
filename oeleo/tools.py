"""Use copy programs that already exist on the machine (rsync, robocopy).

oeleo always works without them. When one is found, and the setting allows it,
the connectors hand the actual byte transfer to it:

* ``rsync`` (SSH destinations): sends only the changed parts of a file that
  already exists on the server (delta transfer), writes to a hidden temporary
  file and renames it when complete. Needs ``rsync`` and ``ssh`` locally,
  ``rsync`` on the server, and key-based login.
* ``robocopy`` (Windows, local or mounted destinations): Windows' own robust
  copier with built-in retries for network shares.

The setting is ``copy_tool`` (or ``OELEO_COPY_TOOL``):

``auto`` (default)
    rsync for SSH on Linux/macOS when available; robocopy for local copies on
    Windows when available; otherwise the built-in Python copy.
``builtin``
    Always use the built-in Python copy (SFTP for SSH, ``shutil`` locally).
``rsync`` / ``robocopy``
    Prefer that tool; fall back to the built-in copy (with a warning) if it is
    missing.
"""

import logging
import os
import shlex
import shutil
import subprocess
import sys
from collections.abc import Sequence
from pathlib import Path, PureWindowsPath

from oeleo.errors import OeleoSettingsError

log = logging.getLogger("oeleo")

COPY_TOOLS = ("auto", "builtin", "rsync", "robocopy")

# Hidden names used for in-progress copies. Listings ignore them.
TEMP_SUFFIX = ".oeleo-part"
ROBOCOPY_TEMP_DIR = ".oeleo-tmp"
RSYNC_PARTIAL_DIR = ".oeleo-partial"

TOOL_TIMEOUT_SECONDS = 6 * 3600
RSYNC_IO_TIMEOUT_SECONDS = 300


def resolve_copy_tool(value: str | None = None) -> str:
    """Return the copy-tool setting: argument, then OELEO_COPY_TOOL, then 'auto'."""
    value = (value or os.environ.get("OELEO_COPY_TOOL") or "auto").lower()
    if value not in COPY_TOOLS:
        raise OeleoSettingsError(
            f"unsupported copy tool {value!r} (OELEO_COPY_TOOL); expected one of {COPY_TOOLS}"
        )
    return value


def find_tool(name: str) -> str | None:
    """Return the full path of an executable on PATH, or None."""
    return shutil.which(name)


def is_temporary_name(path) -> bool:
    """True for oeleo's own in-progress files and folders."""
    parts = str(path).replace("\\", "/").split("/")
    return (
        parts[-1].endswith(TEMP_SUFFIX)
        or ROBOCOPY_TEMP_DIR in parts
        or RSYNC_PARTIAL_DIR in parts
    )


def temporary_name(name: str) -> str:
    """Hidden name used while a file is being written (``.name.oeleo-part``)."""
    return f".{name}{TEMP_SUFFIX}"


def _run(
    cmd: Sequence[str], timeout: float = TOOL_TIMEOUT_SECONDS
) -> subprocess.CompletedProcess:
    log.debug(f"running: {shlex.join(cmd)}")
    return subprocess.run(
        list(cmd),
        capture_output=True,
        text=True,
        timeout=timeout,
    )


# ----------------------------- robocopy ---------------------------------


def robocopy_available() -> bool:
    return sys.platform == "win32" and find_tool("robocopy") is not None


def robocopy_copy(path: Path, to: Path, extra_args: Sequence[str] = ()) -> bool:
    """Copy one file with robocopy into a hidden folder, then rename into place.

    robocopy always copies a file under its own name into a folder, so the copy
    lands in ``<to.parent>/.oeleo-tmp/`` first and is then moved over ``to``
    with ``os.replace`` (atomic on the same volume).
    """
    path = Path(path)
    to = Path(to)
    tmp_dir = to.parent / ROBOCOPY_TEMP_DIR
    tmp_file = tmp_dir / path.name
    try:
        tmp_dir.mkdir(parents=True, exist_ok=True)
        if tmp_file.exists():
            tmp_file.unlink()
        cmd = [
            "robocopy",
            str(path.parent),
            str(tmp_dir),
            path.name,
            "/R:2",
            "/W:5",
            "/IS",
            "/IT",
            "/NP",
            "/NJH",
            "/NJS",
            "/NDL",
            "/NFL",
            *extra_args,
        ]
        result = _run(cmd)
        # robocopy exit codes below 8 mean success (bit flags for copied/extra/etc.).
        if result.returncode >= 8 or not tmp_file.exists():
            log.debug(
                f"robocopy failed ({result.returncode}): {result.stdout} {result.stderr}"
            )
            return False
        os.replace(tmp_file, to)
        return True
    except (OSError, subprocess.SubprocessError) as e:
        log.debug(f"robocopy copy of {path} failed: {e}")
        return False
    finally:
        try:
            tmp_dir.rmdir()  # only removes it if empty
        except OSError:
            pass


# ------------------------------- rsync ----------------------------------


def rsync_local_available() -> bool:
    return find_tool("rsync") is not None and find_tool("ssh") is not None


def split_host_port(host: str):
    """Split 'host:port' (as used by OELEO_EXTERNAL_HOST) into (host, port or None)."""
    if host.count(":") == 1:
        name, port = host.rsplit(":", 1)
        if port.isdigit():
            return name, port
    return host, None


def rsync_source_path(path: Path) -> str:
    """Path form rsync understands for a local file.

    On Windows, rsync builds (cwRsync, Cygwin) expect ``/cygdrive/c/...``.
    Override the prefix with ``OELEO_RSYNC_DRIVE_PREFIX`` (for example ``/``
    for MSYS2 builds that use ``/c/...``).
    """
    if sys.platform != "win32":
        return str(path)
    win = PureWindowsPath(path)
    if not win.drive or not win.drive.endswith(":"):
        return win.as_posix()
    prefix = os.environ.get("OELEO_RSYNC_DRIVE_PREFIX", "/cygdrive").rstrip("/")
    drive = win.drive[0].lower()
    rest = "/".join(win.parts[1:])
    return f"{prefix}/{drive}/{rest}"


def build_ssh_command(
    host: str, key_filename: str | None = None, extra_ssh_args: Sequence[str] = ()
) -> list[str]:
    """ssh command used by rsync.

    The server's host key must already be in OpenSSH's ``known_hosts``
    (``StrictHostKeyChecking=yes``), so rsync never trusts an unknown key.
    Add it once with ``ssh-keyscan -p <port> <host> >> ~/.ssh/known_hosts``
    after checking its fingerprint, or log in once with ``ssh``.
    """
    _, port = split_host_port(host)
    cmd = ["ssh", "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=yes"]
    if port:
        cmd += ["-p", port]
    if key_filename:
        cmd += ["-i", str(key_filename)]
    return cmd + list(extra_ssh_args)


def ssh_login_works(
    username: str, host: str, key_filename=None, extra_ssh_args=()
) -> bool:
    """True if non-interactive ssh (known host key, key login) succeeds."""
    hostname, _ = split_host_port(host)
    cmd = build_ssh_command(host, key_filename, extra_ssh_args)
    cmd += [f"{username}@{hostname}", "true"]
    try:
        result = _run(cmd, timeout=60)
    except (OSError, subprocess.SubprocessError) as e:
        log.debug(f"ssh probe failed to start: {e}")
        return False
    if result.returncode != 0:
        log.debug(f"ssh probe failed ({result.returncode}): {result.stderr.strip()}")
        return False
    return True


def build_rsync_command(
    path: Path,
    remote_path: str,
    username: str,
    host: str,
    key_filename: str | None = None,
    extra_ssh_args: Sequence[str] = (),
    extra_rsync_args: Sequence[str] = (),
) -> list[str]:
    """Build the rsync command for copying one file to ``user@host:remote_path``."""
    hostname, port = split_host_port(host)
    ssh_cmd = build_ssh_command(host, key_filename, extra_ssh_args)
    return [
        "rsync",
        "--protect-args",  # remote path is not split by the remote shell
        "--times",
        f"--partial-dir={RSYNC_PARTIAL_DIR}",
        f"--timeout={RSYNC_IO_TIMEOUT_SECONDS}",
        "-e",
        shlex.join(ssh_cmd),
        *extra_rsync_args,
        rsync_source_path(path),
        f"{username}@{hostname}:{remote_path}",
    ]


def rsync_copy(cmd: Sequence[str]) -> bool:
    try:
        result = _run(cmd)
    except (OSError, subprocess.SubprocessError) as e:
        log.debug(f"rsync failed to start: {e}")
        return False
    if result.returncode != 0:
        log.debug(f"rsync failed ({result.returncode}): {result.stderr.strip()}")
        return False
    return True


def env_args(name: str) -> list[str]:
    """Split extra command-line arguments from an environment variable."""
    raw = os.environ.get(name, "")
    return shlex.split(raw) if raw else []
