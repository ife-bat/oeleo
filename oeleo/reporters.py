import logging
import os
import subprocess
import sys
import time
from contextlib import contextmanager
from datetime import datetime
from threading import Thread
from typing import Any, Protocol

try:
    from rich.progress import Progress as RichProgress
    from rich.progress import SpinnerColumn, TextColumn
except ImportError:  # rich is optional: progress display is then skipped
    TextColumn = SpinnerColumn = RichProgress = None  # type: ignore[misc,assignment]

from oeleo.console import simple_console
from oeleo.utils import get_log_path

# used for same_line reporting in Reporter.report
NOT_LOGGED = ["\n", "\r", "\r\n", "", " ", " .", ".", "-", "o", "v", "!"]

# The longest texts that Windows takes for a tray icon. pystray fails on longer ones.
MAX_NOTIFICATION_LENGTH = 255
MAX_TOOLTIP_LENGTH = 127

WM_RBUTTONUP = 0x0205  # Windows' message for a right-click

log = logging.getLogger("oeleo")


def shorten(text: str, max_length: int) -> str:
    """Cut a text that is too long, and show that with an ellipsis."""
    return text if len(text) <= max_length else text[: max_length - 1] + "…"


def create_icon(width, height, color1, color2):
    from PIL import Image, ImageDraw

    image = Image.new("RGB", (width, height), color1)
    dc = ImageDraw.Draw(image)
    dc.ellipse(
        (
            (width // 6, height // 6),
            (5 * width // 6, 5 * height // 6),
        ),
        fill=color2,
    )
    dc.ellipse(
        (
            (2 * width // 6, 2 * height // 6),
            (4 * width // 6, 4 * height // 6),
        ),
        fill=color1,
    )

    return image


def _icon_class():
    """pystray's icon, with a menu that is up to date when it opens on Windows.

    pystray only rebuilds the menu after a click in it, so the status and the run
    times would be old. Rebuilding it from another thread can destroy an open menu.
    """
    import pystray

    class TrayIcon(pystray.Icon):
        def _on_notify(self, wparam, lparam):  # called by pystray on Windows only
            if lparam == WM_RBUTTONUP:
                self.update_menu()
            super()._on_notify(wparam, lparam)

    return TrayIcon


class NullProgress:
    """A progress tracker that does nothing at all."""

    def __init__(self, *args, **kwargs): ...

    def __enter__(self): ...

    def __exit__(self, *args, **kwargs): ...

    def update(self, *args, **kwargs): ...

    def close(self, *args, **kwargs): ...

    def add_task(self, *args, **kwargs): ...

    def remove_task(self, *args, **kwargs): ...


class ReporterBase(Protocol):
    """Reporter base class.

    Reporters are used in the workers for communicating to the user. Schedulers can tap
    into the workers reporter and both modify the output or send additional output to the user.
    """

    layout: Any = None
    lines: list | None = None

    Progress: Any = NullProgress

    def report(self, status, events=None, same_line=False, replace_line=False): ...

    def status(self, status: str): ...

    def clear(self): ...

    def close(self): ...

    # Set by request_force_run (tray menu, status page), read by the scheduler.
    _force_run_requested: bool = False

    def should_die(self) -> bool:
        """True when the user asked oeleo to stop (only the tray reporter can)."""
        return False

    def request_force_run(self):
        self._force_run_requested = True

    def consume_force_run(self) -> bool:
        if self._force_run_requested:
            self._force_run_requested = False
            return True
        return False

    def notify(self, status: str, title: str | None = None):
        pass

    def update_metadata(
        self, last_run_at: datetime | None = None, next_run_at: datetime | None = None
    ):
        pass

    @contextmanager
    def progress(self, *args, **kwargs):
        if self.Progress is None:
            yield NullProgress()
            return
        with self.Progress(*args, **kwargs) as p:
            yield p


class LogReporter(ReporterBase):
    """Minimal reporter that only writes to the log."""

    @staticmethod
    def report(status, *args, **kwargs):
        """Report status."""

        if status not in NOT_LOGGED:
            log.info(status)

    def clear(self):
        pass

    def status(self, status: str):
        log.debug(f"STATUS: {status}")

    def notify(self, status: str, title: str | None = None):
        log.debug(f"NOTIFICATION: {status}")

    def close(self):
        pass

    def update_metadata(
        self, last_run_at: datetime | None = None, next_run_at: datetime | None = None
    ):
        pass


class LogAndTrayReporter(ReporterBase):
    """Reporter with a system tray icon that also writes to the log."""

    def __init__(self):
        self.status_message = ""
        self.last_status_at = None
        self.last_run_at = None
        self.next_run_at = None
        self.icon_state = False
        self.icon_image = None
        self.icon = None
        self.icon_thread = None
        self.icon_update_thread = None
        self.kill_me = False
        self._force_run_requested = False
        self.create_tray_icon("oeleo")

    def _on_action_clicked(self, icon, item):
        # insert code here, e.g.
        log.debug(f"ACTION: {item}-{icon}@{time.ctime()}")
        log.debug(f"STATUS: {self.status_message}@{time.ctime()}")

    def _on_quit_clicked(self, icon, item):
        self.kill_me = True

    def _on_open_log_clicked(self, icon, item):
        log_path = get_log_path()
        if not log_path.exists():
            self.notify("Log file not found", title="oeleo")
            return

        try:
            if sys.platform.startswith("win"):
                os.startfile(log_path)  # type: ignore[attr-defined]
            elif sys.platform == "darwin":
                subprocess.run(["open", str(log_path)], check=False)
            else:
                subprocess.run(["xdg-open", str(log_path)], check=False)
        except OSError as exc:
            log.error(f"Failed to open log file: {exc}")
            self.notify("Failed to open log file", title="oeleo")

    def _on_force_run_clicked(self, icon, item):
        self._force_run_requested = True
        log.debug("Force run requested from tray")
        self.notify("Force run requested", title="oeleo")

    def _update_icon(self):
        """Keep the icon and its tooltip up to date (runs in a thread)."""
        shown_image = None
        # close() clears self.icon while this thread runs, so use one reference.
        while (icon := self.icon) is not None:
            # Only send a new image: pystray writes each one to a temporary file.
            image = self.icon_image.get(self.status_message) or self.icon_image["oeleo"]
            if image is not shown_image:
                icon.icon = shown_image = image
            icon.title = shorten(self._tooltip(), MAX_TOOLTIP_LENGTH)
            time.sleep(0.1)

    def _tooltip(self) -> str:
        status = self.status_message or "idle"
        if self.last_status_at is None:
            return f"oeleo - {status}"
        return f"oeleo - {status} ({self._format_time(self.last_status_at)})"

    def _make_all_icons(self):
        self.icon_image = {
            "oeleo": create_icon(64, 64, "black", "white"),
            "run": create_icon(64, 64, "black", "red"),
            "check": create_icon(64, 64, "white", "green"),
            "finished": create_icon(64, 64, "black", "white"),
            "sleep": create_icon(64, 64, "black", "blue"),
        }

    @staticmethod
    def _left_click_action(icon, item):
        pass

    def create_tray_icon(self, name="oeleo"):
        log.debug("Creating tray icon")
        # Imported here, not at the top: runs without a tray icon must not load
        # pystray and Pillow (slow on a new install, and they need a display).
        try:
            import pystray

            self._make_all_icons()  # imports Pillow
        except ImportError:
            self.icon = None
            return
        self.icon = _icon_class()(
            name,
            self.icon_image["oeleo"],
            menu=pystray.Menu(
                pystray.MenuItem(text=name, action=None, default=True),
                pystray.MenuItem(self._status_label, None, enabled=False),
                pystray.MenuItem(self._last_update_label, None, enabled=False),
                pystray.MenuItem(self._last_run_label, None, enabled=False),
                pystray.MenuItem(self._next_run_label, None, enabled=False),
                pystray.MenuItem("Force run", self._on_force_run_clicked),
                pystray.MenuItem("Open log", self._on_open_log_clicked),
                pystray.MenuItem(
                    "Quit",
                    pystray.Menu(
                        pystray.MenuItem(
                            "No",
                            None,
                            checked=None,
                            default=True,
                        ),
                        pystray.MenuItem(
                            "Yes - shut down oeleo!",
                            self._on_quit_clicked,
                            checked=None,
                        ),
                    ),
                ),
            ),
        )
        self.icon_thread = Thread(target=self.icon.run)
        self.icon_thread.daemon = True
        self.icon_thread.start()
        self._wait_until_visible()
        self.icon_update_thread = Thread(target=self._update_icon)
        self.icon_update_thread.daemon = True
        self.icon_update_thread.start()

    def _wait_until_visible(self, timeout: float = 5.0):
        """Wait for the icon, since Windows drops notifications sent before that."""
        end = time.monotonic() + timeout
        while not self.icon.visible and time.monotonic() < end:
            if not self.icon_thread.is_alive():
                log.warning("The tray icon could not be shown")
                return
            time.sleep(0.01)

    def _format_time(self, value: datetime) -> str:
        return value.strftime("%Y-%m-%d %H:%M:%S")

    def _status_label(self, item):
        status = self.status_message or "idle"
        return f"Status: {status}"

    def _last_update_label(self, item):
        if self.last_status_at is None:
            return "Last update: n/a"
        return f"Last update: {self._format_time(self.last_status_at)}"

    def _last_run_label(self, item):
        if self.last_run_at is None:
            return "Last run: n/a"
        return f"Last run: {self._format_time(self.last_run_at)}"

    def _next_run_label(self, item):
        if self.next_run_at is None:
            return "Next run: n/a"
        return f"Next run: {self._format_time(self.next_run_at)}"

    @staticmethod
    def report(status, *args, **kwargs):
        """Report status."""

        if status not in NOT_LOGGED:
            log.info(status)

    def notify(self, status, title=None):
        if self.icon is not None:
            self.icon.notify(shorten(str(status), MAX_NOTIFICATION_LENGTH))
            time.sleep(0.1)

    def status(self, status: str):
        if status:
            message = f"{status}"
        else:
            message = "oeleo"
        self.status_message = message
        self.last_status_at = datetime.now()

    def clear(self):
        # TODO: implement clearing tray
        pass

    def close(self, silent=False):
        if self.icon is None:
            return
        icon = self.icon
        self.icon = None  # idempotent if close() runs again after tray quit
        self.icon_update_thread.join(timeout=1)  # no updates on a stopped icon
        if not silent:
            icon.notify("oeleo finished for now.")
            time.sleep(4)
            icon.remove_notification()
        icon.stop()

    def should_die(self) -> bool:
        return self.kill_me

    def update_metadata(
        self, last_run_at: datetime | None = None, next_run_at: datetime | None = None
    ):
        if last_run_at is not None:
            self.last_run_at = last_run_at
        if next_run_at is not None:
            self.next_run_at = next_run_at


class Reporter(ReporterBase):
    """Minimal reporter that uses console for outputs."""

    layout = None

    Progress = RichProgress  # None when rich is not installed

    @staticmethod
    def report(status, same_line=False, **kwargs):
        """Report status to the user."""

        if same_line:
            simple_console.print(status, end="")
            if status not in NOT_LOGGED:
                log.info(status)
        else:
            # Print file names as they are: no [markup], no line breaks (rich).
            simple_console.print(status, markup=False, soft_wrap=True)
            log.info(status)

    def clear(self):
        pass

    @contextmanager
    def progress(self, *args, **kwargs):
        if self.Progress is None:
            yield NullProgress()
            return
        with self.Progress(
            SpinnerColumn(),
            TextColumn("[progress.description]{task.description}"),
            transient=True,
        ) as p:
            yield p

    def close(self):
        pass

    def status(self, status: str):
        pass

    def notify(self, status: str, title: str | None = None):
        pass

    def update_metadata(
        self, last_run_at: datetime | None = None, next_run_at: datetime | None = None
    ):
        pass
