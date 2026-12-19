"""Wake the scheduler early when files change in the source folder.

Uses the optional ``watchdog`` package (``pip install oeleo[watch]``). The
scheduler still runs on its fixed interval; a change only brings the next run
forward, after the folder has been quiet for ``settle_time`` seconds so a file
that is being written is not copied after every write.
"""

import logging
import threading
import time
from pathlib import Path
from typing import Iterable, Optional, Union

log = logging.getLogger("oeleo")


class ChangeWatcher:
    """Remember when a matching file in ``directory`` was last created or changed."""

    def __init__(
        self,
        directory: Union[str, Path],
        recursive: bool = False,
        extensions: Union[str, Iterable[str], None] = None,
    ):
        from watchdog.events import FileSystemEventHandler
        from watchdog.observers import Observer

        if isinstance(extensions, str):
            extensions = [extensions]
        self.extensions = tuple(extensions) if extensions else None
        self._lock = threading.Lock()
        self._last_event: Optional[float] = None

        watcher = self

        class _Handler(FileSystemEventHandler):
            def on_any_event(self, event):
                if event.is_directory:
                    return
                path = getattr(event, "dest_path", None) or event.src_path
                if watcher.extensions and not str(path).endswith(watcher.extensions):
                    return
                watcher.mark()

        self._observer = Observer()
        self._observer.schedule(_Handler(), str(directory), recursive=recursive)

    def mark(self):
        with self._lock:
            self._last_event = time.monotonic()

    def start(self):
        self._observer.start()

    def stop(self):
        self._observer.stop()
        self._observer.join(timeout=5)

    def ready(self, settle_time: float) -> bool:
        """True (and reset) if a change happened and nothing changed for ``settle_time`` s."""
        with self._lock:
            if self._last_event is None:
                return False
            if time.monotonic() - self._last_event < settle_time:
                return False
            self._last_event = None
            return True


def make_watcher(
    directory, recursive=False, extensions=None
) -> Optional[ChangeWatcher]:
    """Return a started ChangeWatcher, or None (with a warning) if watchdog is missing."""
    try:
        watcher = ChangeWatcher(directory, recursive=recursive, extensions=extensions)
    except ImportError:
        log.warning("watch=True needs the 'watchdog' package; using the interval only")
        return None
    watcher.start()
    log.debug(f"Watching {directory} for changes (recursive={recursive})")
    return watcher
