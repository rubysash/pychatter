"""The Auto-delete dialogs: one contact's rule, and every contact's plus Unknown senders."""
import tkinter as tk
from collections.abc import Callable
from tkinter import ttk

from chatter.config import HINT_FONT
from chatter.lock_screen import ERROR_FG
from chatter.storage import MAX_AUTO_DELETE_DAYS

AUTO_DELETE_ERROR = f"Days must be a whole number from 0 (never) to {MAX_AUTO_DELETE_DAYS}."
NEVER_HINT = "0 = never"
KEPT_HINT = "Messages marked Keep are never auto-deleted."
UNKNOWN_SENDERS = "Unknown senders"


def parse_days(text: str) -> int | None:
    """The whole number of days in `text` (0..MAX_AUTO_DELETE_DAYS), else None."""
    text = text.strip()
    if not (text.isascii() and text.isdigit()):
        return None
    days = int(text)
    return days if days <= MAX_AUTO_DELETE_DAYS else None


def _days_spinbox(parent: tk.Misc, days: int) -> ttk.Spinbox:
    spin = ttk.Spinbox(parent, from_=0, to=MAX_AUTO_DELETE_DAYS, increment=1, width=6)
    spin.set(str(days))
    return spin


class _AutoDeleteBase(tk.Toplevel):
    """A small Auto-delete window: Save checks every field first and saves nothing on an
    error, which is shown in the dialog; on success it closes. Return saves, Escape closes."""

    def __init__(self, master: tk.Misc) -> None:
        super().__init__(master)
        self.title("Auto-delete")
        self.resizable(False, False)
        self.transient(master)
        self.body = ttk.Frame(self, padding=15)
        self.body.pack(fill="both", expand=True)
        for sequence in ("<Return>", "<KP_Enter>"):
            self.bind(sequence, self._on_return)
        self.bind("<Escape>", self._on_escape)

    def _finish(self, row: int) -> None:
        """The hints, the error line and Save, from grid row `row` down."""
        ttk.Label(self.body, text=NEVER_HINT, font=HINT_FONT).grid(
            row=row, column=0, columnspan=3, pady=(6, 0), sticky="w")
        ttk.Label(self.body, text=KEPT_HINT, font=HINT_FONT).grid(
            row=row + 1, column=0, columnspan=3, sticky="w")
        self.error_label = ttk.Label(self.body, text="", foreground=ERROR_FG, font=HINT_FONT)
        self.error_label.grid(row=row + 2, column=0, columnspan=3, pady=(8, 0), sticky="w")
        self.save_button = ttk.Button(self.body, text="Save", command=self.save)
        self.save_button.grid(row=row + 3, column=0, columnspan=3, pady=(10, 0), sticky="e")

    def save(self) -> bool:
        raise NotImplementedError

    def _fail(self) -> bool:
        self.error_label.configure(text=AUTO_DELETE_ERROR)
        return False

    def _on_return(self, _event: tk.Event | None = None) -> str:
        self.save()
        return "break"

    def _on_escape(self, _event: tk.Event | None = None) -> None:
        self.destroy()


class ContactAutoDeleteDialog(_AutoDeleteBase):
    """Delete one contact's messages older than N days (0 = never)."""

    def __init__(self, master: tk.Misc, name: str, days: int, on_save: Callable[[int], None]) -> None:
        super().__init__(master)
        self._on_save = on_save
        ttk.Label(self.body, text=f"Auto-delete messages with {name}").grid(
            row=0, column=0, columnspan=3, pady=(0, 8), sticky="w")
        ttk.Label(self.body, text="Delete messages older than (days):").grid(
            row=1, column=0, padx=(0, 10), sticky="w")
        self.days_spinbox = _days_spinbox(self.body, days)
        self.days_spinbox.grid(row=1, column=1, sticky="w")
        self._finish(2)
        self.days_spinbox.focus_set()

    def save(self) -> bool:
        """Save and close; False (dialog kept) when the days are not 0..3650."""
        days = parse_days(self.days_spinbox.get())
        if days is None:
            return self._fail()
        self._on_save(days)
        self.destroy()
        return True


class AutoDeleteDialog(_AutoDeleteBase):
    """Every contact's rule (key, name, days rows), an Unknown senders row, and a Set all to
    spinbox whose button fills every row, Unknown senders included. Save calls
    `on_save({key: days}, unknown_days)`."""

    def __init__(self, master: tk.Misc, contacts: list[tuple[str, str, int]], unknown_days: int,
                 on_save: Callable[[dict[str, int], int], None]) -> None:
        super().__init__(master)
        self._on_save = on_save
        body = self.body
        ttk.Label(body, text="Set all to (days):").grid(row=0, column=0, padx=(0, 10), sticky="w")
        self.set_all_spinbox = _days_spinbox(body, 0)
        self.set_all_spinbox.grid(row=0, column=1, sticky="w")
        self.set_all_spinbox.bind("<Return>", self._on_set_all_return)
        self.set_all_spinbox.bind("<KP_Enter>", self._on_set_all_return)
        self.set_all_button = ttk.Button(body, text="Set all", command=self.set_all)
        self.set_all_button.grid(row=0, column=2, padx=(10, 0), sticky="w")
        ttk.Separator(body).grid(row=1, column=0, columnspan=3, pady=8, sticky="ew")
        ttk.Label(body, text="Delete messages older than (days):").grid(
            row=2, column=0, columnspan=3, pady=(0, 4), sticky="w")
        self.spinboxes: dict[str, ttk.Spinbox] = {}
        row = 3
        for key, name, days in contacts:
            self.spinboxes[key] = self._row(row, name, days)
            row += 1
        self.unknown_spinbox = self._row(row, UNKNOWN_SENDERS, unknown_days)
        self._finish(row + 1)
        next(iter(self.spinboxes.values()), self.unknown_spinbox).focus_set()

    def _row(self, row: int, label: str, days: int) -> ttk.Spinbox:
        ttk.Label(self.body, text=label).grid(row=row, column=0, padx=(0, 10), pady=2, sticky="w")
        spin = _days_spinbox(self.body, days)
        spin.grid(row=row, column=1, pady=2, sticky="w")
        return spin

    def _all_spinboxes(self) -> list[ttk.Spinbox]:
        return [*self.spinboxes.values(), self.unknown_spinbox]

    def set_all(self) -> bool:
        """Fill every row with the Set all to value (nothing is saved yet)."""
        days = parse_days(self.set_all_spinbox.get())
        if days is None:
            return self._fail()
        for spin in self._all_spinboxes():
            spin.set(str(days))
        self.error_label.configure(text="")
        return True

    def _on_set_all_return(self, _event: tk.Event | None = None) -> str:
        self.set_all()
        return "break"  # Return in the Set all to box fills the rows; it doesn't save

    def save(self) -> bool:
        """Save every row and close; False (dialog kept) when any value is not 0..3650."""
        values = [parse_days(spin.get()) for spin in self._all_spinboxes()]
        if any(days is None for days in values):
            return self._fail()
        *contact_days, unknown = values
        self._on_save(dict(zip(self.spinboxes, contact_days, strict=True)), unknown)
        self.destroy()
        return True
