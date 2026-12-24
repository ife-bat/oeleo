import datetime
import logging
import random
from pathlib import Path, PurePath
from typing import Any, Protocol

import peewee
from playhouse.migrate import SqliteMigrator, migrate

DEFAULT_DB_NAME = "oeleo-file-list.db"

CODES = [
    (0, "should-be-copied"),
    (1, "should-be-copied-if-changed"),
    (2, "should-not-be-copied"),
]

TABLE_NAME = "filelist"

# Kept for backwards compatibility only. Each SimpleDbHandler now owns its own
# database connection, so several workers with different databases can run in
# the same process (L10).
database_proxy = peewee.DatabaseProxy()
log = logging.getLogger("oeleo")


class FileList(peewee.Model):
    """One row per source file.

    ``local_name`` is the file's path relative to the source folder, in POSIX
    form (``sub/dir/data.csv``). Before v0.8 it was only the base name.
    """

    processed_date = peewee.DateTimeField(default=datetime.datetime.now)
    local_name = peewee.CharField(unique=True)
    external_name = peewee.CharField(null=True)
    checksum = peewee.CharField(null=True)
    code = peewee.SmallIntegerField(choices=CODES, default=0)
    # Added in v0.8 (migrated automatically on old databases):
    hash_algorithm = peewee.CharField(null=True)  # None means md5 (pre-v0.8 rows)
    size = peewee.BigIntegerField(null=True)
    mtime = peewee.DoubleField(null=True)

    class Meta:
        database = database_proxy
        table_name = TABLE_NAME


# Columns added after the first release, with the field used to create them.
_MIGRATED_COLUMNS = {
    "hash_algorithm": peewee.CharField(null=True),
    "size": peewee.BigIntegerField(null=True),
    "mtime": peewee.DoubleField(null=True),
}


def bind_filelist_model(database: peewee.Database):
    """Return a FileList model class bound to its own database."""

    class BoundFileList(FileList):
        class Meta:
            table_name = TABLE_NAME

    BoundFileList._meta.set_database(database)
    return BoundFileList


class DbHandler(Protocol):
    """What a worker needs from its bookkeeper.

    A handler keeps no per-file state: ``register`` returns the file's record,
    and the caller passes it to the other methods.
    """

    db_name: Path | str | None = None

    def initialize_db(self): ...

    def register(
        self, f: Path, key: str | None = None, external_name: str | None = None
    ) -> FileList: ...

    def is_changed(self, record: FileList, **checks: Any) -> bool: ...

    def update_record(
        self, record: FileList, external_name: Path | str, code: int = 1, **checks: Any
    ): ...

    def update_stat(self, record: FileList, size: int | None, mtime: float | None): ...

    def has_copies_in(self, directory: PurePath) -> bool: ...


class MockDbHandler(DbHandler):
    def __init__(self):
        self.db_name = "mock"

    def initialize_db(self):
        log.debug("mock initialize_db")

    def register(
        self, f: Path, key: str | None = None, external_name: str | None = None
    ) -> FileList:
        log.debug(f"mock register {key or f}")
        return FileList(local_name=key or Path(f).name, code=0)  # never saved

    def is_changed(self, record: FileList, **checks: Any) -> bool:
        _is_changed = random.choice([True, False])
        log.debug(f"mock is_changed({checks}) -> {_is_changed}")
        return _is_changed

    def update_record(
        self, record: FileList, external_name: Path | str, code: int = 1, **checks: Any
    ):
        log.debug(f"mock update_record({external_name}, {checks})")

    def update_stat(self, record: FileList, size: int | None, mtime: float | None):
        pass

    def has_copies_in(self, directory: PurePath) -> bool:
        return False


class SimpleDbHandler(DbHandler):
    """A simple db bookkeeper using sqlite3 that checks on checksum."""

    def __init__(self, db_name: str) -> None:
        self.db_name = db_name
        self.db_instance = peewee.SqliteDatabase(None)
        self.db_model = bind_filelist_model(self.db_instance)

    def initialize_db(self):
        self.db_instance.init(str(self.db_name))
        self.db_instance.connect(reuse_if_open=True)
        self.db_instance.create_tables([self.db_model])
        self._migrate()

    def _migrate(self):
        """Add columns introduced after the database was created."""
        existing = {c.name for c in self.db_instance.get_columns(TABLE_NAME)}
        missing = [name for name in _MIGRATED_COLUMNS if name not in existing]
        if not missing:
            return
        log.info(f"Migrating {self.db_name}: adding columns {missing}")
        migrator = SqliteMigrator(self.db_instance)
        with self.db_instance.atomic():
            migrate(
                *[
                    migrator.add_column(TABLE_NAME, name, _MIGRATED_COLUMNS[name])
                    for name in missing
                ]
            )

    def close(self):
        if not self.db_instance.is_closed():
            self.db_instance.close()

    def register(
        self, f: Path, key: str | None = None, external_name: str | None = None
    ) -> FileList:
        """Get or create the record for a file, and return it.

        Args:
            f: the local file.
            key: the database key, normally the path relative to the source
                folder in POSIX form. Defaults to the base name.
            external_name: where the file goes. Used to adopt rows written by
                oeleo < 0.8, which were keyed by base name only (BUG-02): a
                legacy row is taken over only if it points to the same
                destination, so a row is never shared by two files.
        """
        key = key or Path(f).name
        record = self.db_model.get_or_none(self.db_model.local_name == key)
        if record is None:
            record = self._adopt_legacy_record(Path(f).name, key, external_name)
        if record is None:
            record = self.db_model.create(local_name=key, code=0)
        return record

    def _adopt_legacy_record(self, basename, key, external_name):
        if key == basename or external_name is None:
            return None
        legacy = self.db_model.get_or_none(self.db_model.local_name == basename)
        if legacy is None or legacy.external_name != str(external_name):
            return None
        log.debug(f"Adopting legacy record {basename!r} as {key!r}")
        legacy.local_name = key
        legacy.save()
        return legacy

    def is_changed(self, record: FileList, **checks: Any) -> bool:
        if record.code == 0:
            return True
        if record.code >= 2:
            return False

        _is_changed = False
        for k in checks:
            try:
                v = getattr(record, k)
            except AttributeError as e:
                raise AttributeError("oeleo-model-key mismatch") from e
            if v != checks[k]:
                _is_changed = True
        return _is_changed

    def update_record(
        self,
        record: FileList,
        external_name: Path | str,
        code: int = 1,
        size: int | None = None,
        mtime: float | None = None,
        hash_algorithm: str | None = None,
        **checks: Any,
    ):
        checksum = checks.get("checksum", None)
        record.checksum = checksum
        record.processed_date = datetime.datetime.now()
        record.code = code
        record.external_name = str(external_name) if external_name is not None else None
        record.size = size
        record.mtime = mtime
        record.hash_algorithm = hash_algorithm
        record.save()

    def update_stat(self, record: FileList, size: int | None, mtime: float | None):
        """Store size and modification time without changing anything else."""
        if record.size == size and record.mtime == mtime:
            return
        record.size = size
        record.mtime = mtime
        record.save()

    def has_copies_in(self, directory: PurePath) -> bool:
        """True if a file has been copied to this folder or a folder below it."""
        model = self.db_model
        copied = model.select(model.external_name).where(
            model.code == 1, model.external_name.is_null(False)
        )
        path_class = type(directory)  # the server's path style, not ours
        return any(
            path_class(row.external_name).is_relative_to(directory) for row in copied
        )

    def set_code(self, record: FileList, code: int):
        """Set the copy code of a record (see ``CODES``), e.g. 2 to freeze it."""
        if code not in (0, 1, 2):
            raise ValueError("code is not valid")
        record.code = code
        record.save()
