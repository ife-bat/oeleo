"""SSH to a server that runs Windows (OpenSSH Server with its default shell, cmd.exe).

Skipped unless OELEO_WINDOWS_SSH_DIR is a folder on such a server. CI starts one
with tests/windows-ssh-server.ps1, see the `ssh-windows-server` job.
"""

import os
import uuid
from pathlib import PureWindowsPath

import pytest

from oeleo.connectors import SSHConnector
from oeleo.errors import OeleoConnectionError, OeleoMissingFolder
from oeleo.transferlog import verify_transfer_log
from oeleo.utils import calculate_checksum
from oeleo.workers import ssh_worker

pytestmark = [
    pytest.mark.ssh_windows_server,
    pytest.mark.skipif(
        not os.getenv("OELEO_WINDOWS_SSH_DIR"),
        reason="Set OELEO_WINDOWS_SSH_DIR to test against a Windows SSH server.",
    ),
]


def _connector(directory, **kwargs):
    kwargs = {"use_password": True, "is_posix": False, **kwargs}
    return SSHConnector(directory=directory, **kwargs)


@pytest.fixture
def remote_dir():
    """A new, empty folder on the Windows server."""
    directory = PureWindowsPath(os.environ["OELEO_WINDOWS_SSH_DIR"]) / uuid.uuid4().hex
    connector = _connector(directory)
    try:
        connector.create_directory()
        yield directory
        connector.c.run(f'rmdir /s /q "{directory}"', hide=True, in_stream=False)
    finally:
        connector.close()


@pytest.fixture
def connector(remote_dir):
    connector = _connector(remote_dir)
    connector.connect()
    yield connector
    connector.close()


def _remote_bytes(connector, path):
    """Read a file back over SFTP, without using oeleo's own code."""
    with connector.c.sftp().open("/" + PureWindowsPath(path).as_posix(), "rb") as f:
        return f.read()


@pytest.mark.parametrize("use_password", [True, False], ids=["password", "key"])
def test_login(remote_dir, use_password):
    connector = _connector(remote_dir, use_password=use_password)
    try:
        connector.ensure_connection()
    finally:
        connector.close()


def test_wrong_password_is_named_as_the_reason(remote_dir, monkeypatch):
    monkeypatch.setenv("OELEO_PASSWORD", "not-the-password")
    connector = _connector(remote_dir)
    try:
        with pytest.raises(OeleoConnectionError, match="refused the user name or"):
            connector.ensure_connection()
    finally:
        connector.close()


def test_create_directory(remote_dir):
    connector = _connector(remote_dir / "new folder")
    try:
        with pytest.raises(OeleoMissingFolder):
            connector.ensure_connection()
        connector.create_directory()
        connector.ensure_connection()

        connector.directory = remote_dir / "missing" / "new"
        with pytest.raises(OeleoConnectionError, match="missing does not exist"):
            connector.create_directory()
    finally:
        connector.close()


@pytest.mark.parametrize(
    "name",
    ["data.res", "new dir/sub dir/spaced name.res", "måling æøå 25 °C.res"],
    ids=["plain", "new folders with spaces", "norwegian letters"],
)
def test_copy_and_checksum(connector, remote_dir, tmp_path, name):
    local_file = tmp_path / "local.res"
    local_file.write_bytes(b"cell\r\n\x00\x1a" * 1000)
    assert connector.move_func(local_file, remote_dir / name)
    assert _remote_bytes(connector, remote_dir / name) == local_file.read_bytes()
    assert connector.calculate_checksum(name) == calculate_checksum(local_file)


def test_copy_to_a_folder_below_the_home_folder(tmp_path):
    local_file = tmp_path / "data.res"
    local_file.write_text("cell")
    name = f"oeleo-{uuid.uuid4().hex}"
    connector = _connector(name)
    try:
        connector.create_directory()
        assert connector.move_func(local_file, connector.directory / "data.res")
        listing = connector.c.run(f"dir /b {name}", hide=True, in_stream=False)
        assert listing.stdout.split() == ["data.res"]
        checksum = calculate_checksum(local_file)
        assert connector.calculate_checksum("data.res") == checksum
        full_path = connector.directory / "data.res"  # as the worker asks for it
        assert connector.calculate_checksum(full_path) == checksum
        connector.c.run(f"rmdir /s /q {name}", hide=True, in_stream=False)
    finally:
        connector.close()


def test_copy_replaces_an_older_file(connector, remote_dir, tmp_path):
    local_file = tmp_path / "data.res"
    for content in (b"first version", b"second"):
        local_file.write_bytes(content)
        assert connector.move_func(local_file, remote_dir / "data.res")
        assert _remote_bytes(connector, remote_dir / "data.res") == content
    sftp_dir = "/" + remote_dir.as_posix()
    assert connector.c.sftp().listdir(sftp_dir) == ["data.res"]  # no temporary file


@pytest.mark.parametrize("algorithm", ["md5", "sha1", "sha256", "sha512"])
def test_checksum_algorithms(connector, remote_dir, tmp_path, algorithm):
    local_file = tmp_path / "data.res"
    local_file.write_bytes(b"cell data")
    assert connector.move_func(local_file, remote_dir / "data.res")
    expected = calculate_checksum(local_file, algorithm)
    assert connector.calculate_checksum("data.res", algorithm=algorithm) == expected


def test_checksum_of_an_empty_file(connector, remote_dir, tmp_path):
    local_file = tmp_path / "empty.res"
    local_file.touch()
    assert connector.move_func(local_file, remote_dir / "empty.res")
    assert connector.calculate_checksum("empty.res") == calculate_checksum(local_file)


def test_worker_copies_verifies_and_logs(remote_dir, tmp_path):
    src = tmp_path / "from"
    for sub in ("a", "b"):
        (src / sub).mkdir(parents=True)
        (src / sub / "data.res").write_text(f"cell {sub}")
    log_path = tmp_path / "transfers.jsonl"
    worker = ssh_worker(
        db_name=str(tmp_path / "db.sqlite"),
        base_directory_from=src,
        base_directory_to=str(remote_dir),
        extension=".res",
        use_password=True,
        is_posix=False,
        include_subdirs=True,
        external_subdirs=True,
        transfer_log=log_path,
    )
    worker.connect_to_db()
    try:
        for _ in range(2):  # the second run has nothing to copy
            worker.filter_local()
            assert worker.run() == []
        connector = worker.external_connector
        for sub in ("a", "b"):
            copied = _remote_bytes(connector, remote_dir / sub / "data.res")
            assert copied == (src / sub / "data.res").read_bytes()
    finally:
        worker.close()
    assert len(log_path.read_text().splitlines()) == 2
    assert verify_transfer_log(log_path)[0]


@pytest.mark.xfail(
    strict=True,
    raises=OeleoConnectionError,
    reason="Listing uses the Unix command find, so Worker.check() does not work yet.",
)
def test_list_files(connector, remote_dir, tmp_path):
    local_file = tmp_path / "data.res"
    local_file.write_text("cell")
    assert connector.move_func(local_file, remote_dir / "data.res")
    files = connector.base_filter_sub_method(".res")
    assert [PureWindowsPath(f) for f in files] == [remote_dir / "data.res"]
