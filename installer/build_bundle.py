"""Build the self-contained bundle that the offline installer ships.

The bundle is a standalone CPython (python-build-standalone, fetched by uv)
with oeleo, all its extras and oeleo-app installed into it. Nothing is
downloaded on the instrument PC: the installer only copies this folder.

Run from the repository root (needs uv and internet on the build machine):

    uv run python installer/build_bundle.py

Output:

    installer/build/bundle/python/   Python runtime with everything installed
    installer/build/bundle/VERSION   oeleo version, used by the installer script

On Windows, then build the installer with Inno Setup:

    iscc /DAppVersion=<version> installer/oeleo.iss
"""

import argparse
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BUILD = ROOT / "installer" / "build"
PYTHON_VERSION = "3.12"
# What goes into the bundle: the GUI package and every optional feature.
REQUIREMENTS = ["oeleo[all]", "oeleo-app"]


def run(cmd, **kwargs):
    print("+", " ".join(str(c) for c in cmd), flush=True)
    subprocess.run([str(c) for c in cmd], check=True, **kwargs)


def find_python(runtime_dir: Path) -> Path:
    """The python executable inside a python-build-standalone folder."""
    names = ["python.exe"] if sys.platform == "win32" else ["bin/python3"]
    for candidate_dir in sorted(runtime_dir.iterdir()):
        for name in names:
            exe = candidate_dir / name
            if exe.is_file():
                return exe
    raise FileNotFoundError(f"no Python found in {runtime_dir}")


def oeleo_version() -> str:
    import tomllib

    with open(ROOT / "pyproject.toml", "rb") as f:
        return tomllib.load(f)["project"]["version"]


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--python", default=PYTHON_VERSION, help="Python version to bundle."
    )
    args = parser.parse_args(argv)

    if BUILD.exists():
        shutil.rmtree(BUILD)
    wheels = BUILD / "wheels"
    runtimes = BUILD / "runtimes"
    bundle = BUILD / "bundle"

    # 1. Wheels for oeleo and oeleo-app from this checkout.
    run(["uv", "build", "--all-packages", "--wheel", "--out-dir", wheels], cwd=ROOT)

    # 2. A standalone, relocatable CPython.
    run(["uv", "python", "install", args.python, "--install-dir", runtimes, "--no-bin"])
    source_python = find_python(runtimes)
    runtime_root = (
        source_python.parent if sys.platform == "win32" else source_python.parent.parent
    )
    shutil.copytree(runtime_root, bundle / "python", symlinks=True)
    python = bundle / "python" / source_python.relative_to(runtime_root)

    # 3. Install oeleo + extras + oeleo-app into it (local wheels first).
    run(
        [
            "uv",
            "pip",
            "install",
            "--python",
            python,
            "--break-system-packages",  # it is our private copy of Python
            "--find-links",
            wheels,
            *REQUIREMENTS,
        ]
    )

    # 4. Smoke test the bundle.
    run([python, "-m", "oeleo.cli", "version"])
    run(
        [
            python,
            "-c",
            "import fabric, msal, nicegui, oeleo_app.ui; print('imports ok')",
        ]
    )

    version = oeleo_version()
    (bundle / "VERSION").write_text(version + "\n")
    print(f"Bundle ready: {bundle} (oeleo {version})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
