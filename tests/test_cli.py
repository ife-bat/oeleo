import json

import pytest

from oeleo import cli

SETTINGS = (
    "OELEO_BASE_DIR_FROM",
    "OELEO_BASE_DIR_TO",
    "OELEO_DB_NAME",
    "OELEO_FILTER_EXTENSION",
    "OELEO_LOG_DIR",
)


@pytest.fixture
def local_setup(tmp_path, monkeypatch):
    """Source folder, destination folder and the arguments that select them."""
    src, dst = tmp_path / "from", tmp_path / "to"
    src.mkdir()
    dst.mkdir()
    env_file = tmp_path / "test.env"
    env_file.write_text(
        f"OELEO_BASE_DIR_FROM={src}\n"
        f"OELEO_BASE_DIR_TO={dst}\n"
        f"OELEO_DB_NAME={tmp_path / 'cli.db'}\n"
        "OELEO_FILTER_EXTENSION=.res\n"
        f"OELEO_LOG_DIR={tmp_path}\n"
    )
    for name in SETTINGS:
        # setenv records the original value, so variables the .env file sets
        # are restored after the test.
        monkeypatch.setenv(name, "")
        monkeypatch.delenv(name)
    return src, dst, ["--env-file", str(env_file)]


def test_version(capsys):
    assert cli.main(["version"]) == 0
    assert capsys.readouterr().out.startswith("oeleo ")


def test_run_local_copies_files_and_dump_db(local_setup, tmp_path, capsys):
    src, dst, options = local_setup
    (src / "a.res").write_text("data")
    db = tmp_path / "cli.db"

    assert cli.main([*options, "run"]) == 0
    assert (dst / "a.res").read_text() == "data"

    capsys.readouterr()
    assert cli.main(["dump-db", "--db", str(db), "--format", "json"]) == 0
    rows = json.loads(capsys.readouterr().out)
    assert [row["local_name"] for row in rows] == ["a.res"]


def test_run_with_a_failed_file_copies_the_rest_and_returns_5(local_setup, capsys):
    src, dst, options = local_setup
    (src / "bad.res").write_text("data")
    (src / "good.res").write_text("data")
    (dst / "bad.res").mkdir()  # a folder in the way makes the copy fail

    assert cli.main([*options, "run"]) == 5

    assert (dst / "good.res").read_text() == "data"
    err = capsys.readouterr().err
    assert "1 of 2 files could not be copied" in err
    assert "Traceback" not in err


def test_run_returns_0_again_when_the_failed_file_is_copied(local_setup):
    src, dst, options = local_setup
    (src / "bad.res").write_text("data")
    (dst / "bad.res").mkdir()
    assert cli.main([*options, "run"]) == 5

    (dst / "bad.res").rmdir()

    assert cli.main([*options, "run"]) == 0
    assert (dst / "bad.res").read_text() == "data"


def test_run_rejects_unknown_target(capsys):
    try:
        cli.main(["run", "--target", "ftp"])
    except SystemExit as e:
        assert e.code == 2
    else:
        raise AssertionError("expected argparse to reject the target")


@pytest.mark.parametrize("password_only", [False, True])
def test_run_without_an_ssh_login_says_so(
    local_setup, tmp_path, monkeypatch, capsys, password_only
):
    # For example a .env in the current folder, read instead of secrets.env.
    _src, _dst, options = local_setup
    for name in ("OELEO_PASSWORD", "OELEO_KEY_FILENAME"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("OELEO_USERNAME", "tester")
    monkeypatch.setenv("OELEO_EXTERNAL_HOST", "localhost")
    if password_only:
        monkeypatch.setattr("oeleo.workers._resolve_use_password", lambda _: True)

    assert cli.main([*options, "run", "--target", "ssh"]) == 2

    err = capsys.readouterr().err
    assert "OELEO_PASSWORD" in err
    assert "OELEO_KEY_FILENAME" in err
    assert str(tmp_path / "test.env") in err  # which file was read
    assert "Traceback" not in err
    assert "OELEO_KEY_FILENAME" in (tmp_path / "oeleo.log").read_text()
