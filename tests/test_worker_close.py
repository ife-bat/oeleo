"""`Worker.close` lets go of the database file."""

from unittest.mock import MagicMock

import pytest

from oeleo.workers import simple_worker


@pytest.fixture
def worker(tmp_path):
    """A worker that has copied one file, and still has its database open."""
    src, dst = tmp_path / "from", tmp_path / "to"
    src.mkdir()
    dst.mkdir()
    (src / "a.res").write_text("first")
    worker = simple_worker(
        base_directory_from=src,
        base_directory_to=dst,
        db_name=str(tmp_path / "oeleo.db"),
        extension=".res",
        reporter=MagicMock(should_die=MagicMock(return_value=False)),
    )
    worker.connect_to_db()
    worker.filter_local()
    assert worker.run() == []
    yield worker
    worker.bookkeeper.close()


def test_the_database_can_be_moved_and_deleted(worker, tmp_path):
    worker.close()

    # Only Windows refuses to move an open file, so also ask the database.
    assert worker.bookkeeper.db_instance.is_closed()
    moved = (tmp_path / "oeleo.db").rename(tmp_path / "moved.db")
    moved.unlink()


def test_the_database_is_closed_when_the_connection_fails_to_close(worker):
    worker.external_connector.close = MagicMock(side_effect=OSError("network down"))

    with pytest.raises(OSError, match="network down"):
        worker.close()

    assert worker.bookkeeper.db_instance.is_closed()


def test_closing_twice_is_harmless(worker):
    worker.close()
    worker.close()

    assert worker.bookkeeper.db_instance.is_closed()


def test_a_closed_worker_can_connect_again(worker, tmp_path):
    worker.close()
    worker.connect_to_db()
    (tmp_path / "from" / "b.res").write_text("new")
    worker.filter_local()

    assert worker.run() == []

    names = {row.local_name for row in worker.bookkeeper.db_model.select()}
    assert names == {"a.res", "b.res"}
