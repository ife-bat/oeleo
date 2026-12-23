import atexit
import logging
import time
from datetime import datetime, timedelta
from typing import Any, Protocol

from oeleo.errors import OeleoBusy, OeleoConnectionError, OeleoShutdown
from oeleo.watchers import make_watcher
from oeleo.workers import WorkerBase

log = logging.getLogger("oeleo")

# Back-compat alias for the typed shutdown exception.
ScheduleAborted = OeleoShutdown


class SchedulerBase(Protocol):
    worker: WorkerBase
    state: dict
    update_db: bool = True
    force: bool = False

    def _setup(self): ...

    def start(self): ...

    def _update_db(self): ...

    # consider adding a close_all or clean_up method


class SimpleScheduler(SchedulerBase):
    def __init__(
        self,
        worker: WorkerBase,
        run_interval_time=43_200,
        max_run_intervals=1000,
        update_db=True,
        force=False,
        add_check=False,
        additional_filters=None,
        watch=False,
        settle_time=10.0,
    ):
        """Run the worker every ``run_interval_time`` seconds.

        With ``watch=True`` (needs the optional ``watchdog`` package), a change
        in the source folder starts the next run early, once the folder has
        been quiet for ``settle_time`` seconds.
        """
        self.worker = worker
        self.watch = watch
        self.settle_time = settle_time
        self._watcher = None
        self.state = {"iterations": 0}
        # self.update_interval = 3_600  # not used
        self.run_interval_time = run_interval_time
        self.max_run_intervals = max_run_intervals
        self.update_db: bool = update_db
        self.force: bool = force
        self.additional_filters: Any = additional_filters
        self.add_check: bool = add_check
        # self._last_update = None
        self._sleep_interval = max(run_interval_time / 10, 1)
        self._last_run = None
        self._run_counter = 0

    def _setup(self):
        log.debug("setting up scheduler")
        self.worker.connect_to_db()
        if self.add_check:
            try:
                self.worker.check(
                    update_db=self.update_db,
                    force=self.force,
                    additional_filters=self.additional_filters,
                )
            except OeleoBusy as e:
                log.warning("%s; skipping the start-up check", e)
            except OeleoConnectionError as e:
                # The first run tries again, and may create a missing folder.
                log.error(
                    "Destination not available (%s); skipping the start-up check", e
                )
        # self._last_update = datetime.now()
        if self.watch:
            local = getattr(self.worker, "local_connector", None)
            if local is not None:
                self._watcher = make_watcher(
                    local.directory,
                    recursive=bool(getattr(self.worker, "subdirs", False)),
                    extensions=getattr(self.worker, "extension", None),
                )
        atexit.register(self._cleanup)

    def _stop_watcher(self):
        if self._watcher is not None:
            self._watcher.stop()
            self._watcher = None

    def _cleanup(self):
        self._stop_watcher()
        self.worker.close()

    def start(self):
        log.debug("SimpleScheduler *STARTED*")
        self._setup()
        closed_by_shutdown = False
        while True:
            self.state["iterations"] += 1
            log.debug(f"ITERATING ({self.state['iterations']})")

            try:
                self.worker.filter_local(additional_filters=self.additional_filters)
                self.worker.run()
            except OeleoConnectionError as e:
                log.error(
                    "Destination connection lost (%s); will retry next interval",
                    e,
                )
                self.worker.reporter.report(
                    f"Destination connection lost; retrying next interval ({e})"
                )
            except OeleoBusy as e:
                log.warning("%s; skipping this interval", e)
            except OeleoShutdown:
                log.info("Shutdown requested; stopping scheduler")
                closed_by_shutdown = True
                break
            self._last_run = datetime.now()
            self._run_counter += 1
            next_run_at = self._last_run + timedelta(seconds=self.run_interval_time)
            self.worker.reporter.update_metadata(
                last_run_at=self._last_run, next_run_at=next_run_at
            )

            if self._run_counter >= self.max_run_intervals:
                log.debug("-> BREAK")
                break

            used_time = 0.0
            poll_interval = 1.0
            self.worker.reporter.status("sleep")

            while used_time < self.run_interval_time:
                time.sleep(poll_interval)
                try:
                    self.worker.die_if_necessary()
                except OeleoShutdown:
                    log.info("Shutdown requested; stopping scheduler")
                    closed_by_shutdown = True
                    break
                if self._watcher is not None and self._watcher.ready(self.settle_time):
                    log.debug("Change detected in source folder; running early")
                    self.worker.reporter.update_metadata(next_run_at=datetime.now())
                    break
                if self.worker.reporter.consume_force_run():
                    log.debug("Force run requested; breaking sleep early")
                    self.worker.reporter.update_metadata(next_run_at=datetime.now())
                    break
                used_time = (datetime.now() - self._last_run).total_seconds()
                log.debug(f"slept for {used_time} s of {self.run_interval_time} s")
            if closed_by_shutdown:
                break
        atexit.unregister(self._cleanup)
        self._stop_watcher()
        # die_if_necessary already closed the worker on tray quit.
        if not closed_by_shutdown:
            self.worker.close()

    def _update_db(self):
        pass
