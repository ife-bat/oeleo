import contextlib
import logging
import os
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from pathlib import Path, PurePath
from typing import Any, Protocol, TypeVar

from oeleo.checkers import ChecksumChecker
from oeleo.connectors import (
    Connector,
    LocalConnector,
    OeleoConnectionError,
    OeleoMissingFolder,
    OeleoShutdown,
    OeleoTransferError,
    SharePointConnector,
    SSHConnector,
)
from oeleo.console import console
from oeleo.dryrun import DryRunDbHandler
from oeleo.filters import relative_posix
from oeleo.locking import RunLock, lock_path_for
from oeleo.models import DbHandler, FileList, SimpleDbHandler
from oeleo.reporters import Reporter, ReporterBase
from oeleo.transferlog import TransferLog
from oeleo.utils import calculate_checksum, require_settings, resolve_setting, to_bool

T = TypeVar("T")

log = logging.getLogger("oeleo")


def resolve_reconnect(reconnect: bool | None = None) -> bool:
    """Resolve per-file reconnect: explicit kwarg, else OELEO_RECONNECT, else False."""
    if reconnect is not None:
        return reconnect
    return resolve_setting(None, "OELEO_RECONNECT", False, to_bool)


class WorkerBase(Protocol):
    checker: Any
    bookkeeper: DbHandler
    local_connector: Connector
    external_connector: Connector
    reporter: ReporterBase

    def connect_to_db(self): ...

    def add_local(self, local_files: Iterable[Path]) -> list[Path]: ...

    def filter_local(self, **kwargs): ...

    def filter_external(self, **kwargs): ...

    def check(self, update_db=False, force=False, **kwargs): ...

    def run(self): ...

    def close(self): ...

    def die_if_necessary(self): ...


class MockWorker(WorkerBase):
    def connect_to_db(self):
        console.log("Connecting to database")

    def add_local(self, **kwargs):
        console.log("Adding local files directly for transfer")

    def filter_local(self, **kwargs):
        console.log("Filtering local directory")

    def filter_external(self, **kwargs):
        console.log("Filtering external directory")

    def check(self, update_db=False, force=False, **kwargs):
        console.log("Performing a comparison between local and external directory")
        console.log(f" - update-db:  {update_db}")
        console.log(f" - kwargs:  {kwargs}")

    def run(self):
        console.log("Running...")

    def close(self):
        console.log("Closing all connections")

    def die_if_necessary(self):
        console.log("Dying if necessary")


@dataclass
class Worker(WorkerBase):
    """The worker class is responsible for orchestrating the transfers.

    A typical transfer has three steps:

    1. Ask the bookkeeper to connect to its database (`connect_to_db`).
    2. Collect (and filter) the files in the local directory that are
       candidates for copying to the external directory (`filter_local`).
    3. Calculate the checksum of each collected file and copy the ones that
       are new or have changed (`run`).

    Most users create a worker with one of the factory functions
    (`simple_worker`, `ssh_worker`, `sharepoint_worker`) instead of calling
    this class directly.

    Attributes:
        checker: Checker object that calculates and compares checksums
            (required).
        bookkeeper: DbHandler that talks to the bookkeeping database
            (required).
        local_connector: Connector for the folder to copy from.
        external_connector: Connector for the destination.
        dry_run: if True, report what would be copied without copying,
            updating the database or writing to the transfer log.
        extension: file extension to filter on, including the dot (`.csv`).
        reporter: Reporter used for console and log output.
        reconnect: if True, reconnect the external connector before each
            changed file (opt-in for flaky networks). Default False. A failed
            move always reconnects once and retries regardless of this flag.
        external_name_generator: callable that takes the external connector
            and a local path and returns the destination path.
        verify: re-checksum the file on the destination after each copy and
            only record it as done if it matches (default True).
        quick_check: skip hashing a file whose size and modification time are
            unchanged since it was last copied (default True).
        min_file_age: seconds; leave files modified more recently than this
            for the next run, so files that are still being written are not
            copied half-way (default 0, off).
        transfer_log: path or TransferLog; append a hash-chained JSON line for
            every completed copy (default None, off).

    Examples:
        >>> worker.connect_to_db()
        >>> worker.filter_local(additional_filters=my_filters)
        >>> worker.run()
    """

    checker: Any
    bookkeeper: DbHandler
    local_connector: Connector
    external_connector: Connector
    dry_run: bool = False
    extension: str | None = None
    reporter: ReporterBase = field(default_factory=Reporter)
    external_name_generator: Callable[[Any, Path], Path] | None = None
    reconnect: bool = False
    file_names: list[Path] = field(init=False, default_factory=list)
    subdirs: bool = False
    external_subdirs: bool = False
    verify: bool = True
    quick_check: bool = True
    min_file_age: float = 0.0
    transfer_log: Any = None
    # What the worker is doing now ("check", "run", "finished", ...).
    state: str = field(init=False, default="")
    # Results of the last `check`:
    number_of_local_files: int = field(init=False, default=0)
    number_of_external_duplicates: int = field(init=False, default=0)
    number_of_duplicates_out_of_sync: int = field(init=False, default=0)
    # destination -> db key of the file copied there in this run (L5):
    _claimed_external_names: dict[str, str] = field(init=False, default_factory=dict)

    def __post_init__(self):
        if self.dry_run:
            log.debug("DRY RUN")
            self.bookkeeper = DryRunDbHandler.from_handler(self.bookkeeper)
            self.transfer_log = None
        if self.transfer_log is not None and not isinstance(
            self.transfer_log, TransferLog
        ):
            self.transfer_log = TransferLog(self.transfer_log)
        self.external_connector.connect()
        self.reporter.notify("oeleo started", title="info")

    def _run_lock(self):
        """Lock the database for this pass, so two runs never overlap.

        Dry runs write nothing and take no lock; neither does an in-memory db
        or a bookkeeper without a db file.
        """
        db_name = getattr(self.bookkeeper, "db_name", None)
        path = None if self.dry_run else lock_path_for(db_name)
        if path is None:
            return contextlib.nullcontext()
        return RunLock(path)

    def _set_state(self, state: str) -> None:
        """Remember what the worker is doing and tell the reporter."""
        self.state = state
        self.reporter.status(state)

    def connect_to_db(self):
        self._set_state("connect-to-db")
        self.bookkeeper.initialize_db()
        log.debug(f"Connecting to db -> '{self.bookkeeper.db_name}' DONE")

    def add_local(self, local_files: Iterable[Path]) -> list[Path]:
        """Add the files that should be processed.

        Any iterable works (list, tuple, generator). It is stored as a list,
        because ``check`` and ``run`` both loop over the same files.
        """
        self._set_state("filter-local")
        self.file_names = list(local_files)
        log.debug(f"Adding {len(self.file_names)} files to the worker")
        return self.file_names

    def filter_local(self, **kwargs) -> list[Path]:
        """Selects the files that should be processed through filtering."""
        self._set_state("filter-local")
        self.file_names = [
            Path(f)
            for f in self.local_connector.base_filter_sub_method(
                self.extension, **kwargs
            )
        ]
        log.debug(f"Filtered local files: {self.file_names}")
        return self.file_names

    def filter_external(self, **kwargs) -> list[PurePath]:
        """Filter for external files that correspond to local ones."""
        self._set_state("filter-external")
        log.debug("Filtering external files to the worker")
        return list(
            self.external_connector.base_filter_sub_method(self.extension, **kwargs)
        )

    def _check_local(self, f: Path, sleep_time=1, max_check_counter=300):
        """Checksum a local file, waiting while it is locked by another program.

        Returns None if we are not allowed to read it.
        """
        check_counter = 0
        while True:
            try:
                return self.checker.check(f, connector=self.local_connector)
            except PermissionError as e:
                log.error(f"Permission denied when checking {f}: {e}")
                return None
            except OSError as e:  # e.g. locked by the instrument software
                log.error(f"Error when checking {f}: {e}")
                time.sleep(sleep_time)
                check_counter += 1
                if check_counter > max_check_counter:
                    raise

    # ------------------------------------------------------------------ check

    def check(self, update_db=False, force=True, **kwargs):
        """Check for differences between the two directories.

        Arguments:
            update_db: set to True if you want the check to also update the db.
            force: set to True if you want to update db to also copy missing files (code=0) as
                long as the file is not set to a frozen state.

        Additional keyword arguments:
            sent to the filter functions.
        """
        with self._run_lock():
            return self._check(update_db=update_db, force=force, **kwargs)

    def _check(self, update_db=False, force=True, **kwargs):
        log.debug("<CHECK>")
        self._set_state("check")
        self.reporter.report(
            f"Comparing {self.local_connector.directory} <=> {self.external_connector.directory}"
        )

        with self.reporter.progress() as progress:
            self.die_if_necessary()
            task = progress.add_task("Getting local files...", total=None)
            local_files = self.file_names or self.filter_local(**kwargs)
            progress.remove_task(task)

            task = progress.add_task("Getting external files...", total=None)
            external_files = self._external_files_for_check(**kwargs)
            progress.remove_task(task)

            self.number_of_local_files = 0
            self.number_of_external_duplicates = 0
            self.number_of_duplicates_out_of_sync = 0

            task = progress.add_task("Checking...", total=None)
            for f in local_files:
                self.die_if_necessary()
                self._check_file(f, external_files, update_db=update_db, force=force)
            progress.remove_task(task)

        self._report_check_summary()
        log.debug("<CHECK FINISHED>")

    def _external_files_for_check(self, **kwargs) -> set:
        # A set, since every local file does an `in` lookup against it
        # (a list would make the check scale as local x external files):
        try:
            external_files = set(self.filter_external(**kwargs))
        except OeleoConnectionError as e:
            msg = f"Failed to list external files; aborting check ({e})"
            self.reporter.report(msg)
            self.reporter.notify(msg, title="error")
            raise
        log.debug(f"Checking {len(external_files)} files")
        return external_files

    def _check_file(self, f: Path, external_files: set, update_db: bool, force: bool):
        """Compare one local file with the destination; record the result if asked."""
        self.number_of_local_files += 1
        dest = self.make_external_name(f)
        local_vals = self._check_local(f)
        if local_vals is None:
            return

        exists = dest in external_files
        if exists:
            log.info(f"{f.name} -> {dest}")
            self.number_of_external_duplicates += 1
            try:
                external_vals = self.checker.check(
                    dest, connector=self.external_connector
                )
            except OeleoTransferError as e:
                msg = f"Checksum failed for {dest}; treating as out of sync ({e})"
                self.reporter.report(msg)
                self.reporter.notify(msg, title="error")
                self.number_of_duplicates_out_of_sync += 1
                return
            in_sync = all(local_vals[k] == external_vals[k] for k in local_vals)
            log.debug(f"in sync: {in_sync}")
        else:
            log.debug(f"{f.name} -> {dest} (not on the destination)")
            in_sync = False

        if not in_sync:
            self.number_of_duplicates_out_of_sync += 1
        if update_db:
            self._record_check(f, dest, local_vals, in_sync, exists, force)

    def _record_check(self, f, dest, local_vals, in_sync, exists, force):
        """Write the outcome of comparing f with dest to the database."""
        log.debug("updating db")
        record = self.bookkeeper.register(
            f, key=self.db_key(f), external_name=str(dest)
        )
        if record.code >= 2:  # locked or frozen records are left alone
            return
        code = 1 if in_sync else 0
        if not force and not exists:
            code = record.code
        size, mtime = self._stat(f)
        self.bookkeeper.update_record(
            record,
            dest,
            code=code,
            size=size,
            mtime=mtime,
            hash_algorithm=self.hash_algorithm,
            **local_vals,
        )

    def _report_check_summary(self):
        self.reporter.report("REPORT (CHECK):")
        self.reporter.report(
            f"-Total number of local files:    {self.number_of_local_files}"
        )
        self.reporter.report(
            f"-Files with external duplicates: {self.number_of_external_duplicates}"
        )
        self.reporter.report(
            f"-Files out of sync:              {self.number_of_duplicates_out_of_sync}"
        )

    # -------------------------------------------------------------------- run

    def _ensure_external_connection(self, create_missing: bool = False):
        """Probe the destination; report and re-raise if unreachable.

        With create_missing, a destination folder that is not there is created
        if that is safe (see `_create_external_directory`).
        """
        try:
            try:
                self.external_connector.ensure_connection()
            except OeleoMissingFolder:
                if not create_missing:
                    raise
                self._create_external_directory()
        except OeleoConnectionError as e:
            msg = f"Destination not available; aborting run ({e})"
            self.reporter.report(msg)
            self.reporter.notify(msg, title="error")
            self._set_state("connection-lost")
            raise

    def _create_external_directory(self):
        """Create the missing destination folder, unless that could hide a problem."""
        directory = self.external_connector.directory
        if self.dry_run:
            raise OeleoMissingFolder(
                f"destination folder {directory} does not exist "
                "(a dry run does not create it)"
            )
        if self.bookkeeper.has_copies_in(directory):
            raise OeleoMissingFolder(
                f"destination folder {directory} is gone, but oeleo has copied files "
                "to it before; reconnect the disk or share, or create the folder yourself"
            )
        self.external_connector.create_directory()
        msg = f"Created the destination folder {directory}"
        log.warning(msg)
        self.reporter.report(msg)

    def run(self) -> list[Path]:
        """Copy the files that are new or changed, and update the db.

        Only the files in ``self.file_names`` are handled; set them with
        ``filter_local`` or ``add_local`` first. A missing destination folder is
        created if its parent folder exists and oeleo has not copied files to
        it before.

        Returns:
            The files that could not be copied (they are tried again next run).

        Raises:
            OeleoConnectionError: the destination is gone.
            OeleoShutdown: the user asked oeleo to stop.
            OeleoBusy: another oeleo run is using the same database.
        """
        with self._run_lock():
            return self._run()

    def _run(self) -> list[Path]:
        log.debug("<RUN>")
        self.die_if_necessary()
        self._ensure_external_connection(create_missing=True)
        self._set_state("run")
        self._claimed_external_names = {}

        if not self.file_names:
            self.reporter.report(
                "No files to handle. Did you forget to run `worker.filter_local()`?"
            )

        failed_files = []
        for f in self.file_names:
            try:
                ok = self._process_file(f)
            except (OeleoConnectionError, OeleoShutdown):
                raise
            except Exception:
                log.exception(f"Unexpected error when processing {f}")
                ok = False
            if not ok:
                failed_files.append(f)

        log.debug("<RUN FINISHED>")
        self._set_state("finished")
        return failed_files

    def _process_file(self, f: Path) -> bool:
        """Copy one file if it is new or changed.

        Returns:
            False if the file should have been copied but was not.
        """
        self.die_if_necessary()
        dest = self.make_external_name(f)
        key = self.db_key(f)
        if not self._claim_external_name(key, dest):
            return False

        try:
            size, mtime = self._stat(f)
        except OSError as e:
            log.error(f"Cannot read {f}: {e}")
            return False

        if self.min_file_age and time.time() - mtime < self.min_file_age:
            log.debug(f"{key} changed less than {self.min_file_age} s ago; next run")
            self.reporter.report("~", same_line=True)
            return True

        record = self.bookkeeper.register(f, key=key, external_name=str(dest))

        if self._unchanged_by_stat(record, size, mtime):
            log.debug(f"{key}: size and mtime unchanged; not hashing")
            self.reporter.report(".", same_line=True)
            return True

        checks = self._checksum(f)
        if checks is None:
            return False

        if self._upgrade_legacy_checksum(record, f, dest, checks, size, mtime):
            self.reporter.report(".", same_line=True)
            return True

        if not self.bookkeeper.is_changed(record, **checks):
            log.debug(f"{key} == {dest}")
            self.bookkeeper.update_stat(record, size, mtime)
            self.reporter.report(".", same_line=True)
            return True

        log.debug(f"{key} -> {dest}")
        if self.dry_run:
            self.reporter.report(f"Would copy {key} -> {dest}")
            return True

        if not self._copy(f, dest, key, checks):
            self.reporter.report("!", same_line=True)
            log.debug(f"{key} -> {dest} FAILED COPY!")
            # File-level failure: abort the whole run only if the destination is gone.
            self._ensure_external_connection()
            return False

        self.bookkeeper.update_record(
            record,
            dest,
            size=size,
            mtime=mtime,
            hash_algorithm=self.hash_algorithm,
            **checks,
        )
        self._log_transfer(f, key, dest, checks, size, verified=self.verify)
        self.reporter.report("o", same_line=True)
        log.debug(f"{key} -> {dest} copied")
        return True

    def _checksum(self, f: Path) -> dict | None:
        """Checksum a local file; None (after reporting why) if that fails."""
        try:
            return self.checker.check(f)
        except OeleoTransferError as e:
            msg = f"Checksum failed for {f}: {e}"
            log.error(msg)
            self.reporter.notify(msg, title="error")
        except Exception:
            log.exception(f"Unexpected error when checking {f}")
        return None

    def _copy(self, f: Path, dest, key: str, checks: dict) -> bool:
        """Copy f to dest, retrying once after a reconnect, and verify if asked."""
        if self.reconnect:
            self.external_connector.reconnect()
        success = self.external_connector.move_func(f, dest)

        if not success:
            log.debug("failed - so trying one more time after reconnecting...")
            self.external_connector.reconnect()
            success = self.external_connector.move_func(f, dest)

        if success and self.verify and not self._verify_destination(dest, checks):
            self.reporter.notify(
                f"Copy of {key} could not be verified; will retry next run",
                title="error",
            )
            return False
        return bool(success)

    # ---------------------------------------------------------------- helpers

    @property
    def hash_algorithm(self) -> str:
        return getattr(self.checker, "algorithm", None) or "md5"

    def db_key(self, f) -> str:
        """Database key: the path relative to the source folder, POSIX style (BUG-02)."""
        base = getattr(self.local_connector, "directory", None)
        return relative_posix(f, base)

    @staticmethod
    def _stat(f):
        st = Path(f).stat()
        return st.st_size, st.st_mtime

    def _claim_external_name(self, key: str, dest) -> bool:
        """Refuse to let two source files overwrite the same destination file (L5)."""
        name = str(dest)
        owner = self._claimed_external_names.setdefault(name, key)
        if owner == key:
            return True
        msg = (
            f"Skipping {key}: {owner} is copied to the same destination {name}. "
            "Use include_subdirs with external_subdirs, or a name generator."
        )
        log.error(msg)
        self.reporter.notify(msg, title="error")
        return False

    def _unchanged_by_stat(self, record: FileList, size, mtime) -> bool:
        """True if the stored size/mtime match and the record is up to date.

        Lets oeleo skip reading the whole file to hash it (L3).
        """
        return (
            self.quick_check
            and record.code == 1
            and record.checksum is not None
            and record.hash_algorithm == self.hash_algorithm
            and record.size == size
            and record.mtime == mtime
        )

    def _upgrade_legacy_checksum(
        self, record: FileList, f, dest, checks, size, mtime
    ) -> bool:
        """Accept a record hashed with an older algorithm (e.g. MD5) if it still matches.

        Returns True when the file is unchanged; the record is then rewritten
        with the new algorithm, so switching to SHA-256 never re-copies data.
        """
        old_checksum = record.checksum
        old_algorithm = record.hash_algorithm or "md5"
        if (
            record.code != 1
            or old_checksum is None
            or old_algorithm == self.hash_algorithm
        ):
            return False
        if calculate_checksum(f, old_algorithm) != old_checksum:
            return False
        log.debug(
            f"{f}: unchanged; upgrading checksum {old_algorithm} -> {self.hash_algorithm}"
        )
        self.bookkeeper.update_record(
            record,
            record.external_name or dest,
            code=1,
            size=size,
            mtime=mtime,
            hash_algorithm=self.hash_algorithm,
            **checks,
        )
        return True

    def _verify_destination(self, dest, checks) -> bool:
        """Checksum the copy on the destination and compare with the source (L7)."""
        try:
            remote = self.checker.check(dest, connector=self.external_connector)
        except Exception as e:
            log.error(f"Could not verify {dest}: {e}")
            return False
        same = all(remote.get(k) == v for k, v in checks.items())
        if not same:
            log.error(
                f"Verification failed for {dest}: "
                f"source {checks} != destination {remote}"
            )
        return same

    def _log_transfer(self, f, key, dest, checks, size, verified):
        if self.transfer_log is None:
            return
        try:
            self.transfer_log.append(
                source=str(f),
                key=key,
                destination=str(dest),
                algorithm=self.hash_algorithm,
                checksum=checks.get("checksum"),
                size=size,
                verified=verified,
                tool=getattr(self.external_connector, "active_tool", None),
            )
        except OSError as e:
            msg = f"Could not write transfer log: {e}"
            log.error(msg)
            self.reporter.notify(msg, title="error")

    def _default_external_name_generator(self, f: Path) -> Path:
        if self.subdirs and self.external_subdirs:
            return self.external_connector.directory / f.relative_to(
                self.local_connector.directory
            )
        return self.external_connector.directory / f.name

    def make_external_name(self, f: Path) -> Path:
        """Return the destination path for the local file f."""
        if self.external_name_generator is not None:
            return self.external_name_generator(self.external_connector, f)
        return self._default_external_name_generator(f)

    def close(self):
        """Close the database, the external connection and the reporter.

        The database file can then be moved or deleted, also on Windows. Call
        `connect_to_db` before using the worker again.
        """
        self.reporter.report("<CLOSE WORKER>")
        self.bookkeeper.close()  # first, so a failing connection cannot prevent it
        self.external_connector.close()
        self.reporter.close()

    def die_if_necessary(self):
        if self.reporter.should_die():
            self.reporter.report("You told me to die! Dying...")
            self.close()
            raise OeleoShutdown("Shutdown requested")


COMMON_OPTIONS_DOC = """
    Options shared by all factories (argument, else environment variable, else default):
        hash_algorithm: 'sha256' (default), 'sha1', 'sha512' or 'md5'. OELEO_HASH_ALGORITHM.
        verify: re-checksum each copy on the destination. OELEO_VERIFY (default true).
        quick_check: skip hashing files with unchanged size and mtime. OELEO_QUICK_CHECK (default true).
        min_file_age: seconds a file must be left untouched before it is copied.
            OELEO_MIN_FILE_AGE (default 0).
        transfer_log: path of an append-only, hash-chained JSON-lines log of copies.
            OELEO_TRANSFER_LOG (default off).
        copy_tool: 'auto', 'builtin', 'rsync' or 'robocopy'. OELEO_COPY_TOOL (default 'auto').
"""


def _common_options(
    hash_algorithm=None,
    verify=None,
    quick_check=None,
    min_file_age=None,
    transfer_log=None,
):
    """Resolve the worker options shared by all factories."""
    return dict(
        checker=ChecksumChecker(hash_algorithm),
        verify=resolve_setting(verify, "OELEO_VERIFY", True, to_bool),
        quick_check=resolve_setting(quick_check, "OELEO_QUICK_CHECK", True, to_bool),
        min_file_age=resolve_setting(min_file_age, "OELEO_MIN_FILE_AGE", 0.0, float),
        transfer_log=resolve_setting(transfer_log, "OELEO_TRANSFER_LOG", None),
    )


def simple_worker(
    base_directory_from=None,
    base_directory_to=None,
    db_name=None,
    dry_run=False,
    extension=None,
    reporter=None,
    include_subdirs=False,
    external_subdirs=False,
    reconnect: bool | None = None,
    hash_algorithm: str | None = None,
    verify: bool | None = None,
    quick_check: bool | None = None,
    min_file_age: float | None = None,
    transfer_log: str | Path | None = None,
    copy_tool: str | None = None,
    share_username: str | None = None,
    share_password: str | None = None,
):
    """Create a Worker for copying files locally.

    Args:
        base_directory_from: directory to copy from.
        base_directory_to: directory to copy to.
        db_name: name of the database.
        dry_run: set to True if you would like to run without updating or moving anything.
        extension: file extension to filter on (for example '.csv').
        reporter: reporter to use. If None, a default reporter will be used.
        include_subdirs: set to True if you want to include subdirectories.
        external_subdirs: set to True if you want to include subdirectory structure in the external directory
          (only makes sense if include_subdirs is True).
        reconnect: when True, reconnect before each changed file. When None (default),
            use OELEO_RECONNECT if set, otherwise False.
        share_username: Windows only. When the destination is a network share
            (``\\\\server\\share\\folder``), log in to it as this user before
            each run. Defaults to OELEO_SHARE_USERNAME.
        share_password: password for ``share_username``. Defaults to
            OELEO_SHARE_PASSWORD.

    Returns:
        simple worker that can copy files between two local folder.

    Examples:
        >>> my_oeleo = simple_worker()  # reads necessary settings from .env or ENVs as default.
        >>> my_oeleo.filter_local()  # or my_oeleo.add_local(["file1.csv", "file2.csv"])
        >>> my_oeleo.run()
    """
    db_name, base_directory_from, base_directory_to, extension = require_settings(
        OELEO_DB_NAME=db_name,
        OELEO_BASE_DIR_FROM=base_directory_from,
        OELEO_BASE_DIR_TO=base_directory_to,
        OELEO_FILTER_EXTENSION=extension,
    )

    bookkeeper = SimpleDbHandler(db_name)

    # Consider performing the setting of _include_subdirs in the worker instead
    local_connector = LocalConnector(
        directory=base_directory_from, include_subdirs=include_subdirs
    )
    external_connector = LocalConnector(
        directory=base_directory_to,
        include_subdirs=external_subdirs,
        copy_tool=copy_tool,
        share_username=share_username,
        share_password=share_password,
    )
    reporter = reporter or Reporter()
    log.debug("<Simple Worker created>")
    log.debug(f"from:{base_directory_from}")
    log.debug(f"to  :{base_directory_to}")

    worker = Worker(
        local_connector=local_connector,
        external_connector=external_connector,
        bookkeeper=bookkeeper,
        extension=extension,
        dry_run=dry_run,
        reporter=reporter,
        reconnect=resolve_reconnect(reconnect),
        subdirs=include_subdirs,
        external_subdirs=external_subdirs,
        **_common_options(
            hash_algorithm, verify, quick_check, min_file_age, transfer_log
        ),
    )
    return worker


def _resolve_use_password(use_password: bool | None) -> bool:
    """Password or key login for SSH when the caller did not say.

    Key login when OELEO_KEY_FILENAME is set, password login when only
    OELEO_PASSWORD is set (so the CLI and the scheduled task can use a
    password from secrets.env), otherwise key login.
    """
    if use_password is not None:
        return use_password
    if os.environ.get("OELEO_KEY_FILENAME"):
        return False
    return bool(os.environ.get("OELEO_PASSWORD"))


def ssh_worker(
    base_directory_from: str | None | Path = None,
    base_directory_to: str | None | Path = None,
    db_name: str | None = None,
    extension: str | None = None,
    use_password: bool | None = None,
    dry_run: bool = False,
    reporter: ReporterBase | None = None,
    is_posix: bool = True,
    include_subdirs: bool = False,
    external_subdirs: bool = False,
    reconnect: bool | None = None,
    hash_algorithm: str | None = None,
    verify: bool | None = None,
    quick_check: bool | None = None,
    min_file_age: float | None = None,
    transfer_log: str | Path | None = None,
    copy_tool: str | None = None,
):
    """Create a Worker with SSHConnector.

    Args:
        base_directory_from: directory to copy from.
        base_directory_to: directory to copy to.
        db_name: name of the database.
        dry_run: set to True if you would like to run without updating or moving anything.
        extension: file extension to filter on (for example '.csv').
        use_password: True for password login (OELEO_PASSWORD), False for key-pair
            login (OELEO_KEY_FILENAME). None (default): key-pair if
            OELEO_KEY_FILENAME is set, else password if OELEO_PASSWORD is set.
        is_posix: False if the server runs Windows. Then `run` works, but not
            `check`, and the server must use cmd.exe as its SSH shell (the default).
        reporter: reporter to use. If None, a default reporter will be used.
        include_subdirs: include subdirectories when filtering local files.
        external_subdirs: include subdirectories when filtering remote files.
        reconnect: when True, reconnect before each changed file. When None (default),
            use OELEO_RECONNECT if set, otherwise False. Failed moves still reconnect once.

    Returns:
        worker with SSHConnector attached to it.
    """

    # SSHConnector reads the user name and host itself; they are listed here too, so
    # one message names everything that is missing.
    db_name, base_directory_from, base_directory_to, extension, _, _ = require_settings(
        OELEO_DB_NAME=db_name,
        OELEO_BASE_DIR_FROM=base_directory_from,
        OELEO_BASE_DIR_TO=base_directory_to,
        OELEO_FILTER_EXTENSION=extension or None,
        OELEO_USERNAME=None,
        OELEO_EXTERNAL_HOST=None,
    )

    local_connector = LocalConnector(
        directory=base_directory_from,
        include_subdirs=include_subdirs,
    )
    external_connector = SSHConnector(
        directory=base_directory_to,
        use_password=_resolve_use_password(use_password),
        is_posix=is_posix,
        include_subdirs=external_subdirs,
        copy_tool=copy_tool,
    )

    bookkeeper = SimpleDbHandler(db_name)
    reporter = reporter or Reporter()

    log.debug("<SSH Worker created>")
    log.debug(f"from:{local_connector.directory}")
    log.debug(f"to  :{external_connector.host}:{external_connector.directory}")

    worker = Worker(
        local_connector=local_connector,
        external_connector=external_connector,
        bookkeeper=bookkeeper,
        extension=extension,
        dry_run=dry_run,
        reporter=reporter,
        reconnect=resolve_reconnect(reconnect),
        subdirs=include_subdirs,
        external_subdirs=external_subdirs,
        **_common_options(
            hash_algorithm, verify, quick_check, min_file_age, transfer_log
        ),
    )
    return worker


def sharepoint_worker(
    base_directory_from: Path | str | None = None,
    url: str | None = None,
    sitename: str | None = None,
    doc_library_to: str | None = None,
    db_name: str | None = None,
    extension: str | None = None,
    reporter: ReporterBase | None = None,
    dry_run: bool = False,
    reconnect: bool | None = None,
    include_subdirs: bool = False,
    external_subdirs: bool = False,
    hash_algorithm: str | None = None,
    verify: bool | None = None,
    quick_check: bool | None = None,
    min_file_age: float | None = None,
    transfer_log: str | Path | None = None,
    copy_tool: str | None = None,  # accepted for symmetry; Graph uploads only
):
    """Create a Worker with SharePointConnector (Microsoft Graph, modern auth).

    Args:
        base_directory_from: directory to copy from.
        url: sharepoint url (e.g. https://yourcompany.sharepoint.com).
        sitename: name of the specific SharePoint site.
        doc_library_to: document library, optionally with a folder ("Documents/raw").
        db_name: name of the database.
        extension: file extension to filter on (for example '.csv').
        reporter: reporter to use. If None, a default reporter will be used.
        dry_run: set to True if you would like to run without updating or moving anything.
        reconnect: when True, reconnect before each changed file. When None (default),
            use OELEO_RECONNECT if set, otherwise False.
        include_subdirs: include sub-folders of the source.
        external_subdirs: keep the sub-folder structure in the library.

    Authentication is configured with OELEO_SHAREPOINT_TENANT_ID,
    OELEO_SHAREPOINT_CLIENT_ID and (for unattended app-only access)
    OELEO_SHAREPOINT_CLIENT_SECRET; see oeleo.sharepoint.

    Returns:
        worker with SharePoint attached to it.
    """
    db_name, base_directory_from, url, sitename, doc_library_to, extension = (
        require_settings(
            OELEO_DB_NAME=db_name,
            OELEO_BASE_DIR_FROM=base_directory_from,
            OELEO_SHAREPOINT_URL=url,
            OELEO_SHAREPOINT_SITENAME=sitename,
            OELEO_SHAREPOINT_DOC_LIBRARY=doc_library_to,
            OELEO_FILTER_EXTENSION=extension or None,
        )
    )

    local_connector = LocalConnector(
        directory=base_directory_from, include_subdirs=include_subdirs
    )
    external_connector = SharePointConnector(
        host=sitename,
        url=url,
        directory=doc_library_to,
        include_subdirs=external_subdirs,
    )

    bookkeeper = SimpleDbHandler(db_name)
    reporter = reporter or Reporter()
    log.debug("<SharePoint Worker created>")
    log.debug(f"from: {local_connector.directory}")
    log.debug(
        f"to  : {external_connector.url} {external_connector.library}/{external_connector.directory}"
    )

    worker = Worker(
        local_connector=local_connector,
        external_connector=external_connector,
        bookkeeper=bookkeeper,
        extension=extension,
        dry_run=dry_run,
        reporter=reporter,
        reconnect=resolve_reconnect(reconnect),
        subdirs=include_subdirs,
        external_subdirs=external_subdirs,
        **_common_options(
            hash_algorithm, verify, quick_check, min_file_age, transfer_log
        ),
    )
    return worker


for _factory in (simple_worker, ssh_worker, sharepoint_worker):
    _factory.__doc__ = (_factory.__doc__ or "") + COMMON_OPTIONS_DOC
