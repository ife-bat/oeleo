import logging
import os
from pathlib import Path
from unittest.mock import MagicMock

import dotenv
import pytest

from oeleo import utils
from oeleo.connectors import LocalConnector, OeleoConnectionError
from oeleo.movers import connected_mover, simple_mover
from oeleo.schedulers import SimpleScheduler
from oeleo.utils import start_logger
from oeleo.workers import Worker, resolve_reconnect, simple_worker

start_logger()
log = logging.getLogger("test-oeleo")
TESTENV_PATH = Path(__file__).with_name(".testenv").resolve()


def test_import():
    from oeleo import connectors

    assert "SSHConnector" in dir(connectors)


def test_dotenv():
    dotenv.load_dotenv(TESTENV_PATH)
    assert "OELEO_BASE_DIR_FROM" in os.environ.keys()


# ----------- movers --------------------


def test_simple_mover(external_tmp_path, local_file_tmp_path):
    external_file_tmp_path = external_tmp_path / local_file_tmp_path.name
    assert not external_file_tmp_path.is_file()
    log.info(f"moving {local_file_tmp_path} to {external_file_tmp_path}")
    assert simple_mover(local_file_tmp_path, external_file_tmp_path)
    assert external_file_tmp_path.is_file()


def test_connected_mover_default_connector(external_tmp_path, local_file_tmp_path):
    external_file_tmp_path = external_tmp_path / local_file_tmp_path.name
    assert not external_file_tmp_path.is_file()
    log.info(f"moving {local_file_tmp_path} to {external_file_tmp_path}")
    assert connected_mover(local_file_tmp_path, external_file_tmp_path)
    assert external_file_tmp_path.is_file()


def test_connected_mover_ssh_connector():
    # NOT IMPLEMENTED YET
    # Currently tested "manually" by the developer.
    pass


def test_connected_mover_sharepoint_connector():
    # NOT IMPLEMENTED YET
    # Currently tested "manually" by the developer.
    pass


# ----------- connectors ----------------


def test_local_connector_filter(local_tmp_path):
    local_connector = LocalConnector(local_tmp_path)
    assert local_connector.directory.is_dir()
    base_filter = local_connector.base_filter_sub_method(".xyz")
    assert len(list(base_filter)) == 2
    base_filter = local_connector.base_filter_sub_method(".txt")
    assert len(list(base_filter)) == 1
    base_filter = local_connector.base_filter_sub_method(".*")
    assert len(list(base_filter)) == 3
    base_filter = local_connector.base_filter_sub_method(".kollargoll")
    assert len(list(base_filter)) == 0


def test_local_connector_calc_checksum(local_file_tmp_path):
    local_connector = LocalConnector(local_file_tmp_path.parent)
    assert local_connector.directory.is_dir()
    checksum = local_connector.calculate_checksum(local_file_tmp_path, algorithm="md5")
    assert checksum == "7920697396c631989f51a80df0813e86"


def test_local_connector_move(external_tmp_path, local_file_tmp_path):
    local_connector = LocalConnector(local_file_tmp_path.parent)
    external_file_tmp_path = external_tmp_path / local_file_tmp_path.name
    log.info(f"moving {local_file_tmp_path} to {external_file_tmp_path}")
    assert local_connector.move_func(local_file_tmp_path, external_file_tmp_path)


def test_ssh_connector_connect():
    # NOT IMPLEMENTED YET
    # Currently tested "manually" by the developer.
    pass


def test_ssh_connector_filter():
    # NOT IMPLEMENTED YET
    # Currently tested "manually" by the developer.
    pass


def test_ssh_connector_calc_checksum():
    # NOT IMPLEMENTED YET
    # Currently tested "manually" by the developer.
    pass


def test_ssh_connector_calc_move():
    # NOT IMPLEMENTED YET
    # Currently tested "manually" by the developer.
    pass


def test_sharepoint_connector():
    # NOT IMPLEMENTED YET
    # Currently tested "manually" by the developer.
    pass


# ----------- utils ------------------


def test_calculate_checksum(local_file_tmp_path):
    assert (
        utils.calculate_checksum(local_file_tmp_path, "md5")
        == pytest.checksum_local_file_tmp_path
    )


def test_logger():
    utils.start_logger()
    logging.info("Hello from oeleo test suite")


# ----------- filters ----------------


# ----------- models -----------------


# ----------- checkers ---------------


# ----------- reporters --------------


# ----------- layouts ----------------


# ----------- schedulers -------------


# ----------- workers ----------------


def test_simple_worker(simple_worker_with_two_matching_and_one_not_matching):
    filter_extension = os.environ["OELEO_FILTER_EXTENSION"]
    log.info(f"{filter_extension=}")
    worker = simple_worker_with_two_matching_and_one_not_matching
    from_directory = worker.local_connector.directory
    to_directory = worker.external_connector.directory

    assert from_directory.is_dir()
    assert to_directory.is_dir()
    assert len(os.listdir(to_directory)) == 0

    log.info(f"connecting to db: {worker.bookkeeper.db_name}")
    worker.connect_to_db()
    worker.filter_local()
    worker.check()
    worker.filter_local()
    worker.run()

    assert len(os.listdir(from_directory)) == 3
    assert len(os.listdir(to_directory)) == 2


def test_ssh_worker():
    # NOT IMPLEMENTED YET
    # Currently tested "manually" by the developer.
    pass


def test_worker_with_simple_scheduler(
    simple_worker_with_two_matching_and_one_not_matching,
):
    worker = simple_worker_with_two_matching_and_one_not_matching
    from_directory = worker.local_connector.directory
    to_directory = worker.external_connector.directory

    s = SimpleScheduler(
        simple_worker_with_two_matching_and_one_not_matching,
        run_interval_time=0.1,
        max_run_intervals=2,
    )
    s.start()

    assert len(os.listdir(from_directory)) == 3
    assert len(os.listdir(to_directory)) == 2


def test_worker_with_simple_scheduler_with_subdirs(
    local_tmp_path_with_subdirs,
    external_tmp_path,
    db_tmp_path,
):
    worker = simple_worker(
        db_name=db_tmp_path,
        base_directory_from=local_tmp_path_with_subdirs,
        base_directory_to=external_tmp_path,
        include_subdirs=True,
        external_subdirs=True,
    )
    from_directory = worker.local_connector.directory
    to_directory = worker.external_connector.directory

    s = SimpleScheduler(
        worker,
        run_interval_time=0.1,
        max_run_intervals=2,
    )
    s.start()

    assert len(list(Path(from_directory).rglob("*.xyz"))) == 4
    assert len(list(Path(to_directory).rglob("*.xyz"))) == 4


def _worker_with_mock_external(tmp_path, reconnect=False, move_side_effect=None):
    """Build a Worker with mocked connectors/bookkeeper for reconnect tests."""
    local = MagicMock()
    local.directory = tmp_path / "from"
    local.directory.mkdir(exist_ok=True)

    external = MagicMock()
    external.directory = tmp_path / "to"
    external.directory.mkdir(exist_ok=True)
    if move_side_effect is not None:
        external.move_func.side_effect = move_side_effect
    else:
        external.move_func.return_value = True

    bookkeeper = MagicMock()
    bookkeeper.is_changed.return_value = True

    checker = MagicMock()
    checker.check.return_value = {"checksum": "abc"}

    reporter = MagicMock()
    reporter.should_die.return_value = False

    worker = Worker(
        checker=checker,
        bookkeeper=bookkeeper,
        local_connector=local,
        external_connector=external,
        reporter=reporter,
        reconnect=reconnect,
    )
    return worker, external


def test_reconnect_false_skips_per_file_reconnect(tmp_path):
    worker, external = _worker_with_mock_external(tmp_path, reconnect=False)
    for i in range(3):
        f = tmp_path / "from" / f"file{i}.xyz"
        f.write_text("data")
        worker._process_file(f)

    assert external.reconnect.call_count == 0
    assert external.move_func.call_count == 3


def test_reconnect_true_reconnects_before_each_changed_file(tmp_path):
    worker, external = _worker_with_mock_external(tmp_path, reconnect=True)
    for i in range(3):
        f = tmp_path / "from" / f"file{i}.xyz"
        f.write_text("data")
        worker._process_file(f)

    assert external.reconnect.call_count == 3
    assert external.move_func.call_count == 3


def test_failed_move_reconnects_even_when_reconnect_false(tmp_path):
    worker, external = _worker_with_mock_external(
        tmp_path, reconnect=False, move_side_effect=[False, True]
    )
    f = tmp_path / "from" / "file.xyz"
    f.parent.mkdir(exist_ok=True)
    f.write_text("data")

    result = worker._process_file(f)

    assert result is None
    assert external.reconnect.call_count == 1
    assert external.move_func.call_count == 2


def test_resolve_reconnect_defaults_and_env(monkeypatch):
    monkeypatch.delenv("OELEO_RECONNECT", raising=False)
    assert resolve_reconnect(None) is False
    assert resolve_reconnect(True) is True
    assert resolve_reconnect(False) is False

    monkeypatch.setenv("OELEO_RECONNECT", "true")
    assert resolve_reconnect(None) is True
    assert resolve_reconnect(False) is False


def test_simple_worker_reconnect_from_env(
    monkeypatch, db_tmp_path, local_tmp_path, external_tmp_path
):
    monkeypatch.delenv("OELEO_RECONNECT", raising=False)
    worker = simple_worker(
        db_name=db_tmp_path,
        base_directory_from=local_tmp_path,
        base_directory_to=external_tmp_path,
    )
    assert worker.reconnect is False

    monkeypatch.setenv("OELEO_RECONNECT", "1")
    worker_env = simple_worker(
        db_name=db_tmp_path,
        base_directory_from=local_tmp_path,
        base_directory_to=external_tmp_path,
    )
    assert worker_env.reconnect is True

    worker_kw = simple_worker(
        db_name=db_tmp_path,
        base_directory_from=local_tmp_path,
        base_directory_to=external_tmp_path,
        reconnect=False,
    )
    assert worker_kw.reconnect is False


def test_local_ensure_connection_ok_and_missing(tmp_path):
    dest = tmp_path / "to"
    dest.mkdir()
    LocalConnector(directory=dest).ensure_connection()

    missing = tmp_path / "missing"
    with pytest.raises(OeleoConnectionError):
        LocalConnector(directory=missing).ensure_connection()


def test_run_aborts_when_ensure_connection_fails_at_start(tmp_path):
    worker, external = _worker_with_mock_external(tmp_path)
    external.ensure_connection.side_effect = OeleoConnectionError("gone")
    files = []
    for i in range(3):
        f = tmp_path / "from" / f"file{i}.xyz"
        f.write_text("data")
        files.append(f)
    worker.file_names = files

    with pytest.raises(OeleoConnectionError):
        worker.run()

    assert external.move_func.call_count == 0
    worker.reporter.notify.assert_called()


def test_run_aborts_mid_run_when_connection_lost_after_failed_move(tmp_path):
    worker, external = _worker_with_mock_external(tmp_path)
    # Start probe OK; after the second file's exhausted retries, probe fails.
    external.ensure_connection.side_effect = [None, OeleoConnectionError("gone")]
    external.move_func.side_effect = [True, False, False]
    files = []
    for i in range(3):
        f = tmp_path / "from" / f"file{i}.xyz"
        f.write_text("data")
        files.append(f)
    worker.file_names = files

    with pytest.raises(OeleoConnectionError):
        worker.run()

    # file0: one move; file1: two moves; file2 never reached
    assert external.move_func.call_count == 3
    assert worker.bookkeeper.update_record.call_count == 1


def test_run_continues_when_move_fails_but_connection_ok(tmp_path):
    worker, external = _worker_with_mock_external(tmp_path)
    external.move_func.return_value = False
    files = []
    for i in range(3):
        f = tmp_path / "from" / f"file{i}.xyz"
        f.write_text("data")
        files.append(f)
    worker.file_names = files

    worker.run()

    assert external.move_func.call_count == 6  # two attempts per file
    # start-of-run + once after each failed file
    assert external.ensure_connection.call_count == 4


def test_scheduler_retries_next_interval_after_connection_loss(tmp_path):
    worker, external = _worker_with_mock_external(tmp_path)
    external.ensure_connection.side_effect = OeleoConnectionError("gone")
    f = tmp_path / "from" / "file.xyz"
    f.write_text("data")
    worker.file_names = [f]
    worker.filter_local = MagicMock(return_value=[f])

    s = SimpleScheduler(
        worker,
        run_interval_time=0.05,
        max_run_intervals=2,
    )
    s.start()

    assert s._run_counter == 2
    assert external.move_func.call_count == 0
    assert external.ensure_connection.call_count == 2
