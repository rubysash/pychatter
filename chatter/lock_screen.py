"""Lock-screen controller: a privacy screen over the main content.

It hides the UI only; it does not encrypt chat history (decision D1).
"""
import tkinter as tk
from collections.abc import Callable
from tkinter import ttk

from chatter import auth
from chatter.config import APP_TITLE, HINT_FONT, LOG_BG
from chatter.storage import ChatStore

ERROR_FG = "#e74c3c"
INCORRECT = "Incorrect password."
CURRENT_WRONG = "Current password is incorrect."
ACTIVITY_SEQUENCES = ("<KeyPress>", "<Motion>", "<ButtonPress>", "<MouseWheel>")


class LockScreen:
    def __init__(self, root: tk.Misc, content: tk.Widget, store: ChatStore, *,
                 on_lock: Callable[[], None] | None = None) -> None:
        self._root = root
        self._content = content
        self._store = store
        self._on_lock = on_lock
        self._locked = False
        self._failures = 0
        self._idle_job: str | None = None
        self._backoff_job: str | None = None
        self._bindings: list[tuple[str, str]] = []
        self._build()
        for seq in ACTIVITY_SEQUENCES:
            funcid = root.bind_all(seq, self._on_activity, add="+")
            self._bindings.append((seq, funcid))

    # ---- public API -------------------------------------------------
    @property
    def is_locked(self) -> bool:
        return self._locked

    def start(self) -> None:
        """Show the create view if no password is stored, else lock."""
        self._enter_locked()

    def lock(self) -> None:
        """Hide the content and show the lock view. Idempotent: on_lock runs
        only on an unlocked -> locked transition, not on repeated calls."""
        self._enter_locked()

    def try_unlock(self, password: str) -> bool:
        stored = self._store.get_setting(auth.PASSWORD_KEY)
        if auth.verify_password(password, stored):
            self._unlock()
            return True
        self._failures += 1
        self._error.configure(text=INCORRECT)
        self._entry.delete(0, "end")
        self._begin_backoff(auth.backoff_seconds(self._failures))
        return False

    def create_password(self, password: str, confirm: str) -> str | None:
        error = auth.validate_new_password(password, confirm)
        if error:
            return error
        self._store.set_setting(auth.PASSWORD_KEY, auth.hash_password(password))
        self._unlock()
        return None

    def change_password(self, current: str, new: str, confirm: str) -> str | None:
        """Change the stored hash; the lock state is not affected."""
        stored = self._store.get_setting(auth.PASSWORD_KEY)
        if not auth.verify_password(current, stored):
            return CURRENT_WRONG
        error = auth.validate_new_password(new, confirm)
        if error:
            return error
        self._store.set_setting(auth.PASSWORD_KEY, auth.hash_password(new))
        return None

    def set_idle_minutes(self, minutes: float) -> None:
        self._store.set_setting(auth.IDLE_KEY, f"{minutes:g}")
        self._restart_idle()

    def stop(self) -> None:
        """Teardown: cancel timers, remove our bind_all handlers, destroy frames."""
        self._cancel_idle()
        self._cancel_backoff(reenable=False)
        for seq, funcid in self._bindings:
            self._unbind_all(seq, funcid)
        self._bindings.clear()
        if self._frame.winfo_exists():
            self._frame.destroy()

    # ---- state transitions -----------------------------------------
    def _enter_locked(self) -> None:
        if self._locked:
            return
        self._locked = True
        self._cancel_idle()
        creating = not self._store.get_setting(auth.PASSWORD_KEY)
        self._error.configure(text="")
        self._create_error.configure(text="")
        self._show_view(creating)
        self._content.grid_remove()
        self._frame.grid(**self._cell())
        self._frame.tkraise()
        (self._create_entries[0] if creating else self._entry).focus_set()
        if self._on_lock:
            self._on_lock()

    def _unlock(self) -> None:
        self._locked = False
        self._failures = 0
        self._cancel_backoff()
        for entry in (self._entry, *self._create_entries):
            entry.delete(0, "end")
        self._frame.grid_remove()
        self._content.grid()
        self._restart_idle()

    # ---- back-off ---------------------------------------------------
    def _begin_backoff(self, seconds: int) -> None:
        self._cancel_backoff()
        self._set_enabled(False)
        self._backoff_job = self._root.after(seconds * 1000, self._end_backoff)

    def _end_backoff(self) -> None:
        self._backoff_job = None
        self._set_enabled(True)
        self._entry.focus_set()

    def _set_enabled(self, enabled: bool) -> None:
        state = "normal" if enabled else "disabled"
        self._entry.configure(state=state)
        self._unlock_btn.configure(state=state)

    def _cancel_backoff(self, reenable: bool = True) -> None:
        if self._backoff_job is not None:
            self._root.after_cancel(self._backoff_job)
            self._backoff_job = None
        if reenable:
            self._set_enabled(True)

    # ---- idle timer -------------------------------------------------
    def _idle_ms(self) -> int:
        raw = self._store.get_setting(auth.IDLE_KEY, str(auth.DEFAULT_IDLE_MINUTES))
        try:
            minutes = float(raw)
        except (TypeError, ValueError):
            minutes = float(auth.DEFAULT_IDLE_MINUTES)
        return int(minutes * 60_000) if minutes > 0 else 0

    def _restart_idle(self) -> None:
        self._cancel_idle()
        ms = self._idle_ms()
        if ms and not self._locked:
            self._idle_job = self._root.after(ms, self._on_idle)

    def _cancel_idle(self) -> None:
        if self._idle_job is not None:
            self._root.after_cancel(self._idle_job)
            self._idle_job = None

    def _on_idle(self) -> None:
        self._idle_job = None
        self.lock()

    def _on_activity(self, _event: tk.Event) -> None:
        if not self._locked:
            self._restart_idle()

    def _unbind_all(self, seq: str, funcid: str) -> None:
        # Misc.unbind_all(seq) would drop other handlers, so remove only ours.
        script = self._root.tk.call("bind", "all", seq)
        kept = [ln for ln in str(script).split("\n") if funcid not in ln]
        self._root.tk.call("bind", "all", seq, "\n".join(kept))
        self._root.deletecommand(funcid)

    # ---- views ------------------------------------------------------
    def _cell(self) -> dict:
        info = self._content.grid_info()
        return {"row": info.get("row", 0), "column": info.get("column", 0),
                "sticky": "nsew"}

    def _build(self) -> None:
        self._frame = ttk.Frame(self._content.master)
        self._frame.grid_rowconfigure(0, weight=1)
        self._frame.grid_rowconfigure(2, weight=1)
        self._frame.grid_columnconfigure(0, weight=1)
        self._lock_view = ttk.Frame(self._frame)
        self._create_view = ttk.Frame(self._frame)
        self._build_lock_view()
        self._build_create_view()
        self._frame.grid_remove()

    def _title(self, parent: ttk.Frame, text: str) -> None:
        ttk.Label(parent, text=APP_TITLE, font=("Helvetica", 16, "bold")).pack(pady=(0, 6))
        ttk.Label(parent, text=text, font=("Helvetica", 11)).pack(pady=(0, 10))

    def _build_lock_view(self) -> None:
        v = self._lock_view
        self._title(v, "Locked")
        self._entry = ttk.Entry(v, show="•", width=28)
        self._entry.pack(pady=4)
        self._entry.bind("<Return>", self._submit_unlock)
        self._unlock_btn = ttk.Button(v, text="Unlock", command=self._submit_unlock)
        self._unlock_btn.pack(pady=6)
        self._error = tk.Label(v, text="", fg=ERROR_FG, bg=LOG_BG, font=HINT_FONT)
        self._error.pack()

    def _build_create_view(self) -> None:
        v = self._create_view
        self._title(v, "Create a lock password (at least 8 characters)")
        ttk.Label(v, text="Hides the window; chat history is not encrypted.",
                  font=HINT_FONT).pack(pady=(0, 8))
        self._create_entries = []
        for _ in range(2):
            e = ttk.Entry(v, show="•", width=28)
            e.pack(pady=4)
            e.bind("<Return>", self._submit_create)
            self._create_entries.append(e)
        ttk.Button(v, text="Set Password", command=self._submit_create).pack(pady=6)
        self._create_error = tk.Label(v, text="", fg=ERROR_FG, bg=LOG_BG, font=HINT_FONT)
        self._create_error.pack()

    def _show_view(self, creating: bool) -> None:
        shown, hidden = ((self._create_view, self._lock_view) if creating
                         else (self._lock_view, self._create_view))
        hidden.grid_remove()
        shown.grid(row=1, column=0)

    def _submit_unlock(self, _event: tk.Event | None = None) -> str:
        self.try_unlock(self._entry.get())
        return "break"

    def _submit_create(self, _event: tk.Event | None = None) -> str:
        first, second = (e.get() for e in self._create_entries)
        error = self.create_password(first, second)
        self._create_error.configure(text=error or "")
        return "break"
