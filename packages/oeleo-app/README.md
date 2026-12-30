# oeleo-app

A small status and settings page for [oeleo](../../README.md), built with NiceGUI.
It lives in its own package so that `pip install oeleo` stays lightweight for scripts.

## What it does

- **Status:** counts per status, the most recently processed files, the transfer log
  and the last lines of `oeleo.log`. Refreshes every 10 seconds.
- **Settings:** edits the `oeleo.toml` config file (see `docs/configuration.md`).
  Fields follow the chosen destination type (local, SSH, SharePoint). Passwords and
  client secrets are not edited here; keep them in the environment or in `secrets.env`
  next to `oeleo.toml`.
- **Run now:** starts one `oeleo run` as a separate process, and shows the exit code
  and message if it fails (see `docs/usage.md`). On an installed PC it starts the
  scheduled task instead; the result is then in the task's *Last Run Result* and in
  `oeleo.log`.
- **Edit as administrator** (Windows): opens a settings file that only
  administrators may change (as set up by the installer) in Notepad after a UAC
  prompt. The page itself refuses to run elevated.

The page never runs transfers in its own process. Scheduled runs are done by
`oeleo run` (or the tray app) started by Windows Task Scheduler.

## Run it

```bash
# Not on PyPI. Pulls in oeleo[ssh,sharepoint,rich,watch] and NiceGUI.
pip install "oeleo-app @ git+https://github.com/ife-bat/oeleo#subdirectory=packages/oeleo-app"
oeleo-app                        # opens http://127.0.0.1:8765
oeleo-app --config C:\oeleo\oeleo.toml
```

Each start creates a secret link (`http://127.0.0.1:8765/?token=...`), printed and
opened in the browser. Without the token the page does not open, so other users
of the same PC cannot change settings or start runs. By default the page only
listens on this PC. `--host 0.0.0.0` makes it reachable
from the network; the page has no login, so only do that on a trusted network.

## Development

From the repository root:

```bash
uv sync --all-packages --extra ssh --extra sharepoint --extra rich --extra watch
uv run pytest packages/oeleo-app/tests
uv run oeleo-app
```
