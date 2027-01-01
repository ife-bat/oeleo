"""Reporters: console/log output, the tray icon and force-run requests."""

import logging
import os
import subprocess
import sys
from datetime import datetime
from unittest.mock import MagicMock, patch

import pytest

from oeleo import reporters
from oeleo.reporters import LogAndTrayReporter, LogReporter, NullProgress, Reporter


def test_log_reporter_logs_text_but_not_progress_marks(caplog):
    caplog.set_level(logging.INFO, logger="oeleo")
    r = LogReporter()
    r.report("copied 3 files")
    r.report("o")
    assert "copied 3 files" in caplog.text
    assert [rec.message for rec in caplog.records] == ["copied 3 files"]


def test_reporter_prints_and_logs(caplog, capsys):
    caplog.set_level(logging.INFO, logger="oeleo")
    r = Reporter()
    r.report("hello")
    r.report(".", same_line=True)
    assert "hello" in capsys.readouterr().out
    assert [rec.message for rec in caplog.records] == ["hello"]


@pytest.mark.parametrize("reporter_class", [LogReporter, Reporter])
def test_force_run_is_consumed_once(reporter_class):
    r = reporter_class()
    assert r.consume_force_run() is False
    r.request_force_run()
    assert r.consume_force_run() is True
    assert r.consume_force_run() is False


@pytest.mark.parametrize("reporter_class", [LogReporter, Reporter])
def test_plain_reporters_never_ask_to_stop(reporter_class):
    assert reporter_class().should_die() is False


def test_progress_without_rich_is_a_no_op():
    r = Reporter()
    r.Progress = None
    with r.progress() as p:
        assert isinstance(p, NullProgress)
        task = p.add_task("x", total=None)
        p.remove_task(task)


# ------------------------------------------------------------------ tray


@pytest.fixture
def tray():
    """A tray reporter with pystray and its threads replaced by mocks."""
    fake_pystray = MagicMock()
    with (
        patch.dict(sys.modules, {"pystray": fake_pystray, "PIL": MagicMock()}),
        patch.object(reporters, "Thread", MagicMock()),
        patch.object(reporters.time, "sleep"),
    ):
        r = LogAndTrayReporter()
        yield r, fake_pystray.Icon.return_value


def test_a_run_without_tray_does_not_import_the_tray_libraries(tmp_path):
    """Loading them is slow on a new install, and fails without a display."""
    for name in ("pystray", "PIL"):
        (tmp_path / f"{name}.py").write_text(f"raise RuntimeError('{name} loaded')")
    env = {**os.environ, "PYTHONPATH": str(tmp_path)}
    result = subprocess.run(
        [sys.executable, "-c", "import oeleo.workers, oeleo.schedulers"],
        env=env,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr


@pytest.mark.parametrize("missing", ["pystray", "PIL"])
def test_tray_without_its_libraries_still_works(missing):
    modules = {"pystray": MagicMock(), "PIL": MagicMock(), missing: None}
    with patch.dict(sys.modules, modules):  # None: import fails
        r = LogAndTrayReporter()
    assert r.icon is None
    r.notify("nothing to show")
    r.close()


def test_tray_status_and_labels(tray):
    r, _icon = tray
    assert r._status_label(None) == "Status: idle"
    assert r._last_update_label(None) == "Last update: n/a"

    r.status("run")
    r.update_metadata(
        last_run_at=datetime(2026, 1, 2, 3, 4, 5),
        next_run_at=datetime(2026, 1, 2, 4, 4, 5),
    )

    assert r._status_label(None) == "Status: run"
    assert r._last_update_label(None).startswith("Last update: 20")
    assert r._last_run_label(None) == "Last run: 2026-01-02 03:04:05"
    assert r._next_run_label(None) == "Next run: 2026-01-02 04:04:05"
    r.status("")
    assert r.status_message == "oeleo"


def test_tray_quit_asks_the_worker_to_stop(tray):
    r, _icon = tray
    assert r.should_die() is False
    r._on_quit_clicked(None, None)
    assert r.should_die() is True


def test_tray_force_run(tray):
    r, icon = tray
    r._on_force_run_clicked(None, None)
    assert r.consume_force_run() is True
    icon.notify.assert_called_with("Force run requested")


def test_tray_close_is_idempotent(tray):
    r, icon = tray
    r.close()
    r.close()
    icon.stop.assert_called_once()


def test_tray_open_log_when_missing(tray, tmp_path):
    r, icon = tray
    with patch.object(reporters, "get_log_path", return_value=tmp_path / "none.log"):
        r._on_open_log_clicked(None, None)
    icon.notify.assert_called_with("Log file not found")


def test_tray_open_log_failure_is_reported(tray, tmp_path):
    r, icon = tray
    log_file = tmp_path / "oeleo.log"
    log_file.write_text("x")
    with (
        patch.object(reporters, "get_log_path", return_value=log_file),
        patch.object(reporters.sys, "platform", "linux"),
        patch.object(reporters.subprocess, "run", side_effect=OSError("no viewer")),
    ):
        r._on_open_log_clicked(None, None)
    icon.notify.assert_called_with("Failed to open log file")


def test_tray_icon_updates_stop_when_the_icon_is_closed(tray):
    r, icon = tray
    updates = []

    def close_during_update(_seconds):
        updates.append(icon.title)
        r.icon = None  # what close() does while the update thread runs

    with patch("oeleo.reporters.time.sleep", side_effect=close_during_update):
        r._update_icon()  # returns instead of raising AttributeError

    assert len(updates) == 1


def test_tray_menu_is_updated_when_the_status_changes(tray):
    r, icon = tray
    rounds = iter(["same", "run", "same", "stop"])

    def next_round(_seconds):
        step = next(rounds)
        if step == "run":
            r.status("run")
        elif step == "stop":
            r.icon = None

    with patch("oeleo.reporters.time.sleep", side_effect=next_round):
        r._update_icon()

    assert icon.update_menu.call_count == 2  # at the start and for "run"
    assert icon.icon is r.icon_image["run"]


def test_tray_notification_is_cut_to_what_windows_takes(tray):
    r, icon = tray
    r.notify("x" * 300)
    text = icon.notify.call_args.args[0]
    assert len(text) == 255
    assert text.endswith("x…")


def test_tray_does_not_wait_for_an_icon_that_failed(tray, caplog):
    r, icon = tray
    icon.visible = False
    r.icon_thread.is_alive.return_value = False
    r._wait_until_visible()
    assert "could not be shown" in caplog.text
