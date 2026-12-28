# oeleo

A tool for copying files from an instrument PC to a data server.

`oeleo` ("one-eyed") keeps track of what it has copied on the **local** side
only, in a small SQLite bookkeeping database. It copies a file again only when
its checksum changes. The destination is not used as the source of truth.

## What it does

- Copies new and changed files from a local folder to another folder or a
  mapped network drive, an SSH server (optionally with rsync), or SharePoint
  (Microsoft Graph).
- Filters files by extension, name, path and date.
- Checks each copy against the source checksum, writes through a temporary
  file so a destination file is never left half-written, and can keep a
  tamper-evident transfer log (see [Transfers](transfers.md)).
- Runs once (`oeleo run`), on a schedule, or when files change.
- Lists what it would copy, without copying, in a [dry run](usage.md#dry-run-see-what-would-be-copied).

## Three ways to use it

| You want to... | Use | Read |
|---|---|---|
| Set up an instrument PC, with or without internet | The offline Windows installer (`oeleo-setup-<version>.exe`) and its status page | [Install](install.md#instrument-pcs-offline-windows-installer) |
| Run transfers from a terminal or a task scheduler | The `oeleo` command and an `oeleo.toml` file | [Install](install.md#command-line), [Configuration](configuration.md) |
| Build transfers into your own Python scripts | The `oeleo` package (`pip install oeleo`) | [Usage](usage.md), [API reference](api.md) |

The core package needs only `peewee` and `python-dotenv`. SSH, SharePoint,
file watching, coloured output and the tray icon are extras.

## Settings

Settings come from environment variables, a `.env` file, or an `oeleo.toml`
file, in that order of precedence. See [Configuration](configuration.md).

## Limitations

- One-way only: files go from the instrument PC to the destination, never back.
- The bookkeeping database is the only record of what was copied. If you delete
  it, oeleo starts again with an empty one. `Worker.check(update_db=True)`
  compares the source and destination folders and can fill it in again (see
  [Database](database.md) and the [API reference](api.md)).
- SSH should use key pairs. That can need ACL setup on the server so that the
  oeleo user only reaches the data folder. Password-based SSH works where key
  setup is impractical.

## Hints

Silence noisy paramiko / Fabric / Invoke logs in your own scripts:

```python
import logging

for name in ("paramiko", "fabric", "invoke"):
    logging.getLogger(name).setLevel(logging.WARNING)
```

## Licence

MIT. Source code: [github.com/ife-bat/oeleo](https://github.com/ife-bat/oeleo).
