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
| Scheduled task `oeleo\Run` (optional, on by default) | `oeleo run` every 30 minutes as SYSTEM (an upgrade keeps the schedule you have set) |

After installing, open **oeleo status page** from the Start menu. Press
**Edit as administrator** on the Settings tab: after a Windows (UAC) prompt the
settings open in Notepad. Save, and the next scheduled run uses them.

## Copying to a network share

If the share needs a login, edit two files in `C:\Program Files\oeleo\config` as
administrator:

1. `oeleo.toml`: the share as a UNC path, and the user name.

   ```toml
   target = "local"
   base_dir_to = '\\server\share\folder'
   share_username = 'oeleo'
   ```

2. `secrets.env`: the password. Single quotes keep characters such as `#`.

   ```text
   OELEO_SHARE_PASSWORD='...'
   ```

oeleo creates the destination folder on the first run if it is missing, but not
the folders above it. It logs in before every run, so this also works after a
reboot. More in
[docs/configuration.md](../docs/configuration.md#network-share-login-windows).

## Checking that it works

Start the task with **Run now** on the status page, then look at the task's
*Last Run Result* in Task Scheduler (task `oeleo\Run`):

| Last Run Result | Meaning |
| --- | --- |
| `0x0` | The run finished and no file failed. |
| `0x1` | Unexpected error, for example a setting missing from `oeleo.toml`. Run by hand (below) to see it. |
| `0x2` | `oeleo.toml` is missing or not valid, or there is no password or key file for the SSH server. |
| `0x3` | Another run was using the database; nothing was copied this time. |
| `0x4` | The destination cannot be reached, or its folder is missing and oeleo did not create it. The message is in `data\logs\oeleo.log`. |
| `0x5` | The run finished, but one or more files failed. They are in `data\logs\oeleo.log` and are tried again next run. |

To see the message on screen, run oeleo by hand in a command prompt opened with
"Run as administrator":

```bat
cd /d "C:\Program Files\oeleo"
oeleo.cmd --config config\oeleo.toml config show
oeleo.cmd --config config\oeleo.toml run --dry-run
oeleo.cmd --config config\oeleo.toml run
```

`config show` lists the settings in effect, with passwords masked.
`run --dry-run` connects to the destination and lists the files that would be
copied, without copying them. Without
`--config`, oeleo finds the same settings and `secrets.env` through
`OELEO_CONFIG`, unless the current folder has a `.env` file: then it reads that
instead of `secrets.env`. This runs as you, not as SYSTEM, so a share that opens
here can still refuse the task.

## Why it is set up this way

The scheduled task runs as SYSTEM with these settings. Anyone who could change
them could make SYSTEM copy any file anywhere, so:

- Settings, database and logs live in Program Files, which only administrators
  can change and where users cannot create or redirect folders in advance.
  The install folder is fixed for the same reason (also with `/DIR=`).
- Passwords and client secrets go in `config\secrets.env`, which only SYSTEM
  and administrators can read. `oeleo` loads `secrets.env` from the
  same folder as its settings file, and never together with a `.env`. The status page and "Run now" run with the user's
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

- Change the interval in Task Scheduler (task `oeleo\Run`). An upgrade keeps it, and
  a task you have disabled stays disabled. Installing again after an uninstall starts
  at 30 minutes.
- Silent install for IT deployment: `oeleo-setup-<version>.exe /VERYSILENT /SUPPRESSMSGBOXES`
  (add `/TASKS=""` to skip the scheduled task).

## Things that can go wrong on lab PCs

Checked in CI where possible (see "Testing" below); the rest are known risks.

**Installing**

- *SmartScreen / antivirus / AppLocker.* The installer and `python.exe` are not
  code-signed. SmartScreen shows "Windows protected your PC" (More info → Run
  anyway). Antivirus may quarantine or slow the first start of the bundled
  Python, and AppLocker or WDAC policies may block it entirely. Fix: sign the
  installer with the institute's code-signing certificate, or ask IT to allow
  `C:\Program Files\oeleo\python\python.exe`.
- *Slow first start on a PC without internet.* Microsoft Defender tries to check
  each new program file online and waits for an answer. In the Azure lab the
  first SSH run after an install took over 8 minutes, and the next one 2
  seconds. It happens once per install; wait for it.
- *No admin rights.* The installer needs an administrator (UAC prompt). There
  is no per-user install, on purpose (the task runs as SYSTEM).
- *Old Windows.* Needs Windows 10 or newer, 64-bit. The bundled Python 3.12
  does not run on Windows 7/8.
- *Long paths.* The longest path in the bundle is about 112 characters below
  the install folder, well under the 260-character limit.

**Certificates and HTTPS (SharePoint only; local and SSH copies use no HTTPS)**

- *Company proxy that inspects TLS, or an in-house root CA.* Python normally
  trusts only its own certifi list, so Graph calls fail with
  `CERTIFICATE_VERIFY_FAILED`. oeleo now uses the Windows certificate store
  (`truststore`), which has the root certificates IT rolls out. Turn it off
  with `OELEO_SYSTEM_CERTS=false`.
- *PCs that never get Windows Update.* Windows downloads missing root
  certificates on demand. A PC that is offline or blocked from Windows Update
  may lack a newer root and fail in the same way. Fix: have IT deploy the
  root certificates (or set `OELEO_SYSTEM_CERTS=false` to use certifi).
- *Wrong clock.* PCs without internet drift. Certificate checks and Microsoft
  sign-in both fail when the clock is minutes to years off. Keep the clock
  synced to a local time server.
- *Proxy server.* If HTTPS must go through a proxy, set `HTTPS_PROXY` as a
  machine environment variable; the SYSTEM task does not see per-user proxy
  settings.

**SSH**

- *Host keys.* The built-in SFTP copy (Fabric/paramiko) accepts an unknown
  server key without checking it, so it does not protect against a spoofed
  server on the network. The rsync copy uses OpenSSH and needs the server key
  in SYSTEM's `known_hosts`
  (`C:\Windows\System32\config\systemprofile\.ssh\known_hosts`), otherwise it
  falls back to the built-in copy.
- *Key file.* `OELEO_KEY_FILENAME` must point to a file SYSTEM can read. Users
  can read `config\`, so lock the key file down like `secrets.env`:
  `icacls key /inheritance:r /grant:r *S-1-5-18:F /grant:r *S-1-5-32-544:F`.

**The scheduled task (runs as SYSTEM)**

- *Mapped drives.* SYSTEM does not see `Z:` and other mapped drives. Use UNC
  paths (`\\server\share\folder`).
- *Network shares.* SYSTEM reaches a share as the PC's computer account
  (`DOMAIN\PCNAME$`). On a PC outside the server's domain that is an anonymous
  login, which a password-protected share refuses (exit code 4, "destination
  not available"). Set a share login, see
  [Copying to a network share](#copying-to-a-network-share). (`cmdkey` does not
  help SYSTEM, and a `net use` is lost at reboot; both checked in the Azure lab.)
- *SharePoint sign-in.* The device-code sign-in cannot be done by SYSTEM, which
  has no screen. Use an app registration with a client secret in
  `config\secrets.env` for the scheduled task.
- *"Run now" on the status page* starts the scheduled task (users may start it,
  not change it). Without the task, "Run now" runs with the user's rights and
  cannot write the database or logs in Program Files.
- *Two runs at once.* A manual `oeleo run` while the task is running (or the
  other way round) does not start: it exits with code 3 ("another oeleo run is
  using this database", also in `oeleo.log`), so the task's *Last Result* can show 3. Windows never
  starts the task itself twice.

**The status page**

- It works offline: all page files are served from the bundled NiceGUI, and
  only `127.0.0.1` is used.
- Port 8765 taken by another program: the page will not start. Start it with
  `--port` (edit the Start menu shortcut).

## Testing

The `Windows installer` workflow runs `tests/e2e_windows.ps1` on a fresh
Windows runner after a silent install. It checks HTTPS with the Windows
certificate store, blocks internet for the bundled Python with a firewall rule,
lets the SYSTEM task copy real files, creates a standard (non-admin) user and
drives the status page as that user in a headless browser
(`tests/ui_check.py`, which also blocks every non-local request), checks
that the user cannot read `secrets.env` or change the settings, that
"Run now" copies a new file through the task, and that an upgrade keeps the
settings and the task's schedule. Screenshots and logs are uploaded as the `e2e-screenshots-and-logs`
artifact.

To try the browser check on your own machine against a running page:

```powershell
uv run --no-project --with playwright python -m playwright install chromium
uv run --no-project --with playwright python installer/tests/ui_check.py "http://127.0.0.1:8765/?token=..." shots
```

To click through a simulated lab PC by hand (offline Windows with oeleo, a
fake instrument and a standard user), see [sandbox/README.md](sandbox/README.md):
it starts one in Windows Sandbox on your own PC.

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
