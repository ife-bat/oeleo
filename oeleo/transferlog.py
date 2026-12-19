"""Append-only, hash-chained record of every completed transfer.

Each line in the log is one JSON object. Every entry stores the SHA-256 of the
line before it in ``prev_hash`` (the first entry stores 64 zeros), so editing,
removing or reordering a line breaks the chain from that point onward and
:func:`verify_transfer_log` reports where.

This makes changes *detectable*, not impossible: someone with write access can
rewrite the whole file. For stronger guarantees, copy the log to a location
the instrument PC cannot change (for example, transfer it with oeleo itself)
or anchor the latest hash somewhere else from time to time.

Enable it with ``transfer_log=<path>`` on a worker factory or ``OELEO_TRANSFER_LOG``.
"""

import datetime
import getpass
import hashlib
import json
import logging
import os
import socket
from pathlib import Path
from typing import List, Tuple, Union

log = logging.getLogger("oeleo")

GENESIS_HASH = "0" * 64


def _line_hash(line: str) -> str:
    return hashlib.sha256(line.encode("utf-8")).hexdigest()


def _safe_user() -> str:
    try:
        return getpass.getuser()
    except Exception:  # getuser can fail in service accounts without env vars
        return "unknown"


class TransferLog:
    """Append transfer records to a JSON-lines file with a SHA-256 hash chain."""

    def __init__(self, path: Union[str, Path]):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._prev_hash = self._last_hash()
        self._host = socket.gethostname()
        self._user = _safe_user()

    def _last_hash(self) -> str:
        if not self.path.exists():
            return GENESIS_HASH
        last = None
        with open(self.path, "r", encoding="utf-8") as f:
            for line in f:
                line = line.rstrip("\n")
                if line:
                    last = line
        return _line_hash(last) if last else GENESIS_HASH

    def append(self, **fields) -> dict:
        """Write one entry and return it (including ``prev_hash``)."""
        entry = {
            "time": datetime.datetime.now(datetime.timezone.utc).isoformat(),
            "host": self._host,
            "user": self._user,
            **{
                k: (v if isinstance(v, (str, int, float, bool, type(None))) else str(v))
                for k, v in fields.items()
            },
            "prev_hash": self._prev_hash,
        }
        line = json.dumps(entry, sort_keys=True, ensure_ascii=False)
        with open(self.path, "a", encoding="utf-8") as f:
            f.write(line + "\n")
            f.flush()
            os.fsync(f.fileno())
        self._prev_hash = _line_hash(line)
        return entry


def verify_transfer_log(path: Union[str, Path]) -> Tuple[bool, List[str]]:
    """Check the hash chain of a transfer log.

    Returns ``(ok, problems)`` where ``problems`` names each line number whose
    ``prev_hash`` does not match the line before it, or that is not valid JSON.
    """
    problems = []
    prev = GENESIS_HASH
    with open(path, "r", encoding="utf-8") as f:
        for number, line in enumerate(f, start=1):
            line = line.rstrip("\n")
            if not line:
                continue
            try:
                entry = json.loads(line)
            except json.JSONDecodeError:
                problems.append(f"line {number}: not valid JSON")
                prev = _line_hash(line)
                continue
            if entry.get("prev_hash") != prev:
                problems.append(
                    f"line {number}: chain broken (previous line changed or removed)"
                )
            prev = _line_hash(line)
    return (not problems), problems
