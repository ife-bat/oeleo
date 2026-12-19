# Transfer pipeline (v0.8.0)

Context: the Dec 2026 analysis ("oeleo: code analysis and user stories", chapter 4) listed
the smallest changes that turn non-fit user stories 2–5 into fits. Point 1 (two-way sync)
stays out of scope: oeleo is one-way and additive by design.

## Decisions

| Area | Decision | Alternatives considered |
|---|---|---|
| Speed | Skip hashing when stored `size` + `mtime` match (`quick_check`, default on). `min_file_age` leaves files still being written. Optional `watchdog` trigger with a settle time brings runs forward. | Hash every run (old behaviour); inotify/ReadDirectoryChanges directly (more code, per-OS). |
| BUG-02 | Key = POSIX path relative to source dir. Legacy basename rows adopted only when `external_name` matches. Destination-collision guard per run. | Migrate all rows up front (ambiguous for flat destinations); composite key (bigger schema change). |
| Integrity | SHA-256 default; MD5 rows upgraded by re-hashing with MD5 once, no re-copy. `verify` after each copy (default on). Optional hash-chained JSONL transfer log. | Keep MD5; signed log (needs key management, out of scope). |
| Safe writes | Temp name + rename for local (`os.replace`), SFTP (`posix_rename`, fallback remove+rename), robocopy (temp folder). rsync uses its own temp file + `--partial-dir`. Graph uploads are atomic. | Done-marker files (needs reader cooperation). |
| SharePoint | Microsoft Graph + MSAL: client secret (app-only) or device code with token cache. SharePlum removed. Sub-folders supported. | Office365-REST-Python-Client (another dependency layer). |
| DB | One `SqliteDatabase` + bound model per `SimpleDbHandler`; columns added via `playhouse.migrate`. | Keep global proxy. |
| External tools | `copy_tool=auto`: rsync over SSH (POSIX source, key auth, rsync on both ends), robocopy for local copies on Windows; fall back to built-in. | Always built-in (no delta transfer for growing files). |

Measured (Docker SSH on loopback): 200 MB file + 1 MB appended re-sent in 2.1 s with SFTP,
0.8 s with rsync; rsync sent 1.06 MB. Unchanged re-run over 200 × 5 MB: 0.95 s → 0.08 s with
quick_check.

User docs: `docs/transfers.md`.
