"""Log in to a Windows network share before copying to it.

The installed scheduled task runs as SYSTEM. On a PC that is not in the
server's domain (common for instrument PCs), SYSTEM reaches a share as an
anonymous computer account and a password-protected share refuses it. Found in
the Azure lab (Dec 2026): storing the password with ``cmdkey`` does not help
SYSTEM, while ``net use`` in the SYSTEM session works but is gone after a
reboot.

So oeleo logs in itself, before every run, when ``OELEO_SHARE_USERNAME`` is set
(password in ``OELEO_SHARE_PASSWORD``, kept in ``config\\secrets.env``). That
survives reboots without an extra startup task. The connection is made with
the Windows API (``WNetAddConnection2W``), so the password never appears on a
command line, and it is temporary (not remembered as a mapped drive).
"""

import logging
import sys
from pathlib import PureWindowsPath

from oeleo.errors import OeleoConnectionError

log = logging.getLogger("oeleo")

# Windows error codes that mean "already connected": fine for us.
_ALREADY_CONNECTED = {
    85,  # ERROR_ALREADY_ASSIGNED
    1219,  # ERROR_SESSION_CREDENTIAL_CONFLICT: connected with other credentials
}


def share_root(path) -> str | None:
    r"""Return ``\\server\share`` for a UNC path, or None for any other path.

    Examples:
        >>> share_root(r"\\server\raw\cycler-3")
        '\\\\server\\raw'
        >>> share_root(r"C:\data") is None
        True
    """
    text = str(path).replace("/", "\\")
    if not text.startswith("\\\\"):
        return None
    anchor = PureWindowsPath(text).anchor.rstrip("\\")
    return anchor if anchor.count("\\") == 3 else None


def connect_share(root: str, username: str, password: str | None) -> None:
    r"""Connect this process's logon session to ``root`` (``\\server\share``).

    Does nothing outside Windows. Already being connected is not an error.

    Raises:
        OeleoConnectionError: Windows refused the login (wrong password,
            unknown server, ...). The message includes Windows' reason.
    """
    if sys.platform != "win32":
        log.debug(f"share login for {root} skipped: not on Windows")
        return

    import ctypes
    from ctypes import wintypes

    class NETRESOURCEW(ctypes.Structure):
        _fields_ = [
            ("dwScope", wintypes.DWORD),
            ("dwType", wintypes.DWORD),
            ("dwDisplayType", wintypes.DWORD),
            ("dwUsage", wintypes.DWORD),
            ("lpLocalName", wintypes.LPWSTR),
            ("lpRemoteName", wintypes.LPWSTR),
            ("lpComment", wintypes.LPWSTR),
            ("lpProvider", wintypes.LPWSTR),
        ]

    RESOURCETYPE_DISK = 1
    CONNECT_TEMPORARY = 4

    resource = NETRESOURCEW()
    resource.dwType = RESOURCETYPE_DISK
    resource.lpRemoteName = root
    mpr = ctypes.WinDLL("mpr")
    mpr.WNetAddConnection2W.argtypes = [
        ctypes.POINTER(NETRESOURCEW),
        wintypes.LPCWSTR,
        wintypes.LPCWSTR,
        wintypes.DWORD,
    ]
    mpr.WNetAddConnection2W.restype = wintypes.DWORD
    code = mpr.WNetAddConnection2W(
        ctypes.byref(resource), password, username, CONNECT_TEMPORARY
    )
    if code == 0:
        log.debug(f"logged in to {root} as {username}")
    elif code in _ALREADY_CONNECTED:
        log.debug(f"already connected to {root} (Windows code {code})")
    else:
        reason = ctypes.FormatError(code).strip()
        raise OeleoConnectionError(
            f"could not log in to {root} as {username}: {reason} (Windows error {code})"
        )
