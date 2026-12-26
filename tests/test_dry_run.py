"""A dry run reports what would be copied, and writes nothing."""

import sqlite3
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from oeleo import cli
from oeleo.checkers import ChecksumChecker
from oeleo.connectors import LocalConnector
from oeleo.dryrun import _read_only_uri
from oeleo.reporters import Reporter
from oeleo.workers import Worker, simple_worker

FILES = {"unchanged.res", "changed.res", "new.res", "touched.res", "frozen.res"}


@pytest.fixture
def lab(tmp_path, monkeypatch):
    """A folder that was copied once, and then got new and changed files."""
    monkeypatch.chdir(tmp_path)
    src, dst = tmp_path / "from", tmp_path / "to"
    src.mkdir()
    dst.mkdir()
    for name in FILES - {"new.res"}:
        (src / name).write_text("first")
    _run(tmp_path)

    (src / "new.res").write_text("new")
    (src / "changed.res").write_text("second version")
    (src / "frozen.res").write_text("second version")
    (src / "touched.res").touch()  # new mtime, same content
    with sqlite3.connect(tmp_path / "oeleo.db") as db:
        db.execute("UPDATE filelist SET code = 2 WHERE local_name = 'frozen.res'")
    db.close()
    return tmp_path


def _run(folder: Path, **kwargs):
    """One pass; returns the lines given to the reporter and the failed files."""
    reporter = MagicMock(should_die=MagicMock(return_value=False))
    worker = simple_worker(
        base_directory_from=folder / "from",
        base_directory_to=folder / "to",
        db_name=str(folder / "oeleo.db"),
        extension=".res",
        reporter=reporter,
        **{"transfer_log": folder / "transfers.jsonl", **kwargs},
    )
    worker.connect_to_db()
    worker.filter_local()
    failed = worker.run()
    worker.bookkeeper.close()  # Windows cannot delete or move an open database
    return [call.args[0] for call in reporter.report.call_args_list], failed


def _would_copy(lines) -> set[str]:
    prefix = "Would copy "
    return {
        line.removeprefix(prefix).split(" -> ")[0]
        for line in lines
        if line.startswith(prefix)
    }


def _snapshot(folder: Path) -> dict[Path, bytes | None]:
    """Every file with its content, and every folder with None."""
    return {p: p.read_bytes() if p.is_file() else None for p in folder.rglob("*")}


def test_reports_exactly_the_new_and_changed_files(lab):
    lines, failed = _run(lab, dry_run=True)

    assert _would_copy(lines) == {"new.res", "changed.res"}
    assert f"Would copy new.res -> {lab / 'to' / 'new.res'}" in lines
    assert failed == []


def test_writes_nothing(lab):
    """Not to the destination, the database, the transfer log or anywhere else."""
    before = _snapshot(lab)

    _run(lab, dry_run=True)

    assert _snapshot(lab) == before


def test_does_not_create_the_folder_for_the_transfer_log(lab):
    _run(lab, dry_run=True, transfer_log=lab / "logs" / "transfers.jsonl")

    assert not (lab / "logs").exists()


def test_real_run_copies_what_the_dry_run_reported(lab):
    lines, _ = _run(lab, dry_run=True)
    before = _snapshot(lab / "to")

    _run(lab)

    after = _snapshot(lab / "to")
    copied = {p.name for p in after if after[p] != before.get(p)}
    assert copied == _would_copy(lines)


def test_without_a_database_every_file_is_new_and_no_database_is_created(lab):
    (lab / "oeleo.db").unlink()
    before = _snapshot(lab)

    lines, _ = _run(lab, dry_run=True)

    assert _would_copy(lines) == FILES
    assert _snapshot(lab) == before


def test_old_database_is_read_without_migrating_it(lab):
    """Databases from before v0.8 have MD5 checksums and lack three columns."""
    path = lab / "oeleo.db"
    path.unlink()
    db = sqlite3.connect(path)
    db.execute(
        "CREATE TABLE filelist (id INTEGER PRIMARY KEY, processed_date DATETIME, "
        "local_name VARCHAR(255), external_name VARCHAR(255), "
        "checksum VARCHAR(255), code SMALLINT)"
    )
    db.execute(
        "INSERT INTO filelist VALUES (1, '2024-01-01', 'unchanged.res', ?, ?, 1)",
        (
            str(lab / "to" / "unchanged.res"),
            "8b04d5e3775d298e78455efc5ca404d5",  # md5 of "first"
        ),
    )
    db.commit()
    db.close()
    before = _snapshot(lab)

    lines, _ = _run(lab, dry_run=True)

    assert _would_copy(lines) == FILES - {"unchanged.res"}
    assert _snapshot(lab) == before


def test_database_path_with_special_characters(lab):
    """The path becomes part of a URI, where these characters have a meaning."""
    folder = lab / "50% #1 lab"
    folder.mkdir()
    for name in ("from", "to", "oeleo.db"):
        (lab / name).rename(folder / name)

    lines, _ = _run(folder, dry_run=True)

    assert _would_copy(lines) == {"new.res", "changed.res"}


def test_check_with_update_db_does_not_change_the_database(lab):
    worker = simple_worker(
        base_directory_from=lab / "from",
        base_directory_to=lab / "to",
        db_name=str(lab / "oeleo.db"),
        extension=".res",
        reporter=MagicMock(should_die=MagicMock(return_value=False)),
        dry_run=True,
    )
    before = _snapshot(lab)

    worker.connect_to_db()
    worker.check(update_db=True)

    assert _snapshot(lab) == before


def test_cli_prints_the_files(lab, monkeypatch, capsys):
    monkeypatch.setenv("OELEO_BASE_DIR_FROM", str(lab / "from"))
    monkeypatch.setenv("OELEO_BASE_DIR_TO", str(lab / "to"))
    monkeypatch.setenv("OELEO_DB_NAME", str(lab / "oeleo.db"))
    monkeypatch.setenv("OELEO_FILTER_EXTENSION", ".res")
    monkeypatch.setenv("OELEO_LOG_DIR", str(lab))
    env_file = lab / "empty.env"
    env_file.touch()
    before = _snapshot(lab / "to")

    assert cli.main(["--env-file", str(env_file), "run", "--dry-run"]) == 0

    out = capsys.readouterr().out
    assert "Would copy new.res" in out
    assert "Would copy changed.res" in out
    assert "unchanged.res" not in out
    assert _snapshot(lab / "to") == before


def test_file_names_are_printed_as_they_are(capsys):
    """rich would remove [raw] as markup, and break long lines at 80 characters."""
    line = f"Would copy run [raw].res -> /{'long folder name/' * 10}run [raw].res"
    Reporter().report(line)
    assert capsys.readouterr().out == f"{line}\n"


def test_custom_bookkeeper_is_not_touched(lab):
    """It may write anywhere, so a dry run does not call it."""
    bookkeeper = MagicMock()
    reporter = MagicMock(should_die=MagicMock(return_value=False))
    worker = Worker(
        checker=ChecksumChecker(),
        bookkeeper=bookkeeper,
        local_connector=LocalConnector(directory=lab / "from"),
        external_connector=LocalConnector(directory=lab / "to"),
        extension=".res",
        reporter=reporter,
        dry_run=True,
    )
    worker.connect_to_db()
    worker.filter_local()
    worker.run()

    assert bookkeeper.method_calls == []
    lines = [call.args[0] for call in reporter.report.call_args_list]
    assert _would_copy(lines) == FILES


@pytest.mark.parametrize(
    ("path", "uri"),
    [
        ("/data/oeleo.db", "file:///data/oeleo.db?mode=ro"),
        ("C:/my data/oeleo.db", "file:///C:/my%20data/oeleo.db?mode=ro"),
        ("//server/share/oeleo.db", "file:////server/share/oeleo.db?mode=ro"),
    ],
)
def test_read_only_uri(path, uri):
    resolved = MagicMock(as_posix=MagicMock(return_value=path))
    assert _read_only_uri(MagicMock(resolve=lambda: resolved)) == uri
