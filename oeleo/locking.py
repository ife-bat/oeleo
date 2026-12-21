"""One oeleo run at a time per bookkeeping database.

Two runs on one database at once (for example the Windows scheduled task and
a manual ``oeleo run``) would copy the same files twice, fail on the
database's unique constraint and fork the transfer log's hash chain. A run
therefore holds an operating-system lock on ``<database>.lock``.

The lock belongs to the open file, so the operating system drops it when the
process ends, also after a crash: there is never a stale lock to clean up.
The lock file itself is left in place (deleting it could race with a run
that is just opening it).
"""

from __future__ import annotations

import os
import sys
from pathlib import Path, PurePath
from typing import IO

from oeleo.errors import OeleoBusy

if sys.platform == "win32":
    import msvcrt

    def _lock(f: IO[bytes]) -> None:
        f.seek(0)
        msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)  # OSError if held

    def _unlock(f: IO[bytes]) -> None:
        f.seek(0)
        msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)

else:
    import fcntl

    def _lock(f: IO[bytes]) -> None:
        fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)  # OSError if held

    def _unlock(f: IO[bytes]) -> None:
        fcntl.flock(f.fileno(), fcntl.LOCK_UN)


def lock_path_for(db_name: str | os.PathLike | None) -> Path | None:
    """The lock file for a database, or None when there is no db file.

    None for an in-memory database and for anything that is not a path
    (for example a test double).
    """
    if not isinstance(db_name, (str, PurePath)) or str(db_name) in ("", ":memory:"):
        return None
    return Path(f"{db_name}.lock")


class RunLock:
    """A non-blocking, exclusive lock on a file.

    Examples:
        >>> with RunLock("oeleo.db.lock"):
        ...     worker.run()
    """

    def __init__(self, path: str | os.PathLike) -> None:
        self.path = Path(path)
        self._file: IO[bytes] | None = None

    def acquire(self) -> bool:
        """Take the lock. Returns False at once if someone else holds it."""
        if self._file is not None:
            return True
        f = open(self.path, "a+b")
        try:
            _lock(f)
        except OSError:
            f.close()
            return False
        self._file = f
        return True

    def release(self) -> None:
        if self._file is None:
            return
        try:
            _unlock(self._file)
        finally:
            self._file.close()
            self._file = None

    def __enter__(self) -> RunLock:
        if not self.acquire():
            raise OeleoBusy(
                f"another oeleo run is using this database (lock file {self.path})"
            )
        return self

    def __exit__(self, *exc) -> None:
        self.release()
