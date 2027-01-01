# Transfers

How oeleo decides what to copy, how it copies, and how it proves a copy is good. All settings below can be given as keyword arguments to the worker factories or as environment variables (see [Configuration](configuration.md)).

## Deciding what to copy

For each file in the source folder that passes the filters:

1. **Still being written?** With `min_file_age=N` (`OELEO_MIN_FILE_AGE`), a file modified less than `N` seconds ago is left for the next run.
2. **Quick check.** If the file's size and modification time equal what was stored after its last successful copy, oeleo skips it without reading it (`quick_check`, on by default). Re-running over 200 unchanged 5 MB files took 0.95 s with hashing and 0.08 s with the quick check in our test; the gain grows with data volume and slow disks or shares. Turn it off if your instrument rewrites files without changing their time stamp.
3. **Checksum.** Otherwise the file is hashed (SHA-256 by default) and compared with the database. Only new or changed files are copied.

Files are identified by their path relative to the source folder, so `exp_1/data.csv` and `exp_2/data.csv` are tracked separately. If two source files would be written to the same destination file (for example `include_subdirs=True` with `external_subdirs=False`), the second one is skipped and an error is reported instead of overwriting the first. It counts as a failed file, so `oeleo run` ends with [exit code 5](usage.md#exit-codes) until you change the names or settings.

### Path filters

Besides the base-name filters (`startswith`, `contains`, `not_contains`, `excluded`, `callable`) and the date filters (`not_before`, `not_after`), these filters look at the relative path:

```python
worker.filter_local(additional_filters=[
    ("path_startswith", "2024/"),          # only the 2024 folder
    ("path_glob", "*/exp_*/data.csv"),     # glob on the relative path
    ("path_not_contains", "calibration/"), # leave a folder out
])
```

## Copying

oeleo never exposes a half-written file at the destination:

| Destination | How a file is written |
|:--|:--|
| Local or mounted folder | Copied to `.<name>.oeleo-part` next to the target, then renamed over it. |
| Local, robocopy | Copied into `.oeleo-tmp/` next to the target, then renamed over it. |
| SSH, SFTP | Uploaded to `.<name>.oeleo-part`, then renamed with the SFTP `posix-rename` extension. |
| SSH, rsync | rsync's own temporary file; interrupted transfers wait in `.oeleo-partial/` and resume. |
| SharePoint | Graph creates or replaces the file only when the whole upload has arrived. |

oeleo's own listings ignore these temporary names.

### Using tools that are already installed

`copy_tool` (`OELEO_COPY_TOOL`) chooses the program that moves the bytes:

- `auto` (default): rsync for SSH destinations when the source is Linux or macOS, `rsync` and `ssh` are installed locally, the server has rsync, you log in with a key, and the server's host key is already in `~/.ssh/known_hosts` (rsync never accepts an unknown host key; add it once with `ssh-keyscan -p <port> <host> >> ~/.ssh/known_hosts` after checking the fingerprint). robocopy for local or mounted destinations on Windows. Otherwise the built-in Python copy.
- `builtin`: always the built-in copy (SFTP for SSH, Python's `shutil` locally).
- `rsync` or `robocopy`: prefer that program; if it is missing, oeleo logs a warning and uses the built-in copy. Use `copy_tool="rsync"` to use rsync from Windows (cwRsync, Cygwin or MSYS2; see `OELEO_RSYNC_DRIVE_PREFIX`).

What each tool buys you:

- **rsync** sends only the parts of a file the server does not have yet. For cycler files that keep growing, this is the main speed-up. In our test (200 MB file with 1 MB appended, over a local Docker SSH server), re-sending took 2.1 s over SFTP and 0.8 s with rsync, and rsync sent 1.06 MB instead of the whole 201 MB. On a slow or remote link the difference in time is close to the difference in bytes.
- **robocopy** is Windows' own copier, with retries suited to network shares. For a single file on a fast disk it is about as fast as the built-in copy.

The program in use is logged at the start of a run (`SSHConnector copy tool: rsync`) and recorded in the transfer log.

## Proving a copy is good

### Verification

With `verify=True` (default), after each copy oeleo checksums the file on the destination (local hash, `sha256sum` on an SSH server (`certutil` if it runs Windows), a download for SharePoint) and only records the file as done if it matches. A failed verification is reported, `oeleo run` ends with [exit code 5](usage.md#exit-codes), and the file is tried again on the next run. For SharePoint this means each file is downloaded once after upload; set `verify=False` if that is too costly.

### Hash algorithm

`hash_algorithm` (`OELEO_HASH_ALGORITHM`) is `sha256` by default; `sha1`, `sha512` and `md5` are also accepted. The SSH server needs the matching `<algorithm>sum` command (part of GNU coreutils). Rows written by older versions with MD5 are upgraded without re-copying (see [Database](database.md#upgrading-an-older-database)).

### Transfer log

With `transfer_log="transfers.jsonl"` (`OELEO_TRANSFER_LOG`), oeleo appends one JSON line per completed copy: time (UTC), host, user, source, relative key, destination, algorithm, checksum, size, whether it was verified, and the copy tool. Each line also stores the SHA-256 of the previous line (`prev_hash`), so editing, removing or reordering lines is detected:

```python
from oeleo.transferlog import verify_transfer_log

ok, problems = verify_transfer_log("transfers.jsonl")
```

This makes changes detectable, not impossible: anyone who can write the file can rewrite the whole chain. Keep a copy where the instrument PC cannot change it (oeleo can transfer the log itself), and note that the log has no electronic signatures, so on its own it does not meet 21 CFR Part 11 or GLP requirements.

## Running early when files change

`SimpleScheduler(..., watch=True, settle_time=10)` (app: `OA_WATCH`, `OA_WATCH_SETTLE_SECONDS`) watches the source folder with the optional `watchdog` package (`pip install oeleo[watch]`). A matching change brings the next run forward once the folder has been quiet for `settle_time` seconds. The regular interval still runs as a safety net. Without `watchdog`, oeleo logs a warning and uses the interval only.
