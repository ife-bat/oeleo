"""Errors that must reach the caller instead of being logged and swallowed."""

from pathlib import Path
from unittest.mock import patch

import pytest

from oeleo.errors import OeleoConnectionError, OeleoShutdown
from oeleo.reporters import LogReporter, Reporter
from oeleo.workers import simple_worker


class StoppableReporter(LogReporter):
    """A log reporter whose stop button we can press from the test."""

    stop = False

    def should_die(self) -> bool:
        return self.stop


def _worker(tmp_path: Path, n_files: int = 3, **kwargs):
    src, dst = tmp_path / "from", tmp_path / "to"
    src.mkdir()
    dst.mkdir()
    for i in range(n_files):
        (src / f"file_{i}.xyz").write_text(str(i))
    w = simple_worker(
        db_name=str(tmp_path / "db.sqlite"),
        base_directory_from=src,
        base_directory_to=dst,
        extension=".xyz",
        **kwargs,
    )
    w.connect_to_db()
    w.filter_local()
    return w, dst


def test_shutdown_during_run_stops_the_run(tmp_path):
    reporter = StoppableReporter()
    w, dst = _worker(tmp_path, reporter=reporter)
    real_move = w.external_connector.move_func

    def move_then_press_stop(*args, **kwargs):
        reporter.stop = True
        return real_move(*args, **kwargs)

    with patch.object(w.external_connector, "move_func", move_then_press_stop):
        with pytest.raises(OeleoShutdown):
            w.run()

    assert len(list(dst.iterdir())) == 1


@pytest.mark.parametrize("reporter_class", [LogReporter, Reporter])
def test_progress_does_not_swallow_errors(reporter_class):
    with pytest.raises(OeleoConnectionError):
        with reporter_class().progress():
            raise OeleoConnectionError("gone")


def test_check_does_not_retry_programming_errors(tmp_path):
    w, _ = _worker(tmp_path, n_files=1)
    with patch.object(w.checker, "check", side_effect=TypeError("bug")) as check:
        with pytest.raises(TypeError):
            w._check_local(w.file_names[0], sleep_time=0)
    assert check.call_count == 1


def test_check_retries_os_errors(tmp_path):
    w, _ = _worker(tmp_path, n_files=1)
    f = w.file_names[0]
    results = [OSError("locked"), {"checksum": "abc"}]
    with patch.object(w.checker, "check", side_effect=results):
        assert w._check_local(f, sleep_time=0) == {"checksum": "abc"}


def test_unexpected_error_for_one_file_does_not_stop_the_others(tmp_path, caplog):
    w, dst = _worker(tmp_path, n_files=2)
    real_move = w.external_connector.move_func
    calls = []

    def fail_first(path, *args, **kwargs):
        calls.append(path)
        if len(calls) == 1:
            raise ValueError("unexpected")
        return real_move(path, *args, **kwargs)

    with patch.object(w.external_connector, "move_func", fail_first):
        w.run()

    assert len(list(dst.iterdir())) == 1
    assert "Traceback" in caplog.text or any(r.exc_info for r in caplog.records)
