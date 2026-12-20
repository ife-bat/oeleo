# Lightweight core, GUI and installer (decision, Dec 2026)

## Context
oeleo is used both from scripts and as an app on instrument PCs. A GUI and an
installer are planned; script users must not pay for them.

## Decision (accepted by Jan Petter, 2026-12-19)
- `pip install oeleo` = core only (peewee, python-dotenv). Fabric, msal/requests,
  rich, watchdog, pystray are extras: `ssh`, `sharepoint`, `rich`, `watch`, `tray`, `all`.
- Optional libraries are imported only where used; a missing extra raises an
  ImportError naming the extra. `tests/lightweight_check.py` (CI job `core-only`,
  `nox -s core`) guards this.
- Stdlib `argparse` CLI (`oeleo run`, `oeleo dump-db`, `oeleo version`).
- GUI: NiceGUI status/settings page in a separate `oeleo-app` package (uv workspace
  member). The worker runs headless as a scheduled task; the GUI edits config and
  reads the bookkeeping DB / transfer log, it never runs transfers itself.
- Installer: one offline Inno Setup installer (Python + all wheels bundled) for all
  PCs, since some instrument PCs have no internet. PyApp / `uv tool install` are
  extra routes for online PCs and developers.

## Order of work
1. Lean core + CLI (v0.9.0).
2. TOML config file shared by GUI and scripts (`oeleo/config.py`, `oeleo config` CLI). Tables `[oeleo]`/`[app]` map to `OELEO_`/`OA_` variables; env > .env > file; secrets left out of written files by default.
3. `oeleo-app` NiceGUI page in `packages/oeleo-app` (uv workspace member): status (DB counts read-only via sqlite3, recent files, transfer log, log tail), settings form writing `oeleo.toml`, Run now = `oeleo run` subprocess. Binds 127.0.0.1 by default, no login. `OELEO_TARGET` picks local/ssh/sharepoint.
4. Inno Setup installer (`installer/`): `build_bundle.py` puts a uv-fetched python-build-standalone with `oeleo[all]` + oeleo-app in `installer/build/bundle`; `oeleo.iss` installs to a fixed `C:\Program Files\oeleo` with settings in `config\` and DB/logs in `data\` (admin-only, no ProgramData: avoids planted files/junctions), `OELEO_CONFIG` machine var, optional SYSTEM task `oeleo\Run` every 30 min. Status page never runs elevated; admins edit settings via elevated Notepad (UAC). Workflow `installer.yml` builds, silently installs, checks ACLs, uninstalls.
5. Testing without a lab PC: `installer/tests/e2e_windows.ps1` in the Windows workflow (SYSTEM task copies real files, a standard user drives the page with Playwright via `installer/tests/ui_check.py`, firewall blocks internet for the bundled Python, upgrade keeps settings). Found and fixed: "Run now" as a standard user cannot write DB/logs in Program Files, so with the task installed it starts `oeleo\Run` (`--run-task`; installer grants Users read+execute on the task only). HTTPS uses the Windows certificate store via truststore (`OELEO_SYSTEM_CERTS`). Lab-PC risks listed in `installer/README.md`.

## Alternatives considered
Tray + Tkinter + PyInstaller (fallback), Flet, PySide6 + Briefcase MSI, CLI + Textual.
Full comparison: https://claude.ai/artifact/VfE8dnbg5ci96HQwGL7FXs
