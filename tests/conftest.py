import datetime
import logging
import os
import shlex
from pathlib import Path

import dotenv
import pytest

from oeleo.connectors import SSHConnector
from oeleo.utils import start_logger
from oeleo.workers import simple_worker

start_logger()
log = logging.getLogger("test-oeleo")
TESTENV_PATH = Path(__file__).with_name(".testenv").resolve()


def pytest_configure():
    pytest.checksum_local_file_tmp_path = "7920697396c631989f51a80df0813e86"


@pytest.fixture
def local_tmp_path(tmp_path):
    """create tmp dir with two .xyz files and one .txt file"""
    log.setLevel(logging.DEBUG)
    dotenv.load_dotenv(TESTENV_PATH)

    content = "some random strings"

    d1 = tmp_path / "from"
    d1.mkdir()

    p1 = d1 / "filename1.xyz"
    p1.write_text(content)

    p2 = d1 / "filename2.xyz"
    p2.write_text(content)

    p3 = d1 / "filename3.txt"
    p3.write_text(content)

    return d1


@pytest.fixture
def local_tmp_path_with_subdirs(local_tmp_path):
    content = (
        f"some random strings {datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S')}"
    )

    d1 = local_tmp_path / "subdir1"
    d1.mkdir()
    (d1 / "filename1.xyz").write_text(content)
    (d1 / "filename1.txt").write_text(content)

    d2 = local_tmp_path / "subdir2"
    d2.mkdir()
    (d2 / "filename2.xyz").write_text(content)
    (d2 / "filename2.txt").write_text(content)

    return local_tmp_path


@pytest.fixture
def local_file_tmp_path(local_tmp_path):
    return local_tmp_path / "filename1.xyz"


@pytest.fixture
def external_tmp_path(tmp_path):
    d2 = tmp_path / "to"
    d2.mkdir()
    return d2


@pytest.fixture
def db_tmp_path():
    return ":memory:"


@pytest.fixture
def simple_worker_with_two_matching_and_one_not_matching(
    db_tmp_path, local_tmp_path, external_tmp_path
):
    worker = simple_worker(
        db_name=db_tmp_path,
        base_directory_from=local_tmp_path,
        base_directory_to=external_tmp_path,
    )

    return worker


@pytest.fixture(scope="module")
def ssh_remote_dir():
    """A new folder on the SSH test server, with root.txt and sub/nested.txt."""
    if os.getenv("OELEO_SSH_TESTS") != "1":
        pytest.skip("Set OELEO_SSH_TESTS=1 to enable SSH integration tests.")
    required = ["OELEO_USERNAME", "OELEO_EXTERNAL_HOST", "OELEO_PASSWORD"]
    missing = [key for key in required if not os.getenv(key)]
    if missing:
        pytest.skip(f"Missing SSH env vars: {', '.join(missing)}")

    connector = SSHConnector(directory="/tmp", use_password=True)
    connector.connect()
    options = {"hide": True, "in_stream": False}
    try:
        base_dir = connector.c.run("mktemp -d", **options).stdout.strip()
        folder = shlex.quote(base_dir)
        try:
            connector.c.run(
                f"cd {folder} && mkdir sub && printf root > root.txt "
                "&& printf nested > sub/nested.txt",
                **options,
            )
            yield base_dir
        finally:
            connector.c.run(f"rm -rf {folder}", warn=True, **options)
    finally:
        connector.close()
