"""Tests for external copy tools (rsync/robocopy), the Graph SharePoint
connector (with a fake HTTP session) and the watch trigger."""

import json
import time
from pathlib import Path, PurePosixPath
from unittest.mock import MagicMock

import pytest

from oeleo import tools
from oeleo.connectors import LocalConnector, SSHConnector
from oeleo.sharepoint import SIMPLE_UPLOAD_LIMIT, SharePointConnector

# ------------------------------------------------------------------ tools


def test_resolve_copy_tool(monkeypatch):
    monkeypatch.delenv("OELEO_COPY_TOOL", raising=False)
    assert tools.resolve_copy_tool() == "auto"
    monkeypatch.setenv("OELEO_COPY_TOOL", "RSYNC")
    assert tools.resolve_copy_tool() == "rsync"
    assert tools.resolve_copy_tool("builtin") == "builtin"
    with pytest.raises(ValueError):
        tools.resolve_copy_tool("scp")


def test_split_host_port():
    assert tools.split_host_port("localhost:2222") == ("localhost", "2222")
    assert tools.split_host_port("server.example.org") == ("server.example.org", None)


def test_build_rsync_command(monkeypatch):
    monkeypatch.setattr(tools.sys, "platform", "linux")
    cmd = tools.build_rsync_command(
        PurePosixPath("/data/a b.res"),  # a Linux path, also when run on Windows
        "/srv/raw/a b.res",
        "lab",
        "srv:2222",
        key_filename="/k/id",
    )
    assert cmd[0] == "rsync"
    assert "--protect-args" in cmd and "--partial-dir=.oeleo-partial" in cmd
    ssh = cmd[cmd.index("-e") + 1]
    assert "-p 2222" in ssh and "-i /k/id" in ssh and "BatchMode=yes" in ssh
    assert "StrictHostKeyChecking=yes" in ssh
    assert cmd[-2:] == ["/data/a b.res", "lab@srv:/srv/raw/a b.res"]


def test_rsync_source_path_on_windows(monkeypatch):
    monkeypatch.setattr(tools.sys, "platform", "win32")
    monkeypatch.delenv("OELEO_RSYNC_DRIVE_PREFIX", raising=False)
    assert tools.rsync_source_path(r"C:\data\run 1.res") == "/cygdrive/c/data/run 1.res"


def test_is_temporary_name():
    assert tools.is_temporary_name("/x/.a.res.oeleo-part")
    assert tools.is_temporary_name("/x/.oeleo-partial/a.res")
    assert tools.is_temporary_name(r"C:\x\.oeleo-tmp\a.res")
    assert not tools.is_temporary_name("/x/a.res")


def test_robocopy_copy_moves_result_into_place(tmp_path, monkeypatch):
    src = tmp_path / "src" / "run.res"
    src.parent.mkdir()
    src.write_text("cycler data")
    dst = tmp_path / "dst" / "renamed.res"
    dst.parent.mkdir()

    def fake_run(cmd, timeout=None):
        assert cmd[0] == "robocopy" and cmd[3] == "run.res"
        (Path(cmd[2]) / cmd[3]).write_bytes(Path(cmd[1], cmd[3]).read_bytes())
        return MagicMock(returncode=1, stdout="", stderr="")  # 1 = files copied

    monkeypatch.setattr(tools, "_run", fake_run)
    assert tools.robocopy_copy(src, dst)
    assert dst.read_text() == "cycler data"
    assert not (dst.parent / tools.ROBOCOPY_TEMP_DIR).exists()


def test_robocopy_failure_code(tmp_path, monkeypatch):
    src = tmp_path / "run.res"
    src.write_text("x")
    monkeypatch.setattr(
        tools,
        "_run",
        lambda cmd, timeout=None: MagicMock(returncode=8, stdout="", stderr=""),
    )
    assert not tools.robocopy_copy(src, tmp_path / "out.res")


def test_local_connector_picks_robocopy_only_when_available(tmp_path, monkeypatch):
    monkeypatch.setattr(tools, "robocopy_available", lambda: True)
    assert LocalConnector(tmp_path, copy_tool="auto").active_tool == "robocopy"
    assert LocalConnector(tmp_path, copy_tool="builtin").active_tool == "builtin"
    monkeypatch.setattr(tools, "robocopy_available", lambda: False)
    assert LocalConnector(tmp_path, copy_tool="robocopy").active_tool == "builtin"


# ------------------------------------------------- SSH tool selection


@pytest.fixture
def ssh_env(monkeypatch):
    monkeypatch.setenv("OELEO_USERNAME", "tester")
    monkeypatch.setenv("OELEO_EXTERNAL_HOST", "localhost:2222")
    monkeypatch.setenv("OELEO_PASSWORD", "secret")
    monkeypatch.setenv("OELEO_KEY_FILENAME", "/tmp/key")
    monkeypatch.setattr(tools.sys, "platform", "linux")


def _ssh(copy_tool="auto", use_password=False, remote_rsync=True):
    con = SSHConnector(directory="/srv", use_password=use_password, copy_tool=copy_tool)
    con.c = MagicMock()
    con.c.run.return_value = MagicMock(
        ok=remote_rsync, stdout="/usr/bin/rsync\n" if remote_rsync else ""
    )
    return con


def test_ssh_uses_rsync_when_everything_is_available(ssh_env, monkeypatch):
    monkeypatch.setattr(tools, "rsync_local_available", lambda: True)
    monkeypatch.setattr(tools, "ssh_login_works", lambda *a: True)
    assert _ssh().active_tool == "rsync"


@pytest.mark.parametrize(
    "kwargs, local_ok, login_ok",
    [
        (dict(use_password=True), True, True),
        (dict(remote_rsync=False), True, True),
        (dict(), False, True),
        (dict(), True, False),  # host key not in known_hosts
        (dict(copy_tool="builtin"), True, True),
    ],
)
def test_ssh_falls_back_to_sftp(ssh_env, monkeypatch, kwargs, local_ok, login_ok):
    monkeypatch.setattr(tools, "rsync_local_available", lambda: local_ok)
    monkeypatch.setattr(tools, "ssh_login_works", lambda *a: login_ok)
    assert _ssh(**kwargs).active_tool == "builtin"


def test_token_cache_is_written_owner_only(tmp_path):
    import stat

    from oeleo.sharepoint import GraphAuth

    auth = GraphAuth.__new__(GraphAuth)
    auth.cache_path = tmp_path / "cache" / "tokens.json"
    auth.cache = MagicMock(has_state_changed=True)
    auth.cache.serialize.return_value = "{}"
    auth._save_cache()
    assert auth.cache_path.read_text() == "{}"
    if tools.sys.platform != "win32":
        assert stat.S_IMODE(auth.cache_path.stat().st_mode) == 0o600
        assert stat.S_IMODE(auth.cache_path.parent.stat().st_mode) == 0o700


def test_ssh_sftp_upload_uses_temporary_name_then_renames(ssh_env, monkeypatch):
    monkeypatch.setattr(tools, "rsync_local_available", lambda: False)
    con = _ssh()
    local = Path("/local/a.res")
    assert con.move_func(local, PurePosixPath("/srv/sub/a.res"))
    con.c.put.assert_called_once_with(str(local), remote="/srv/sub/.a.res.oeleo-part")
    con.c.sftp.return_value.posix_rename.assert_called_once_with(
        "/srv/sub/.a.res.oeleo-part", "/srv/sub/a.res"
    )


def test_ssh_listing_drops_rsync_partial_dir(ssh_env):
    con = _ssh()
    con.include_subdirs = True
    con.c.run.return_value = MagicMock(
        ok=True, stdout="/srv/a.res\n/srv/.oeleo-partial/b.res\n"
    )
    assert con.base_filter_sub_method(".res") == [PurePosixPath("/srv/a.res")]


# ------------------------------------------------- SharePoint via Graph


class FakeResponse:
    def __init__(self, status=200, body=None, content=b""):
        self.status_code = status
        self._body = body or {}
        self.content = content
        self.headers = {}
        self.text = json.dumps(self._body)

    def json(self):
        return self._body

    def iter_content(self, chunk_size=1):
        yield self.content


class FakeGraph:
    """Minimal in-memory stand-in for the Graph endpoints oeleo uses."""

    def __init__(self):
        self.files = {}
        self.calls = []

    def request(self, method, url, headers=None, data=None, json=None, **kw):
        self.calls.append((method, url, headers or {}))
        if url.endswith("/sites/contoso.sharepoint.com:/sites/Lab"):
            return FakeResponse(body={"id": "site-1"})
        if url.endswith("/sites/site-1/drives"):
            return FakeResponse(
                body={
                    "value": [
                        {
                            "id": "drv",
                            "name": "Documents",
                            "webUrl": "https://x/sites/Lab/Shared%20Documents",
                        }
                    ]
                }
            )
        if method == "PUT" and url.endswith(":/content"):
            path = url.split("root:/", 1)[1][: -len(":/content")]
            self.files[path] = data
            return FakeResponse(201, {"name": path})
        if method == "POST" and url.endswith(":/createUploadSession"):
            self.session_path = url.split("root:/", 1)[1][
                : -len(":/createUploadSession")
            ]
            self.files[self.session_path] = b""
            return FakeResponse(body={"uploadUrl": "https://upload.example/session"})
        if url == "https://upload.example/session":
            assert "Authorization" not in headers
            self.files[self.session_path] += data
            start, end_total = headers["Content-Range"][6:].split("-")
            end, total = end_total.split("/")
            return FakeResponse(201 if int(end) + 1 == int(total) else 202)
        if method == "GET" and url.endswith("/children"):
            return FakeResponse(
                body=(
                    {
                        "value": [
                            {"name": "a.res", "file": {}},
                            {"name": "notes.txt", "file": {}},
                            {"name": "sub", "folder": {}},
                        ]
                    }
                    if "sub" not in url
                    else {"value": [{"name": "b.res", "file": {}}]}
                )
            )
        if method == "GET" and url.endswith(":/content"):
            path = url.split("root:/", 1)[1][: -len(":/content")]
            return FakeResponse(content=self.files[path])
        return FakeResponse(404)


def _sharepoint(fake, include_subdirs=False):
    auth = MagicMock()
    auth.token.return_value = "tok"
    con = SharePointConnector(
        url="https://contoso.sharepoint.com",
        host="Lab",
        directory="Shared Documents/raw",
        include_subdirs=include_subdirs,
        session=fake,
        auth=auth,
    )
    con.connect()
    return con


def test_sharepoint_connects_to_library_by_url_name():
    fake = FakeGraph()
    con = _sharepoint(fake)
    assert con.drive_id == "drv"
    assert con.directory == PurePosixPath("raw")
    assert fake.calls[0][2]["Authorization"] == "Bearer tok"


def test_sharepoint_lists_recursively_and_filters_on_extension():
    con = _sharepoint(FakeGraph(), include_subdirs=True)
    found = con.base_filter_sub_method(".res")
    assert sorted(map(str, found)) == ["raw/a.res", "raw/sub/b.res"]


def test_sharepoint_small_and_large_upload_and_checksum(tmp_path, monkeypatch):
    import oeleo.sharepoint as sp

    monkeypatch.setattr(sp, "UPLOAD_CHUNK_SIZE", 320 * 1024)
    fake = FakeGraph()
    con = _sharepoint(fake)

    small = tmp_path / "small.res"
    small.write_bytes(b"x" * 10)
    assert con.move_func(small, PurePosixPath("raw/small.res"))
    assert fake.files["raw/small.res"] == b"x" * 10

    big = tmp_path / "big.res"
    big.write_bytes(b"y" * (SIMPLE_UPLOAD_LIMIT + 1000))
    assert con.move_func(big, PurePosixPath("raw/sub/big.res"))
    assert fake.files["raw/sub/big.res"] == big.read_bytes()

    from oeleo.utils import calculate_checksum

    assert con.calculate_checksum(
        PurePosixPath("raw/sub/big.res")
    ) == calculate_checksum(big)


def test_sharepoint_requires_app_ids(monkeypatch):
    for name in ("OELEO_SHAREPOINT_TENANT_ID", "OELEO_SHAREPOINT_CLIENT_ID"):
        monkeypatch.delenv(name, raising=False)
    con = SharePointConnector(
        url="https://contoso.sharepoint.com", host="Lab", directory="Documents"
    )
    from oeleo.errors import OeleoConnectionError

    with pytest.raises(OeleoConnectionError, match="CLIENT_ID"):
        _ = con.auth


# ------------------------------------------------------------ watching


def test_change_watcher_waits_for_quiet_period(tmp_path):
    pytest.importorskip("watchdog")
    from oeleo.watchers import make_watcher

    w = make_watcher(tmp_path, extensions=".res")
    try:
        assert not w.ready(0)
        (tmp_path / "ignored.txt").write_text("x")
        (tmp_path / "run.res").write_text("x")
        deadline = time.time() + 5
        while w._last_event is None and time.time() < deadline:
            time.sleep(0.05)
        assert not w.ready(60)  # changed just now: not settled yet
        assert w.ready(0)
        assert not w.ready(0)  # reset after firing
    finally:
        w.stop()


def test_scheduler_runs_early_on_change(tmp_path):
    pytest.importorskip("watchdog")
    from oeleo.schedulers import SimpleScheduler
    from oeleo.workers import simple_worker

    src, dst = tmp_path / "from", tmp_path / "to"
    src.mkdir()
    dst.mkdir()
    worker = simple_worker(
        db_name=str(tmp_path / "db.sqlite"),
        base_directory_from=src,
        base_directory_to=dst,
        extension=".res",
    )
    s = SimpleScheduler(
        worker, run_interval_time=3600, max_run_intervals=2, watch=True, settle_time=0.2
    )

    import threading

    def write_later():
        time.sleep(1.5)
        (src / "new.res").write_text("data")

    threading.Thread(target=write_later, daemon=True).start()
    started = time.time()
    s.start()
    assert time.time() - started < 30
    assert (dst / "new.res").read_text() == "data"


def test_system_certificates_can_be_turned_off(monkeypatch):
    from oeleo import sharepoint

    monkeypatch.setattr(sharepoint, "_SYSTEM_CERTS_DONE", False)
    monkeypatch.setenv("OELEO_SYSTEM_CERTS", "false")
    assert sharepoint.use_system_certificates() is False


def test_system_certificates_use_truststore(monkeypatch):
    import sys
    import types

    from oeleo import sharepoint

    calls = []
    fake = types.SimpleNamespace(inject_into_ssl=lambda: calls.append(1))
    monkeypatch.setitem(sys.modules, "truststore", fake)
    monkeypatch.setattr(sharepoint, "_SYSTEM_CERTS_DONE", False)
    monkeypatch.delenv("OELEO_SYSTEM_CERTS", raising=False)
    assert sharepoint.use_system_certificates() is True
    assert sharepoint.use_system_certificates() is True  # only injected once
    assert calls == [1]
