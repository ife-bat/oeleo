"""Check that a bare `pip install oeleo` stays lightweight.

Run this in a fresh environment that has only oeleo installed (no extras):

    uv venv .venv-core
    uv pip install --python .venv-core .
    .venv-core/bin/python tests/lightweight_check.py   # Windows: .venv-core\\Scripts\\python

It fails if importing oeleo pulls in an optional dependency, if a local-to-local
transfer does not work without extras, or if the SSH connector does not explain
which extra to install. Not collected by pytest (no `test_` prefix) because the
normal test environment has all extras installed.
"""

import subprocess
import sys
import tempfile
from pathlib import Path

OPTIONAL = [
    "fabric",
    "paramiko",
    "invoke",
    "msal",
    "requests",
    "rich",
    "watchdog",
    "pystray",
]

MODULES = [
    "oeleo",
    "oeleo.checkers",
    "oeleo.cli",
    "oeleo.config",
    "oeleo.connectors",
    "oeleo.console",
    "oeleo.filters",
    "oeleo.models",
    "oeleo.movers",
    "oeleo.reporters",
    "oeleo.schedulers",
    "oeleo.sharepoint",
    "oeleo.tools",
    "oeleo.transferlog",
    "oeleo.utils",
    "oeleo.watchers",
    "oeleo.workers",
]


def check_optional_not_installed():
    import importlib.util

    installed = [name for name in OPTIONAL if importlib.util.find_spec(name)]
    assert not installed, (
        f"Run this check in an environment without extras; found: {installed}"
    )


def check_imports():
    import importlib

    for name in MODULES:
        importlib.import_module(name)
    loaded = [name for name in OPTIONAL if name in sys.modules]
    assert not loaded, f"Importing oeleo loaded optional packages: {loaded}"


def check_local_transfer():
    from oeleo.workers import simple_worker

    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        src, dst = tmp / "from", tmp / "to"
        src.mkdir()
        dst.mkdir()
        (src / "a.res").write_text("data")
        worker = simple_worker(
            base_directory_from=src,
            base_directory_to=dst,
            db_name=str(tmp / "test.db"),
            extension=".res",
        )
        worker.connect_to_db()
        worker.filter_local()
        worker.run()
        worker.close()
        assert (dst / "a.res").read_text() == "data", "local transfer failed"


def check_ssh_needs_extra():
    from oeleo.connectors import SSHConnector

    try:
        SSHConnector(username="u", host="h", directory="/tmp")
    except ImportError as e:
        assert "oeleo[ssh]" in str(e), f"unclear message: {e}"
    else:
        raise AssertionError("SSHConnector should need the ssh extra")


def check_cli():
    out = subprocess.run(
        [sys.executable, "-m", "oeleo.cli", "version"],
        capture_output=True,
        text=True,
        check=True,
    )
    assert out.stdout.startswith("oeleo "), out.stdout


def main():
    checks = [
        check_optional_not_installed,
        check_imports,
        check_local_transfer,
        check_ssh_needs_extra,
        check_cli,
    ]
    for check in checks:
        check()
        print(f"ok  {check.__name__}")
    print("oeleo core is lightweight")


if __name__ == "__main__":
    main()
