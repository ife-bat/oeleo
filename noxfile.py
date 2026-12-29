import os
from pathlib import Path

import dotenv
import nox

dotenv.load_dotenv()

BINS = Path("oeleo-bins")
PACK_PYTHON = "3.12"


@nox.session(venv_backend="uv")
def core(session):
    """Check that oeleo without extras stays lightweight."""
    session.install(".")
    session.run("python", "tests/lightweight_check.py")


@nox.session(venv_backend="uv", default=False)
def pack(session):
    """Collect oeleo and its dependencies as wheels for an offline 64-bit Windows PC.

    The versions are the ones in uv.lock. For a PC without Python, use the
    installer instead (installer/README.md).
    """
    session.install("pip")
    session.run("uv", "build", "--wheel", "--out-dir", str(BINS), external=True)

    tmp = Path(session.create_tmp()).resolve()
    locked, windows = str(tmp / "locked.txt"), str(tmp / "windows.txt")
    session.run(
        *["uv", "export", "--quiet", "--frozen", "--extra", "all", "--no-dev"],
        *["--no-emit-project", "--no-hashes", "--output-file", locked],
        external=True,
    )
    # Keep only what Windows needs: pip would judge the platform markers by the
    # machine it runs on, not by --platform.
    session.run(
        *["uv", "pip", "compile", "--quiet", "--no-deps", locked],
        *["--python-platform", "x86_64-pc-windows-msvc"],
        *["--python-version", PACK_PYTHON, "--output-file", windows],
        external=True,
    )
    session.run(
        *["python", "-m", "pip", "download", "--no-deps", "--only-binary=:all:"],
        *["--platform", "win_amd64", "--python-version", PACK_PYTHON],
        *["--requirement", windows, "--dest", str(BINS)],
    )

    server_name = os.getenv("BIN_SERVER_NAME")
    server_folder = os.getenv("BIN_SERVER_FOLDER")
    if server_name and server_folder:
        wheels = sorted(str(wheel) for wheel in BINS.glob("*.whl"))
        session.run("scp", *wheels, f"{server_name}:{server_folder}", external=True)

    session.log(f"Copy {BINS} to the PC (Python {PACK_PYTHON}) and install with:")
    session.log(f'pip install --no-index --find-links {BINS} "oeleo[all]"')
