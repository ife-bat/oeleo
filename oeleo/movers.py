import logging
import random
import shutil
import os
from pathlib import Path

from oeleo.tools import temporary_name

log = logging.getLogger("oeleo")


def atomic_copy(path: Path, to: Path, make_dirs: bool = False) -> bool:
    """Copy to a hidden temporary name next to ``to``, then rename into place.

    Readers of the destination never see a half-written file: the final name
    appears only when the copy is complete (``os.replace`` is atomic on the
    same file system, and replaces an existing file).
    """
    path = Path(path)
    to = Path(to)
    tmp = to.with_name(temporary_name(to.name))
    try:
        if path.is_dir():
            raise IsADirectoryError(str(path))
        if make_dirs:
            to.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(path, tmp)
        os.replace(tmp, to)
        return True
    except OSError as e:
        log.debug(f"Could not copy {path} to {to}: {e}")
        try:
            tmp.unlink()
        except OSError:
            pass
        return False


def mock_mover(path: Path, to: Path, *args, **kwargs):
    print(f"COPYING {path} -> {to}")
    success = random.choice([True, False])
    print(f"success={success}")
    return success


def simple_recursive_mover(path: Path, to: Path, *args, **kwargs) -> bool:
    try:
        if path.is_dir():
            raise IOError("DIRECTORY")
        f_dir = to.parent
        if not f_dir.exists():
            os.makedirs(f_dir)
        shutil.copyfile(path, to)
        return True
    except OSError:
        log.debug(
            f"Could not copy {path.name} to directory {to.parent} - destination most likely not writable!"
        )
        return False


def simple_mover(path: Path, to: Path, *args, **kwargs) -> bool:
    try:
        shutil.copyfile(path, to)
        return True
    except OSError as e:
        print(f"Could not copy this file - {e}")
        log.debug("Could not copy this file - destination most likely not writable!")
        return False


def connected_mover(path: Path, to: Path, connector=None, *args, **kwargs):
    """Copies files using the method implemented in the connector."""
    if connector is None:
        move_func = simple_mover
    else:
        move_func = connector.move_func
    try:
        success = move_func(path, to)
        return success
    except OSError:
        log.debug("Could not copy this file - destination most likely not writable!")
        return False
