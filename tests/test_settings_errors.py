"""Missing or invalid OELEO_* settings are named, instead of a bare KeyError."""

import os

import pytest

from oeleo import cli
from oeleo.connectors import LocalConnector, SSHConnector
from oeleo.errors import OeleoSettingsError
from oeleo.sharepoint import SharePointConnector
from oeleo.workers import sharepoint_worker, simple_worker, ssh_worker


@pytest.fixture
def settings(tmp_path, monkeypatch):
    """A complete local setup in the environment; no other oeleo settings."""
    for name in list(os.environ):
        if name.startswith("OELEO_"):
            monkeypatch.delenv(name)
    # No .env, oeleo.toml or user config file from the real machine.
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setenv("APPDATA", str(tmp_path / "config"))
    (tmp_path / "from").mkdir()
    (tmp_path / "to").mkdir()
    monkeypatch.setenv("OELEO_BASE_DIR_FROM", str(tmp_path / "from"))
    monkeypatch.setenv("OELEO_BASE_DIR_TO", str(tmp_path / "to"))
    monkeypatch.setenv("OELEO_DB_NAME", str(tmp_path / "test.db"))
    monkeypatch.setenv("OELEO_FILTER_EXTENSION", ".res")
    monkeypatch.setenv("OELEO_LOG_DIR", str(tmp_path))
    return monkeypatch


@pytest.mark.parametrize(
    "name",
    [
        "OELEO_BASE_DIR_FROM",
        "OELEO_BASE_DIR_TO",
        "OELEO_DB_NAME",
        "OELEO_FILTER_EXTENSION",
    ],
)
def test_run_names_the_missing_setting(settings, tmp_path, capsys, name):
    settings.delenv(name)

    assert cli.main(["run"]) == 2

    err = capsys.readouterr().err
    assert name in err
    assert "Traceback" not in err
    assert name in (tmp_path / "oeleo.log").read_text()


@pytest.mark.parametrize(
    ("target", "expected"),
    [
        ("local", ["OELEO_DB_NAME", "OELEO_BASE_DIR_FROM", "OELEO_BASE_DIR_TO"]),
        ("ssh", ["OELEO_BASE_DIR_TO", "OELEO_USERNAME", "OELEO_EXTERNAL_HOST"]),
        (
            "sharepoint",
            [
                "OELEO_SHAREPOINT_URL",
                "OELEO_SHAREPOINT_SITENAME",
                "OELEO_SHAREPOINT_DOC_LIBRARY",
            ],
        ),
    ],
)
def test_run_names_all_missing_settings_at_once(settings, capsys, target, expected):
    for name in ("OELEO_DB_NAME", "OELEO_BASE_DIR_FROM", "OELEO_BASE_DIR_TO"):
        settings.delenv(name)

    assert cli.main(["run", "--target", target]) == 2

    err = capsys.readouterr().err
    assert [name for name in expected if name not in err] == []


def test_run_says_which_files_were_read(settings, tmp_path, capsys):
    settings.delenv("OELEO_BASE_DIR_TO")
    config = tmp_path / "oeleo.toml"
    config.write_text("[oeleo]\nverify = true\n")
    settings.setenv("OELEO_VERIFY", "true")  # restored after the test

    assert cli.main(["--config", str(config), "run"]) == 2

    assert str(config) in capsys.readouterr().err


def test_an_empty_source_folder_is_missing_and_not_the_current_folder(settings, capsys):
    settings.setenv("OELEO_BASE_DIR_FROM", "")

    assert cli.main(["run", "--dry-run"]) == 2

    assert "OELEO_BASE_DIR_FROM" in capsys.readouterr().err


def test_an_empty_filter_extension_still_means_all_files(settings, tmp_path):
    settings.setenv("OELEO_FILTER_EXTENSION", "")
    (tmp_path / "from" / "a.txt").write_text("data")

    assert cli.main(["run"]) == 0

    assert (tmp_path / "to" / "a.txt").exists()


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("OELEO_MIN_FILE_AGE", "soon"),
        ("OELEO_VERIFY", "maybe"),
        ("OELEO_RECONNECT", "maybe"),
        ("OELEO_HASH_ALGORITHM", "crc"),
        ("OELEO_COPY_TOOL", "scp"),
    ],
)
def test_run_names_the_invalid_setting(settings, capsys, name, value):
    settings.setenv(name, value)

    assert cli.main(["run"]) == 2

    err = capsys.readouterr().err
    assert name in err
    assert value in err
    assert "Traceback" not in err


def test_dump_db_without_a_database_name_says_so(settings, capsys):
    settings.delenv("OELEO_DB_NAME")

    assert cli.main(["dump-db"]) == 2

    assert "OELEO_DB_NAME" in capsys.readouterr().err


@pytest.mark.parametrize("factory", [simple_worker, ssh_worker, sharepoint_worker])
def test_factories_raise_a_settings_error(settings, factory):
    settings.delenv("OELEO_DB_NAME")

    with pytest.raises(OeleoSettingsError, match="OELEO_DB_NAME"):
        factory()


def test_arguments_replace_missing_settings(settings, tmp_path):
    settings.delenv("OELEO_DB_NAME")
    settings.delenv("OELEO_BASE_DIR_TO")

    worker = simple_worker(
        db_name=str(tmp_path / "arg.db"), base_directory_to=tmp_path / "to"
    )
    worker.close()


@pytest.mark.parametrize(
    ("connector", "name"),
    [
        (LocalConnector, "OELEO_BASE_DIR_FROM"),
        (SSHConnector, "OELEO_EXTERNAL_HOST"),
        (SharePointConnector, "OELEO_SHAREPOINT_URL"),
    ],
)
def test_connectors_raise_a_settings_error(settings, connector, name):
    settings.delenv("OELEO_BASE_DIR_FROM")

    with pytest.raises(OeleoSettingsError, match=name):
        connector()
