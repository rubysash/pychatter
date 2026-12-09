"""The Erase everything dialog: wipes contacts, history and settings after the lock password."""
import tkinter as tk
from collections.abc import Callable
from tkinter import ttk

from chatter import crypto
from chatter.config import HINT_FONT
from chatter.lock_screen import ERROR_FG, RULES_HINT

ERASED_HEADING = "This permanently erases:"
ERASED_ITEMS = (
    "• your contacts",
    "• all chat history",
    "• saved connection passwords",
    "• settings (theme, font sizes, server port, divider width, auto-delete)",
)
V1_ITEM = "• the old unencrypted v1 backup next to chat_app.db"
KEPT_TEXT = "Your lock password stays; it will protect a new, empty encryption key."
SSD_NOTE = ("On SSDs, fragments of old data can survive inside the drive, but they can't be read "
            "without the destroyed key.")
CHANGE_LABEL = "Also change my lock password"
WRAP = 380


class EraseDialog(tk.Toplevel):
    """What will be erased and what stays, the lock password, an optional new lock password,
    an error line and a red Erase button. Erase calls `on_erase(password, new, confirm)` (new
    and confirm are "" unless the box is ticked): None means done and the dialog closes;
    anything else is shown in the dialog, which stays open."""

    def __init__(self, master: tk.Misc, on_erase: Callable[[str, str, str], str | None],
                 v1_present: bool) -> None:
        super().__init__(master)
        self._on_erase = on_erase
        self.title("Erase everything")
        self.resizable(False, False)
        self.transient(master)
        body = ttk.Frame(self, padding=15)
        body.pack(fill="both", expand=True)
        lines = [ERASED_HEADING, *ERASED_ITEMS, *([V1_ITEM] if v1_present else []), KEPT_TEXT]
        for row, text in enumerate(lines):
            ttk.Label(body, text=text, wraplength=WRAP, justify="left").grid(
                row=row, column=0, columnspan=2, pady=(8, 0) if text == KEPT_TEXT else 0, sticky="w")
        row = len(lines)
        ttk.Label(body, text=SSD_NOTE, font=HINT_FONT, wraplength=WRAP, justify="left").grid(
            row=row, column=0, columnspan=2, pady=(4, 10), sticky="w")
        _, self.password_entry = self._password_row(body, row + 1, "Lock password:")
        self.change_password = tk.BooleanVar(self, value=False)
        self.change_check = ttk.Checkbutton(body, text=CHANGE_LABEL, variable=self.change_password,
                                            command=self._show_new_fields)
        self.change_check.grid(row=row + 2, column=0, columnspan=2, pady=(6, 0), sticky="w")
        new_label, self.new_entry = self._password_row(body, row + 3, "New password:")
        confirm_label, self.confirm_entry = self._password_row(body, row + 4, "Confirm new password:")
        rules = ttk.Label(body, text=RULES_HINT, font=HINT_FONT, wraplength=WRAP)
        rules.grid(row=row + 5, column=0, columnspan=2, sticky="w")
        self._new_fields = (new_label, self.new_entry, confirm_label, self.confirm_entry, rules)
        self._show_new_fields()
        self.error_label = ttk.Label(body, text="", foreground=ERROR_FG, font=HINT_FONT, wraplength=WRAP)
        self.error_label.grid(row=row + 6, column=0, columnspan=2, pady=(8, 0), sticky="w")
        self.erase_button = ttk.Button(body, text="Erase", bootstyle="danger", command=self.erase)
        self.erase_button.grid(row=row + 7, column=1, pady=(10, 0), sticky="e")
        for sequence in ("<Return>", "<KP_Enter>"):
            self.bind(sequence, self._on_return)
        self.bind("<Escape>", self._on_escape)
        self.password_entry.focus_set()

    @staticmethod
    def _password_row(body: ttk.Frame, row: int, label: str) -> tuple[ttk.Label, ttk.Entry]:
        text = ttk.Label(body, text=label)
        text.grid(row=row, column=0, padx=(0, 10), pady=4, sticky="w")
        entry = ttk.Entry(body, show="•", width=28)
        entry.grid(row=row, column=1, pady=4, sticky="ew")
        return text, entry

    def _show_new_fields(self) -> None:
        """The new password fields show only while the box is ticked."""
        for widget in self._new_fields:
            if self.change_password.get():
                widget.grid()
            else:
                widget.grid_remove()

    def erase(self) -> bool:
        """Erase and close; False (dialog kept) when on_erase gives an error."""
        new = confirm = ""
        if self.change_password.get():
            new, confirm = self.new_entry.get(), self.confirm_entry.get()
            if not (new or confirm):  # ticked but left empty: don't erase under the old password
                return self._fail(crypto.validate_password("", "") or "")
        error = self._on_erase(self.password_entry.get(), new, confirm)
        if error is not None:
            return self._fail(error)
        if self.winfo_exists():  # the app may have closed it with the other dialogs
            self.destroy()
        return True

    def _fail(self, message: str) -> bool:
        self.error_label.configure(text=message)
        return False

    def _on_return(self, _event: tk.Event | None = None) -> str:
        self.erase()
        return "break"

    def _on_escape(self, _event: tk.Event | None = None) -> None:
        self.destroy()
