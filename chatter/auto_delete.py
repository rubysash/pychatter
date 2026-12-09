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
    in its own Tk callback queued once Tk is idle (see _schedule_step), so the window keeps
    responding and redrawing during a run. It works
    behind the lock screen too (the vault stays open there); a closed vault or a database
    error ends the run quietly. `on_done(total)` is called once at the end of every run."""

    def __init__(self, root: tk.Misc, store: ChatStore, on_done: Callable[[int], None]) -> None:
        self._root = root
        self._store = store
        self._on_done = on_done
        self._step_job: str | None = None
        self._hourly_job: str | None = None
        self._running = False
        self._pending = False  # run() was called mid-run: start one more run when this one ends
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
        """Start a run. During a run, ask for one more when it ends (however many times), so a
        rule saved mid-run reaches the rows that run had already passed."""
        if self._running:
            self._pending = True
            return
        self._running = True
        self._now = datetime.datetime.now()  # one cutoff for the whole run
        self._total = 0
        self._schedule_step(0)

    def stop(self) -> None:
        """Cancel the run in progress (on_done is not called) and the hourly timer."""
        jobs = (self._step_job, self._hourly_job)
        self._step_job = self._hourly_job = None
        self._running = False
        self._pending = False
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
            self._schedule_step(last)
            return
        self._running = False
        self._on_done(self._total)
        if self._pending:
            self._pending = False
            self.run()

    def _schedule_step(self, after_id: int) -> None:
        """Run the next step once Tk is idle, through a 0 ms timer (the Tcl idiom). A timer that
        re-arms itself at 0 ms is always ready, so Tk's idle handlers, where widgets redraw,
        would never run until the run ended; waiting for idle first lets the window repaint
        between steps. `_step_job` is whichever of the two is pending, for stop()."""
        def queue() -> None:
            self._step_job = self._root.after(0, lambda: self._step(after_id))

        self._step_job = self._root.after_idle(queue)
