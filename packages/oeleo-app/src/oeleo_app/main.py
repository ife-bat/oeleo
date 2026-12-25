"""Start the oeleo status and settings page.

oeleo-app                    # opens http://127.0.0.1:8765 in the browser
oeleo-app --config C:\\oeleo\\oeleo.toml
oeleo-app --host 0.0.0.0     # reachable from other PCs: see the warning below
"""

import argparse
import os
import secrets
import sys

from oeleo.config import load_env_file
from oeleo_app import status

DEFAULT_PORT = 8765


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="oeleo-app", description=__doc__.splitlines()[0]
    )
    parser.add_argument(
        "--config", default=None, help="TOML config file to show and edit."
    )
    parser.add_argument(
        "--host",
        default="127.0.0.1",
        help="Address to listen on (default: this PC only). The page has no login.",
    )
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    parser.add_argument(
        "--no-browser", action="store_true", help="Do not open a browser."
    )
    parser.add_argument(
        "--run-task",
        default=None,
        metavar="NAME",
        help="Windows scheduled task that 'Run now' starts (the installer's "
        "oeleo\\Run), instead of running the transfer with your own rights.",
    )
    return parser


def _ensure_streams() -> bool:
    """pythonw.exe (used by the Start menu shortcut) has no stdout/stderr.

    Returns True when there was no console (so messages need a dialog).
    """
    if sys.stdout is None or sys.stderr is None:
        devnull = open(os.devnull, "w")
        sys.stdout = sys.stdout or devnull
        sys.stderr = sys.stderr or devnull
        return True
    return False


ELEVATED_MESSAGE = (
    "Please start the oeleo status page without 'Run as administrator'.\n\n"
    "A web page served with administrator rights could be used by other "
    "programs on this PC. To change settings shared by all users, use the "
    "'Edit as administrator' button on the Settings tab."
)


def _refuse_if_elevated(no_console: bool = False) -> bool:
    from oeleo_app.status import is_elevated

    if not is_elevated():
        return False
    print(ELEVATED_MESSAGE, file=sys.stderr)
    if not no_console:
        return True
    try:  # pythonw.exe has no console, so show a message box instead
        import ctypes

        ctypes.windll.user32.MessageBoxW(  # type: ignore[attr-defined]
            None, ELEVATED_MESSAGE, "oeleo", 0x30
        )
    except (AttributeError, OSError):
        pass
    return True


def main(argv: list[str] | None = None) -> int:
    no_console = _ensure_streams()
    args = build_parser().parse_args(argv)
    if _refuse_if_elevated(no_console):
        return 1
    # Never search parent folders for .env, and ignore ./.env with an explicit
    # --config (the installed shortcut), so the protected config file wins.
    load_env_file(config=args.config)
    cfg_path = status.config_path(args.config)

    if args.host not in ("127.0.0.1", "localhost"):
        print(
            f"Warning: listening on {args.host}. Anyone who can reach this PC on port "
            f"{args.port} can change oeleo's settings and start runs.",
            file=sys.stderr,
        )

    from nicegui import ui  # imported late so --help is fast

    from oeleo_app.ui import build_root

    # A fresh secret per start: only the browser we open (or whoever sees this
    # output) can use the page, not other users of the same PC. The page runs
    # with the user's own rights (never elevated, see above).
    token = secrets.token_urlsafe(16)
    path = f"/?token={token}"
    print(f"oeleo status page: http://{args.host}:{args.port}{path}", flush=True)

    ui.run(
        build_root(cfg_path, token=token, run_task=args.run_task),
        host=args.host,
        port=args.port,
        title="oeleo",
        show=False if args.no_browser else path,
        reload=False,
        show_welcome_message=False,
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
