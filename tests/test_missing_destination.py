"""A missing destination folder is created, unless creating it could hide a problem."""

from pathlib import Path
from unittest.mock import MagicMock

import pytest

from oeleo import cli
from oeleo.connectors import LocalConnector, SSHConnector
from oeleo.errors import OeleoConnectionError, OeleoMissingFolder
from oeleo.schedulers import SimpleScheduler
from oeleo.workers import simple_worker


@pytest.fixture
def src(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    folder = tmp_path / "from"
    folder.mkdir()
    (folder / "a.res").write_text("data")
    return folder


def _worker(src: Path, dst: Path, **kwargs):
    worker = simple_worker(
        base_directory_from=src,
        base_directory_to=dst,
        db_name=str(src.parent / "test.db"),
        extension=".res",
        reporter=MagicMock(should_die=MagicMock(return_value=False)),
        **kwargs,
    )
    worker.connect_to_db()
    worker.filter_local()
    return worker


# ----------------------------------------------------------------- the worker


def test_run_creates_missing_folder_and_copies(src, tmp_path):
    dst = tmp_path / "to"
    worker = _worker(src, dst)

    assert worker.run() == []

    assert (dst / "a.res").read_text() == "data"
    reported = [call.args[0] for call in worker.reporter.report.call_args_list]
    assert f"Created the destination folder {dst}" in reported


def test_run_does_not_create_missing_parent(src, tmp_path):
    parent = tmp_path / "not-mounted"

    with pytest.raises(OeleoConnectionError, match="not-mounted"):
        _worker(src, parent / "to").run()

    assert not parent.exists()


def test_run_does_not_recreate_a_folder_it_has_copied_to(src, tmp_path):
    """The folder was there before, so its disk or share is probably gone."""
    dst = tmp_path / "to"
    _worker(src, dst).run()
    dst.rename(tmp_path / "moved")

    with pytest.raises(OeleoConnectionError, match="copied files to it before"):
        _worker(src, dst).run()

    assert not dst.exists()


def test_run_creates_a_new_folder_when_the_destination_setting_changed(src, tmp_path):
    _worker(src, tmp_path / "to").run()
    new = tmp_path / "to-2"

    _worker(src, new).run()

    assert new.is_dir()


def test_dry_run_does_not_create_folder(src, tmp_path):
    dst = tmp_path / "to"

    with pytest.raises(OeleoConnectionError, match="dry run"):
        _worker(src, dst, dry_run=True).run()

    assert not dst.exists()


def test_folder_that_disappears_during_the_run_is_not_recreated(src, tmp_path):
    dst = tmp_path / "to"
    worker = _worker(src, dst)

    def lose_folder(*args):
        if dst.exists():
            dst.rmdir()
        return False

    worker.external_connector.move_func = lose_folder

    with pytest.raises(OeleoMissingFolder):
        worker.run()

    assert not dst.exists()


# ------------------------------------------------------------- the connectors


def test_local_folder_that_cannot_be_created(tmp_path, monkeypatch):
    def refuse(self, *args, **kwargs):
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr(Path, "mkdir", refuse)

    with pytest.raises(OeleoConnectionError, match="to: Permission denied"):
        LocalConnector(directory=tmp_path / "to").create_directory()


def test_local_destination_that_is_a_file_is_not_a_missing_folder(tmp_path):
    path = tmp_path / "to"
    path.write_text("a file")

    with pytest.raises(OeleoConnectionError, match="not a folder") as error:
        LocalConnector(directory=path).ensure_connection()

    assert not isinstance(error.value, OeleoMissingFolder)


def _ssh_connector(monkeypatch, existing=(), mkdir_error=""):
    """An SSHConnector whose server has the given folders. Records its commands."""
    monkeypatch.setenv("OELEO_PASSWORD", "secret")
    connector = SSHConnector(
        username="u", host="server", directory="/data/raw", use_password=True
    )
    commands = []

    def run(cmd, **kwargs):
        commands.append(cmd)
        if cmd.startswith("test -d "):
            return MagicMock(ok=cmd.removeprefix("test -d ") in existing)
        return MagicMock(ok=not mkdir_error, stderr=mkdir_error)

    connector.c = MagicMock()
    connector.c.run.side_effect = run
    return connector, commands


def test_ssh_missing_folder_is_reported_as_missing(monkeypatch):
    connector, _ = _ssh_connector(monkeypatch, existing=["/data"])
    with pytest.raises(OeleoMissingFolder, match="/data/raw"):
        connector.ensure_connection()


def test_ssh_creates_folder_without_creating_parents(monkeypatch):
    connector, commands = _ssh_connector(monkeypatch, existing=["/data"])
    connector.create_directory()
    assert commands[-1] == "mkdir /data/raw"


def test_ssh_does_not_create_folder_when_parent_is_missing(monkeypatch):
    connector, commands = _ssh_connector(monkeypatch)
    with pytest.raises(OeleoConnectionError, match="/data does not exist"):
        connector.create_directory()
    assert not any("mkdir" in cmd for cmd in commands)


def test_ssh_refused_mkdir_gives_the_servers_reason(monkeypatch):
    connector, _ = _ssh_connector(
        monkeypatch, existing=["/data"], mkdir_error="mkdir: Permission denied\n"
    )
    with pytest.raises(OeleoConnectionError, match="mkdir: Permission denied$"):
        connector.create_directory()


# ------------------------------------------------------ scheduler and command


def test_scheduler_survives_unreachable_destination_in_startup_check(src, tmp_path):
    """The SSH listing fails while the folder is missing; the first run creates it."""
    dst = tmp_path / "to"
    worker = _worker(src, dst)
    worker.check = MagicMock(side_effect=OeleoConnectionError("cannot list"))

    SimpleScheduler(worker, max_run_intervals=1, add_check=True).start()

    assert (dst / "a.res").exists()


def test_cli_missing_parent_gives_one_line_and_exit_code_4(
    src, tmp_path, monkeypatch, capsys
):
    monkeypatch.setenv("OELEO_BASE_DIR_FROM", str(src))
    monkeypatch.setenv("OELEO_BASE_DIR_TO", str(tmp_path / "not-mounted" / "to"))
    monkeypatch.setenv("OELEO_DB_NAME", str(tmp_path / "cli.db"))
    monkeypatch.setenv("OELEO_FILTER_EXTENSION", ".res")
    monkeypatch.setenv("OELEO_LOG_DIR", str(tmp_path))
    env_file = tmp_path / "empty.env"
    env_file.touch()

    assert cli.main(["--env-file", str(env_file), "run", "--target", "local"]) == 4

    err = capsys.readouterr().err.strip()
    assert len(err.splitlines()) == 1
    assert "not-mounted does not exist" in err
