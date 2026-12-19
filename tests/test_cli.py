import json

from oeleo import cli


def test_version(capsys):
    assert cli.main(["version"]) == 0
    assert capsys.readouterr().out.startswith("oeleo ")


def test_run_local_copies_files_and_dump_db(tmp_path, monkeypatch, capsys):
    src, dst = tmp_path / "from", tmp_path / "to"
    src.mkdir()
    dst.mkdir()
    (src / "a.res").write_text("data")
    db = tmp_path / "cli.db"
    env_file = tmp_path / "test.env"
    env_file.write_text(
        f"OELEO_BASE_DIR_FROM={src}\n"
        f"OELEO_BASE_DIR_TO={dst}\n"
        f"OELEO_DB_NAME={db}\n"
        "OELEO_FILTER_EXTENSION=.res\n"
        f"OELEO_LOG_DIR={tmp_path}\n"
    )
    for name in (
        "OELEO_BASE_DIR_FROM",
        "OELEO_BASE_DIR_TO",
        "OELEO_DB_NAME",
        "OELEO_FILTER_EXTENSION",
        "OELEO_LOG_DIR",
    ):
        # setenv records the original value, so variables the .env file sets
        # are restored after the test.
        monkeypatch.setenv(name, "")
        monkeypatch.delenv(name)

    assert cli.main(["--env-file", str(env_file), "run"]) == 0
    assert (dst / "a.res").read_text() == "data"

    capsys.readouterr()
    assert cli.main(["dump-db", "--db", str(db), "--format", "json"]) == 0
    rows = json.loads(capsys.readouterr().out)
    assert [row["local_name"] for row in rows] == ["a.res"]


def test_run_rejects_unknown_target(capsys):
    try:
        cli.main(["run", "--target", "ftp"])
    except SystemExit as e:
        assert e.code == 2
    else:
        raise AssertionError("expected argparse to reject the target")
