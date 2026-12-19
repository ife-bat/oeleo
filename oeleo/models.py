import datetime
import logging
import random
from pathlib import Path
from typing import Any, Optional, Protocol, Union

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
    db_name: Union[Path, str] = None

    def initialize_db(self): ...

    def register(
        self, f: Path, key: Optional[str] = None, external_name: Optional[str] = None
    ): ...

    def is_changed(self, **checks: Any) -> bool: ...

    def update_record(self, external_name: Path, code: int = 1, **checks: Any): ...

    def update_stat(self, size: Optional[int], mtime: Optional[float]): ...


class MockDbHandler(DbHandler):
    def __init__(self):
        self.db_name = "mock"
        self.record = None

    def initialize_db(self):
        print("INITIALIZING DB")

    def register(
        self, f: Path, key: Optional[str] = None, external_name: Optional[str] = None
    ):
        print(f"REGISTERING {key or f}")

    def is_changed(self, **checks) -> bool:
        print("CHECKING IF IT HAS CHANGED")
        print(f"checks: {checks}")
        _is_changed = random.choice([True, False])
        print(f"is-changed: {_is_changed}")
        return _is_changed

    def update_record(self, external_name: Path, code: int = 1, **checks: Any):
        print("UPDATE RECORD IN DB")
        print(f"external name: {external_name}")
        print(f"additional checks: {checks}")

    def update_stat(self, size, mtime):
        pass

    @property
    def code(self):
        return 0


class SimpleDbHandler(DbHandler):
    """A simple db bookkeeper using sqlite3 that checks on checksum."""

    def __init__(self, db_name: str) -> None:
        self.db_name = db_name
        self.db_instance = peewee.SqliteDatabase(None)
        self.db_model = bind_filelist_model(self.db_instance)
        self._current_record = None

    @property
    def record(self):
        return self._current_record

    @record.setter
    def record(self, value):
        self._current_record = value

    @record.deleter
    def record(self):
        self._current_record = None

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
        self, f: Path, key: Optional[str] = None, external_name: Optional[str] = None
    ):
        """Get or create the record for a file.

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
        self._current_record = record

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

    def is_changed(self, **checks) -> bool:
        if self.record.code == 0:
            return True
        if self.record.code >= 2:
            return False

        _is_changed = False
        for k in checks:
            try:
                v = getattr(self.record, k)
            except AttributeError as e:
                raise AttributeError("oeleo-model-key mismatch") from e
            if v != checks[k]:
                _is_changed = True
        return _is_changed

    def update_record(
        self,
        external_name: Path,
        code: int = 1,
        size: Optional[int] = None,
        mtime: Optional[float] = None,
        hash_algorithm: Optional[str] = None,
        **checks: Any,
    ):
        checksum = checks.get("checksum", None)
        self.record.checksum = checksum
        self.record.processed_date = datetime.datetime.now()
        self.record.code = code
        self.record.external_name = (
            str(external_name) if external_name is not None else None
        )
        self.record.size = size
        self.record.mtime = mtime
        self.record.hash_algorithm = hash_algorithm
        self.record.save()

    def update_stat(self, size: Optional[int], mtime: Optional[float]):
        """Store size and modification time without changing anything else."""
        if self.record.size == size and self.record.mtime == mtime:
            return
        self.record.size = size
        self.record.mtime = mtime
        self.record.save()

    @property
    def code(self):
        return self.record.code

    @code.setter
    def code(self, code):
        if code not in (0, 1, 2):
            raise ValueError("code is not valid")
        self.record.code = code
        self.record.save()
