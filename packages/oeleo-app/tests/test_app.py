import json
import os

import pytest

from oeleo import config as oeleo_config
from oeleo.workers import simple_worker
from oeleo_app import status


@pytest.fixture
def env(monkeypatch, tmp_path):
    for name in list(os.environ):
        if name.startswith(("OELEO_", "OA_")):
            monkeypatch.delenv(name)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "userconfig"))
    monkeypatch.chdir(tmp_path)
    saved = dict(os.environ)
    yield monkeypatch
    os.environ.clear()
    os.environ.update(saved)


@pytest.fixture
def setup(env, tmp_path):
    """A config file, a source folder with one file, and an empty destination."""
    src, dst = tmp_path / "from", tmp_path / "to"
    src.mkdir()
    dst.mkdir()
    (src / "a.res").write_text("data")
    cfg = oeleo_config.write_config(
        {
            "oeleo": {
                "base_dir_from": str(src),
                "base_dir_to": str(dst),
                "db_name": str(tmp_path / "oeleo.db"),
                "filter_extension": ".res",
                "log_dir": str(tmp_path),
                "transfer_log": str(tmp_path / "transfers.jsonl"),
            }
        },
        tmp_path / "oeleo.toml",
    )
    return cfg, src, dst


def test_save_settings_merges_and_keeps_unknown_keys(env, tmp_path):
    cfg = oeleo_config.write_config(
        {"oeleo": {"db_name": "old.db", "password": "kept"}}, tmp_path / "c.toml"
    )
    status.save_settings(
        cfg,
        {"OELEO_DB_NAME": "new.db", "OELEO_FILTER_EXTENSION": "", "OA_HOURS_SLEEP": 2},
    )
    assert oeleo_config.read_config(cfg) == {
        "oeleo": {"db_name": "new.db", "password": "kept"},
        "app": {"hours_sleep": 2},
    }


def test_effective_value_prefers_environment(env):
    settings = {"oeleo": {"db_name": "file.db"}}
    assert status.effective_value(settings, "OELEO_DB_NAME") == "file.db"
    env.setenv("OELEO_DB_NAME", "env.db")
    assert status.effective_value(settings, "OELEO_DB_NAME") == "env.db"


def test_status_helpers_handle_missing_files(tmp_path):
    assert status.db_summary(None)["exists"] is False
    assert status.db_summary(tmp_path / "missing.db")["exists"] is False
    empty = tmp_path / "empty.db"
    empty.write_bytes(b"")
    assert status.db_summary(empty)["exists"] is False
    assert status.tail_lines(tmp_path / "missing.log") == []


def test_run_once_then_status_shows_the_copy(setup, tmp_path):
    cfg, src, dst = setup
    code, output = status.run_once(cfg)
    assert code == 0, output
    assert (dst / "a.res").read_text() == "data"

    summary = status.db_summary(tmp_path / "oeleo.db")
    assert summary["exists"] and summary["total"] == 1
    assert summary["recent"][0]["local_name"] == "a.res"

    entries = status.transfer_log_tail(tmp_path / "transfers.jsonl")
    assert len(entries) == 1 and entries[0]["source"].endswith("a.res")
    assert status.tail_lines(tmp_path / "oeleo.log")


def test_transfer_log_tail_skips_bad_lines(tmp_path):
    log = tmp_path / "t.jsonl"
    log.write_text(json.dumps({"n": 1}) + "\nnot json\n" + json.dumps({"n": 2}) + "\n")
    assert status.transfer_log_tail(log) == [{"n": 2}, {"n": 1}]


async def test_page_shows_status_and_saves_settings(setup, tmp_path):
    from nicegui.testing.user_simulation import user_simulation

    from oeleo_app.ui import build_root

    cfg, src, dst = setup
    # Fill the database so the page has rows.
    os.environ.update(oeleo_config.config_to_env(oeleo_config.read_config(cfg)))
    worker = simple_worker()
    worker.connect_to_db()
    worker.filter_local()
    worker.run()
    worker.close()

    async with user_simulation(root=build_root(cfg)) as user:
        await user.open("/")
        await user.should_see("copied (re-copied if changed)")
        await user.should_see(marker="recent-table")
        (table,) = user.find(marker="recent-table").elements
        assert [row["local_name"] for row in table.rows] == ["a.res"]
        user.find("Settings").click()
        user.find(marker="OELEO_FILTER_EXTENSION").clear().type(".csv")
        user.find(marker="save").click()
        await user.should_see("Saved to")
    assert oeleo_config.read_config(cfg)["oeleo"]["filter_extension"] == ".csv"


async def test_page_needs_token_when_set(setup):
    from nicegui.testing.user_simulation import user_simulation

    from oeleo_app.ui import build_root

    cfg, _, _ = setup
    async with user_simulation(root=build_root(cfg, token="s3cret")) as user:
        await user.open("/")
        await user.should_see(marker="token-required")
        await user.should_not_see(marker="run-now")
        await user.open("/?token=wrong")
        await user.should_see(marker="token-required")
        await user.open("/?token=s3cret")
        await user.should_see(marker="run-now")


async def test_save_without_permission_explains_why(setup, monkeypatch):
    from nicegui.testing.user_simulation import user_simulation

    from oeleo_app.ui import build_root

    cfg, _, _ = setup

    def refuse(*args, **kwargs):
        raise PermissionError("denied")

    monkeypatch.setattr(status, "save_settings", refuse)
    async with user_simulation(root=build_root(cfg)) as user:
        await user.open("/")
        user.find("Settings").click()
        user.find(marker="save").click()
        await user.should_see("administrator")


def test_refuses_to_run_elevated(monkeypatch, capsys):
    from oeleo_app import main as app_main

    monkeypatch.setattr(status, "is_elevated", lambda: True)
    assert app_main.main(["--no-browser"]) == 1
    assert "without 'Run as administrator'" in capsys.readouterr().err


async def test_run_now_starts_task_when_configured(setup, monkeypatch):
    from nicegui.testing.user_simulation import user_simulation

    from oeleo_app.ui import build_root

    cfg, _, _ = setup
    started = []
    monkeypatch.setattr(
        status, "start_task", lambda name: started.append(name) or (0, "")
    )
    monkeypatch.setattr(
        status, "run_once", lambda *a, **k: (_ for _ in ()).throw(AssertionError)
    )
    async with user_simulation(root=build_root(cfg, run_task="oeleo\\Run")) as user:
        await user.open("/")
        user.find(marker="run-now").click()
        await user.should_see("Started the scheduled transfer")
    assert started == ["oeleo\\Run"]
