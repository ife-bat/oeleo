"""Tests for the v0.8 changes: relative-path keys (BUG-02), quick checks,
SHA-256 with verification, transfer log, atomic writes and per-handler DBs."""

import os
import sqlite3
import time
from pathlib import Path
from unittest.mock import patch

import pytest

from oeleo.connectors import LocalConnector
from oeleo.filters import additional_filtering
from oeleo.models import SimpleDbHandler
from oeleo.movers import atomic_copy
from oeleo.transferlog import TransferLog, verify_transfer_log
from oeleo.utils import calculate_checksum
from oeleo.workers import simple_worker


def _make_tree(root: Path, files: dict):
    for rel, content in files.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content)


def _worker(src, dst, db, **kwargs):
    kwargs.setdefault("extension", ".xyz")
    w = simple_worker(
        db_name=str(db), base_directory_from=src, base_directory_to=dst, **kwargs
    )
    w.connect_to_db()
    return w


def _run(worker, **filter_kwargs):
    worker.filter_local(**filter_kwargs)
    worker.run()


def _rows(worker):
    return {r.local_name: r for r in worker.bookkeeper.db_model.select()}


# ------------------------------------------------------------------ BUG-02


def test_same_file_name_in_two_subfolders_gets_two_records(tmp_path):
    src, dst = tmp_path / "from", tmp_path / "to"
    dst.mkdir()
    _make_tree(src, {"a/data.xyz": "A", "b/data.xyz": "B"})
    w = _worker(
        src, dst, tmp_path / "db.sqlite", include_subdirs=True, external_subdirs=True
    )

    _run(w)

    rows = _rows(w)
    assert set(rows) == {"a/data.xyz", "b/data.xyz"}
    assert (dst / "a" / "data.xyz").read_text() == "A"
    assert (dst / "b" / "data.xyz").read_text() == "B"

    with patch.object(
        w.external_connector, "move_func", wraps=w.external_connector.move_func
    ) as mv:
        _run(w)
        assert mv.call_count == 0  # nothing changed, nothing re-copied

        (src / "b" / "data.xyz").write_text("B2")
        _run(w)
        assert mv.call_count == 1
    assert (dst / "b" / "data.xyz").read_text() == "B2"


def test_flattening_two_equal_names_skips_the_second_instead_of_overwriting(tmp_path):
    src, dst = tmp_path / "from", tmp_path / "to"
    dst.mkdir()
    _make_tree(src, {"a/data.xyz": "A", "b/data.xyz": "B"})
    w = _worker(
        src, dst, tmp_path / "db.sqlite", include_subdirs=True, external_subdirs=False
    )

    w.filter_local()
    w.file_names = sorted(w.file_names)
    w.run()

    assert (dst / "data.xyz").read_text() == "A"
    assert "b/data.xyz" not in {k for k, r in _rows(w).items() if r.code == 1}
    w.reporter.notify  # reporter is real; the skip is logged as an error


def _legacy_db(path: Path, rows):
    con = sqlite3.connect(path)
    con.execute(
        "CREATE TABLE filelist (id INTEGER PRIMARY KEY, processed_date DATETIME, "
        "local_name VARCHAR(255) NOT NULL UNIQUE, external_name VARCHAR(255), "
        "checksum VARCHAR(255), code SMALLINT NOT NULL)"
    )
    con.executemany(
        "INSERT INTO filelist (processed_date, local_name, external_name, checksum, code) "
        "VALUES ('2024-01-01 00:00:00', ?, ?, ?, 1)",
        rows,
    )
    con.commit()
    con.close()


def test_pre_v08_database_is_migrated_and_adopted_without_recopying(tmp_path):
    src, dst = tmp_path / "from", tmp_path / "to"
    _make_tree(src, {"sub/data.xyz": "hello"})
    _make_tree(dst, {"sub/data.xyz": "hello"})
    md5 = calculate_checksum(src / "sub" / "data.xyz", "md5")
    db = tmp_path / "old.db"
    _legacy_db(db, [("data.xyz", str(dst / "sub" / "data.xyz"), md5)])

    w = _worker(src, dst, db, include_subdirs=True, external_subdirs=True)
    with patch.object(w.external_connector, "move_func") as mv:
        _run(w)
    assert mv.call_count == 0

    rows = _rows(w)
    assert list(rows) == ["sub/data.xyz"]  # basename key adopted as relative key
    row = rows["sub/data.xyz"]
    assert row.hash_algorithm == "sha256"
    assert row.checksum == calculate_checksum(src / "sub" / "data.xyz", "sha256")
    assert row.size == 5


# -------------------------------------------------------------- speed (2)


def test_quick_check_skips_hashing_unchanged_files(tmp_path):
    src, dst = tmp_path / "from", tmp_path / "to"
    dst.mkdir()
    _make_tree(src, {"one.xyz": "1", "two.xyz": "2"})
    w = _worker(src, dst, tmp_path / "db.sqlite")
    _run(w)

    with patch.object(w.checker, "check", wraps=w.checker.check) as chk:
        _run(w)
        assert chk.call_count == 0

        later = time.time() + 5
        os.utime(src / "one.xyz", (later, later))
        _run(w)
        assert (
            chk.call_count == 1
        )  # only the touched file is hashed (and not re-copied)


def test_quick_check_can_be_turned_off(tmp_path):
    src, dst = tmp_path / "from", tmp_path / "to"
    dst.mkdir()
    _make_tree(src, {"one.xyz": "1"})
    w = _worker(src, dst, tmp_path / "db.sqlite", quick_check=False)
    _run(w)
    with patch.object(w.checker, "check", wraps=w.checker.check) as chk:
        _run(w)
        assert chk.call_count == 1


def test_min_file_age_leaves_files_that_are_still_being_written(tmp_path):
    src, dst = tmp_path / "from", tmp_path / "to"
    dst.mkdir()
    _make_tree(src, {"old.xyz": "o", "fresh.xyz": "f"})
    past = time.time() - 3600
    os.utime(src / "old.xyz", (past, past))
    w = _worker(src, dst, tmp_path / "db.sqlite", min_file_age=60)

    _run(w)

    assert (dst / "old.xyz").exists()
    assert not (dst / "fresh.xyz").exists()


# ------------------------------------------------------ integrity (4)


def test_sha256_is_the_default(tmp_path):
    src, dst = tmp_path / "from", tmp_path / "to"
    dst.mkdir()
    _make_tree(src, {"one.xyz": "1"})
    w = _worker(src, dst, tmp_path / "db.sqlite")
    _run(w)
    row = _rows(w)["one.xyz"]
    assert row.hash_algorithm == "sha256" and len(row.checksum) == 64


def test_failed_verification_is_not_recorded_as_copied(tmp_path):
    src, dst = tmp_path / "from", tmp_path / "to"
    dst.mkdir()
    _make_tree(src, {"one.xyz": "1"})
    w = _worker(src, dst, tmp_path / "db.sqlite")
    with patch.object(w.external_connector, "calculate_checksum", return_value="bad"):
        _run(w)
    assert _rows(w)["one.xyz"].code == 0  # still marked "should be copied"

    _run(w)  # verification passes now
    assert _rows(w)["one.xyz"].code == 1


def test_transfer_log_is_hash_chained_and_detects_edits(tmp_path):
    src, dst = tmp_path / "from", tmp_path / "to"
    dst.mkdir()
    _make_tree(src, {"one.xyz": "1", "two.xyz": "2"})
    log_path = tmp_path / "logs" / "transfers.jsonl"
    w = _worker(src, dst, tmp_path / "db.sqlite", transfer_log=log_path)
    _run(w)

    lines = log_path.read_text().splitlines()
    assert len(lines) == 2
    assert '"verified": true' in lines[0]
    assert verify_transfer_log(log_path) == (True, [])

    # a new TransferLog continues the chain from the existing file
    TransferLog(log_path).append(source="x", destination="y")
    assert verify_transfer_log(log_path)[0]

    tampered = log_path.read_text().replace('"size": 1', '"size": 2', 1)
    log_path.write_text(tampered)
    ok, problems = verify_transfer_log(log_path)
    assert not ok and "line 2" in problems[0]


# ------------------------------------------------------- safe writes (5)


def test_atomic_copy_leaves_no_temporary_file(tmp_path):
    src = tmp_path / "a.xyz"
    src.write_text("data")
    dst = tmp_path / "out" / "a.xyz"
    assert atomic_copy(src, dst, make_dirs=True)
    assert dst.read_text() == "data"
    assert [p.name for p in dst.parent.iterdir()] == ["a.xyz"]


def test_atomic_copy_failure_cleans_up(tmp_path):
    src = tmp_path / "a.xyz"
    src.write_text("data")
    dst = tmp_path / "out" / "a.xyz"
    dst.parent.mkdir()
    with patch("oeleo.movers.os.replace", side_effect=OSError("disk full")):
        assert not atomic_copy(src, dst)
    assert list(dst.parent.iterdir()) == []


def test_local_listing_ignores_temporary_files(tmp_path):
    _make_tree(
        tmp_path, {"a.xyz": "1", ".b.xyz.oeleo-part": "2", ".oeleo-tmp/c.xyz": "3"}
    )
    con = LocalConnector(directory=tmp_path, include_subdirs=True)
    assert [p.name for p in con.base_filter_sub_method(".xyz")] == ["a.xyz"]


def test_two_handlers_in_one_process_use_their_own_databases(tmp_path):
    a = SimpleDbHandler(str(tmp_path / "a.db"))
    b = SimpleDbHandler(str(tmp_path / "b.db"))
    a.initialize_db()
    b.initialize_db()
    a.register(Path("x.xyz"))
    b.register(Path("y.xyz"))
    b.register(Path("z.xyz"))
    assert [r.local_name for r in a.db_model.select()] == ["x.xyz"]
    assert [r.local_name for r in b.db_model.select()] == ["y.xyz", "z.xyz"]


# ------------------------------------------------------------ filters (3)


def test_path_filters_see_the_relative_path(tmp_path):
    files = [
        tmp_path / "2024" / "exp_1" / "data.xyz",
        tmp_path / "2023" / "exp_2" / "data.xyz",
    ]
    keep = list(
        additional_filtering(files, [("path_startswith", "2024/")], base=tmp_path)
    )
    assert keep == files[:1]
    keep = list(
        additional_filtering(files, [("path_glob", "*/exp_2/*.xyz")], base=tmp_path)
    )
    assert keep == files[1:]
    keep = list(
        additional_filtering(files, [("path_not_contains", "exp_1")], base=tmp_path)
    )
    assert keep == files[1:]


def test_worker_filter_local_with_path_filter(tmp_path):
    src, dst = tmp_path / "from", tmp_path / "to"
    dst.mkdir()
    _make_tree(src, {"keep/a.xyz": "1", "skip/b.xyz": "2"})
    w = _worker(
        src, dst, tmp_path / "db.sqlite", include_subdirs=True, external_subdirs=True
    )
    _run(w, additional_filters=[("path_contains", "keep/")])
    assert (dst / "keep" / "a.xyz").exists()
    assert not (dst / "skip").exists()
