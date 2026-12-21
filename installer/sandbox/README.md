# Simulated lab PC (Windows Sandbox)

A throwaway Windows "instrument PC" with oeleo installed, for trying the
installer, the status page and the scheduled task by hand without a real lab PC.
It runs in [Windows Sandbox](https://learn.microsoft.com/windows/security/application-security/application-isolation/windows-sandbox/),
a clean Windows that is deleted when you close its window.

## What you get

- oeleo installed silently, offline (the sandbox has no network by default),
  with the scheduled task that runs as SYSTEM, every 2 minutes here instead of 30.
- A fake battery cycler writing `cell_NNN.res` files (and some `.txt` files that
  oeleo should skip) into `C:\data\raw` inside the sandbox.
- A "server share" that is a folder on your own PC
  (`%USERPROFILE%\oeleo-lab-pc\server-share\raw`): copied files show up there.
- The status page opened in Edge as a standard user (`labuser`), the way an
  operator sees it. The page refuses to run as administrator, and the sandbox's
  own account is an administrator.

## One-time setup

Windows Sandbox needs Windows Pro or Enterprise with virtualization. Turn it on
from an administrator PowerShell and restart:

```powershell
Enable-WindowsOptionalFeature -Online -FeatureName Containers-DisposableClientVM -All
```

On a PC managed by IT, ask them to turn on "Windows Sandbox".

## Start it

1. Get the installer: download the `oeleo-setup` artifact from the latest
   "Windows installer" run on GitHub Actions (a zip is fine), or build it
   (`installer\build\oeleo-setup-*.exe`).
2. Run from the repository:

   ```powershell
   powershell -ExecutionPolicy Bypass -File installer\sandbox\start-lab-pc.ps1
   ```

   It finds the newest `oeleo-setup*` in `installer\build` or `Downloads`.
   Options: `-Setup <path>`, `-Online` (give the sandbox network, like a lab PC
   with internet), `-Workspace <folder>`, `-MemoryMB 4096`.

Setup inside the sandbox takes a minute or two. Its log is in
`%USERPROFILE%\oeleo-lab-pc\out\guest-setup.log`, and `status.txt` there says
`ready` or why it failed.

## Things to try

- Watch `server-share\raw` on your own PC fill up every 2 minutes.
- Press "Run now" on the status page (starts the SYSTEM task as a standard user).
- Settings tab: Save is refused for the standard user; "Edit as administrator"
  (UAC + Notepad) is the part CI cannot check.
- Run the installer again inside the sandbox (upgrade keeps settings and data).

## Limits

- The share is a sandbox mapped folder, not a real SMB share: UNC paths,
  credentials and the SYSTEM account's network identity are not tested here.
- GitHub runners cannot start Windows Sandbox, so CI (job `lab-pc` in
  `.github/workflows/installer.yml`) runs `lab-pc-guest.ps1` directly on a fresh
  runner instead. The sandbox launcher itself is only tested by hand.
