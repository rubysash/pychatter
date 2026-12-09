"""Lock-screen controller: hides the main content until the lock password
unlocks the vault that encrypts the chat history."""
import math
import tkinter as tk
from collections.abc import Callable
from tkinter import simpledialog, ttk

from chatter import auth, crypto, upgrade
from chatter.config import APP_TITLE, HINT_FONT
from chatter.storage import V1_NOTE_SETTING, ChatStore, ResetScrubError
from chatter.vault import DB_KEY_SETTING, Vault

ERROR_FG = "#e74c3c"
INCORRECT = "Incorrect password."
CURRENT_WRONG = "Current password is incorrect."
ACTIVITY_SEQUENCES = ("<KeyPress>", "<Motion>", "<ButtonPress>", "<MouseWheel>")
ENTER_SEQUENCES = ("<Return>", "<KP_Enter>")
MAX_IDLE_MINUTES = 1440
RULES_HINT = ("At least 12 characters with upper and lower case, a number and a symbol "
              "(plain keyboard characters only).")
ENCRYPTION_HINT = ("Your chat history is encrypted with this password. "
                   "If you forget it, the history can't be recovered.")
RESET_WARNING = ("Resetting permanently deletes all contacts, chat history, nicknames and connection "
                 "passwords. They cannot be recovered.\n\nType RESET to continue.")
SCRUB_FAILED = "History deleted, but old encrypted data may remain in the file's free space"
SECURING = "Securing your history…"
UPGRADE_FAILED = "Couldn't secure your history: {error}. Free some disk space and unlock again."


def parse_idle_ms(raw: object) -> int:
    """Idle delay in ms; 0 = off. Corrupt or out-of-range values (not a finite
    number in 0..1440 minutes, or rounding to 0 ms unless exactly 0) fall back
    to the default."""
    default = int(auth.DEFAULT_IDLE_MINUTES * 60_000)
    try:
        minutes = float(raw)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return default
    if not math.isfinite(minutes) or not 0 <= minutes <= MAX_IDLE_MINUTES:
        return default
    if minutes == 0:
        return 0
    ms = int(minutes * 60_000)
    return ms if ms >= 1 else default


class LockScreen:
    def __init__(self, root: tk.Misc, content: tk.Widget, store: ChatStore, *,
                 on_lock: Callable[[], None] | None = None,
                 on_unlock: Callable[[], None] | None = None,
                 on_reset: Callable[[], None] | None = None,
                 ask_reset: Callable[[], bool] | None = None,
                 before_reset: Callable[[], None] | None = None) -> None:
        self._root = root
        self._content = content
        self._store = store
        self._on_lock = on_lock
        self._on_unlock = on_unlock
        self._on_reset = on_reset
        self._before_reset = before_reset
        self._ask_reset = ask_reset or self._ask_reset_dialog
        self._locked, self._failures, self._prior_focus = False, 0, ""
        self._notice: str | None = None  # from opening the store, for the log (take_notice)
        self._idle_job: str | None = None
        self._backoff_job: str | None = None
        self._bindings: list[tuple[str, str]] = []
        self._cell_opts = self._read_cell() or {"row": 0, "column": 0}
        self._keys_tag = f"LockScreenKeys{id(self)}"
        self._build()
        self._load_idle()
        for seq in ACTIVITY_SEQUENCES:
            funcid = root.bind_all(seq, self._on_activity, add="+")
            self._bindings.append((seq, funcid))

    # ---- public API -------------------------------------------------
    @property
    def is_locked(self) -> bool:
        return self._locked

    @property
    def idle_minutes(self) -> float:
        """The idle delay in effect, in minutes (0 = off)."""
        return self._idle_delay / 60_000

    def start(self) -> None:
        """Show the create view if no password is stored, else lock."""
        self._enter_locked()
        self._load_idle()

    def lock(self) -> None:
        """Hide the content and show the lock view. Idempotent: on_lock runs
        only on an unlocked -> locked transition, not on repeated calls."""
        self._enter_locked()

    def try_unlock(self, password: str) -> bool:
        vault = Vault.unlock(password, self._store.get_setting(DB_KEY_SETTING))
        if vault is not None:
            # The first unlock opens the store; a failed conversion keeps it locked, with no
            # back-off (the password was right).
            if self._store.vault is None and not self._open_store(vault, self._error):
                self._entry.delete(0, "end")
                return False
            self._unlock()
            if self._on_unlock:
                self._on_unlock()
            return True
        self._failures += 1
        self._error.configure(text=INCORRECT)
        self._entry.delete(0, "end")
        self._begin_backoff(auth.backoff_seconds(self._failures))
        return False

    def take_notice(self) -> str | None:
        """The notice from opening the store (a conversion's) for the log, once."""
        notice, self._notice = self._notice, None
        return notice

    def create_password(self, password: str, confirm: str) -> str | None:
        error = crypto.validate_password(password, confirm)
        if error:
            return error
        vault, setting = Vault.create(password)
        self._store.set_setting(DB_KEY_SETTING, setting)
        if not self._open_store(vault, self._create_error):
            # The password is set now, so the lock view asks for it, as after a restart.
            failure = str(self._create_error.cget("text"))
            self._clear_entries()
            self._create_error.configure(text="")
            self._show_view(False)
            self._error.configure(text=failure)
            self._entry.focus_set()
            return failure
        self._delete_v1_note()
        self._unlock()
        if self._on_unlock:
            self._on_unlock()
        return None

    def change_password(self, current: str, new: str, confirm: str) -> str | None:
        """Re-wrap the data key under the new password; history stays readable
        and the lock state is not affected."""
        vault = Vault.unlock(current, self._store.get_setting(DB_KEY_SETTING))
        if vault is None:
            return CURRENT_WRONG
        error = crypto.validate_password(new, confirm)
        if error:
            return error
        self._store.set_setting(DB_KEY_SETTING, vault.wrap(new))
        return None

    def reset(self) -> bool:
        """Forgotten password: after confirmation, wipe the encrypted data and
        show the create view. The screen stays locked. before_reset runs after the
        confirmation and before the wipe (e.g. to stop work that writes the data);
        on_reset after it."""
        if not self._ask_reset():
            return False
        if self._before_reset:
            self._before_reset()
        scrub_error = ""
        try:
            self._store.reset_encrypted_data()
        except ResetScrubError as e:  # the data is gone; only the file scrub failed
            scrub_error = f"{SCRUB_FAILED} ({e})"
        except Exception as e:  # nothing was deleted: stay on the lock view
            self._error.configure(text=f"Reset failed: {e}")
            return False
        try:
            if self._on_reset:
                # Let the app drop every decrypted view/state before the screen can unlock again.
                self._on_reset()
        finally:
            self._clear_entries()
            self._error.configure(text="")
            self._create_error.configure(text=scrub_error)
            self._show_view(True)
            self._create_entries[0].focus_set()
        return True

    def _open_store(self, vault: Vault, line: ttk.Label) -> bool:
        """Open the store with `vault`, converting a 2.5 database first (chatter.upgrade);
        `line` is the message line of the view on screen. False, with the reason on that
        line, when the conversion fails (nothing changed then)."""
        try:
            converting = upgrade.needs_upgrade(self._store.db_path)
        except Exception:
            converting = True  # open() fails too and says why
        if converting:
            line.configure(text=SECURING)
            self._root.update_idletasks()  # paint it: the conversion holds the Tk thread
        try:
            self._notice = self._store.open(vault)
        except upgrade.UpgradeError as e:
            line.configure(text=UPGRADE_FAILED.format(error=e))
            return False
        line.configure(text="")
        return True

    def _ask_reset_dialog(self) -> bool:
        return simpledialog.askstring("Reset PyChatter", RESET_WARNING, parent=self._root) == "RESET"

    def _delete_v1_note(self) -> None:
        self._store.delete_setting(V1_NOTE_SETTING)

    def set_idle_minutes(self, minutes: float) -> None:
        text = f"{minutes:g}"
        self._store.set_setting(auth.IDLE_KEY, text)
        self._idle_delay = parse_idle_ms(text)
        self._restart_idle()

    def stop(self) -> None:
        """Teardown: cancel timers, remove our bind_all handlers, destroy frames."""
        self._cancel_idle()
        self._cancel_backoff(reenable=False)
        for seq, funcid in self._bindings:
            self._unbind_all(seq, funcid)
        self._bindings.clear()
        for seq in ENTER_SEQUENCES:
            self._root.bind_class(self._keys_tag, seq, "")
        if self._frame.winfo_exists():
            self._frame.destroy()

    # ---- state transitions -----------------------------------------
    def _enter_locked(self) -> None:
        if self._locked:
            return
        # Fail closed: hide the content before anything that can raise.
        self._remember_cell()
        self._content.grid_remove()
        self._locked = True
        self._prior_focus = str(self._root.tk.call("focus", "-lastfor", self._root))
        self._cancel_idle()
        self._clear_entries()
        try:
            creating = not self._store.get_setting(DB_KEY_SETTING)
        except Exception:
            creating = False
        for label in (self._error, self._create_error):
            label.configure(text="")
        self._show_view(creating)
        self._frame.grid(sticky="nsew", **self._cell_opts)
        self._frame.tkraise()
        (self._create_entries[0] if creating else self._entry).focus_set()
        if self._on_lock:
            self._on_lock()

    def _unlock(self) -> None:
        self._locked, self._failures = False, 0
        self._cancel_backoff()
        self._clear_entries()
        self._frame.grid_remove()
        self._content.grid()
        self._restore_focus()
        self._restart_idle()

    def _clear_entries(self) -> None:
        for entry in (self._entry, *self._create_entries):
            entry.delete(0, "end")

    def _restore_focus(self) -> None:
        """Put focus back in the content, never on a (now hidden) lock widget."""
        self._root.update_idletasks()  # map the content first; Tk ignores focus on unmapped widgets
        path, content = self._prior_focus, str(self._content)
        inside = path == content or path.startswith(content + ".")
        ok = inside and self._root.tk.call("winfo", "exists", path)
        (self._root.nametowidget(path) if ok else self._content).focus_set()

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
    def _load_idle(self) -> None:
        """Read the setting once; the activity path must not touch the DB."""
        try:
            raw = self._store.get_setting(auth.IDLE_KEY, str(auth.DEFAULT_IDLE_MINUTES))
        except Exception:
            raw = None  # storage error: fall back to the default delay
        self._idle_delay = parse_idle_ms(raw)

    def _restart_idle(self) -> None:
        self._cancel_idle()
        ms = self._idle_delay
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
    def _read_cell(self) -> dict:
        info = self._content.grid_info()
        keys = ("row", "column", "rowspan", "columnspan")
        return {k: int(info[k]) for k in keys if k in info}

    def _remember_cell(self) -> None:
        cell = self._read_cell()  # empty once content has been grid_remove()d
        if cell:
            self._cell_opts = cell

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
        self._tag_widgets(self._frame)
        for seq in ENTER_SEQUENCES:
            self._root.bind_class(self._keys_tag, seq, self._on_enter_key)

    def _tag_widgets(self, widget: tk.Misc) -> None:
        """Every widget in the lock frame handles Return/KP_Enter itself, so
        nothing propagates to window-level handlers that act on hidden content."""
        tags = list(widget.bindtags())
        tags.insert(1, self._keys_tag)
        widget.bindtags(tuple(tags))
        for child in widget.winfo_children():
            self._tag_widgets(child)

    def _on_enter_key(self, _event: tk.Event | None = None) -> str:
        if not self._locked:
            return "break"
        if self._create_view.winfo_manager():
            return self._submit_create()
        return self._submit_unlock()

    def _title(self, parent: ttk.Frame, text: str) -> None:
        ttk.Label(parent, text=APP_TITLE, font=("Helvetica", 16, "bold")).pack(pady=(0, 6))
        ttk.Label(parent, text=text, font=("Helvetica", 11)).pack(pady=(0, 10))

    def _build_lock_view(self) -> None:
        v = self._lock_view
        self._title(v, "Locked")
        self._entry = ttk.Entry(v, show="•", width=28)
        self._entry.pack(pady=4)
        self._unlock_btn = ttk.Button(v, text="Unlock", command=self._submit_unlock)
        self._unlock_btn.pack(pady=6)
        self._error = ttk.Label(v, text="", foreground=ERROR_FG, font=HINT_FONT)
        self._error.pack()
        self._forgot_btn = ttk.Button(v, text="Forgot password?", bootstyle="link", command=self.reset)
        self._forgot_btn.pack(pady=(8, 0))

    def _build_create_view(self) -> None:
        v = self._create_view
        self._title(v, "Create a lock password")
        ttk.Label(v, text=RULES_HINT, font=HINT_FONT, wraplength=420,
                  justify="center").pack(pady=(0, 4))
        ttk.Label(v, text=ENCRYPTION_HINT, font=HINT_FONT, wraplength=420,
                  justify="center").pack(pady=(0, 8))
        self._v1_label = ttk.Label(v, text="", font=HINT_FONT, wraplength=420, justify="center")
        self._create_entries = []
        for _ in range(2):
            e = ttk.Entry(v, show="•", width=28)
            e.pack(pady=4)
            self._create_entries.append(e)
        ttk.Button(v, text="Set Password", command=self._submit_create).pack(pady=6)
        self._create_error = ttk.Label(v, text="", foreground=ERROR_FG, font=HINT_FONT, wraplength=420,
                                       justify="center")
        self._create_error.pack()

    def _show_view(self, creating: bool) -> None:
        shown, hidden = ((self._create_view, self._lock_view) if creating
                         else (self._lock_view, self._create_view))
        hidden.grid_remove()
        if creating:
            self._refresh_v1_note()
        shown.grid(row=1, column=0)

    def _refresh_v1_note(self) -> None:
        try:
            name = self._store.get_setting(V1_NOTE_SETTING)
        except Exception:
            name = None
        if name:
            self._v1_label.configure(
                text=f"PyChatter 2.0 starts with a new, encrypted history. Your old, unencrypted "
                     f"history was moved to {name}; delete that file if you don't need it.")
            self._v1_label.pack(pady=(0, 8), before=self._create_entries[0])
        else:
            self._v1_label.pack_forget()

    def _submit_unlock(self, _event: tk.Event | None = None) -> str:
        if not self._locked or self._backoff_job is not None:
            return "break"
        self.try_unlock(self._entry.get())
        return "break"

    def _submit_create(self, _event: tk.Event | None = None) -> str:
        first, second = (e.get() for e in self._create_entries)
        error = self.create_password(first, second)
        self._create_error.configure(text=error or "")
        return "break"
