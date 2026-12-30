# Usage

## Run flow

1. Create an `oeleo` worker instance.
2. Connect the worker's bookkeeper to a SQLite database.
3. Filter local files.
4. Run to copy files.
5. Repeat from step 3.

You can build a worker with the `Worker` class or the factory helpers in `oeleo.workers` (for example `simple_worker` and `ssh_worker`).

## One run at a time

Only one run (or check) at a time can use a database: a run holds an operating-system lock on `<database>.lock`, next to the database file. A second run at the same time copies nothing:

- `oeleo run` prints a message and exits with code 3.
- `SimpleScheduler` logs a warning and skips that interval.
- In a script, `Worker.run()` and `Worker.check()` raise `oeleo.errors.OeleoBusy`.

The lock goes away with the process, also after a crash. The `.lock` file itself stays on disk; that is normal, and you do not need to delete it. Dry runs and in-memory databases take no lock.

## Dry run: see what would be copied

`oeleo run --dry-run` (or `dry_run=True` in a worker factory) compares the files with the database in the same way as a real run, and copies nothing:

```text
$ oeleo run --dry-run
Would copy a.res -> out/new/a.res
Would copy b.res -> out/new/b.res
```

It does connect to the destination, so it also shows whether the login works. It writes nothing there, and does not change the database or the transfer log (see [Database](database.md#dry-runs)). Only `oeleo.log` gets new lines.

A dry run uses the same [exit codes](#exit-codes) as a real run, except 3, because it takes no lock. If the destination folder does not exist yet, a dry run does not create it: it stops with code 4 and lists no files.

!!! warning "Older versions copy the files"
    In 0.7.0, 0.8.0 and builds of 0.9.0 from before 24 December 2026, a dry run could really copy files. Do not use it there. On PyPI, 0.10.0 is the first version with the fix.

## Exit codes

`oeleo run` returns one of these codes, for use in scripts and in the Windows Task Scheduler (*Last Run Result*, where 3 is shown as `0x3`):

| Code | Meaning | What to do |
|-----:|:--------|:-----------|
| 0 | The run finished and no file failed. | Nothing. |
| 1 | Unexpected error, with a Python traceback. | Read the last line of the traceback. |
| 2 | A setting is missing or has an invalid value, wrong command-line option, unknown target, no password or key file for the SSH server, a config file that is missing or not valid, or an `--env-file` that does not exist. | Read the message. |
| 3 | Busy: another run is using the same database. Nothing was copied. | Usually nothing; the other run copies the files. |
| 4 | The destination cannot be reached: server or VPN down, login refused, or the destination folder does not exist and oeleo did not create it (see [Configuration](configuration.md#core-transfer-settings)). | Read the message. The next run tries again. |
| 5 | The run finished, but one or more files could not be read, copied or verified. The other files were copied. | Look in `oeleo.log` for the files and the reasons. The next run tries them again. |

With code 4, `oeleo run` prints one line, for example:

```text
oeleo: cannot reach the destination: could not log in to \\server\raw as oeleo: The user name or password is incorrect. (Windows error 1326)
```

The same message is written to `oeleo.log`. For an SSH server it says which step failed:

| The message contains | Check |
|:---------------------|:------|
| `the name was not found` | The server name in `OELEO_EXTERNAL_HOST`, and the network or VPN. |
| `did not answer` | That the server is on, and the network or VPN. |
| `refused the connection` | That the SSH service runs on the server, and the port number. |
| `did not answer as an SSH server` | The port number. The server can also be overloaded or block this PC. |
| `the server refused the user name or password` (or `the key`) | `OELEO_USERNAME`, and `OELEO_PASSWORD` or the key. The server does not say which of the two is wrong. |
| `closed the connection during login` | The server log. The server may be overloaded, block this PC, or have ended the login after too many attempts. |
| `does not accept password login` | Use a key file (`OELEO_KEY_FILENAME`) instead. |
| `cannot read the key file`, `is protected by a passphrase` or `is not a private key` | The file in `OELEO_KEY_FILENAME`. |
| `Lost connection` | Nothing at first: the login worked, but the connection broke afterwards. |

With code 2 because of missing settings, the message names all of them and the files that were read:

```text
oeleo: missing settings: OELEO_BASE_DIR_FROM, OELEO_BASE_DIR_TO (settings files read: C:\work\oeleo.toml)
```

In `oeleo.toml` the same settings are called `base_dir_from` and `base_dir_to` (see [Configuration](configuration.md)). An empty value counts as missing, except for `OELEO_FILTER_EXTENSION`, where empty means all files.

With code 2 because of a missing SSH login, the message names the settings to fill in and the file that was read, which shows if a stray `.env` was used instead of `secrets.env`:

```text
oeleo: no login for the SSH server: set OELEO_PASSWORD, or OELEO_KEY_FILENAME for a key file (.env or secrets.env read: C:\work\.env)
```

These messages and the one for code 3 are also written to `oeleo.log`.

With code 5, it prints how many files failed:

```text
oeleo: 1 of 12 files could not be copied; see oeleo.log. They are tried again on the next run
```

!!! note "Files that are waiting do not count as failed"
    A file that changed less than `OELEO_MIN_FILE_AGE` seconds ago is left for a later run, and the exit code is still 0.

In a script, codes 3 and 4 are the exceptions `OeleoBusy` and `OeleoConnectionError`. A missing SSH login is `OeleoMissingLogin` (a `ValueError`), raised by `ssh_worker()` itself. The files behind code 5 are the list that `Worker.run()` returns:

```python
from oeleo.errors import OeleoBusy, OeleoConnectionError

try:
    failed_files = worker.run()
except OeleoBusy:
    print("another run is using this database")
except OeleoConnectionError as e:
    print(f"cannot reach the destination: {e}")
```

## Local folder → local folder

```python
import os
from pathlib import Path
import time

import dotenv

from oeleo.checkers import ChecksumChecker
from oeleo.models import SimpleDbHandler
from oeleo.connectors import LocalConnector
from oeleo.workers import Worker
from oeleo.utils import start_logger


def main():
  log = start_logger()
  # assuming you have made a .env file:
  dotenv.load_dotenv()

  db_name = os.environ["OELEO_DB_NAME"]
  base_directory_from = Path(os.environ["OELEO_BASE_DIR_FROM"])
  base_directory_to = Path(os.environ["OELEO_BASE_DIR_TO"])
  filter_extension = os.environ["OELEO_FILTER_EXTENSION"]

  # Making a worker using the Worker class.
  # You can also use the `factory` functions in `oeleo.workers`
  # (e.g. `ssh_worker` and `simple_worker`)
  bookkeeper = SimpleDbHandler(db_name)
  checker = ChecksumChecker()
  local_connector = LocalConnector(directory=base_directory_from)
  external_connector = LocalConnector(directory=base_directory_to)

  worker = Worker(
    checker=checker,
    local_connector=local_connector,
    external_connector=external_connector,
    bookkeeper=bookkeeper,
    extension=filter_extension
  )

  # Running the worker with 5 minutes intervals.
  # You can also use an oeleo scheduler for this.
  worker.connect_to_db()
  while True:
    worker.filter_local()
    worker.run()
    time.sleep(300)


if __name__ == "__main__":
  main()
```

## Using an `oeleo` scheduler

Instead of a `while` loop, you can use an external scheduler (for example `rocketry`, `watchdog`, `schedule`, or Airflow), or oeleo's own `SimpleScheduler`:

```python
import dotenv

from oeleo.schedulers import SimpleScheduler
from oeleo.workers import simple_worker

# assuming you have created an appropriate .env file
dotenv.load_dotenv()
worker = simple_worker()
s = SimpleScheduler(
        worker,
        run_interval_time=4,  # seconds
        max_run_intervals=4,
    )
s.start()
```

## Windows PC → Linux server (SSH)

```python
import logging
import os
from pathlib import Path

import dotenv

from oeleo.connectors import register_password
from oeleo.utils import start_logger
from oeleo.workers import ssh_worker

log = start_logger()

print(" ssh ".center(80, "-"))
log.setLevel(logging.DEBUG)
log.info(f"Starting oeleo!")
dotenv.load_dotenv()

external_dir = "/srv/data"
filter_extension = ".res"

register_password(os.environ["OELEO_PASSWORD"])

worker = ssh_worker(
  db_name="ssh_to_server.db",
  base_directory_from=Path(r"data\raw"),
  base_directory_to=external_dir,
  extension=filter_extension,
)
worker.connect_to_db()
try:
  worker.check(update_db=True)
  worker.filter_local()
  worker.run()
finally:
  worker.close()
```

See [Configuration](configuration.md) for environment variables and [Database](database.md) for bookkeeping details.
