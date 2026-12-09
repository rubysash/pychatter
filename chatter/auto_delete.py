"""Auto-delete: removes messages older than their contact's rule, at unlock and every hour."""
import datetime
import sys
import tkinter as tk
from collections.abc import Callable

from chatter.storage import ChatStore

AUTO_DELETE_INTERVAL_MS = 3_600_000  # an hour


def removed_notice(n: int) -> str:
    """The log line for a run that deleted `n` messages."""
    return f"Auto-delete removed {n} old message{'' if n == 1 else 's'}"


class AutoDelete:
    """Runs the store's delete_expired over the whole table one batch at a time, each batch
    in its own root.after(0) call, so the window keeps responding during a run. It works
    behind the lock screen too (the vault stays open there); a closed vault or a database
    error ends the run quietly. `on_done(total)` is called once at the end of every run."""

    def __init__(self, root: tk.Misc, store: ChatStore, on_done: Callable[[int], None]) -> None:
        self._root = root
        self._store = store
        self._on_done = on_done
        self._step_job: str | None = None
        self._hourly_job: str | None = None
        self._running = False
        self._now = datetime.datetime.now()
        self._total = 0

    @property
    def running(self) -> bool:
        return self._running

    def start(self) -> None:
        """Run now, then every AUTO_DELETE_INTERVAL_MS (a running runner is restarted)."""
        self.stop()
        self.run()
        self._hourly_job = self._root.after(AUTO_DELETE_INTERVAL_MS, self._hourly)

    def run(self) -> None:
        """Start a run; nothing if one is in progress."""
        if self._running:
            return
        self._running = True
        self._now = datetime.datetime.now()  # one cutoff for the whole run
        self._total = 0
        self._step_job = self._root.after(0, lambda: self._step(0))

    def stop(self) -> None:
        """Cancel the run in progress (on_done is not called) and the hourly timer."""
        jobs = (self._step_job, self._hourly_job)
        self._step_job = self._hourly_job = None
        self._running = False
        for job in jobs:
            if job is not None:
                self._root.after_cancel(job)

    def _hourly(self) -> None:
        self._hourly_job = self._root.after(AUTO_DELETE_INTERVAL_MS, self._hourly)
        self.run()

    def _step(self, after_id: int) -> None:
        self._step_job = None
        try:
            last, deleted = self._store.delete_expired(self._now, after_id)
        except Exception as e:  # sqlite3.Error, RuntimeError (vault closed), ...: never wedge the runner
            print(f"Auto-delete stopped: {e}", file=sys.stderr)
            last, deleted = None, 0
        self._total += deleted
        if last is not None:
            self._step_job = self._root.after(0, lambda: self._step(last))
            return
        self._running = False
        self._on_done(self._total)
