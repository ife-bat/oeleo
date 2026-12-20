from collections import deque
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
import logging
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Iterable, List, Protocol, TypeVar, Union

from oeleo.checkers import ChecksumChecker
from oeleo.connectors import (
    Connector,
    LocalConnector,
    OeleoConnectionError,
    OeleoShutdown,
    OeleoTransferError,
    SSHConnector,
    SharePointConnector,
)
from oeleo.console import console
from oeleo.filters import relative_posix
from oeleo.models import DbHandler, MockDbHandler, SimpleDbHandler
from oeleo.reporters import Reporter, ReporterBase
from oeleo.transferlog import TransferLog
from oeleo.utils import calculate_checksum, resolve_setting, to_bool

T = TypeVar("T")

log = logging.getLogger("oeleo")


def resolve_reconnect(reconnect: Union[bool, None] = None) -> bool:
    """Resolve per-file reconnect: explicit kwarg, else OELEO_RECONNECT, else False."""
    if reconnect is not None:
        return reconnect
    raw = os.environ.get("OELEO_RECONNECT")
    if raw is None or raw == "":
        return False
    return to_bool(raw)


def chunkify(file_list: Iterable[T], n: int = 10) -> Iterable[List[T]]:
    """Split a file-list into chunks of size n"""
    file_list = iter(file_list)
    buffer = deque()
    while True:
        try:
            buffer.append(next(file_list))
        except StopIteration:
            break

        if len(buffer) == n:
            yield list(buffer)
            buffer.clear()
    if buffer:
        yield list(buffer)


class WorkerBase(Protocol):
    checker: Any
    bookkeeper: DbHandler
    local_connector: Connector = None
    external_connector: Connector = None
    reporter: ReporterBase = None

    def connect_to_db(self):
        ...

    def add_local(self, **kwargs):
        ...

    def filter_local(self, **kwargs):
        ...

    def filter_external(self, **kwargs):
        ...

    def check(self, update_db=False, force=False, **kwargs):
        ...

    def run(self):
        ...

    def close(self):
        ...

    def die_if_necessary(self):
        ...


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
        console.log("Performing a comparison between local and " "external directory")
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
        dry_run: if True, report what would be copied without copying or
            updating the database.
        extension: file extension to filter on, including the dot (`.csv`).
        reporter: Reporter used for console and log output.
        reconnect: if True, reconnect the external connector before each
            changed file (opt-in for flaky networks). Default False. A failed
            move always reconnects once and retries regardless of this flag.
        external_name_generator: callable that takes the worker and a local
            path and returns the destination path.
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
    dry_run: bool = False
    local_connector: Connector = None
    external_connector: Connector = None
    extension: str = None
    reporter: ReporterBase = field(default_factory=Reporter)
    external_name_generator: Callable[[Any, Path], Path] = field(default=None)
    reconnect: bool = False
    file_names: Iterable[Path] = field(init=False, default_factory=list)
    subdirs: bool = False
    external_subdirs: bool = False
    verify: bool = True
    quick_check: bool = True
    min_file_age: float = 0.0
    transfer_log: Any = None
    _external_name: Union[Path, str] = field(init=False, default="")
    _status: dict = field(init=False, default_factory=dict)

    def __post_init__(self):
        if self.dry_run:
            log.debug("DRY RUN")
            self.bookkeeper = MockDbHandler()
        if self.transfer_log is not None and not isinstance(self.transfer_log, TransferLog):
            self.transfer_log = TransferLog(self.transfer_log)
        self._claimed_external_names = {}
        self.external_connector.connect()
        self.reporter.notify("oeleo started", title="info")
        self.number_of_local_files = 0
        self.number_of_external_duplicates = 0
        self.number_of_duplicates_out_of_sync = 0

    def _reset_check_counter(self):
        self.number_of_local_files = 0
        self.number_of_external_duplicates = 0
        self.number_of_duplicates_out_of_sync = 0

    def connect_to_db(self):
        self.status = ("state", "connect-to-db")
        self.bookkeeper.initialize_db()
        log.debug(f"Connecting to db -> '{self.bookkeeper.db_name}' DONE")

    def add_local(self, local_files: Iterable) -> List:
        """Add the files that should be processed."""
        if not isinstance(local_files, list):
            log.warning(
                "Please provide a list for local files when using add_local. "
                "If it is a generator, you will have to re-run "
                "add_local before each call to check or run."
            )
            local_files = list(local_files)
        self.status = ("state", "filter-local")
        self.status = ("filtered_once", False)
        self.file_names = local_files
        log.debug(f"Adding {len(local_files)} files to the worker")
        return local_files

    def filter_local(self, **kwargs):
        """Selects the files that should be processed through filtering."""
        self.status = ("state", "filter-local")
        self.status = ("filtered_once", True)
        local_files = list(
            self.local_connector.base_filter_sub_method(self.extension, **kwargs)
        )

        self.file_names = local_files
        log.debug("Filtering files to the worker")
        log.debug(f"Files: {local_files}")

        return local_files

    def filter_external(self, **kwargs):
        """Filter for external files that correspond to local ones."""
        self.status = ("state", "filter-external")
        external_files = self.external_connector.base_filter_sub_method(
            self.extension, **kwargs
        )
        log.debug("Filtering external files to the worker")
        return external_files

    def _check_local(self, f: Path, sleep_time=1, max_check_counter=300):
        check_counter = 0
        while True:
            try:
                local_vals = self.checker.check(
                    f,
                    connector=self.local_connector,
                )
                break
            except PermissionError as e:
                log.error(f"Permission denied when checking {f}: {e}")
                return None
            except Exception as e:
                log.error(f"Error when checking {f}: {e}")
                time.sleep(sleep_time)
                check_counter += 1
                if check_counter > max_check_counter:
                    raise e
        return local_vals

    def check(self, update_db=False, force=True, **kwargs):
        """Check for differences between the two directories.

        Arguments:
            update_db: set to True if you want the check to also update the db.
            force: set to True if you want to update db to also copy missing files (code=0) as
                long as the file is not set to a frozen state.

        Additional keyword arguments:
            sent to the filter functions.
        """
        log.debug("<CHECK>")
        self.status = ("state", "check")
        self.reporter.report(
            f"Comparing {self.local_connector.directory} <=> {self.external_connector.directory}"
        )

        with self.reporter.progress() as progress:
            self.die_if_necessary()
            task = progress.add_task("Getting local files...", total=None)
            local_files = self.file_names or self.filter_local(**kwargs)

            progress.remove_task(task)

            # cannot be a generator since we need to do a `if in` lookup:
            task = progress.add_task("Getting external files...", total=None)
            try:
                external_files = list(self.filter_external(**kwargs))
            except OeleoConnectionError as e:
                msg = f"Failed to list external files; aborting check ({e})"
                self.reporter.report(msg)
                self.reporter.notify(msg, title="error")
                raise
            log.debug(f"Checking {len(external_files)} files")
            progress.remove_task(task)

            self._reset_check_counter()

            task = progress.add_task("Checking...", total=None)
            for f in local_files:
                self.die_if_necessary()
                self.number_of_local_files += 1
                self.make_external_name(f)
                local_vals = self._check_local(f)
                if local_vals is None:
                    continue

                if self.external_name in external_files:
                    log.info(f"{f.name} -> {self.external_name}")
                    code = 1
                    exists = True
                    self.number_of_external_duplicates += 1
                    try:
                        external_vals = self.checker.check(
                            self.external_name,
                            connector=self.external_connector,
                        )
                    except OeleoTransferError as e:
                        msg = (
                            f"Checksum failed for {self.external_name}; "
                            f"treating as out of sync ({e})"
                        )
                        self.reporter.report(msg)
                        self.reporter.notify(msg, title="error")
                        self.number_of_duplicates_out_of_sync += 1
                        continue
                    same = True
                    for k in local_vals:
                        if local_vals[k] != external_vals[k]:
                            same = False
                            self.number_of_duplicates_out_of_sync += 1
                            code = 0
                            break

                    log.debug(f"in sync: {same}")

                else:
                    self.number_of_duplicates_out_of_sync += 1
                    logging.debug(f"{f.name} -> {self.external_name}")
                    exists = False
                    code = 0

                if update_db:
                    log.debug("updating db")
                    self.bookkeeper.register(
                        f, key=self.db_key(f), external_name=str(self.external_name)
                    )
                    if self.bookkeeper.code < 2:
                        if not force and not exists:
                            code = self.bookkeeper.code
                        size, mtime = self._stat(f)
                        self.bookkeeper.update_record(
                            self.external_name,
                            code=code,
                            size=size,
                            mtime=mtime,
                            hash_algorithm=self.hash_algorithm,
                            **local_vals,
                        )
            progress.remove_task(task)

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
        log.debug("<CHECK FINISHED>")

    def _ensure_external_connection(self):
        """Probe the destination; report and re-raise if unreachable."""
        try:
            self.external_connector.ensure_connection()
        except OeleoConnectionError as e:
            msg = f"Destination connection lost; aborting run ({e})"
            self.reporter.report(msg)
            self.reporter.notify(msg, title="error")
            self.status = ("state", "connection-lost")
            raise

    def run(self):
        """Copy the files that needs to be copied and update the db.

        Remarks:
            The method only iterates over the files that are registered in the
            self.file_names attribute. This attribute is typically set by the filter_local
            method.
        """
        use_threads = (
            False  # To be implemented - but need to fix log rotation etc. first
        )

        log.debug("<RUN>")
        self.die_if_necessary()
        self._ensure_external_connection()
        self.status = ("state", "run")
        self.status = ("local_exists", False)
        self._claimed_external_names = {}

        failed_files = []

        for chunk in chunkify(self.file_names, n=20):
            self.die_if_necessary()
            if use_threads:
                failed = self._process_chunk(chunk)
            else:
                failed = self._process_single_chunk(chunk)
            failed_files.extend(failed)

        if not self.status["local_exists"]:
            self.reporter.report(
                "No files to handle. Did you forget to run `worker.filter_local()`?"
            )

        log.debug("<RUN FINISHED>")
        self.status = ("state", "finished")

    def _process_chunk(self, chunk):
        failed_files = []
        futures = []
        with ThreadPoolExecutor(max_workers=20) as executor:
            for f in chunk:
                self.status = ("local_exists", True)
                futures.append(executor.submit(self._process_file, f))
            for future in as_completed(futures):
                try:
                    failed_file = future.result()
                    if failed_file:
                        failed_files.append(failed_file)
                except OeleoConnectionError:
                    raise
                except Exception as e:
                    log.error(f"Error when processing file: {e}")
        return failed_files

    def _process_single_chunk(self, chunk):
        failed_files = []
        for f in chunk:
            self.status = ("local_exists", True)
            try:
                failed_file = self._process_file(f)
                if failed_file:
                    failed_files.append(failed_file)
            except OeleoConnectionError:
                raise
            except Exception as e:
                log.error(f"Error when processing file: {e}")
                failed_files.append(f)
        return failed_files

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

    def _claim_external_name(self, key: str) -> bool:
        """Refuse to let two source files overwrite the same destination file (L5)."""
        name = str(self.external_name)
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

    def _unchanged_by_stat(self, size, mtime) -> bool:
        """True if the stored size/mtime match and the record is up to date.

        Lets oeleo skip reading the whole file to hash it (L3).
        """
        record = getattr(self.bookkeeper, "record", None)
        if not self.quick_check or record is None:
            return False
        return (
            getattr(record, "code", None) == 1
            and getattr(record, "checksum", None) is not None
            and getattr(record, "hash_algorithm", None) == self.hash_algorithm
            and getattr(record, "size", None) == size
            and getattr(record, "mtime", None) == mtime
        )

    def _upgrade_legacy_checksum(self, f, checks, size, mtime) -> bool:
        """Accept a record hashed with an older algorithm (e.g. MD5) if it still matches.

        Returns True when the file is unchanged; the record is then rewritten
        with the new algorithm, so switching to SHA-256 never re-copies data.
        """
        record = getattr(self.bookkeeper, "record", None)
        old_checksum = getattr(record, "checksum", None)
        old_algorithm = getattr(record, "hash_algorithm", None) or "md5"
        if (
            getattr(record, "code", None) != 1
            or not isinstance(old_checksum, str)
            or not isinstance(old_algorithm, str)
            or old_algorithm == self.hash_algorithm
        ):
            return False
        if calculate_checksum(f, old_algorithm) != old_checksum:
            return False
        log.debug(f"{f}: unchanged; upgrading checksum {old_algorithm} -> {self.hash_algorithm}")
        self.bookkeeper.update_record(
            record.external_name or self.external_name,
            code=1,
            size=size,
            mtime=mtime,
            hash_algorithm=self.hash_algorithm,
            **checks,
        )
        return True

    def _verify_destination(self, checks) -> bool:
        """Checksum the copy on the destination and compare with the source (L7)."""
        try:
            remote = self.checker.check(
                self.external_name, connector=self.external_connector
            )
        except Exception as e:
            log.error(f"Could not verify {self.external_name}: {e}")
            return False
        same = all(remote.get(k) == v for k, v in checks.items())
        if not same:
            log.error(
                f"Verification failed for {self.external_name}: "
                f"source {checks} != destination {remote}"
            )
        return same

    def _log_transfer(self, f, key, checks, size, verified):
        if self.transfer_log is None:
            return
        try:
            self.transfer_log.append(
                source=str(f),
                key=key,
                destination=str(self.external_name),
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

    def _process_file(self, f):
        """Process a single file."""
        del self.status
        self.die_if_necessary()
        self.make_external_name(f)
        key = self.db_key(f)
        if not self._claim_external_name(key):
            return f

        try:
            size, mtime = self._stat(f)
        except OSError as e:
            log.error(f"Cannot read {f}: {e}")
            return f

        if self.min_file_age and time.time() - mtime < self.min_file_age:
            log.debug(f"{key} changed less than {self.min_file_age} s ago; next run")
            self.reporter.report("~", same_line=True)
            return

        self.bookkeeper.register(f, key=key, external_name=str(self.external_name))

        if self._unchanged_by_stat(size, mtime):
            log.debug(f"{key}: size and mtime unchanged; not hashing")
            self.reporter.report(".", same_line=True)
            return

        try:
            checks = self.checker.check(f)
        except OeleoTransferError as e:
            msg = f"Checksum failed for {f}: {e}"
            log.error(msg)
            self.reporter.notify(msg, title="error")
            return f
        except Exception as e:
            log.error(f"Error when checking {f}: {e}")
            return f

        if self._upgrade_legacy_checksum(f, checks, size, mtime):
            self.reporter.report(".", same_line=True)
            return

        if not self.bookkeeper.is_changed(**checks):
            log.debug(f"{key} == {self.external_name}")
            self.bookkeeper.update_stat(size, mtime)
            self.reporter.report(".", same_line=True)
            return

        log.debug(f"{key} -> {self.external_name}")

        self.status = ("changed", True)

        if self.reconnect:
            self.external_connector.reconnect()
        success = self.external_connector.move_func(f, self.external_name)

        if not success:
            log.debug("failed - so trying one more time after reconnecting...")
            self.external_connector.reconnect()
            success = self.external_connector.move_func(f, self.external_name)

        if success and self.verify:
            success = self._verify_destination(checks)
            if not success:
                self.reporter.notify(
                    f"Copy of {key} could not be verified; will retry next run",
                    title="error",
                )

        if success:
            self.status = ("moved", True)
            self.bookkeeper.update_record(
                self.external_name,
                size=size,
                mtime=mtime,
                hash_algorithm=self.hash_algorithm,
                **checks,
            )
            self._log_transfer(f, key, checks, size, verified=self.verify)
            self.reporter.report("o", same_line=True)
            log.debug(f"{key} -> {self.external_name} copied")
            return

        self.reporter.report("!", same_line=True)
        log.debug(f"{key} -> {self.external_name} FAILED COPY!")
        # File-level failure: abort the whole run only if the destination is gone.
        self._ensure_external_connection()
        return f

    def _default_external_name_generator(self, f):
        log.debug(f"{self.subdirs=} {self.external_subdirs=}")

        if self.subdirs and self.external_subdirs:
            ext_name = self.external_connector.directory / f.relative_to(
                self.local_connector.directory
            )
        else:
            ext_name = self.external_connector.directory / f.name
        return ext_name

    def make_external_name(self, f):
        if self.external_name_generator is not None:
            name = self.external_name_generator(self.external_connector, f)
        else:
            name = self._default_external_name_generator(f)
        self.external_name = name
        self.status = ("name", f.name)
        self.status = ("external_name", str(self.external_name))

    @property
    def status(self):
        return self._status

    @status.setter
    def status(self, pair: tuple):
        key, value = pair
        self._status[key] = value
        if key == "state":
            self.reporter.status(value)

    @status.deleter
    def status(self):
        for k in self._status:
            if k != "state" and k != "local_exists":  # protected members
                self._status[k] = None

    @property
    def external_name(self):
        return self._external_name

    @external_name.setter
    def external_name(self, name):
        self._external_name = name

    def close(self):
        self.reporter.report("<CLOSE WORKER>")
        self.external_connector.close()
        self.reporter.close()

    def die_if_necessary(self):
        should_die = self.reporter.should_die()
        if should_die:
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
    reconnect: Union[bool, None] = None,
    hash_algorithm: str = None,
    verify: Union[bool, None] = None,
    quick_check: Union[bool, None] = None,
    min_file_age: Union[float, None] = None,
    transfer_log: Union[str, Path, None] = None,
    copy_tool: Union[str, None] = None,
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

    Returns:
        simple worker that can copy files between two local folder.

    Examples:
        >>> my_oeleo = simple_worker()  # reads necessary settings from .env or ENVs as default.
        >>> my_oeleo.filter_local()  # or my_oeleo.add_local(["file1.csv", "file2.csv"])
        >>> my_oeleo.run()
    """
    db_name = db_name or os.environ["OELEO_DB_NAME"]
    base_directory_from = base_directory_from or os.environ["OELEO_BASE_DIR_FROM"]
    base_directory_to = base_directory_to or os.environ["OELEO_BASE_DIR_TO"]
    if extension is None:
        extension = os.environ["OELEO_FILTER_EXTENSION"]

    bookkeeper = SimpleDbHandler(db_name)

    # Consider performing the setting of _include_subdirs in the worker instead
    local_connector = LocalConnector(
        directory=base_directory_from, include_subdirs=include_subdirs
    )
    external_connector = LocalConnector(
        directory=base_directory_to,
        include_subdirs=external_subdirs,
        copy_tool=copy_tool,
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
        **_common_options(hash_algorithm, verify, quick_check, min_file_age, transfer_log),
    )
    return worker


def ssh_worker(
    base_directory_from: Union[str, None, Path] = None,
    base_directory_to: Union[str, None, Path] = None,
    db_name: Union[str, None] = None,
    extension: str = None,
    use_password: bool = False,
    dry_run: bool = False,
    reporter: ReporterBase = None,
    is_posix: bool = True,
    include_subdirs: bool = False,
    external_subdirs: bool = False,
    reconnect: Union[bool, None] = None,
    hash_algorithm: str = None,
    verify: Union[bool, None] = None,
    quick_check: Union[bool, None] = None,
    min_file_age: Union[float, None] = None,
    transfer_log: Union[str, Path, None] = None,
    copy_tool: Union[str, None] = None,
):
    """Create a Worker with SSHConnector.

    Args:
        base_directory_from: directory to copy from.
        base_directory_to: directory to copy to.
        db_name: name of the database.
        dry_run: set to True if you would like to run without updating or moving anything.
        extension: file extension to filter on (for example '.csv').
        use_password: set to True if you want to connect using a password instead of key-pair.
        is_posix: make external path (base_directory_to) a PurePosixPath.
        reporter: reporter to use. If None, a default reporter will be used.
        include_subdirs: include subdirectories when filtering local files.
        external_subdirs: include subdirectories when filtering remote files.
        reconnect: when True, reconnect before each changed file. When None (default),
            use OELEO_RECONNECT if set, otherwise False. Failed moves still reconnect once.

    Returns:
        worker with SSHConnector attached to it.
    """

    db_name = db_name or os.environ["OELEO_DB_NAME"]
    base_directory_from = base_directory_from or os.environ["OELEO_BASE_DIR_FROM"]
    base_directory_to = base_directory_to or os.environ["OELEO_BASE_DIR_TO"]
    extension = extension or os.environ["OELEO_FILTER_EXTENSION"]

    local_connector = LocalConnector(
        directory=base_directory_from,
        include_subdirs=include_subdirs,
    )
    external_connector = SSHConnector(
        directory=base_directory_to,
        use_password=use_password,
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
        **_common_options(hash_algorithm, verify, quick_check, min_file_age, transfer_log),
    )
    return worker


def sharepoint_worker(
    base_directory_from: Union[Path, None] = None,
    url: Union[str, None] = None,
    sitename: Union[str, None] = None,
    doc_library_to: Union[str, None] = None,
    db_name: Union[str, None] = None,
    extension: str = None,
    reporter: ReporterBase = None,
    dry_run: bool = False,
    reconnect: Union[bool, None] = None,
    include_subdirs: bool = False,
    external_subdirs: bool = False,
    hash_algorithm: str = None,
    verify: Union[bool, None] = None,
    quick_check: Union[bool, None] = None,
    min_file_age: Union[float, None] = None,
    transfer_log: Union[str, Path, None] = None,
    copy_tool: Union[str, None] = None,  # accepted for symmetry; Graph uploads only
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
    db_name = db_name or os.environ["OELEO_DB_NAME"]

    base_directory_from = base_directory_from or os.environ["OELEO_BASE_DIR_FROM"]
    doc_library_to = doc_library_to or os.environ["OELEO_SHAREPOINT_DOC_LIBRARY"]
    url = url or os.getenv("OELEO_SHAREPOINT_URL")
    sitename = sitename or os.getenv("OELEO_SHAREPOINT_SITENAME")
    extension = extension or os.environ["OELEO_FILTER_EXTENSION"]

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
    log.debug(f"to  : {external_connector.url} {external_connector.library}/{external_connector.directory}")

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
        **_common_options(hash_algorithm, verify, quick_check, min_file_age, transfer_log),
    )
    return worker


for _factory in (simple_worker, ssh_worker, sharepoint_worker):
    _factory.__doc__ = (_factory.__doc__ or "") + COMMON_OPTIONS_DOC
