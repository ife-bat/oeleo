"""Only one oeleo run at a time per database (found in the Azure lab).

Two runs on one database at once (the SYSTEM task and a manual `oeleo run`)
copied the same file twice, failed with "UNIQUE constraint failed" and forked
the transfer log's hash chain.
"""

import subprocess
import sys
import textwrap
import time

import pytest

from oeleo import cli
from oeleo.errors import OeleoBusy
from oeleo.locking import RunLock, lock_path_for
from oeleo.schedulers import SimpleScheduler
from oeleo.workers import simple_worker


@pytest.fixture
def dirs(tmp_path):
    src, dst = tmp_path / "from", tmp_path / "to"
    src.mkdir()
    dst.mkdir()
    (src / "a.res").write_text("data")
    return src, dst, tmp_path / "oeleo.db"


def _worker(dirs, **kwargs):
    src, dst, db = dirs
    return simple_worker(
        db_name=str(db),
        base_directory_from=src,
        base_directory_to=dst,
        extension=".res",
        **kwargs,
    )


def test_second_lock_on_same_file_is_refused(tmp_path):
    path = tmp_path / "x.lock"
    first, second = RunLock(path), RunLock(path)
    assert first.acquire()
    assert not second.acquire()
    first.release()
    assert second.acquire()
    second.release()


def test_lock_file_sits_next_to_the_database(tmp_path):
    assert lock_path_for(tmp_path / "oeleo.db") == tmp_path / "oeleo.db.lock"
    assert lock_path_for(":memory:") is None


def test_lock_held_by_another_process_blocks_a_run(dirs):
    src, dst, db = dirs
    holder = textwrap.dedent(
        f"""
        import sys, time
        from oeleo.locking import RunLock
        lock = RunLock(r"{lock_path_for(db)}")
        assert lock.acquire()
        print("locked", flush=True)
        sys.stdin.readline()   # hold the lock until the test closes stdin
        """
    )
    p = subprocess.Popen(
        [sys.executable, "-c", holder],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
    )
    try:
        assert p.stdout.readline().strip() == "locked"
        worker = _worker(dirs)
        worker.connect_to_db()
        worker.filter_local()
        with pytest.raises(OeleoBusy):
            worker.run()
        assert not (dst / "a.res").exists()
    finally:
        p.stdin.close()
        p.wait(timeout=30)

    # The lock is gone with the process (no stale lock file to clean up).
    worker.run()
    assert (dst / "a.res").read_text() == "data"


def test_check_is_locked_too(dirs):
    src, dst, db = dirs
    worker = _worker(dirs)
    worker.connect_to_db()
    worker.filter_local()
    lock = RunLock(lock_path_for(db))
    assert lock.acquire()
    try:
        with pytest.raises(OeleoBusy):
            worker.check(update_db=True)
    finally:
        lock.release()


def test_dry_run_takes_no_lock(dirs):
    src, dst, db = dirs
    lock = RunLock(lock_path_for(db))
    assert lock.acquire()
    try:
        worker = _worker(dirs, dry_run=True)
        worker.connect_to_db()
        worker.filter_local()
        worker.run()  # does not raise
    finally:
        lock.release()


def test_cli_run_says_busy_and_returns_3(dirs, monkeypatch, capsys):
    src, dst, db = dirs
    monkeypatch.setenv("OELEO_BASE_DIR_FROM", str(src))
    monkeypatch.setenv("OELEO_BASE_DIR_TO", str(dst))
    monkeypatch.setenv("OELEO_DB_NAME", str(db))
    monkeypatch.setenv("OELEO_FILTER_EXTENSION", ".res")
    monkeypatch.setenv("OELEO_LOG_DIR", str(db.parent))
    lock = RunLock(lock_path_for(db))
    assert lock.acquire()
    try:
        assert cli.main(["run"]) == 3
    finally:
        lock.release()
    # Said once on screen, and kept in the log for runs nobody watches.
    assert capsys.readouterr().err.count("another oeleo run") == 1
    log_text = (db.parent / "oeleo.log").read_text()
    assert "another oeleo run" in log_text
    assert "exit code 3" in log_text
    assert not (dst / "a.res").exists()


def test_scheduler_skips_a_busy_pass_and_goes_on(dirs):
    src, dst, db = dirs
    worker = _worker(dirs)
    lock = RunLock(lock_path_for(db))
    assert lock.acquire()
    try:
        s = SimpleScheduler(worker, run_interval_time=0.05, max_run_intervals=1)
        start = time.monotonic()
        s.start()  # must not raise
        assert time.monotonic() - start < 30
    finally:
        lock.release()
    assert not (dst / "a.res").exists()
