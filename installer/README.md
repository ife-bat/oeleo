# Offline Windows installer

One `oeleo-setup-<version>.exe` for every instrument PC, with or without internet.
It contains a standalone Python with oeleo (all extras) and oeleo-app, so nothing
is downloaded during installation.

## What it installs

| What | Where |
| --- | --- |
| Python + oeleo + oeleo-app | `C:\Program Files\oeleo\python` |
| `oeleo.cmd` (command line) | `C:\Program Files\oeleo` |
| Settings (kept on upgrade and uninstall; admins write, users read) | `C:\ProgramData\oeleo\oeleo.toml` |
| Database and logs (defaults in the template) | `C:\ProgramData\oeleo` |
| `OELEO_CONFIG` machine variable | points at the settings file |
| Start menu: "oeleo status page" | opens the NiceGUI page |
| Scheduled task `oeleo\Run` (optional, on by default) | `oeleo run` every 30 minutes as SYSTEM |

After installing, right-click **oeleo status page** in the Start menu, choose
**Run as administrator**, fill in the Settings tab and press Save. The next
scheduled run picks the settings up. Started normally, the page shows status
and settings but cannot save them.

Why administrator: the scheduled task runs as SYSTEM with these settings, so a
user who could change them could make SYSTEM copy any file anywhere. The
installer therefore lets only SYSTEM and administrators write
`C:\ProgramData\oeleo`; users can read it.

The page also has no login. Each start makes a secret link
(`http://127.0.0.1:8765/?token=...`) and opens it in the browser; other users
of the same PC cannot use the page without that link.

Notes:

- The task runs as SYSTEM, which cannot see mapped drive letters. Use UNC paths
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
