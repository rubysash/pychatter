"""The Set Password dialog: a per-connection message password, or none."""
import tkinter as tk
from collections.abc import Callable
from tkinter import messagebox, ttk

from chatter.config import HINT_FONT
from chatter.crypto import validate_password
from chatter.lock_screen import ERROR_FG, RULES_HINT


def _ask_remove(name: str, parent: tk.Misc) -> bool:
    return messagebox.askyesno(
        "Remove Password",
        f"Messages with {name} will no longer be encrypted. Remove the password?", parent=parent)


class PasswordDialog(tk.Toplevel):
    """Password and confirmation for one connection.

    Save with both fields empty removes the password (after `confirm_remove(name)`
    says yes); otherwise the password must pass `validate_password`. An error is
    shown in the dialog and keeps it open. `on_save("")` means remove."""

    def __init__(self, master: tk.Misc, name: str, on_save: Callable[[str], None],
                 confirm_remove: Callable[[str], bool] | None = None) -> None:
        super().__init__(master)
        self._name = name
        self._on_save = on_save
        # The default confirmation is parented here, so it can't open behind this dialog.
        self._confirm_remove = confirm_remove or (lambda n: _ask_remove(n, self))
        self.title(f"Set Password: {name}")
        self.resizable(False, False)
        self.transient(master)
        body = ttk.Frame(self, padding=15)
        body.pack(fill="both", expand=True)
        self.password_entry = self._password_row(body, 0, "Password:")
        self.confirm_entry = self._password_row(body, 1, "Confirm password:")
        ttk.Label(body, text=RULES_HINT, font=HINT_FONT, wraplength=360).grid(
            row=2, column=0, columnspan=2, sticky="w")
        ttk.Label(body, text="Leave both fields empty to remove the password.",
                  font=HINT_FONT).grid(row=3, column=0, columnspan=2, sticky="w")
        self.error_label = ttk.Label(body, text="", foreground=ERROR_FG, font=HINT_FONT)
        self.error_label.grid(row=4, column=0, columnspan=2, pady=(8, 0), sticky="w")
        self.save_button = ttk.Button(body, text="Save", command=self.save)
        self.save_button.grid(row=5, column=1, pady=(10, 0), sticky="e")
        for sequence in ("<Return>", "<KP_Enter>"):
            self.bind(sequence, self._on_return)
        self.bind("<Escape>", self._on_escape)
        self.password_entry.focus_set()

    def _password_row(self, body: ttk.Frame, row: int, label: str) -> ttk.Entry:
        ttk.Label(body, text=label).grid(row=row, column=0, padx=(0, 10), pady=4, sticky="w")
        entry = ttk.Entry(body, show="•", width=28)
        entry.grid(row=row, column=1, pady=4, sticky="ew")
        return entry

    def save(self) -> bool:
        """Apply and close; False (dialog kept) on an error or a declined removal."""
        password, confirm = self.password_entry.get(), self.confirm_entry.get()
        if not password and not confirm:
            if not self._confirm_remove(self._name):
                if self.winfo_exists():  # a lock may have closed it meanwhile
                    self.error_label.configure(text="")  # an earlier error no longer applies
                return False
            self._finish("")
            return True
        error = validate_password(password, confirm)
        if error:
            self.error_label.configure(text=error)
            return False
        self._finish(password)
        return True

    def _finish(self, password: str) -> None:
        self._on_save(password)
        if self.winfo_exists():
            self.destroy()

    def _on_return(self, _event: tk.Event | None = None) -> str:
        self.save()
        return "break"

    def _on_escape(self, _event: tk.Event | None = None) -> None:
        self.destroy()
