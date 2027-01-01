"""The tray icon in the real Windows notification area (no mocks of pystray).

Needs Windows, the `tray` extra and a desktop with a taskbar. Skipped without them,
unless OELEO_TRAY_TESTS=1 (as in CI), which makes that an error. The mouse pointer
moves while the tests run.
"""

import ctypes
import os
import sys
import time
from ctypes import wintypes
from unittest.mock import patch

import pytest

from oeleo import reporters
from oeleo.errors import OeleoConnectionError
from oeleo.reporters import LogAndTrayReporter
from oeleo.schedulers import SimpleScheduler
from oeleo.workers import simple_worker

REQUIRED = os.getenv("OELEO_TRAY_TESTS") == "1"

if not REQUIRED:
    if sys.platform != "win32":
        pytest.skip("The tray tests need Windows.", allow_module_level=True)
    pytest.importorskip("pystray")

user32 = ctypes.WinDLL("user32", use_last_error=True)
shell32 = ctypes.WinDLL("shell32", use_last_error=True)

WM_RBUTTONUP = 0x0205
WM_TRAY = 0x0400 + 11  # the message that pystray asks Windows to send for clicks
MN_GETHMENU = 0x01E1
MF_BYPOSITION = 0x0400
MF_GRAYED_OR_DISABLED = 0x0003
MENU_WINDOW_CLASS = "#32768"
MOUSE_LEFT_DOWN, MOUSE_LEFT_UP = 0x0002, 0x0004

user32.FindWindowW.restype = wintypes.HWND
user32.FindWindowW.argtypes = (wintypes.LPCWSTR, wintypes.LPCWSTR)
user32.SendMessageW.restype = ctypes.c_ssize_t
user32.SendMessageW.argtypes = (
    wintypes.HWND,
    wintypes.UINT,
    wintypes.WPARAM,
    wintypes.LPARAM,
)
user32.PostMessageW.argtypes = user32.SendMessageW.argtypes
user32.GetMenuItemCount.argtypes = (wintypes.HMENU,)
user32.GetMenuStringW.argtypes = (
    wintypes.HMENU,
    wintypes.UINT,
    wintypes.LPWSTR,
    ctypes.c_int,
    wintypes.UINT,
)
user32.GetMenuState.argtypes = (wintypes.HMENU, wintypes.UINT, wintypes.UINT)
user32.GetMenuItemRect.argtypes = (
    wintypes.HWND,
    wintypes.HMENU,
    wintypes.UINT,
    ctypes.POINTER(wintypes.RECT),
)
WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)


class NOTIFYICONIDENTIFIER(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("hWnd", wintypes.HWND),
        ("uID", wintypes.UINT),
        ("guidItem", ctypes.c_byte * 16),
    ]


def wait_for(condition, what, timeout=10.0):
    """Return the first true value of condition(), or fail."""
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if value := condition():
            return value
        time.sleep(0.05)
    pytest.fail(f"Timed out waiting for {what}")


def in_notification_area(hwnd) -> bool:
    """Ask Windows whether the taskbar has an icon that belongs to this window."""
    icon_id = NOTIFYICONIDENTIFIER(hWnd=hwnd, uID=0)
    icon_id.cbSize = ctypes.sizeof(icon_id)
    rect = wintypes.RECT()
    return (
        shell32.Shell_NotifyIconGetRect(ctypes.byref(icon_id), ctypes.byref(rect)) == 0
    )


def open_menus() -> list[int]:
    """Windows of the menus that are open in this process (a submenu has its own)."""
    found = []

    def collect(hwnd, _):
        name = ctypes.create_unicode_buffer(32)
        user32.GetClassNameW(wintypes.HWND(hwnd), name, 32)
        pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(wintypes.HWND(hwnd), ctypes.byref(pid))
        if (
            name.value == MENU_WINDOW_CLASS
            and pid.value == os.getpid()
            and user32.IsWindowVisible(wintypes.HWND(hwnd))
        ):
            found.append(hwnd)
        return True

    user32.EnumWindows(WNDENUMPROC(collect), 0)
    return found


def menu_items(menu_window) -> dict[str, tuple[int, bool]]:
    """Text of each item in an open menu, with its position and if it is enabled."""
    hmenu = user32.SendMessageW(menu_window, MN_GETHMENU, 0, 0)
    items = {}
    for i in range(user32.GetMenuItemCount(hmenu)):
        text = ctypes.create_unicode_buffer(256)
        user32.GetMenuStringW(hmenu, i, text, 256, MF_BYPOSITION)
        state = user32.GetMenuState(hmenu, i, MF_BYPOSITION)
        items[text.value] = (i, not state & MF_GRAYED_OR_DISABLED)
    return items


def click(menu_window, text):
    """Move the mouse to an item in an open menu and press the left button."""
    position, _ = menu_items(menu_window)[text]
    hmenu = user32.SendMessageW(menu_window, MN_GETHMENU, 0, 0)
    rect = wintypes.RECT()
    assert user32.GetMenuItemRect(None, hmenu, position, ctypes.byref(rect))
    x, y = (rect.left + rect.right) // 2, (rect.top + rect.bottom) // 2
    assert user32.SetCursorPos(x, y)
    time.sleep(0.2)
    user32.mouse_event(MOUSE_LEFT_DOWN, 0, 0, 0, 0)
    user32.mouse_event(MOUSE_LEFT_UP, 0, 0, 0, 0)


class Tray:
    """A tray reporter, and what a user can see and do with its icon."""

    def __init__(self):
        self.reporter = LogAndTrayReporter()
        self.icon = self.reporter.icon
        wait_for(lambda: self.icon.visible, "the icon")
        self.hwnd = self.icon._hwnd

    def open_menu(self):
        """Right-click the icon: send what Windows sends to the program then."""
        user32.PostMessageW(self.hwnd, WM_TRAY, 0, WM_RBUTTONUP)
        return wait_for(open_menus, "the menu")[0]

    def choose(self, *path):
        """Open the menu and click an item, by way of its submenus."""
        window = self.open_menu()
        for depth, text in enumerate(path, start=1):
            click(window, text)
            if depth < len(path):
                windows = wait_for(
                    lambda depth=depth: len(w := open_menus()) > depth and w,
                    "the submenu",
                )
                window = next(w for w in windows if path[depth] in menu_items(w))
        wait_for(lambda: not open_menus(), "the menu to close")


@pytest.fixture(scope="module", autouse=True)
def taskbar():
    if user32.FindWindowW("Shell_TrayWnd", None):
        return
    if REQUIRED:
        pytest.fail("There is no taskbar.")
    pytest.skip("There is no taskbar.")


@pytest.fixture
def tray():
    tray = Tray()
    yield tray
    tray.reporter.close(silent=True)


def test_icon_is_shown_and_removed():
    tray = Tray()
    assert in_notification_area(tray.hwnd)
    tray.reporter.close(silent=True)
    wait_for(lambda: not in_notification_area(tray.hwnd), "the icon to go away")
    tray.reporter.icon_thread.join(timeout=5)
    assert not tray.reporter.icon_thread.is_alive()


def test_icon_is_ready_when_the_reporter_is(tmp_path):
    """Otherwise the first notification ("oeleo started") is lost."""
    reporter = LogAndTrayReporter()
    try:
        assert in_notification_area(reporter.icon._hwnd)
    finally:
        reporter.close(silent=True)


def test_tooltip_and_colour_follow_the_status(tray):
    tray.reporter.status("run")
    wait_for(lambda: tray.icon.title.startswith("oeleo - run ("), "the tooltip")
    red = tray.reporter.icon_image["run"]
    wait_for(lambda: tray.icon.icon is red, "the colour")


def test_icon_is_only_sent_to_windows_when_it_changes(tray):
    """Each time, pystray writes the image to a temporary file."""
    tray.reporter.status("sleep")
    time.sleep(0.5)
    with patch.object(tray.icon, "_update_icon", wraps=tray.icon._update_icon) as sent:
        time.sleep(1)
        assert sent.call_count == 0
        tray.reporter.status("run")
        wait_for(lambda: sent.call_count, "the new icon")


def test_menu_shows_the_current_status(tray):
    tray.reporter.status("sleep")
    tray.reporter.update_metadata(last_run_at=tray.reporter.last_status_at)
    time.sleep(0.5)
    window = tray.open_menu()
    items = menu_items(window)
    click(window, "oeleo")  # does nothing, but closes the menu
    assert "Status: sleep" in items
    assert not any(text == "Last run: n/a" for text in items)
    assert [text for text, (_, enabled) in items.items() if enabled] == [
        "oeleo",
        "Force run",
        "Open log",
        "Quit",
    ]


def test_status_change_while_the_menu_is_open(tray):
    window = tray.open_menu()
    tray.reporter.status("run")
    time.sleep(0.5)
    click(window, "Force run")
    wait_for(tray.reporter.consume_force_run, "the forced run")


def test_choose_force_run(tray):
    tray.choose("Force run")
    wait_for(tray.reporter.consume_force_run, "the forced run")
    assert tray.reporter.consume_force_run() is False


def test_choose_open_log(tray, tmp_path):
    log_file = tmp_path / "oeleo.log"
    log_file.write_text("x")
    with (
        patch.object(reporters, "get_log_path", return_value=log_file),
        patch.object(reporters.os, "startfile") as startfile,
    ):
        tray.choose("Open log")
        wait_for(lambda: startfile.called, "the log")
    startfile.assert_called_once_with(log_file)


def test_choose_not_to_quit(tray):
    tray.choose("Quit", "No")
    time.sleep(0.5)
    assert tray.reporter.should_die() is False


@pytest.mark.parametrize("length", [20, 255, 256, 2000])
def test_notifications_of_any_length(tray, length):
    """Windows takes 255 characters; an error with two long paths has more."""
    tray.reporter.notify("x" * length, title="error")


def test_long_connection_error_is_not_replaced_by_a_tray_error(tray, tmp_path):
    missing = tmp_path / "missing" / ("x" * 100)
    worker = simple_worker(
        db_name=":memory:",
        base_directory_from=tmp_path,
        base_directory_to=missing,
        extension=".res",
        reporter=tray.reporter,
    )
    worker.connect_to_db()
    with pytest.raises(OeleoConnectionError):
        worker.run()
    worker.bookkeeper.close()


def test_scheduler_runs_on_request_and_stops_from_the_menu(tray, tmp_path):
    """The whole way: first run, Force run, then Quit, all from the tray."""
    src, dst = tmp_path / "from", tmp_path / "to"
    src.mkdir()
    dst.mkdir()
    (src / "first.res").write_text("cell 1")
    worker = simple_worker(
        db_name=str(tmp_path / "db.sqlite"),
        base_directory_from=src,
        base_directory_to=dst,
        extension=".res",
        reporter=tray.reporter,
    )
    scheduler = SimpleScheduler(worker, run_interval_time=3600)
    thread = reporters.Thread(target=scheduler.start, daemon=True)
    thread.start()
    wait_for((dst / "first.res").exists, "the first run")

    (src / "second.res").write_text("cell 2")
    wait_for(lambda: tray.reporter.status_message == "sleep", "the end of the run")
    tray.choose("Force run")
    wait_for((dst / "second.res").exists, "the forced run")

    wait_for(lambda: tray.reporter.status_message == "sleep", "the end of the run")
    tray.choose("Quit", "Yes - shut down oeleo!")
    thread.join(timeout=20)
    assert not thread.is_alive()
    wait_for(lambda: not in_notification_area(tray.hwnd), "the icon to go away")
