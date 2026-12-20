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

**Not changed.** The bookkeeper (`DbHandler`) still keeps the current record in
`self.record` between `register()` and `update_record()`. Changing that touches the
public `DbHandler` protocol and the app; do it as a separate step if needed.
