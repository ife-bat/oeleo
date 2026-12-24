# Install

## End users (PyPI)

The core package is small: it needs only `peewee` and `python-dotenv`, and it
copies files local-to-local (including mapped network drives). Add extras for
the features you use:

```bash
pip install oeleo                  # core: local / network-drive copies
pip install "oeleo[ssh]"           # + SSH/rsync targets (Fabric)
pip install "oeleo[sharepoint]"    # + SharePoint via Microsoft Graph (msal, requests)
pip install "oeleo[rich]"          # + coloured console output and progress spinners
pip install "oeleo[watch]"         # + start runs when files change (watchdog)
pip install "oeleo[tray]"          # + Windows tray icon (pystray)
pip install "oeleo[all]"           # everything
```

Extras combine: `pip install "oeleo[ssh,rich]"`.

If you use a feature without its extra, oeleo tells you what to install, for
example `SSH support needs the 'ssh' extra: pip install oeleo[ssh]`.

!!! note "Upgrading from 0.8 or earlier"
    Up to 0.8.0, `pip install oeleo` also installed Fabric, msal, requests and
    rich. From 0.9.0 these are extras. If you copy over SSH, install
    `oeleo[ssh]`; for SharePoint, `oeleo[sharepoint]`.

## Command line

Installing oeleo adds an `oeleo` command. It reads settings from environment
variables or a `.env` file, like scripts do (see [Configuration](configuration.md)):

```bash
oeleo version
oeleo run                         # one transfer pass, local -> local
oeleo run --target ssh            # local -> SSH server (needs oeleo[ssh])
oeleo run --dry-run --env-file my.env
oeleo dump-db --format csv --output filelist.csv
```

`oeleo run` returns 0 when the run finished without failed files, 3 when another
run is using the same database, 4 when the destination cannot be reached and 5
when one or more files could not be copied; see
[Exit codes](usage.md#exit-codes).

## Instrument PCs (offline Windows installer)

For PCs without Python, or without internet, use `oeleo-setup-<version>.exe`. It bundles Python, oeleo with all extras and the status page, sets up a scheduled task that runs `oeleo run` every 30 minutes, and keeps settings in `C:\Program Files\oeleo\config\oeleo.toml` (administrators edit them; the status page has an "Edit as administrator" button). See [installer/README.md](https://github.com/ife-bat/oeleo/blob/main/installer/README.md).

## Status and settings page (GUI)

The GUI is a separate package, so it never weighs down a plain `oeleo` install:

```bash
pip install oeleo-app
oeleo-app        # opens http://127.0.0.1:8765
```

See [packages/oeleo-app/README.md](https://github.com/ife-bat/oeleo/blob/main/packages/oeleo-app/README.md).

## Development (clone)

Day-to-day toolchain is **uv** (`uv.lock` is committed). Requires Python `>=3.11,<3.13` (see `pyproject.toml`); develop on **3.11+** (CI uses 3.12).

```bash
uv sync --extra ssh --extra sharepoint --extra rich --extra watch   # what CI uses
uv sync --all-extras   # also pystray (Windows tray app; needs a display on Linux)
```

To check that the core stays lightweight (no extras imported), run
`uv run nox -s core`. CI runs the same check in the `core-only` job.

See [Development](development.md) for tests, formatting, docs builds, and publishing.
