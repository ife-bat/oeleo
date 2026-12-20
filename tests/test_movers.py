"""File copy helpers in oeleo.movers."""

from unittest.mock import MagicMock

from oeleo.movers import (
    atomic_copy,
    connected_mover,
    mock_mover,
    simple_mover,
    simple_recursive_mover,
)
from oeleo.tools import is_temporary_name


def _src(tmp_path, text="data"):
    src = tmp_path / "src.txt"
    src.write_text(text)
    return src


def test_atomic_copy_replaces_existing_file(tmp_path):
    src, dst = _src(tmp_path, "new"), tmp_path / "dst.txt"
    dst.write_text("old")
    assert atomic_copy(src, dst) is True
    assert dst.read_text() == "new"
    assert not [p for p in tmp_path.iterdir() if is_temporary_name(p.name)]


def test_atomic_copy_can_create_folders(tmp_path):
    dst = tmp_path / "a" / "b" / "dst.txt"
    assert atomic_copy(_src(tmp_path), dst) is False
    assert atomic_copy(_src(tmp_path), dst, make_dirs=True) is True
    assert dst.read_text() == "data"


def test_atomic_copy_refuses_folders(tmp_path):
    folder = tmp_path / "folder"
    folder.mkdir()
    assert atomic_copy(folder, tmp_path / "dst") is False


def test_simple_mover(tmp_path):
    src = _src(tmp_path)
    assert simple_mover(src, tmp_path / "dst.txt") is True
    assert simple_mover(src, tmp_path / "missing" / "dst.txt") is False


def test_simple_recursive_mover(tmp_path):
    src = _src(tmp_path)
    assert simple_recursive_mover(src, tmp_path / "a" / "dst.txt") is True
    assert (tmp_path / "a" / "dst.txt").read_text() == "data"
    assert simple_recursive_mover(tmp_path / "a", tmp_path / "b" / "x") is False


def test_connected_mover_uses_the_connector(tmp_path):
    src, dst = _src(tmp_path), tmp_path / "dst.txt"
    connector = MagicMock()
    connector.move_func.return_value = True

    assert connected_mover(src, dst, connector=connector) is True
    connector.move_func.assert_called_once_with(src, dst)
    assert connected_mover(src, dst) is True  # no connector: plain copy
    assert dst.read_text() == "data"

    connector.move_func.side_effect = OSError("read-only")
    assert connected_mover(src, dst, connector=connector) is False


def test_mock_mover_returns_a_bool(tmp_path):
    assert mock_mover(tmp_path / "a", tmp_path / "b") in (True, False)
