# oeleo

## What this project is

`oeleo` (“one-eyed”) copies files from an instrument or lab PC to a destination (local folder, SSH host, or SharePoint), tracking transfer state only on the **local** side via a SQLite bookkeeping DB keyed by checksum changes. Primary users are researchers / lab operators (IFE context) who need reliable, schedule-friendly sync without a full bidirectional sync product.

## Stack / runtime

- **Language:** Python (`requires-python = ">=3.11"` in `pyproject.toml`; develop with **3.11+**; CI tests **3.12** and **3.13**).
- **Package manager:** **`uv`** (`uv.lock` present). Prefer `uv run` / `uv sync` — do **not** assume Poetry for day-to-day work.
- **Build backend:** hatchling.
- **Core deps:** peewee, python-dotenv, rich, Fabric, msal, requests; optional `watchdog` (`[watch]`) and `pystray` + `watchdog` (`[all]`).
- **App packaging:** PyInstaller (`oeleo_runner.spec`, `examples/legacy_tray_app/oa.pyw`, legacy), `auto-py-to-exe` as a dev helper.
- **External services:** SSH servers (Fabric/paramiko); Microsoft SharePoint (Microsoft Graph + MSAL, `oeleo/sharepoint.py`); optional local `rsync`/`robocopy` (`oeleo/tools.py`); local Docker OpenSSH for integration tests.
- **Quality tools (dev):** pytest, pytest-cov, ruff (lint + format, replaces black/isort), mypy; all run in CI (`lint` job in `.github/workflows/tests.yml`). nox (`core`: lightweight check, `pack`: offline Windows wheels).

## How to run / test

```bash
# Install / sync (with tray extras when building the Windows app)
uv sync
uv sync --all-extras   # when you need pystray

# Unit tests (default CI path)
uv run pytest -m "not ssh"

# SSH integration tests (needs Docker SSH — see tests/README.md)
source ./set-ssh-env.sh   # or set OELEO_SSH_TESTS=1 and OELEO_* vars
uv run pytest -m ssh

# Format (project historically uses black + isort; not enforced in CI)
uv run black oeleo tests app
uv run isort oeleo tests app
```

Config is via **environment variables** / `.env` (see `.env_example` and README). Never commit `.env`.

## Conventions

- Issue work goes through **issue-flow** (`.issueflows/`, `iflow …` skills). Focus issue only under `01-current-issues`.
- Branch names: `<N>-<short-slug>`. Assume squash-merges; use `iflow cleanup` after merge.
- Before planning/implementing, skim `.issueflows/04-designs-and-guides/` — especially [`code-review-overview.md`](code-review-overview.md). Dependency/security bumps: [`code-review-dependabot.md`](code-review-dependabot.md).
- Public composition API: factories in `oeleo/workers.py` + `Worker` methods `connect_to_db` → `filter_local` → (`check`) → `run` → `close`.
- Logging: package logger name `"oeleo"`; prefer `start_logger(...)` from `oeleo.utils`.
- **Multi-root workspaces:** this repo uses **uv**, not conda. Sibling repos may differ — keep toolchain notes here.

## Release & version bump

- **Static version (uv):** `[project] version` lives in `pyproject.toml`.
- Bump with `uv version --bump <level>` before the release commit when closing a release-oriented issue.
- Changelog: `HISTORY.md`. A `v*` tag publishes through `release.yml` after approval, see `docs/development.md`; keep PyPI tokens out of the repo.

## Entry points

| Path | Purpose |
|------|---------|
| `oeleo/workers.py` | Factories + `Worker` orchestration |
| `oeleo/connectors.py` | Local / SSH / SharePoint connectors |
| `oeleo/models.py` | Peewee `FileList` + `SimpleDbHandler` (per-handler DB, auto-migration) |
| `oeleo/tools.py` | rsync / robocopy detection and commands |
| `oeleo/sharepoint.py` | Graph SharePoint connector |
| `oeleo/transferlog.py` | Hash-chained transfer log |
| `oeleo/watchers.py` | Optional watchdog trigger for the scheduler |
| `examples/scripted_workers.py` | Example scripts showing the worker factories (not shipped in the package) |
| `examples/legacy_tray_app/oa.pyw` | Legacy Windows tray app, superseded by `packages/oeleo-app` + `installer/` |
| `oeleo_runner.spec` | PyInstaller one-file windowed build |
| `install_task.ps1` | Register Windows scheduled task for `dist\oeleo_runner.exe` |
| `tests/` | pytest unit + SSH integration |
| `docs/` + `zensical.toml` | User docs (Zensical); publish via Read the Docs — see [`documentation-zensical-rtd.md`](documentation-zensical-rtd.md) |

Agent onboarding docs: [`code-review-overview.md`](code-review-overview.md).

## Non-goals / known limitations

- **One-eyed only:** destination is not the source of truth; deleting remote files is not mirrored locally.
- Not a general sync/backup product (no bidirectional sync, no conflict UI).
- SharePoint support is thinner than local/SSH (filters incomplete; few automated tests).
- Threaded `Worker.run` path exists but is disabled (`use_threads = False`).
- Near-term agent work should prefer hardening existing transfer/DB paths over new GUI/web-app features (README “future” list).
