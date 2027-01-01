# History

Changes in each release of `oeleo` on [PyPI](https://pypi.org/project/oeleo/).
The status page (`oeleo-app`) and the Windows installer are not on PyPI.

## [Unreleased]

## [0.10.0] - 2027-01-01

The first release on PyPI since 0.7.0. Versions 0.8.0 and 0.9.0 were only used
in the repository and in the Windows installer, so their changes are listed here.

**Upgrade if you use dry runs.** In 0.7.0, `dry_run=True` can really copy files.
From this release a dry run copies nothing and lists what would be copied.

### Before you upgrade from 0.7.0

- **Python 3.11 or newer is required.** 0.7.0 accepted 3.8 to 3.12.
- **SSH and SharePoint are now extras.** Install `oeleo[ssh]` or
  `oeleo[sharepoint]`. A plain `pip install oeleo` only copies to local folders
  and network drives. Coloured output is in `oeleo[rich]`.
- **SharePoint login has changed.** User name and password no longer work. Set
  `OELEO_SHAREPOINT_TENANT_ID` and `OELEO_SHAREPOINT_CLIENT_ID`, and
  `OELEO_SHAREPOINT_CLIENT_SECRET` for unattended use.
- **Empty settings count as missing.** An empty `OELEO_BASE_DIR_FROM` used to mean
  the current folder. An empty `OELEO_FILTER_EXTENSION` still means all files in
  local copies.
- **Files with the same destination are not overwritten.** If two source files end
  up with the same destination, the second is skipped and reported.
- **SSH reconnects only when needed.** 0.7.0 reconnected before every changed file.
  Now oeleo reconnects after a failed copy. Set `OELEO_RECONNECT=true` for the old
  behaviour.

The database from 0.7.0 is upgraded the first time it is opened, and unchanged
files are not copied again. The exception is files with the same name in different
subfolders: they shared one row in 0.7.0, so they may be copied once more. Keep a
copy of the database if you may want to go back.

Scripts that use the classes directly:

- A missing setting raises `OeleoSettingsError` (a `ValueError`), not `KeyError`.
- Quitting from the tray icon raises `OeleoShutdown` instead of calling `sys.exit`.
- `Worker` needs `local_connector` and `external_connector`.
- `Worker.external_name`, `Worker.status`, `chunkify`, `MockDbHandler` and
  `oeleo.main` are removed. Use `worker.make_external_name(f)` and `worker.state`.
- `register()` in a bookkeeper returns the record. The `record` and `code`
  properties are removed.
- `calculate_checksum()` in a custom connector must accept `algorithm=`, and a
  custom bookkeeper needs a `close()` method.

### Added

- Support for Python 3.13. On 3.13, `pip install oeleo` used to install 0.5.0 from
  2023, because later versions did not allow it.
- An `oeleo` command: `run`, `dump-db`, `config` and `version`.
- Exit codes for `oeleo run`: 2 for a missing or invalid setting, 3 when another
  run uses the same database, 4 when the destination cannot be reached, and 5 when
  some files could not be copied.
- An `oeleo.toml` settings file, beside environment variables and `.env`.
- Every copy is checked against the source file afterwards (`OELEO_VERIFY`).
- An optional transfer log that shows if it has been changed (`OELEO_TRANSFER_LOG`).
- `OELEO_MIN_FILE_AGE` leaves files alone while they are still being written.
- `SimpleScheduler(watch=True)` starts a run when files change (`oeleo[watch]`).
- rsync and robocopy are used when they are available (`OELEO_COPY_TOOL`).
- Login to password-protected Windows shares (`OELEO_SHARE_USERNAME`,
  `OELEO_SHARE_PASSWORD`).
- Filters on the path below the source folder, such as `path_contains`.
- Export of the database to CSV or JSON.

### Changed

- Checksums use SHA-256 instead of MD5 (`OELEO_HASH_ALGORITHM`).
- Files with the same size and time as last run are not read again
  (`OELEO_QUICK_CHECK`).
- Files are copied under a temporary name and then renamed, so a stopped copy does
  not leave half a file under the real name.
- A missing destination folder is created if its parent exists and the database
  shows no earlier copies there.
- Only one run at a time can use a database.
- The SharePoint connection uses Microsoft Graph, and can copy subfolders.

### Fixed

- A dry run could really copy files.
- Files with the same name in different subfolders shared one row in the database.
- A missing setting gave a `KeyError` for the first one only. The message now names
  all missing and invalid settings at once.
- `OELEO_PASSWORD` was required also for SSH login with a key file.
- SSH paths with spaces or special characters.
- Names with letters such as å and ø were read wrongly from an SSH server on Windows,
  so `Worker.check()` reported those files as missing on the server.
- Errors while listing or checking files over SSH were not reported as errors.
- A failed SSH connection now says why, for example a wrong password or a server
  that does not answer.
- Copies to an SSH server that runs Windows (`is_posix=False`) always failed.
  `Worker.check()` does not work with such a server yet.
- **Quit** in the tray menu did not stop a run in progress.
- With a tray icon, an error message longer than 256 characters stopped the
  program, for example when a long destination path could not be reached.
- The tray menu showed an old status and old run times until it was clicked.
- The notification "oeleo started" from the tray icon could be lost.
- `Worker.close()` and `dump_db()` left the database open, so Windows could not move
  or delete it.
