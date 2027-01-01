import os
import shlex
from pathlib import PurePosixPath

import pytest

from oeleo.connectors import SSHConnector
from oeleo.errors import OeleoConnectionError, OeleoMissingFolder
from oeleo.utils import calculate_checksum


def _run_quoted(connector, template, *parts, **kwargs):
    """Run a remote command with each path-like part shell-quoted."""
    quoted = [shlex.quote(str(p)) for p in parts]
    return connector.c.run(template.format(*quoted), **kwargs)


@pytest.mark.ssh
def test_ssh_connector_no_subdirs(ssh_remote_dir):
    connector = SSHConnector(
        directory=ssh_remote_dir,
        use_password=True,
        is_posix=True,
        include_subdirs=False,
    )
    connector.connect()
    try:
        files = connector.base_filter_sub_method(".txt")
        file_names = {f.name for f in files}
        assert "root.txt" in file_names
        assert "nested.txt" not in file_names
    finally:
        connector.close()


@pytest.mark.ssh
def test_ssh_connector_with_subdirs(ssh_remote_dir):
    connector = SSHConnector(
        directory=ssh_remote_dir,
        use_password=True,
        is_posix=True,
        include_subdirs=True,
    )
    connector.connect()
    try:
        files = connector.base_filter_sub_method(".txt")
        file_names = {f.name for f in files}
        assert "root.txt" in file_names
        assert "nested.txt" in file_names
    finally:
        connector.close()


@pytest.mark.ssh
def test_ssh_connector_creates_missing_remote_dirs(ssh_remote_dir, tmp_path):
    connector = SSHConnector(
        directory=ssh_remote_dir,
        use_password=True,
        is_posix=True,
        include_subdirs=True,
    )
    connector.connect()
    try:
        local_file = tmp_path / "local.txt"
        local_file.write_text("hello")

        remote_dir = PurePosixPath(ssh_remote_dir) / "newdir"
        remote_file = remote_dir / "local.txt"

        _run_quoted(
            connector,
            "rm -rf {}",
            remote_dir,
            hide=True,
            in_stream=False,
            warn=True,
        )

        success = connector.move_func(local_file, remote_file)
        assert success is True

        result = _run_quoted(
            connector,
            "test -f {}",
            remote_file,
            hide=True,
            in_stream=False,
            warn=True,
        )
        assert result.ok
    finally:
        connector.close()


@pytest.mark.ssh
def test_ssh_connector_handles_spaces_in_remote_path(ssh_remote_dir, tmp_path):
    connector = SSHConnector(
        directory=ssh_remote_dir,
        use_password=True,
        is_posix=True,
        include_subdirs=True,
    )
    connector.connect()
    try:
        local_file = tmp_path / "spaced name.txt"
        local_file.write_text("hello spaces")

        remote_dir = PurePosixPath(ssh_remote_dir) / "dir with spaces"
        remote_file = remote_dir / "spaced name.txt"

        _run_quoted(
            connector,
            "rm -rf {}",
            remote_dir,
            hide=True,
            in_stream=False,
            warn=True,
        )

        success = connector.move_func(local_file, remote_file)
        assert success is True

        checksum = connector.calculate_checksum(
            PurePosixPath("dir with spaces") / "spaced name.txt"
        )
        assert checksum == calculate_checksum(local_file)

        files = connector.base_filter_sub_method(".txt")
        assert any(f.name == "spaced name.txt" for f in files)

        result = _run_quoted(
            connector,
            "test -f {}",
            remote_file,
            hide=True,
            in_stream=False,
            warn=True,
        )
        assert result.ok
    finally:
        connector.close()


@pytest.mark.ssh
def test_ssh_file_names_with_norwegian_letters(ssh_remote_dir, tmp_path):
    """Windows does not use UTF-8 by default, but the server does."""
    name = "måling æøå 25 °C.res"
    local_file = tmp_path / name
    local_file.write_text("cell")
    connector = SSHConnector(directory=ssh_remote_dir, use_password=True)
    connector.connect()
    try:
        remote_file = PurePosixPath(ssh_remote_dir) / name
        assert connector.move_func(local_file, remote_file)
        assert connector.calculate_checksum(name) == calculate_checksum(local_file)
        assert connector.base_filter_sub_method(".res") == [remote_file]
    finally:
        connector.close()


# --------------------------------------------------------------- v0.8
# Key-based login needs OELEO_KEY_FILENAME; the rsync test also needs rsync on both sides.


@pytest.fixture
def ssh_key_remote_dir(ssh_remote_dir):
    if not os.getenv("OELEO_KEY_FILENAME"):
        pytest.skip("Set OELEO_KEY_FILENAME for key-based SSH tests.")
    return ssh_remote_dir


@pytest.mark.ssh
def test_ssh_rsync_copy_and_delta_update(ssh_key_remote_dir, tmp_path):
    from oeleo import tools

    if not tools.rsync_local_available():
        pytest.skip("rsync/ssh not installed locally")
    connector = SSHConnector(directory=ssh_key_remote_dir, copy_tool="rsync")
    connector.connect()
    try:
        if connector.active_tool != "rsync":
            pytest.skip(
                "rsync not usable: missing on the server or host key not in known_hosts"
            )
        local_file = tmp_path / "growing file.res"
        local_file.write_bytes(b"0123456789" * 100_000)
        remote_file = PurePosixPath(ssh_key_remote_dir) / "rs" / "growing file.res"

        assert connector.move_func(local_file, remote_file)
        with open(local_file, "ab") as f:
            f.write(b"more data")
        assert connector.move_func(local_file, remote_file)

        assert connector.calculate_checksum(remote_file) == calculate_checksum(
            local_file
        )
        listing = connector._list_content("*", max_depth=None, hide=True)
        assert not any(".oeleo" in line for line in listing)
    finally:
        connector.close()


@pytest.mark.ssh
@pytest.mark.parametrize("login", ["password", "key"])
def test_ssh_worker_end_to_end_with_subdirs_verify_and_log(
    ssh_remote_dir, tmp_path, login
):
    from oeleo.transferlog import verify_transfer_log
    from oeleo.workers import ssh_worker

    if login == "key" and not os.getenv("OELEO_KEY_FILENAME"):
        pytest.skip("Set OELEO_KEY_FILENAME for key-based SSH tests.")
    remote_dir = PurePosixPath(ssh_remote_dir) / f"worker-{login}"
    connector = SSHConnector(directory=remote_dir, use_password=True)
    connector.connect()
    try:
        connector.create_directory()
    finally:
        connector.close()

    src = tmp_path / "from"
    for sub in ("a", "b"):
        (src / sub).mkdir(parents=True)
        (src / sub / "data.res").write_text(f"cell {sub}")
    log_path = tmp_path / "transfers.jsonl"
    worker = ssh_worker(
        db_name=str(tmp_path / "db.sqlite"),
        base_directory_from=src,
        base_directory_to=remote_dir,
        extension=".res",
        use_password=login == "password",
        include_subdirs=True,
        external_subdirs=True,
        transfer_log=log_path,
    )
    worker.connect_to_db()
    try:
        worker.filter_local()
        worker.run()
        worker.filter_local()
        worker.run()  # second run: nothing to copy
        for sub in ("a", "b"):
            name = f"{sub}/data.res"
            remote_checksum = worker.external_connector.calculate_checksum(name)
            assert remote_checksum == calculate_checksum(src / name)
    finally:
        worker.close()

    rows = {r.local_name: r for r in worker.bookkeeper.db_model.select()}
    assert set(rows) == {"a/data.res", "b/data.res"}
    assert all(r.code == 1 and r.hash_algorithm == "sha256" for r in rows.values())
    assert len(log_path.read_text().splitlines()) == 2
    assert verify_transfer_log(log_path)[0]


@pytest.mark.ssh
def test_ssh_create_directory(ssh_remote_dir):
    new = f"{ssh_remote_dir}/new folder"
    connector = SSHConnector(directory=new, use_password=True)
    try:
        with pytest.raises(OeleoMissingFolder):
            connector.ensure_connection()
        connector.create_directory()
        connector.ensure_connection()

        connector.directory = PurePosixPath(ssh_remote_dir) / "missing" / "new"
        with pytest.raises(OeleoConnectionError, match="missing does not exist"):
            connector.create_directory()
    finally:
        connector.close()


@pytest.mark.ssh
def test_ssh_wrong_password_is_named_as_the_reason(ssh_remote_dir, monkeypatch):
    monkeypatch.setenv("OELEO_PASSWORD", "not-the-password")
    connector = SSHConnector(directory=ssh_remote_dir, use_password=True)
    try:
        with pytest.raises(OeleoConnectionError, match="refused the user name or"):
            connector.ensure_connection()
    finally:
        connector.close()


@pytest.mark.ssh
def test_ssh_worker_with_a_folder_below_the_home_folder(ssh_remote_dir, tmp_path):
    """OELEO_BASE_DIR_TO can be relative; the copy must still pass verification."""
    from oeleo.workers import ssh_worker

    src = tmp_path / "from"
    src.mkdir()
    (src / "data.res").write_text("cell")
    connector = SSHConnector(directory=ssh_remote_dir, use_password=True)
    connector.connect()
    try:
        home = connector.c.run("pwd", hide=True, in_stream=False).stdout.strip()
    finally:
        connector.close()
    relative = os.path.relpath(ssh_remote_dir, home).replace(os.sep, "/")
    worker = ssh_worker(
        db_name=":memory:",
        base_directory_from=src,
        base_directory_to=f"{relative}/below-home",
        extension=".res",
        use_password=True,
    )
    worker.connect_to_db()
    try:
        worker.filter_local()
        assert worker.run() == []
    finally:
        worker.close()
