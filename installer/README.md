# Offline Windows installer

One `oeleo-setup-<version>.exe` for every instrument PC, with or without internet.
It contains a standalone Python with oeleo (all extras) and oeleo-app, so nothing
is downloaded during installation.

## What it installs

Everything goes into `C:\Program Files\oeleo` (the folder cannot be changed):

| What | Where |
| --- | --- |
| Python + oeleo + oeleo-app | `python\` |
| `oeleo.cmd` (command line) | `oeleo.cmd` |
| Settings (kept on upgrade and uninstall; users can read) | `config\oeleo.toml` |
| Passwords and client secrets (SYSTEM and administrators only) | `config\secrets.env` |
| Database and logs (defaults in the settings) | `data\` |
| `OELEO_CONFIG` machine variable | points at the settings file |
| Start menu: "oeleo status page" | opens the NiceGUI page |
| Scheduled task `oeleo\Run` (optional, on by default) | `oeleo run` every 30 minutes as SYSTEM |

After installing, open **oeleo status page** from the Start menu. Press
**Edit as administrator** on the Settings tab: after a Windows (UAC) prompt the
settings open in Notepad. Save, and the next scheduled run uses them.

## Why it is set up this way

The scheduled task runs as SYSTEM with these settings. Anyone who could change
them could make SYSTEM copy any file anywhere, so:

- Settings, database and logs live in Program Files, which only administrators
  can change and where users cannot create or redirect folders in advance.
  The install folder is fixed for the same reason (also with `/DIR=`).
- Passwords and client secrets go in `config\secrets.env`, which only SYSTEM
  and administrators can read. `oeleo --config <file>` loads `secrets.env`
  from the same folder. The status page and "Run now" run with the user's
  rights and therefore without these secrets.
- The status page runs with the user's own rights and refuses to start with
  "Run as administrator". A web page served by an elevated process could be
  used by any program the user runs. Settings are changed in an elevated
  Notepad instead, behind a UAC prompt.
- The page has no login. Each start makes a secret link
  (`http://127.0.0.1:8765/?token=...`) and opens it in the browser, so other
  users of the same PC cannot use it.
- `oeleo` and the status page never search parent folders for a `.env` file,
  and load none when started with `--config` (as the task and the shortcut are).

Notes:

- SYSTEM cannot see mapped drive letters. Use UNC paths
  (`\\server\share\folder`) for network folders, and an SSH key file SYSTEM can read.
- Change the interval in Task Scheduler (task `oeleo\Run`).
- Silent install for IT deployment: `oeleo-setup-<version>.exe /VERYSILENT /SUPPRESSMSGBOXES`
  (add `/TASKS=""` to skip the scheduled task).

## Building it

The GitHub Actions workflow `Windows installer` builds, installs, checks and
uninstalls it, and uploads the `.exe` as an artifact. It runs on tags `v*`, on
pull requests that touch the code or installer, and on demand.

By hand on Windows (needs uv and Inno Setup 6):

```powershell
uv run --no-project --python 3.12 python installer/build_bundle.py
iscc /DAppVersion=0.9.0 installer\oeleo.iss
# -> installer\build\oeleo-setup-0.9.0.exe
```

The installer is not code-signed yet, so Windows SmartScreen will warn on first run.
