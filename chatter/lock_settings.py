"""The Lock Settings dialog: change the lock password and the idle timeout."""
import tkinter as tk
from tkinter import ttk

from chatter.config import HINT_FONT
from chatter.lock_screen import ERROR_FG, RULES_HINT, LockScreen

MAX_IDLE_SETTING = 120
IDLE_ERROR = f"Idle minutes must be a whole number from 0 to {MAX_IDLE_SETTING}."


class LockSettingsDialog(tk.Toplevel):
    """Current / new / confirm password and an idle-minutes Spinbox (0 = off).

    Leave the password fields empty to change only the idle time. Save checks
    everything first and saves nothing on an error, which is shown in the
    dialog; on success the dialog closes."""

    def __init__(self, master: tk.Misc, lock: LockScreen) -> None:
        super().__init__(master)
        self._lock = lock
        self.title("Lock Settings")
        self.resizable(False, False)
        self.transient(master)
        body = ttk.Frame(self, padding=15)
        body.pack(fill="both", expand=True)
        self.current_entry = self._password_row(body, 0, "Current password:")
        self.new_entry = self._password_row(body, 1, "New password:")
        self.confirm_entry = self._password_row(body, 2, "Confirm new password:")
        ttk.Label(body, text="Leave the password fields empty to keep your password.",
                  font=HINT_FONT).grid(row=3, column=0, columnspan=2, sticky="w")
        ttk.Label(body, text=RULES_HINT, font=HINT_FONT, wraplength=360).grid(
            row=4, column=0, columnspan=2, pady=(0, 10), sticky="w")
        ttk.Label(body, text="Lock after idle (minutes):").grid(row=5, column=0, pady=4, sticky="w")
        self.idle_spinbox = ttk.Spinbox(body, from_=0, to=MAX_IDLE_SETTING, increment=1, width=6)
        self.idle_spinbox.set(f"{lock.idle_minutes:g}")
        self.idle_spinbox.grid(row=5, column=1, pady=4, sticky="w")
        ttk.Label(body, text="0 turns the idle lock off.", font=HINT_FONT).grid(
            row=6, column=0, columnspan=2, sticky="w")
        self.error_label = ttk.Label(body, text="", foreground=ERROR_FG, font=HINT_FONT)
        self.error_label.grid(row=7, column=0, columnspan=2, pady=(8, 0), sticky="w")
        self.save_button = ttk.Button(body, text="Save", command=self.save)
        self.save_button.grid(row=8, column=1, pady=(10, 0), sticky="e")
        for sequence in ("<Return>", "<KP_Enter>"):
            self.bind(sequence, self._on_return)
        self.bind("<Escape>", self._on_escape)
        self.current_entry.focus_set()

    def _password_row(self, body: ttk.Frame, row: int, label: str) -> ttk.Entry:
        ttk.Label(body, text=label).grid(row=row, column=0, padx=(0, 10), pady=4, sticky="w")
        entry = ttk.Entry(body, show="•", width=28)
        entry.grid(row=row, column=1, pady=4, sticky="ew")
        return entry

    def save(self) -> bool:
        """Apply the settings and close; False (dialog kept) on an error."""
        minutes = self._idle_value()
        if minutes is None:
            return self._fail(IDLE_ERROR)
        passwords = [e.get() for e in (self.current_entry, self.new_entry, self.confirm_entry)]
        if any(passwords):
            error = self._lock.change_password(*passwords)
            if error:
                return self._fail(error)
        self._lock.set_idle_minutes(minutes)
        self.destroy()
        return True

    def _idle_value(self) -> int | None:
        text = self.idle_spinbox.get().strip()
        if not (text.isascii() and text.isdigit()):
            return None
        minutes = int(text)
        return minutes if minutes <= MAX_IDLE_SETTING else None

    def _fail(self, message: str) -> bool:
        self.error_label.configure(text=message)
        return False

    def _on_return(self, _event: tk.Event | None = None) -> str:
        self.save()
        return "break"

    def _on_escape(self, _event: tk.Event | None = None) -> None:
        self.destroy()
