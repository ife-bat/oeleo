"""Command line interface for oeleo.

Built on the standard library (``argparse``) so it adds no dependencies.
Settings come from environment variables or a ``.env`` file, the same way
as when oeleo is used from a script.

Examples
--------
oeleo version
oeleo run                      # one pass, local -> local
oeleo run --target ssh         # one pass, local -> SSH server (needs oeleo[ssh])
oeleo run --dry-run --env-file my.env
oeleo dump-db --format csv --output filelist.csv
"""

import argparse
import logging
import sys
from typing import List, Optional

import dotenv

import oeleo

TARGETS = ("local", "ssh", "sharepoint")


def _make_worker(target: str, dry_run: bool):
    # Imported here so `oeleo version` and `oeleo --help` stay fast.
    from oeleo.workers import sharepoint_worker, simple_worker, ssh_worker

    factories = {
        "local": simple_worker,
        "ssh": ssh_worker,
        "sharepoint": sharepoint_worker,
    }
    return factories[target](dry_run=dry_run)


def cmd_run(args: argparse.Namespace) -> int:
    """Run one transfer pass: find new or changed files and copy them."""
    from oeleo.utils import start_logger

    screen_level = logging.DEBUG if args.verbose else logging.WARNING
    start_logger(screen_level=screen_level, only_oeleo=True)

    worker = _make_worker(args.target, args.dry_run)
    try:
        worker.connect_to_db()
        worker.filter_local()
        worker.run()
    finally:
        worker.close()
    return 0


def cmd_dump_db(args: argparse.Namespace) -> int:
    """Print or export the bookkeeping database."""
    from oeleo.utils import dump_db

    if args.format == "human":
        # The human format is written through the "oeleo" logger.
        logging.basicConfig(level=logging.INFO, format="%(message)s")
    text = dump_db(
        db_name=args.db,
        code=args.code,
        verbose=args.verbose,
        output_format=args.format,
        output=args.output,
    )
    if text is not None and args.output is None:
        print(text)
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
        help="Read settings from this .env file (default: .env in the current folder).",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_run = sub.add_parser("run", help="Run one transfer pass.")
    p_run.add_argument(
        "--target",
        choices=TARGETS,
        default="local",
        help="Where files are copied to (default: local).",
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

    p_version = sub.add_parser("version", help="Show the oeleo version.")
    p_version.set_defaults(func=cmd_version)

    return parser


def main(argv: Optional[List[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    if args.env_file:
        dotenv.load_dotenv(args.env_file)
    else:
        dotenv.load_dotenv(dotenv.find_dotenv(usecwd=True))
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
