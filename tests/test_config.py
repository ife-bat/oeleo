import os
import tomllib

import pytest

from oeleo import cli, config


@pytest.fixture
def clean_env(monkeypatch, tmp_path):
    """No OELEO_/OA_ variables, no config file in cwd or user dir."""
    for name in list(os.environ):
        if name.startswith(("OELEO_", "OA_")):
            monkeypatch.delenv(name)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "userconfig"))
    monkeypatch.delenv("APPDATA", raising=False)
    monkeypatch.chdir(tmp_path)
    saved = dict(os.environ)
    yield monkeypatch
    # apply_config writes to os.environ directly; undo that too.
    os.environ.clear()
    os.environ.update(saved)


def test_round_trip_keeps_types_and_windows_paths(tmp_path):
    settings = {
        "oeleo": {
            "base_dir_from": "C:\\data\\raw",
            "filter_extension": ".res",
            "verify": True,
            "min_file_age": 30,
        },
        "app": {"hours_sleep": 0.5, "starts_with": ["cell", "batch"]},
    }
    path = config.write_config(settings, tmp_path / "oeleo.toml")
    assert config.read_config(path) == settings
    with open(path, "rb") as f:
        assert tomllib.load(f) == settings


def test_config_to_env_uses_prefixes_and_strings():
    env = config.config_to_env(
        {
            "oeleo": {"verify": False, "db_name": "x.db"},
            "app": {"starts_with": ["a", "b"]},
        }
    )
    assert env == {
        "OELEO_VERIFY": "false",
        "OELEO_DB_NAME": "x.db",
        "OA_STARTS_WITH": "a;b",
    }


def test_apply_config_does_not_override_environment(clean_env, tmp_path):
    path = config.write_config(
        {"oeleo": {"db_name": "from_file.db", "filter_extension": ".res"}},
        tmp_path / "oeleo.toml",
    )
    clean_env.setenv("OELEO_DB_NAME", "from_env.db")
    assert config.apply_config() == path  # found in cwd
    assert os.environ["OELEO_DB_NAME"] == "from_env.db"
    assert os.environ["OELEO_FILTER_EXTENSION"] == ".res"


def test_find_config_order(clean_env, tmp_path):
    assert config.find_config() is None
    user = config.write_config(
        {"oeleo": {"db_name": "u.db"}}, config.user_config_path()
    )
    assert config.find_config() == user
    local = config.write_config({"oeleo": {"db_name": "l.db"}}, tmp_path / "oeleo.toml")
    assert config.find_config() == local
    other = config.write_config({"oeleo": {"db_name": "o.db"}}, tmp_path / "other.toml")
    clean_env.setenv("OELEO_CONFIG", str(other))
    assert config.find_config() == other


def test_explicit_missing_file_is_an_error(clean_env, tmp_path):
    with pytest.raises(FileNotFoundError):
        config.find_config(tmp_path / "missing.toml")


def test_unknown_table_and_bad_values_rejected(tmp_path):
    bad_table = tmp_path / "a.toml"
    bad_table.write_text('[server]\nhost = "x"\n')
    with pytest.raises(ValueError, match="unknown table"):
        config.read_config(bad_table)
    bad_value = tmp_path / "b.toml"
    bad_value.write_text("[oeleo]\nnested = { a = 1 }\n")
    with pytest.raises(ValueError, match="values must be"):
        config.read_config(bad_value)


def test_env_to_config_leaves_out_secrets_by_default():
    env = {
        "OELEO_DB_NAME": "x.db",
        "OELEO_PASSWORD": "pw",
        "OELEO_SHAREPOINT_CLIENT_SECRET": "s",
        "OA_HOURS_SLEEP": "2",
        "OELEO_CONFIG": "c.toml",
        "PATH": "/bin",
    }
    assert config.env_to_config(env) == {
        "oeleo": {"db_name": "x.db"},
        "app": {"hours_sleep": "2"},
    }
    assert "password" in config.env_to_config(env, include_secrets=True)["oeleo"]


def test_cli_config_init_and_show(clean_env, tmp_path, capsys):
    clean_env.setenv("OELEO_DB_NAME", "x.db")
    clean_env.setenv("OELEO_PASSWORD", "pw")
    target = tmp_path / "saved.toml"
    assert cli.main(["config", "init", "--path", str(target)]) == 0
    assert config.read_config(target) == {"oeleo": {"db_name": "x.db"}}
    assert cli.main(["config", "init", "--path", str(target)]) == 1  # no overwrite

    capsys.readouterr()
    assert cli.main(["config", "show"]) == 0
    out = capsys.readouterr().out
    assert "OELEO_DB_NAME=x.db" in out
    assert "OELEO_PASSWORD=********" in out
    assert "pw" not in out.replace("OELEO_PASSWORD", "")


def test_cli_reads_config_file(clean_env, tmp_path, capsys):
    path = config.write_config({"oeleo": {"db_name": "cfg.db"}}, tmp_path / "c.toml")
    assert cli.main(["--config", str(path), "config", "show"]) == 0
    out = capsys.readouterr().out
    assert f"# config file: {path}" in out
    assert "OELEO_DB_NAME=cfg.db" in out


def test_cli_reports_missing_config(clean_env, tmp_path, capsys):
    assert cli.main(["--config", str(tmp_path / "nope.toml"), "version"]) == 2
    assert "not found" in capsys.readouterr().err


def test_env_file_only_from_current_folder(clean_env, tmp_path):
    (tmp_path / ".env").write_text("OELEO_DB_NAME=parent.db\n")
    child = tmp_path / "child"
    child.mkdir()
    clean_env.chdir(child)
    assert config.load_env_file() is None  # parent folder is not searched
    assert "OELEO_DB_NAME" not in os.environ

    clean_env.chdir(tmp_path)
    assert config.load_env_file(config="c.toml") is None  # explicit config: no .env
    assert "OELEO_DB_NAME" not in os.environ
    assert config.load_env_file() == tmp_path / ".env"
    assert os.environ["OELEO_DB_NAME"] == "parent.db"


def test_missing_explicit_env_file_is_an_error(clean_env, tmp_path):
    with pytest.raises(FileNotFoundError):
        config.load_env_file(env_file=tmp_path / "nope.env")


def test_explicit_config_loads_secrets_next_to_it(clean_env, tmp_path):
    cfg_dir = tmp_path / "config"
    cfg_dir.mkdir()
    (cfg_dir / "secrets.env").write_text("OELEO_PASSWORD=pw\n")
    (tmp_path / ".env").write_text("OELEO_DB_NAME=cwd.db\n")
    clean_env.chdir(tmp_path)
    assert (
        config.load_env_file(config=cfg_dir / "oeleo.toml") == cfg_dir / "secrets.env"
    )
    assert os.environ["OELEO_PASSWORD"] == "pw"
    assert "OELEO_DB_NAME" not in os.environ  # ./.env is not read with --config


@pytest.fixture
def installed(clean_env, tmp_path):
    """Laid out as the Windows installer does it: OELEO_CONFIG points at the settings."""
    cfg_dir = tmp_path / "config"
    path = config.write_config({"oeleo": {"db_name": "cfg.db"}}, cfg_dir / "oeleo.toml")
    (cfg_dir / "secrets.env").write_text("OELEO_PASSWORD=pw\n")
    clean_env.setenv("OELEO_CONFIG", str(path))
    return cfg_dir


def test_cli_without_config_option_reads_installed_secrets(installed, capsys):
    assert cli.main(["config", "show"]) == 0
    out = capsys.readouterr().out
    assert "OELEO_DB_NAME=cfg.db" in out
    assert os.environ["OELEO_PASSWORD"] == "pw"


def test_secrets_next_to_the_user_config_are_read(clean_env):
    path = config.write_config({"oeleo": {}}, config.user_config_path())
    secrets = path.with_name("secrets.env")
    secrets.write_text("OELEO_PASSWORD=pw\n")
    assert config.load_env_file() == secrets


def test_env_file_in_current_folder_is_not_mixed_with_secrets(installed, tmp_path):
    # Otherwise a stray .env could send the installed password to another server.
    (tmp_path / ".env").write_text("OELEO_EXTERNAL_HOST=other\n")
    assert config.load_env_file() == tmp_path / ".env"
    assert "OELEO_PASSWORD" not in os.environ


def test_environment_wins_over_secrets(installed, clean_env):
    clean_env.setenv("OELEO_PASSWORD", "from_env")
    config.load_env_file()
    assert os.environ["OELEO_PASSWORD"] == "from_env"


def test_cli_reports_missing_config_from_variable(clean_env, tmp_path, capsys):
    clean_env.setenv("OELEO_CONFIG", str(tmp_path / "nope.toml"))
    assert cli.main(["config", "show"]) == 2
    assert "not found" in capsys.readouterr().err


def test_unreadable_secrets_are_skipped(clean_env, tmp_path, monkeypatch):
    import dotenv

    (tmp_path / "secrets.env").write_text("OELEO_PASSWORD=pw\n")

    def refuse(*args, **kwargs):
        raise PermissionError("denied")

    monkeypatch.setattr(dotenv, "load_dotenv", refuse)
    assert config.load_env_file(config=tmp_path / "oeleo.toml") is None
