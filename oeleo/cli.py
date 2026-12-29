"""Command line interface for oeleo.

Built on the standard library (``argparse``) so it adds no dependencies.
Settings come from environment variables, a ``.env`` file and an
``oeleo.toml`` config file, in that order of precedence (see oeleo.config).

Examples
--------
oeleo version
oeleo run                      # one pass, local -> local
oeleo run --target ssh         # one pass, local -> SSH server (needs oeleo[ssh])
oeleo --env-file my.env run --dry-run
oeleo dump-db --format csv --output filelist.csv
oeleo config show              # settings in effect, secrets masked
oeleo config init              # save current OELEO_/OA_ settings to a config file
"""

import argparse
import logging
import os
import sys
from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING

import oeleo

if TYPE_CHECKING:
    from oeleo.workers import Worker

log = logging.getLogger("oeleo")

TARGETS = ("local", "ssh", "sharepoint")


def _make_worker(target: str, dry_run: bool) -> "Worker":
    # Imported here so `oeleo version` and `oeleo --help` stay fast.
    from oeleo.workers import sharepoint_worker, simple_worker, ssh_worker

    factories: dict[str, Callable[..., Worker]] = {
        "local": simple_worker,
        "ssh": ssh_worker,
        "sharepoint": sharepoint_worker,
    }
    return factories[target](dry_run=dry_run)


def _settings_files(args: argparse.Namespace) -> str:
    """The files that settings were read from, for error messages.

    Naming them shows when a file in the current folder was used instead of the
    installed one.
    """
    files = [str(f) for f in (args.config_used, args.env_file_used) if f]
    return f"settings files read: {', '.join(files) or 'none'}"


def cmd_run(args: argparse.Namespace) -> int:
    """Run one transfer pass: find new or changed files and copy them."""
    from oeleo.utils import start_logger

    screen_level = logging.DEBUG if args.verbose else logging.WARNING
    start_logger(screen_level=screen_level, only_oeleo=True)

    target = args.target or os.environ.get("OELEO_TARGET", "local")
    if target not in TARGETS:
        print(
            f"oeleo: OELEO_TARGET must be one of {', '.join(TARGETS)}", file=sys.stderr
        )
        return 2
    from oeleo.errors import (
        OeleoBusy,
        OeleoConnectionError,
        OeleoMissingLogin,
        OeleoSettingsError,
    )

    try:
        worker = _make_worker(target, args.dry_run)
    except OeleoMissingLogin:
        # Naming the file that was read shows when a .env in the current folder
        # was used instead of the installed secrets.env.
        message = (
            "no login for the SSH server: set OELEO_PASSWORD, or OELEO_KEY_FILENAME "
            f"for a key file (.env or secrets.env read: {args.env_file_used or 'none'})"
        )
        # Logged as info, because a warning would also show up on screen.
        log.info(f"{message} (exit code 2)")
        print(f"oeleo: {message}", file=sys.stderr)
        return 2
    except OeleoSettingsError as e:
        message = f"{e} ({_settings_files(args)})"
        log.info(f"{message} (exit code 2)")
        print(f"oeleo: {message}", file=sys.stderr)
        return 2
    try:
        worker.connect_to_db()
        worker.filter_local()
        failed_files = worker.run()
    except OeleoBusy as e:
        # Not an error: the other run copies the files. Exit code 3 tells
        # scripts (and the Task Scheduler's "Last Result") that nothing ran.
        # Logged as info, because a warning would also show up on screen.
        log.info(f"{e}; nothing done this time (exit code 3)")
        print(f"oeleo: {e}; nothing done this time", file=sys.stderr)
        return 3
    except OeleoConnectionError as e:
        # An expected failure (share down, wrong password, VPN off): one line,
        # no traceback. The log file has the details.
        print(f"oeleo: cannot reach the destination: {e}", file=sys.stderr)
        return 4
    finally:
        worker.close()

    if failed_files:
        # The other files are done and these are tried again next run. Exit code 5
        # keeps the Task Scheduler from showing the run as a success.
        print(
            f"oeleo: {len(failed_files)} of {len(worker.file_names)} files could not "
            "be copied; see oeleo.log. They are tried again on the next run",
            file=sys.stderr,
        )
        return 5
    return 0


def cmd_dump_db(args: argparse.Namespace) -> int:
    """Print or export the bookkeeping database."""
    from oeleo.errors import OeleoSettingsError
    from oeleo.utils import dump_db, require_settings

    try:
        [db_name] = require_settings(OELEO_DB_NAME=args.db)
    except OeleoSettingsError as e:
        print(f"oeleo: {e} ({_settings_files(args)})", file=sys.stderr)
        return 2

    if args.format == "human":
        # The human format is written through the "oeleo" logger.
        logging.basicConfig(level=logging.INFO, format="%(message)s")
    text = dump_db(
        db_name=db_name,
        code=args.code,
        verbose=args.verbose,
        output_format=args.format,
        output=args.output,
    )
    if text is not None and args.output is None:
        print(text)
    return 0


def cmd_config_path(args: argparse.Namespace) -> int:
    from oeleo import config

    if args.config_used:
        print(args.config_used)
    else:
        print(f"No config file found. Default location: {config.user_config_path()}")
    return 0


def cmd_config_show(args: argparse.Namespace) -> int:
    from oeleo import config

    print(f"# config file: {args.config_used or 'none'}")
    for name, value in config.current_settings(mask_secrets=True).items():
        print(f"{name}={value}")
    return 0


def cmd_config_init(args: argparse.Namespace) -> int:
    from oeleo import config

    path = Path(args.path) if args.path else config.user_config_path()
    if path.exists() and not args.force:
        print(f"{path} already exists (use --force to replace it)", file=sys.stderr)
        return 1
    settings = config.env_to_config(include_secrets=args.include_secrets)
    config.write_config(settings, path)
    count = sum(len(table) for table in settings.values())
    print(f"Wrote {count} settings to {path}")
    if not args.include_secrets:
        print("Passwords and secrets were left out; keep them in the environment.")
    return 0


def cmd_version(args: argparse.Namespace) -> int:
    print(f"oeleo {oeleo.__version__}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="oeleo", description="A one-eyed tool to copy files with."
    )
    parser.add_argument(
        "--env-file",
        default=None,
        help="Read settings from this .env file (default: .env in the current "
        "folder, else secrets.env next to the config file; with --config only the "
        "latter).",
    )
    parser.add_argument(
        "--config",
        default=None,
        help="TOML config file (default: $OELEO_CONFIG, ./oeleo.toml, then the user config file).",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_run = sub.add_parser("run", help="Run one transfer pass.")
    p_run.add_argument(
        "--target",
        choices=TARGETS,
        default=None,
        help="Where files are copied to (default: OELEO_TARGET, else local).",
    )
    p_run.add_argument(
        "--dry-run", action="store_true", help="Show what would be copied."
    )
    p_run.add_argument(
        "-v", "--verbose", action="store_true", help="Show debug log on screen."
    )
    p_run.set_defaults(func=cmd_run)

    p_dump = sub.add_parser("dump-db", help="Show the bookkeeping database.")
    p_dump.add_argument(
        "--db", default=None, help="Database file (default: OELEO_DB_NAME)."
    )
    p_dump.add_argument("--format", choices=("human", "csv", "json"), default="human")
    p_dump.add_argument("--output", default=None, help="Write csv/json to this file.")
    p_dump.add_argument(
        "--code",
        type=int,
        choices=(0, 1, 2),
        default=None,
        help="Filter on status code.",
    )
    p_dump.add_argument("-v", "--verbose", action="store_true")
    p_dump.set_defaults(func=cmd_dump_db)

    p_config = sub.add_parser("config", help="Show or create the config file.")
    config_sub = p_config.add_subparsers(dest="config_command", required=True)
    p_cpath = config_sub.add_parser("path", help="Show which config file is used.")
    p_cpath.set_defaults(func=cmd_config_path)
    p_cshow = config_sub.add_parser("show", help="Show the settings in effect.")
    p_cshow.set_defaults(func=cmd_config_show)
    p_cinit = config_sub.add_parser(
        "init", help="Save the current OELEO_/OA_ settings to a config file."
    )
    p_cinit.add_argument(
        "--path", default=None, help="Where to write (default: user config file)."
    )
    p_cinit.add_argument(
        "--force", action="store_true", help="Replace an existing file."
    )
    p_cinit.add_argument(
        "--include-secrets",
        action="store_true",
        help="Also write passwords and client secrets (not recommended).",
    )
    p_cinit.set_defaults(func=cmd_config_init)

    p_version = sub.add_parser("version", help="Show the oeleo version.")
    p_version.set_defaults(func=cmd_version)

    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    from oeleo.config import apply_config, load_env_file

    # .env first, then the config file without overriding: the environment wins.
    try:
        args.env_file_used = load_env_file(args.env_file, args.config)
        args.config_used = apply_config(args.config)
    except (FileNotFoundError, ValueError) as e:
        print(f"oeleo: {e}", file=sys.stderr)
        return 2
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
