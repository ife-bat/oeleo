"""Bookkeeping for dry runs: read the real database, but never write to it."""

import logging
import os
import sqlite3
from contextlib import closing
from pathlib import Path, PurePath
from urllib.parse import quote

from oeleo.models import DbHandler, SimpleDbHandler

log = logging.getLogger("oeleo")

IN_MEMORY = ":memory:"


def _read_only_uri(path: Path) -> str:
    """SQLite URI that opens a database without creating or changing it.

    Not `Path.as_uri`: it puts the server of a Windows share (`//server/share`)
    where SQLite only accepts an empty name or `localhost`.
    """
    posix = path.resolve().as_posix()
    if not posix.startswith("/"):  # Windows drive: C:/data -> /C:/data
        posix = f"/{posix}"
    return f"file://{quote(posix, safe='/:')}?mode=ro"


class DryRunDbHandler(SimpleDbHandler):
    """Works on a copy in memory of the real database.

    The worker can then decide which files are new or changed in the same way as
    in a real run, while the database file is only read. Everything written here
    (also the migration of an old database) is gone when the program ends.
    """

    def __init__(self, source: str | os.PathLike | None) -> None:
        super().__init__(IN_MEMORY)
        self.source = Path(source) if source is not None else None

    @classmethod
    def from_handler(cls, handler: DbHandler) -> "DryRunDbHandler":
        """Make a dry-run version of the handler a real run would use.

        A custom handler may not keep its records in an oeleo database, so there
        is nothing to compare with: all files are then reported as new.
        """
        db_name = handler.db_name
        if not isinstance(handler, SimpleDbHandler):
            log.warning("Dry run: cannot read the bookkeeper; all files count as new")
            return cls(None)
        if not isinstance(db_name, (str, PurePath)) or str(db_name) == IN_MEMORY:
            return cls(None)
        return cls(db_name)

    def initialize_db(self):
        self.close()  # start from an empty copy, also when called again
        self.db_instance.init(self.db_name)
        self.db_instance.connect()
        if self.source is not None and self.source.exists():
            uri = _read_only_uri(self.source)
            with closing(sqlite3.connect(uri, uri=True)) as source:
                source.backup(self.db_instance.connection())
        # Not super().initialize_db(): it reconnects, which would empty the copy.
        self.db_instance.create_tables([self.db_model])
        self._migrate()
