# Worker: per-file state is passed explicitly

**Context.** Until v0.9.0, `Worker.make_external_name(f)` stored the destination
in `self.external_name`, and later steps (claim, verify, transfer log, db update)
read it back. Progress went through `self.status = (key, value)` and
`del self.status`. Following one file meant tracking hidden state, and the
(disabled) thread-pool path would have raced on it.

**Decision (Dec 2026, code-quality PR).**
- `make_external_name(f)` returns the destination; each helper takes `dest` as an argument.
- `_process_file(f)` returns `True`/`False` (ok / failed); `run()` returns the failed files.
- `_process_file` is split into `_checksum`, `_copy` (move + retry + verify) and the db update;
  `check()` into `_external_files_for_check`, `_check_file`, `_record_check`, `_report_check_summary`.
- `worker.state` (a string) and `_set_state()` replace the `status` dict; only `state`
  was ever used outside the worker (forwarded to the reporter).
- Removed the unused thread-pool path (`use_threads = False`) and `chunkify`.

**Bookkeeper (follow-up, Dec 2026).** `DbHandler` used to keep the current record in
`self.record` between `register()` and `update_record()`. Now:
- `register(f, ...)` returns the record; `is_changed`, `update_record` and `update_stat`
  take it as their first argument.
- The worker reads `record.code` directly. The `record` and `code` properties are gone;
  `SimpleDbHandler.set_code(record, code)` replaces the `code` setter.
- `Worker.close()` closes the bookkeeper, so `DbHandler` also has `close()`.
- `MockDbHandler` is removed: dry runs use `DryRunDbHandler`, a copy in memory of the
  real database.

This changes the public `DbHandler` protocol: a custom handler must return a record from
`register()` and accept it in the other methods. The app does not use these methods.
