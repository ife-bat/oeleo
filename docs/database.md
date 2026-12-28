# Database

The bookkeeping database contains one table called `filelist`:

| id  | processed_date             | local_name         | external_name                         | checksum                         | code |
|-----|:---------------------------|:-------------------|:--------------------------------------|:---------------------------------|-----:|
| 1   | 2022-07-05 15:55:02.521154 | file_number_1.xyz  | C:\oeleo\check\to\file_number_1.xyz   | c976e564825667d7c11ba200457af263 |    1 |
| 2   | 2022-07-05 15:55:02.536152 | file_number_10.xyz | C:\oeleo\check\to\file_number_10.xyz  | d502512c0d32d7503feb3fd3dd287376 |    1 |
| 3   | 2022-07-05 15:55:02.553157 | file_number_2.xyz  | C:\oeleo\check\to\file_number_2.xyz   | cb89d576f5bd57566c78247892baffa3 |    1 |

`processed_date` is when the file was last updated (the last time `oeleo` found a new checksum for it).

Since v0.8:

- `local_name` is the file's path **relative to the source folder**, with `/` separators (`2024/exp_12/data.csv`). Before, it was only the base name, so files with the same name in different sub-folders shared one row (BUG-02). For files directly in the source folder nothing changes.
- New columns: `hash_algorithm` (empty means MD5, as written by older versions), `size` and `mtime` (used to skip hashing unchanged files).
- Each `SimpleDbHandler` has its own database connection, so several workers with different databases can run in the same Python process.

### Moving or deleting the database

Call `worker.close()` first. It closes the database file, which Windows otherwise refuses to move or delete until the program exits. A scheduler closes its worker when it stops. A custom bookkeeper needs a `close()` method too.

### Upgrading an older database

Nothing to do. When an older database is opened, the new columns are added automatically. A row keyed by base name is taken over by the file whose relative path now identifies it, but only if the row's `external_name` is the destination that file is copied to, so a row is never given to the wrong file. Rows with MD5 checksums are rechecked once with MD5 and rewritten with SHA-256 if the file is unchanged, so switching algorithm never re-copies data.

### Dry runs

A dry run (`oeleo run --dry-run`, or `dry_run=True` in a worker factory) compares the files with the database in the same way as a real run, and prints `Would copy <file> -> <destination>` for each file that is new or changed. It writes nothing to the destination, the database or the transfer log. The database is opened read-only and copied to memory; an older database is upgraded only in that copy, and a database that does not exist is not created (all files then count as new).

## Status codes

| code | meaning                       |
|:-----|:------------------------------|
| 0    | `should-be-copied`            |
| 1    | `should-be-copied-if-changed` |
| 2    | `should-not-be-copied`        |

You can **lock** a file (never copy it) by setting `code` to `2` manually.

## Export

Use `oeleo.utils.dump_db` to inspect the bookkeeping table (CSV or JSON):

```python
from oeleo.utils import dump_db

dump_db("oeleo-file-list.db", output_format="csv", output="filelist.csv")
print(dump_db("oeleo-file-list.db", output_format="json"))
```

Optional `code=` filters by status code. `output_format="human"` logs rows (legacy behaviour).

## Transfer log

The database holds the *current* state of each file. For a history of every copy, enable the transfer log (`OELEO_TRANSFER_LOG`); see [Transfers](transfers.md#transfer-log).
