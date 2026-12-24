"""The bookkeeper keeps no per-file state: records are passed explicitly."""

from pathlib import Path

import pytest

from oeleo.models import MockDbHandler, SimpleDbHandler


@pytest.fixture
def handler(tmp_path):
    handler = SimpleDbHandler(str(tmp_path / "book.db"))
    handler.initialize_db()
    yield handler
    handler.close()


def _row(handler, key):
    return handler.db_model.get(handler.db_model.local_name == key)


def test_records_can_be_used_interleaved(handler):
    a = handler.register(Path("a.xyz"))
    b = handler.register(Path("b.xyz"))  # must not affect what happens to a

    handler.update_record(a, Path("to/a.xyz"), size=1, mtime=1.0, checksum="A")
    handler.update_record(b, Path("to/b.xyz"), size=2, mtime=2.0, checksum="B")
    handler.update_stat(a, 10, 10.0)

    assert not handler.is_changed(a, checksum="A")
    assert handler.is_changed(b, checksum="A")
    row_a, row_b = _row(handler, "a.xyz"), _row(handler, "b.xyz")
    assert (row_a.checksum, row_a.size, row_a.code) == ("A", 10, 1)
    assert (row_b.checksum, row_b.size, row_b.code) == ("B", 2, 1)


def test_register_returns_the_existing_record(handler):
    first = handler.register(Path("a.xyz"))
    handler.update_record(first, Path("to/a.xyz"), checksum="A")

    again = handler.register(Path("a.xyz"))

    assert again.id == first.id
    assert again.checksum == "A"


def test_set_code_freezes_a_record(handler):
    record = handler.register(Path("a.xyz"))
    handler.set_code(record, 2)

    assert _row(handler, "a.xyz").code == 2
    assert not handler.is_changed(record, checksum="new")
    with pytest.raises(ValueError):
        handler.set_code(record, 3)


def test_mock_handler_returns_a_record_that_should_be_copied():
    record = MockDbHandler().register(Path("sub/a.xyz"), key="sub/a.xyz")
    assert (record.local_name, record.code) == ("sub/a.xyz", 0)
