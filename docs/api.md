# API reference

This page is generated from the docstrings in the `oeleo` package. Use it
when you write your own transfer scripts (see [Usage](usage.md) for worked
examples).

The usual entry points are the factory functions below. They read their
settings from environment variables (see [Configuration](configuration.md))
and return a ready [`Worker`][oeleo.workers.Worker]:

```python
from oeleo.workers import simple_worker

worker = simple_worker()   # settings from .env / environment
worker.connect_to_db()
worker.filter_local()
worker.run()
```

Some classes need an extra (`oeleo[ssh]`, `oeleo[sharepoint]`, `oeleo[watch]`,
`oeleo[tray]`); see [Install](install.md).

## Workers

::: oeleo.workers.simple_worker

::: oeleo.workers.ssh_worker

::: oeleo.workers.sharepoint_worker

::: oeleo.workers.Worker

## Connectors

::: oeleo.connectors.LocalConnector

::: oeleo.connectors.SSHConnector

::: oeleo.sharepoint.SharePointConnector

## Checkers

::: oeleo.checkers.ChecksumChecker

## Bookkeeping database

::: oeleo.models.SimpleDbHandler

::: oeleo.models.FileList

## Schedulers and watchers

::: oeleo.schedulers.SimpleScheduler

::: oeleo.watchers.make_watcher

## Errors

::: oeleo.errors.OeleoBusy

::: oeleo.errors.OeleoConnectionError

## Configuration

::: oeleo.config
    options:
      members:
        - apply_config
        - find_config
        - read_config
        - write_config
        - current_settings
        - user_config_path

## Filters

::: oeleo.filters
    options:
      members:
        - base_filter
        - additional_filtering

## Transfer log

::: oeleo.transferlog.TransferLog

::: oeleo.transferlog.verify_transfer_log

## Errors

::: oeleo.errors
