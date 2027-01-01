"""Upgrade a database made by the real oeleo 0.7.0 from PyPI to this version.

0.7.0 needs Python below 3.13, so it runs in its own environment. Point
OELEO_070_PYTHON to that environment's interpreter (see tests/README.md).
"""

import os
import shlex
import sqlite3
import subprocess
import sys
from contextlib import closing
from pathlib import PurePosixPath

import pytest

from oeleo.connectors import SSHConnector
from oeleo.utils import calculate_checksum
from oeleo.workers import simple_worker

OLD_PYTHON = os.getenv("OELEO_070_PYTHON")

pytestmark = pytest.mark.skipif(
    not OLD_PYTHON, reason="Set OELEO_070_PYTHON to test the upgrade from 0.7.0."
)

# Run by 0.7.0: one normal transfer. The arguments follow the script.
OLD_RUN = """
import sys
from importlib.metadata import version
from oeleo.workers import simple_worker, ssh_worker

assert version("oeleo") == "0.7.0"
kind, source, destination, db_name, subdirs = sys.argv[1:]
options = {"use_password": True} if kind == "ssh" else {}
worker = {"local": simple_worker, "ssh": ssh_worker}[kind](
    base_directory_from=source,
    base_directory_to=destination,
    db_name=db_name,
    extension=".res",
    include_subdirs=subdirs == "yes",
    external_subdirs=subdirs == "yes",
    **options,
)
worker.connect_to_db()
worker.filter_local()
worker.run()
worker.close()
"""

NAMES = ["same.res", "changed.res", "måling 1.res"]
NEW_COLUMNS = {"hash_algorithm", "size", "mtime"}


def run_oeleo_070(kind, source, destination, db_name, subdirs=False):
    args = [kind, str(source), str(destination), str(db_name)]
    args.append("yes" if subdirs else "no")
    subprocess.run(
        [OLD_PYTHON, "-I", "-c", OLD_RUN, *args],
        cwd=source.parent,  # its log file is written to the current folder
        check=True,
        timeout=120,
    )


def run_oeleo(kind, source, destination, db_name, *options):
    """Run the `oeleo` command of this version, as a scheduled task does."""
    env = os.environ | {
        "OELEO_BASE_DIR_FROM": str(source),
        "OELEO_BASE_DIR_TO": str(destination),
        "OELEO_DB_NAME": str(db_name),
        "OELEO_FILTER_EXTENSION": ".res",
        "OELEO_LOG_DIR": str(source.parent),
        "PYTHONIOENCODING": "utf-8",
    }
    if kind == "ssh":
        env.pop("OELEO_KEY_FILENAME", None)  # log in with the password, as 0.7.0 did
    result = subprocess.run(
        [sys.executable, "-m", "oeleo.cli", "run", "--target", kind, *options],
        cwd=source.parent,
        env=env,
        capture_output=True,
        encoding="utf-8",
        timeout=120,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    return result.stdout


def read_rows(db_name):
    """The database as it is on disk, read without oeleo."""
    with closing(sqlite3.connect(db_name)) as db:
        db.row_factory = sqlite3.Row
        rows = db.execute("SELECT * FROM filelist").fetchall()
    return {row["local_name"]: dict(row) for row in rows}


@pytest.fixture
def source(tmp_path):
    folder = tmp_path / "from"
    folder.mkdir()
    for name in NAMES:
        (folder / name).write_text(f"first version of {name}", encoding="utf-8")
    return folder


def change_source(source):
    (source / "changed.res").write_text("second version")
    (source / "new.res").write_text("new file")


def check_upgraded_rows(old_rows, new_rows, source, destination):
    assert set(new_rows) == {*NAMES, "new.res"}
    for name, row in new_rows.items():
        assert row["code"] == 1
        assert row["hash_algorithm"] == "sha256"
        assert row["checksum"] == calculate_checksum(source / name, "sha256")
        assert row["size"] == (source / name).stat().st_size
        assert row["external_name"] == str(destination / name)
    for name, row in old_rows.items():
        assert new_rows[name]["id"] == row["id"]


def test_upgrade_local(source, tmp_path):
    destination = tmp_path / "to"
    destination.mkdir()
    db_name = tmp_path / "oeleo.db"
    run_oeleo_070("local", source, destination, db_name)
    old_rows = read_rows(db_name)
    assert set(old_rows) == set(NAMES)
    assert not NEW_COLUMNS & set(old_rows["same.res"])

    change_source(source)
    # Overwritten if the file is copied again although it has not changed.
    for name in ("same.res", "måling 1.res"):
        (destination / name).write_text("not copied again")

    before = db_name.read_bytes()
    output = run_oeleo("local", source, destination, db_name, "--dry-run")
    assert "Would copy changed.res" in output
    assert "Would copy new.res" in output
    assert "Would copy same.res" not in output
    assert not (destination / "new.res").exists()
    assert db_name.read_bytes() == before

    run_oeleo("local", source, destination, db_name)
    copied = {f.name: f.read_text() for f in destination.iterdir()}
    assert copied == {
        "same.res": "not copied again",
        "måling 1.res": "not copied again",
        "changed.res": "second version",
        "new.res": "new file",
    }
    rows = read_rows(db_name)
    check_upgraded_rows(old_rows, rows, source, destination)

    run_oeleo("local", source, destination, db_name)  # nothing left to do
    assert read_rows(db_name) == rows


def test_upgrade_local_with_subfolders(tmp_path):
    """0.7.0 used the bare file name as key, so subfolders are the hard case."""
    source, destination = tmp_path / "from", tmp_path / "to"
    destination.mkdir()
    for name in ("a/one.res", "b/two.res", "a/twin.res", "b/twin.res"):
        (source / name).parent.mkdir(parents=True, exist_ok=True)
        (source / name).write_text(name)
    db_name = tmp_path / "oeleo.db"
    run_oeleo_070("local", source, destination, db_name, subdirs=True)
    assert set(read_rows(db_name)) == {"one.res", "two.res", "twin.res"}
    for name in ("a/one.res", "b/two.res"):
        (destination / name).write_text("not copied again")

    worker = simple_worker(
        base_directory_from=source,
        base_directory_to=destination,
        db_name=str(db_name),
        extension=".res",
        include_subdirs=True,
        external_subdirs=True,
    )
    worker.connect_to_db()
    try:
        worker.filter_local()
        assert worker.run() == []
    finally:
        worker.close()

    rows = read_rows(db_name)
    assert set(rows) == {"a/one.res", "b/two.res", "a/twin.res", "b/twin.res"}
    assert all(row["code"] == 1 for row in rows.values())
    assert (destination / "a/one.res").read_text() == "not copied again"
    assert (destination / "b/two.res").read_text() == "not copied again"
    assert (destination / "a/twin.res").read_text() == "a/twin.res"
    assert (destination / "b/twin.res").read_text() == "b/twin.res"


@pytest.mark.ssh
def test_upgrade_ssh(ssh_remote_dir, source, tmp_path):
    destination = PurePosixPath(ssh_remote_dir) / "upgrade"
    db_name = tmp_path / "oeleo.db"
    remote = SSHConnector(directory=destination, use_password=True)
    remote.connect()

    def write_remote(name, text):
        path = shlex.quote(str(destination / name))
        remote.c.run(f"printf %s {shlex.quote(text)} > {path}", in_stream=False)

    try:
        remote.create_directory()
        run_oeleo_070("ssh", source, destination, db_name)
        old_rows = read_rows(db_name)
        assert set(old_rows) == set(NAMES)

        change_source(source)
        for name in ("same.res", "måling 1.res"):
            write_remote(name, "not copied again")
        run_oeleo("ssh", source, destination, db_name)

        check_upgraded_rows(old_rows, read_rows(db_name), source, destination)
        sentinel = tmp_path / "sentinel"
        sentinel.write_text("not copied again")
        for name in ("same.res", "måling 1.res"):
            assert remote.calculate_checksum(name) == calculate_checksum(sentinel)
        for name in ("changed.res", "new.res"):
            assert remote.calculate_checksum(name) == calculate_checksum(source / name)
    finally:
        remote.close()
