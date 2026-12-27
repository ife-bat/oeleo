# Configuration

Configuration is done with environment variables, typically via a `.env` file loaded with `python-dotenv`. The same settings can also live in an `oeleo.toml` config file (see [Config file](#config-file)), which the `oeleo` command and the GUI read.

## Example `.env`

```.env
OELEO_BASE_DIR_FROM=C:\data\local
OELEO_BASE_DIR_TO=C:\data\pub
OELEO_FILTER_EXTENSION=.csv
OELEO_DB_NAME=local2pub.db
OELEO_LOG_DIR=C:\oeleo\logs
# OELEO_RECONNECT=true

## only needed for advanced connectors:
# OELEO_DB_HOST=<db host>
# OELEO_DB_PORT=<db port>
# OELEO_DB_USER=<db user>
# OELEO_DB_PASSWORD=<db user>
# OELEO_EXTERNAL_HOST=<ssh hostname>
# OELEO_USERNAME=<ssh username>
# OELEO_PASSWORD=<ssh password>
# OELEO_KEY_FILENAME=<ssh key-pair filename>

## transfer behaviour (defaults shown):
# OELEO_HASH_ALGORITHM=sha256
# OELEO_VERIFY=true
# OELEO_QUICK_CHECK=true
# OELEO_MIN_FILE_AGE=0
# OELEO_TRANSFER_LOG=C:\oeleo\logs\transfers.jsonl
# OELEO_COPY_TOOL=auto

## only needed for a Windows network share with a login:
# OELEO_SHARE_USERNAME=<share username>
# OELEO_SHARE_PASSWORD=<share password>

## only needed for SharePointConnector (Microsoft Graph):
# OELEO_SHAREPOINT_URL=https://yourtenant.sharepoint.com
# OELEO_SHAREPOINT_SITENAME=<name of sharepoint site>
# OELEO_SHAREPOINT_DOC_LIBRARY=<library, optionally with a folder, e.g. Documents/raw>
# OELEO_SHAREPOINT_TENANT_ID=<tenant id>
# OELEO_SHAREPOINT_CLIENT_ID=<app registration id>
# OELEO_SHAREPOINT_CLIENT_SECRET=<secret; leave unset for device-code sign-in>
```

Never commit a real `.env` file. See `.env_example` in the repository for a template.

## Config file

An `oeleo.toml` file holds the same settings as the environment variables. Each table is a prefix, and keys are the variable names without the prefix, in lower case:

```toml
[oeleo]                          # OELEO_* variables
base_dir_from = 'C:\data\local'  # single quotes: backslashes are kept as-is
base_dir_to = 'C:\data\pub'
filter_extension = ".csv"
db_name = "local2pub.db"
verify = true
min_file_age = 30

[app]                            # OA_* variables
hours_sleep = 0.5
starts_with = ["cell", "batch"]  # joined with ";"
```

**Which file is used**, first match wins: `--config PATH` on the command line, the `OELEO_CONFIG` variable, `oeleo.toml` in the current folder, then the per-user file (`%APPDATA%\oeleo\oeleo.toml` on Windows, `~/.config/oeleo/oeleo.toml` elsewhere).

**Precedence**, highest first: environment variables, the `.env` file, the config file. A value in the config file never replaces one that is already set.

**Which `.env` the command line reads:** one file, the first of these that applies:

1. The file given with `--env-file`.
2. With `--config`: `secrets.env` in the same folder as the config file. A `.env` in the current folder is ignored, so it cannot override an explicit config file.
3. `.env` in the current folder (parent folders are not searched).
4. `secrets.env` in the same folder as the config file that is used (see above), for example the one `OELEO_CONFIG` points to.

`secrets.env` is skipped if this user cannot read it. It is never combined with a `.env`, because that could send the passwords in it to another server. The Windows installer uses `secrets.env` for passwords and client secrets, readable by SYSTEM and administrators only.

**From the command line:**

```bash
oeleo config path    # which file is used
oeleo config show    # settings in effect (passwords and secrets masked)
oeleo config init    # save the current OELEO_/OA_ settings (e.g. from .env) to the user config file
```

`oeleo config init` leaves out passwords and client secrets unless you pass `--include-secrets`. Keep those in the environment or a protected `.env`.

**From a script:** scripts are not affected by the config file unless they ask for it:

```python
import dotenv
from oeleo.config import apply_config

dotenv.load_dotenv()   # optional: .env first, so it wins
apply_config()         # then oeleo.toml fills in what is not set
```

## Environment variables reference

### Core transfer settings

- `OELEO_TARGET`: destination type for `oeleo run` and the GUI: `local` (default), `ssh` or `sharepoint`.
- `OELEO_BASE_DIR_FROM`: local source directory.
- `OELEO_BASE_DIR_TO`: destination directory (local or remote, depending on connector).
- `OELEO_FILTER_EXTENSION`: file extension filter (include the dot, e.g. `.csv`).
- `OELEO_DB_NAME`: sqlite database filename used for bookkeeping.
- `OELEO_LOG_DIR`: directory for log files; defaults to the current working directory.
- `OELEO_RECONNECT`: when `true` / `1` / `yes`, reconnect the destination connector before each changed file (useful on flaky networks). Default is off so SSH runs keep one session across files. A failed copy still reconnects once and retries regardless of this setting. Factories also accept a `reconnect=` kwarg that overrides the env var.
- **Destination connection checks:** before each `Worker.run` (and again after a copy fails even with reconnect-retry), oeleo probes the destination via `Connector.ensure_connection()`. If the target directory/host/SharePoint library is gone, the current run aborts with `OeleoConnectionError` instead of marking every remaining file as failed. `SimpleScheduler` catches that error, reports it, and waits for the next interval so a temporary VPN/mount outage does not kill the process.
- **Missing destination folder:** at the start of a run, oeleo creates the destination folder if it does not exist, and says so. It stops with a one-line error (`OeleoConnectionError`, exit code 4 from `oeleo run`) and creates nothing when:
    - the parent folder is missing too, which usually means a typing error or a disk or share that is not connected;
    - the database shows that oeleo has copied files to that folder before, so the folder has disappeared. Reconnect the disk or share, or create the folder yourself;
    - it is a dry run.

    On Linux and macOS, an unmounted disk can leave an empty mount point behind. oeleo cannot tell that from an ordinary folder on the first run, so check that the disk is mounted before you start. SharePoint folders are created on the first upload.

### Transfer behaviour

Every factory (`simple_worker`, `ssh_worker`, `sharepoint_worker`) also accepts these as keyword arguments; a keyword wins over the environment. See [Transfers](transfers.md) for what each one does.

- `OELEO_HASH_ALGORITHM`: `sha256` (default), `sha1`, `sha512` or `md5`.
- `OELEO_VERIFY`: re-checksum each copy on the destination before recording it as done (default `true`).
- `OELEO_QUICK_CHECK`: skip hashing files whose size and modification time are unchanged (default `true`).
- `OELEO_MIN_FILE_AGE`: seconds a file must be left untouched before it is copied (default `0`, off).
- `OELEO_TRANSFER_LOG`: path of an append-only, hash-chained JSON-lines log of completed copies (default off).
- `OELEO_COPY_TOOL`: `auto` (default), `builtin`, `rsync` or `robocopy`.
- `OELEO_RSYNC_ARGS`, `OELEO_SSH_ARGS`, `OELEO_ROBOCOPY_ARGS`: extra command-line arguments for those programs.
- `OELEO_RSYNC_DRIVE_PREFIX`: Windows rsync builds only; `/cygdrive` (default, cwRsync/Cygwin) or `/` (MSYS2).

### Network share login (Windows)

- `OELEO_SHARE_USERNAME`: user name for the share (`share_username` in `oeleo.toml`).
- `OELEO_SHARE_PASSWORD`: its password. Keep it out of `oeleo.toml`.

Set these when `OELEO_BASE_DIR_TO` is a network share (`\\server\share\folder`) that the account running oeleo cannot open by itself. The usual case is the installed scheduled task on a PC outside the server's domain: it runs as SYSTEM, which reaches the share anonymously and is refused.

For an installed PC, the user name and the password go in two different files in `C:\Program Files\oeleo\config`:

```toml
# oeleo.toml
[oeleo]
target = "local"                               # a network share counts as local
base_dir_to = '\\server\share\folder'
share_username = 'oeleo'
```

```.env
# secrets.env
OELEO_SHARE_PASSWORD='the password'
```

Single quotes keep characters such as `#` and spaces in the password.

How it works:

- oeleo logs in before every run, so it keeps working after a reboot. The connection is temporary and no drive letter is mapped.
- If the account is already connected to that server, also as another user, oeleo uses the existing connection.
- If Windows refuses the login, the run stops with `OeleoConnectionError` and Windows' reason; `oeleo run` [exits with code 4](usage.md#exit-codes).
- oeleo creates the destination folder on the first run if only the last folder in the path is missing; see "Missing destination folder" under [Core transfer settings](#core-transfer-settings).
- Only the destination gets this login, not a source folder on a share. The settings do nothing for a local path or a mapped drive letter, or outside Windows.

In a script, `simple_worker` takes the same values as `share_username=` and `share_password=`.

### SSH connector settings

- `OELEO_EXTERNAL_HOST`: SSH host (optionally with port, e.g. `host:2222`).
- `OELEO_USERNAME`: SSH username.
- `OELEO_PASSWORD`: SSH password (used when connecting with password).
- `OELEO_KEY_FILENAME`: SSH private key path (used when connecting with key-pair).

Key-pair login is used when `OELEO_KEY_FILENAME` is set; otherwise password login when `OELEO_PASSWORD` is set (for the installed scheduled task, put it in `config\secrets.env`). If neither is set, or the one that is set is empty, `oeleo run` stops with [exit code 2](usage.md#exit-codes) and names both settings.

### SharePoint connector settings

oeleo talks to SharePoint through Microsoft Graph with MSAL (modern authentication). Password login through SharePlum was removed in v0.8.

- `OELEO_SHAREPOINT_URL`: SharePoint base URL (e.g. `https://yourcompany.sharepoint.com`).
- `OELEO_SHAREPOINT_SITENAME`: SharePoint site name.
- `OELEO_SHAREPOINT_DOC_LIBRARY`: document library, by display name (`Documents`) or URL name (`Shared Documents`), optionally followed by a folder (`Documents/raw/cycler-3`).
- `OELEO_SHAREPOINT_TENANT_ID`: Entra ID tenant id.
- `OELEO_SHAREPOINT_CLIENT_ID`: application (client) id of an app registration.
- `OELEO_SHAREPOINT_CLIENT_SECRET`: set for unattended app-only access (application permission `Sites.Selected` granted on the site, or `Sites.ReadWrite.All`). Leave unset to sign in once with a device code, which works with MFA; the app then needs the delegated `Files.ReadWrite.All` and `Sites.ReadWrite.All` permissions and "Allow public client flows".
- `OELEO_SYSTEM_CERTS`: verify HTTPS against the operating system's certificate store (default `true`, via `truststore`). Needed behind company proxies that inspect TLS or with in-house root certificates; set `false` to use Python's certifi bundle.
- `OELEO_SHAREPOINT_TOKEN_CACHE`: where the device-code sign-in is remembered (default `~/.oeleo/msal_token_cache.json`). Protect this file like a password.

### Legacy tray app settings (`examples/legacy_tray_app/oa.pyw`)

These only apply to the old tray app. The installer and `oeleo-app` use `oeleo.toml` instead.

- `OA_SINGLE_RUN`: run once and exit when `true`.
- `OA_ADD_CHECK`: run the check step before copying when `true`.
- `OA_MAX_RUN_INTERVALS`: number of scheduler runs before stopping.
- `OA_HOURS_SLEEP`: hours to sleep between runs.
- `OA_FROM_YEAR`: filter out files older than this year.
- `OA_FROM_MONTH`: filter out files older than this month.
- `OA_FROM_DAY`: filter out files older than this day.
- `OA_STARTS_WITH`: only include files starting with any of these prefixes; delimit with `;`.
- `OA_INCLUDE_SUBDIRS`: include subdirectories in local search when `true`.
- `OA_EXTERNAL_SUBDIRS`: include subdirectories on the destination when `true`.
- `OA_WATCH`: also start a run early when files change in the source folder (needs `pip install oeleo[watch]`).
- `OA_WATCH_SETTLE_SECONDS`: how long the folder must be quiet before such an early run (default `10`).
