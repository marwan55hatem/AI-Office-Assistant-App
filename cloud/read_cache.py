"""Answers the window's reads from memory and refreshes them in the background.

A request to the server takes a third of a second or more, and the screens read on the window's own
thread, so every click used to freeze the window once per request. With this cache:

* a read that was answered before returns at once, and is asked again in the background; if the answer
  changed, ``on_changed(path)`` tells the window to redraw;
* a read that was never answered still goes to the server directly (``prefetch`` makes these rare);
* a write forgets the answers it affects, so a screen never shows its own change as missing.

Only lists and totals are kept, never single records: an edit form must start from the current row.
Other threads (the sync loop, the reports and AI workers) are never answered from memory. Everything
is in memory only and is forgotten at sign-in, sign-out and when the session ends.
"""
import copy
import logging
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor, wait

logger = logging.getLogger(__name__)

FRESH_SECONDS = 3.0                        # an answer this new is not asked again
WORKERS = 6
MAX_ENTRIES = 300

CACHEABLE = re.compile(
    r"^/(users|stats/today|stats/range|events/recent|sessions|tasks|calendar|notifications|documents|ai/chats"
    r"|meeting-requests|meeting-requests/waiting-count|chat/conversations|chat/unread-count|chat/[^/]+/messages)$")

# First part of a written path -> the answers it makes wrong. Anything not listed forgets everything.
AFFECTED = {
    "tasks": ("/tasks", "/stats", "/notifications"),
    "calendar": ("/calendar",),
    "meeting-requests": ("/meeting-requests", "/calendar", "/notifications"),
    "documents": ("/documents",),
    "ai": ("/ai",),
}
# Written in the background or already shown by the screen itself: ask again soon, but keep answering.
KEEP_ANSWERING = {"chat": ("/chat",), "notifications": ("/notifications",),
                  "sessions": ("/sessions", "/stats", "/events")}


class ReadCache:
    """Memory of the newest answers for the window thread: answers at once and refreshes in the background (see
    the module text).
    """
    def __init__(self, fetch, on_changed=None):
        """``fetch(path, params)`` asks the server; ``on_changed(path)`` is called on a worker thread."""
        self._fetch = fetch
        self._on_changed = on_changed
        self._window_thread = threading.get_ident()
        self._lock = threading.Lock()
        self._entries: dict = {}                    # key -> [answer, asked at (monotonic)]
        self._running: set = set()
        self._generation = 0                        # an answer asked before a write or sign-out is dropped
        self._pool = ThreadPoolExecutor(WORKERS, thread_name_prefix="read-cache")

    def get(self, path: str, params: dict):
        """Answer a read: from memory on the window thread (refreshing it when old), otherwise from the server."""
        if not CACHEABLE.match(path):
            return self._fetch(path, params)
        key = (path, tuple(sorted(params.items())))
        if threading.get_ident() == self._window_thread:
            with self._lock:
                entry = self._entries.get(key)
            if entry is not None:
                if time.monotonic() - entry[1] > FRESH_SECONDS:
                    self._refresh_later(key, path, params)
                return copy.deepcopy(entry[0])      # the screens change the rows they are given
        return copy.deepcopy(self._ask(key, path, params))

    def has(self, path: str, params: dict) -> bool:
        """True when an answer to this read is already kept."""
        with self._lock:
            return (path, tuple(sorted(params.items()))) in self._entries

    def _ask(self, key, path, params):
        """Ask the server and keep the answer, unless a write or sign-out happened meanwhile."""
        with self._lock:
            generation = self._generation
        answer = self._fetch(path, params)
        self._store(key, answer, generation)
        return answer

    def _store(self, key, answer, generation) -> bool:
        """Keep the answer; True when it replaces a different one."""
        with self._lock:
            if generation != self._generation:
                return False
            old = self._entries.pop(key, None)
            self._entries[key] = [answer, time.monotonic()]
            while len(self._entries) > MAX_ENTRIES:
                self._entries.pop(next(iter(self._entries)))
            return old is not None and old[0] != answer

    def _refresh_later(self, key, path, params) -> None:
        """Ask again on a worker thread; tell the window if the answer changed. Only one refresh per read at a
        time.
        """
        with self._lock:
            if key in self._running:
                return
            self._running.add(key)
            generation = self._generation

        def work():
            """The background refresh: a failure keeps the old answer, a changed answer calls on_changed."""
            try:
                changed = self._store(key, self._fetch(path, params), generation)
            except Exception as error:              # offline, signed out or refused: keep the old answer
                logger.debug("background read of %s failed: %s", path, type(error).__name__)
                return
            finally:
                with self._lock:
                    self._running.discard(key)
            if changed and self._on_changed is not None:
                self._on_changed(path)

        if not self.run(work):
            with self._lock:
                self._running.discard(key)

    def run(self, work) -> bool:
        """Run ``work()`` on a background thread; False when the app is closing."""
        try:
            self._pool.submit(work)
        except RuntimeError:
            return False
        return True

    def prefetch(self, reads, timeout: float) -> None:
        """Run the reads side by side and wait, at most ``timeout`` seconds, for their answers."""
        try:
            wait([self._pool.submit(read) for read in reads], timeout=timeout)
        except RuntimeError:
            pass

    def written(self, path: str) -> None:
        """Something was written to ``path``: forget (or mark as old) what it changed."""
        area = path.strip("/").split("/")[0]
        with self._lock:
            if area in KEEP_ANSWERING:
                for key, entry in self._entries.items():
                    if key[0].startswith(KEEP_ANSWERING[area]):
                        entry[1] = float("-inf")
                return
            self._generation += 1
            affected = AFFECTED.get(area, ("/",))
            for key in [k for k in self._entries if k[0].startswith(affected)]:
                del self._entries[key]

    def clear(self) -> None:
        """Forget every answer (sign-in, sign-out, session end)."""
        with self._lock:
            self._generation += 1
            self._entries.clear()

    def close(self) -> None:
        """Forget everything and stop the worker threads."""
        self.clear()
        self._pool.shutdown(wait=False, cancel_futures=True)
