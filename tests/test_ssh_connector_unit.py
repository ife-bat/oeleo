"""SSHConnector behaviour with a fake Fabric connection (no SSH server needed)."""

from pathlib import PurePosixPath, PureWindowsPath
from unittest.mock import MagicMock, patch

import pytest

from oeleo import connectors
from oeleo.connectors import SSHConnector
from oeleo.errors import OeleoConnectionError, OeleoTransferError


@pytest.fixture
def ssh_env(monkeypatch):
    monkeypatch.setenv("OELEO_PASSWORD", "secret")
    monkeypatch.setenv("OELEO_USERNAME", "tester")
    monkeypatch.setenv("OELEO_EXTERNAL_HOST", "localhost")


def _result(ok=True, stdout=""):
    r = MagicMock()
    r.ok = ok
    r.stdout = stdout
    return r


@pytest.fixture
def con(ssh_env):
    """A connector whose Fabric connection is a MagicMock."""
    c = SSHConnector(directory="/remote", use_password=True, copy_tool="builtin")
    c.c = MagicMock()
    c.c.run.return_value = _result()
    return c


def test_reconnect_wraps_errors(con):
    con.c.close.side_effect = RuntimeError("socket closed")
    with pytest.raises(OeleoConnectionError, match="close"):
        con.reconnect()

    con.c.close.side_effect = None
    with (
        patch.object(con, "connect", side_effect=RuntimeError("refused")),
        pytest.raises(OeleoConnectionError, match="connect"),
    ):
        con.reconnect()


def test_ensure_connection(con):
    con.ensure_connection()
    assert con.c.run.call_args.args[0] == "test -d /remote"

    con.c.run.return_value = _result(ok=False)
    with pytest.raises(OeleoConnectionError, match="not available"):
        con.ensure_connection()

    con.c.run.side_effect = EOFError()
    with pytest.raises(
        OeleoConnectionError, match="Lost connection to SSH server localhost .EOFError"
    ):
        con.ensure_connection()


def test_ensure_connection_connects_first(con):
    con.c = None
    with (
        patch.object(con, "connect", side_effect=RuntimeError("refused")),
        pytest.raises(
            OeleoConnectionError,
            match="could not connect to SSH server localhost: RuntimeError: refused",
        ),
    ):
        con.ensure_connection()


def test_listing_skips_temporary_upload_files(con):
    con.c.run.return_value = _result(
        stdout="/remote/a.xyz\n/remote/.a.xyz.oeleo-tmp\n/remote/b.xyz\n"
    )
    with patch.object(connectors.tools, "is_temporary_name", lambda f: "tmp" in f):
        files = con.base_filter_sub_method(".xyz")
    assert files == [PurePosixPath("/remote/a.xyz"), PurePosixPath("/remote/b.xyz")]
    assert "-maxdepth 1" in con.c.run.call_args.args[0]


def test_listing_with_subdirs_has_no_depth_limit(con):
    con.include_subdirs = True
    con.base_filter_sub_method([".xyz", ".csv"])
    commands = [call.args[0] for call in con.c.run.call_args_list]
    assert len(commands) == 2
    assert all("-maxdepth" not in cmd for cmd in commands)


def test_checksum_uses_first_word_of_output(con):
    con.c.run.return_value = _result(stdout="abc123  /remote/a.xyz\n")
    assert con.calculate_checksum("a.xyz", algorithm="sha256") == "abc123"
    assert con.c.run.call_args.args[0] == "sha256sum /remote/a.xyz"


def test_move_uploads_to_temporary_name_then_renames(con):
    to = PurePosixPath("/remote/sub/a.xyz")
    assert con.move_func("local/a.xyz", to) is True

    assert con.c.run.call_args_list[0].args[0] == "mkdir -p /remote/sub"
    remote_tmp = con.c.put.call_args.kwargs["remote"]
    assert remote_tmp != str(to)
    con.c.sftp.return_value.posix_rename.assert_called_once_with(remote_tmp, str(to))


def test_move_falls_back_to_plain_rename(con):
    sftp = con.c.sftp.return_value
    sftp.posix_rename.side_effect = OSError("not supported")
    assert con.move_func("local/a.xyz", PurePosixPath("/remote/a.xyz")) is True
    sftp.remove.assert_called_once_with("/remote/a.xyz")
    sftp.rename.assert_called_once()


def test_move_retries_then_gives_up(con):
    con.c.put.side_effect = OSError("broken pipe")
    with (
        patch.object(connectors.time, "sleep"),
        patch.object(con, "reconnect") as reconnect,
    ):
        assert con.move_func("local/a.xyz", PurePosixPath("/remote/a.xyz")) is False
    assert con.c.put.call_count == connectors.CONNECTION_RETRIES
    assert reconnect.call_count == connectors.CONNECTION_RETRIES


def test_rsync_is_not_used_with_password_login(ssh_env):
    c = SSHConnector(directory="/remote", use_password=True, copy_tool="rsync")
    assert c.active_tool == "builtin"


def test_rsync_is_used_when_everything_is_in_place(ssh_env, monkeypatch):
    monkeypatch.setenv("OELEO_KEY_FILENAME", "/keys/id")
    monkeypatch.setattr(connectors.sys, "platform", "linux")
    c = SSHConnector(directory="/remote", use_password=False, copy_tool="auto")
    c.c = MagicMock()
    c.c.run.return_value = _result(stdout="/usr/bin/rsync\n")
    with (
        patch.object(connectors.tools, "rsync_local_available", return_value=True),
        patch.object(connectors.tools, "ssh_login_works", return_value=True),
    ):
        assert c.active_tool == "rsync"


def test_rsync_failure_is_retried(ssh_env, monkeypatch):
    monkeypatch.setenv("OELEO_KEY_FILENAME", "/keys/id")
    c = SSHConnector(directory="/remote", use_password=False)
    c.c = MagicMock()
    c.c.run.return_value = _result()
    c._active_tool = "rsync"
    with (
        patch.object(c, "_rsync_put", side_effect=[False, True]) as put,
        patch.object(connectors.time, "sleep"),
        patch.object(c, "reconnect"),
    ):
        assert c.move_func("local/a.xyz", PurePosixPath("/remote/a.xyz")) is True
    assert put.call_count == 2


def test_windows_server_paths(ssh_env):
    c = SSHConnector(directory=r"C:\data", use_password=True, is_posix=False)
    assert c._remote_shell_token(r"C:\my data") == '"C:\\my data"'
    c.c = MagicMock()
    c.c.run.return_value = _result()
    c.ensure_connection()
    assert c.c.run.call_args.args[0].startswith("if not exist")


def test_server_text_is_read_as_utf8_whatever_this_computer_uses(ssh_env):
    connector = SSHConnector(directory="/remote", use_password=True)
    connector.connect()  # Fabric connects at the first command, so no server is needed
    assert connector.c.config.run.encoding == "utf-8"


@pytest.fixture
def windows_con(ssh_env):
    c = SSHConnector(directory=r"C:\my data", use_password=True, is_posix=False)
    c.c = MagicMock()
    return c


def test_windows_server_gets_sftp_paths(windows_con):
    """Fabric takes C:\\... for a path relative to the home folder."""
    to = windows_con.directory / "sub" / "a.xyz"
    assert windows_con.move_func("local/a.xyz", to) is True
    remote_tmp = windows_con.c.put.call_args.kwargs["remote"]
    assert remote_tmp.startswith("/C:/my data/sub/")
    windows_con.c.sftp.return_value.posix_rename.assert_called_once_with(
        remote_tmp, "/C:/my data/sub/a.xyz"
    )


@pytest.mark.parametrize(
    ("path", "expected"),
    [
        (r"C:\data\a.xyz", "/C:/data/a.xyz"),
        (r"data\a.xyz", "data/a.xyz"),  # relative to the home folder, as in commands
        (r"\\server\share\a.xyz", "//server/share/a.xyz"),
    ],
)
def test_windows_server_sftp_path_forms(windows_con, path, expected):
    assert windows_con._sftp_path(PureWindowsPath(path)) == expected


@pytest.mark.parametrize("checksum", ["900150983cd24fb0d6963f7d28e17f72", "90 01" * 8])
def test_windows_server_checksum(windows_con, checksum):
    windows_con.c.run.return_value = _result(
        stdout=f"MD5-hash av C:\\my data\\a.xyz:\r\n{checksum}\r\nCertUtil: ferdig.\r\n"
    )
    result = windows_con.calculate_checksum("a.xyz", algorithm="md5")
    assert result == checksum.replace(" ", "")
    command = windows_con.c.run.call_args.args[0]
    assert command == r'certutil -hashfile "C:\my data\a.xyz" MD5'


@pytest.mark.parametrize(
    "name",
    [
        r"..\..\evil.xyz",
        r"C:\evil.xyz",
        "D:evil.xyz",
        "a.xyz:evil",
        r".. \evil.xyz",
        "a.xyz.",
    ],
)
def test_windows_server_refuses_names_that_lead_to_another_folder(windows_con, name):
    """Linux allows these file names, but on Windows they are paths."""
    source = PurePosixPath("/data") / name
    assert windows_con.move_func(source, windows_con.directory / name) is False
    windows_con.c.put.assert_not_called()
    windows_con.c.run.assert_not_called()


def test_windows_server_answer_without_checksum(windows_con):
    windows_con.c.run.return_value = _result(stdout="CertUtil: Access is denied.\r\n")
    with pytest.raises(OeleoTransferError, match="no checksum"):
        windows_con.calculate_checksum("a.xyz")


@pytest.mark.parametrize("directory", ["data", "/data"])
@pytest.mark.parametrize("with_directory", [True, False])
def test_checksum_path_has_the_folder_once(ssh_env, directory, with_directory):
    c = SSHConnector(directory=directory, use_password=True)
    c.c = MagicMock()
    c.c.run.return_value = _result(stdout="abc123  a.xyz")
    c.calculate_checksum(c.directory / "a.xyz" if with_directory else "a.xyz")
    assert c.c.run.call_args.args[0] == f"sha256sum {directory}/a.xyz"
