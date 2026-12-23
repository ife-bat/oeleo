"""Share login for UNC destinations and the CLI message for an unreachable one."""

import sys
from pathlib import Path

import pytest

from oeleo import cli, shares
from oeleo.connectors import LocalConnector
from oeleo.errors import OeleoConnectionError


@pytest.mark.parametrize(
    "path, root",
    [
        (r"\\server\raw\cycler-3", r"\\server\raw"),
        (r"\\10.40.1.10\raw", r"\\10.40.1.10\raw"),
        ("//server/raw/x", r"\\server\raw"),
        (r"C:\data\raw", None),
        ("/srv/oeleo/raw", None),
        ("relative/dir", None),
    ],
)
def test_share_root(path, root):
    assert shares.share_root(path) == root


def test_connector_logs_in_to_the_share_before_checking(monkeypatch, tmp_path):
    calls = []
    monkeypatch.setattr(shares, "connect_share", lambda *a: calls.append(a))
    monkeypatch.setattr(shares, "share_root", lambda p: r"\\server\raw")
    connector = LocalConnector(
        directory=tmp_path, share_username="oeleo", share_password="pw"
    )
    connector.ensure_connection()
    assert calls == [(r"\\server\raw", "oeleo", "pw")]


def test_connector_reads_share_login_from_environment(monkeypatch, tmp_path):
    monkeypatch.setenv("OELEO_SHARE_USERNAME", "labuser")
    monkeypatch.setenv("OELEO_SHARE_PASSWORD", "secret")
    connector = LocalConnector(directory=tmp_path)
    assert connector.share_username == "labuser"
    assert connector.share_password == "secret"


def test_no_share_login_without_user_name(monkeypatch, tmp_path):
    monkeypatch.delenv("OELEO_SHARE_USERNAME", raising=False)
    calls = []
    monkeypatch.setattr(shares, "connect_share", lambda *a: calls.append(a))
    monkeypatch.setattr(shares, "share_root", lambda p: r"\\server\raw")
    LocalConnector(directory=tmp_path).ensure_connection()
    assert calls == []


def test_no_share_login_for_a_local_folder(monkeypatch, tmp_path):
    calls = []
    monkeypatch.setattr(shares, "connect_share", lambda *a: calls.append(a))
    LocalConnector(
        directory=tmp_path, share_username="oeleo", share_password="pw"
    ).ensure_connection()
    assert calls == []


def test_failed_share_login_is_a_connection_error(monkeypatch, tmp_path):
    def refuse(*args):
        raise OeleoConnectionError("could not log in to \\\\server\\raw: bad password")

    monkeypatch.setattr(shares, "connect_share", refuse)
    monkeypatch.setattr(shares, "share_root", lambda p: r"\\server\raw")
    connector = LocalConnector(
        directory=tmp_path, share_username="oeleo", share_password="pw"
    )
    with pytest.raises(OeleoConnectionError, match="bad password"):
        connector.ensure_connection()


@pytest.mark.skipif(sys.platform == "win32", reason="checks the non-Windows path")
def test_connect_share_does_nothing_off_windows():
    shares.connect_share(r"\\server\raw", "oeleo", "pw")  # no error, no effect


@pytest.mark.skipif(sys.platform != "win32", reason="needs Windows networking")
def test_connect_share_reports_windows_error():
    # .invalid never resolves, so Windows refuses quickly with a readable error.
    with pytest.raises(OeleoConnectionError, match=r"\\\\oeleo-test\.invalid\\raw"):
        shares.connect_share(r"\\oeleo-test.invalid\raw", "nobody", "nothing")


def test_cli_prints_short_message_when_destination_is_unreachable(
    monkeypatch, tmp_path, capsys
):
    missing = tmp_path / "gone" / "to"  # a missing parent is not created
    monkeypatch.setenv("OELEO_BASE_DIR_FROM", str(tmp_path))
    monkeypatch.setenv("OELEO_BASE_DIR_TO", str(missing))
    monkeypatch.setenv("OELEO_DB_NAME", str(tmp_path / "t.db"))
    monkeypatch.setenv("OELEO_FILTER_EXTENSION", ".res")
    monkeypatch.setenv("OELEO_LOG_DIR", str(tmp_path))
    (tmp_path / "a.res").write_text("x")

    code = cli.main(["run", "--target", "local"])

    err = capsys.readouterr().err
    assert code == 4
    assert "cannot reach the destination" in err
    assert str(Path(missing)) in err
    assert "Traceback" not in err
