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
MAX_VISIBLE_ROWS = 10  # more contacts than this and the rows scroll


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
        self.scrollbar: ttk.Scrollbar | None = None
        self.canvas: tk.Canvas | None = None
        names = [name for _key, name, _days in contacts]
        scrolls = len(contacts) > MAX_VISIBLE_ROWS
        rows_parent: tk.Misc = body
        if scrolls:
            rows_parent = self._scroll_area(row=3)
        row = 0 if scrolls else 3
        for key, name, days in contacts:
            shown = f"{name} ({key})" if names.count(name) > 1 else name
            self.spinboxes[key] = self._row(rows_parent, row, shown, days)
            row += 1
        if scrolls:
            self._size_scroll_area(rows_parent)
            row = 4
        self.unknown_spinbox = self._row(body, row, UNKNOWN_SENDERS, unknown_days)
        self._finish(row + 1)
        next(iter(self.spinboxes.values()), self.unknown_spinbox).focus_set()

    def _scroll_area(self, row: int) -> ttk.Frame:
        """A canvas with a scrollbar at body grid row `row`; returns the frame the rows go in."""
        holder = ttk.Frame(self.body)
        holder.grid(row=row, column=0, columnspan=3, sticky="nsew")
        self.canvas = tk.Canvas(holder, highlightthickness=0, borderwidth=0)
        self.scrollbar = ttk.Scrollbar(holder, orient="vertical", command=self.canvas.yview)
        self.canvas.configure(yscrollcommand=self.scrollbar.set)
        self.scrollbar.pack(side="right", fill="y")
        self.canvas.pack(side="left", fill="both", expand=True)
        inner = ttk.Frame(self.canvas)
        self.canvas.create_window(0, 0, window=inner, anchor="nw")
        inner.bind("<Configure>", lambda _e: self.canvas.configure(scrollregion=self.canvas.bbox("all")))
        return inner

    def _size_scroll_area(self, inner: ttk.Frame) -> None:
        """Show MAX_VISIBLE_ROWS rows at a time, and let the wheel scroll while the pointer is
        over the rows (the bindings live on the rows' own widgets, so nothing global is left
        behind and the lock screen's activity bindings are untouched)."""
        inner.update_idletasks()
        height = inner.grid_bbox(0, 0, 1, MAX_VISIBLE_ROWS - 1)[3]
        self.canvas.configure(width=inner.winfo_reqwidth(), height=height)
        for widget in (self.canvas, inner, *inner.winfo_children()):
            widget.bind("<MouseWheel>", self._on_wheel)

    def _on_wheel(self, event: tk.Event) -> str:
        self.canvas.yview_scroll(-1 if event.delta > 0 else 1, "units")
        return "break"

    def _row(self, parent: tk.Misc, row: int, label: str, days: int) -> ttk.Spinbox:
        ttk.Label(parent, text=label).grid(row=row, column=0, padx=(0, 10), pady=2, sticky="w")
        spin = _days_spinbox(parent, days)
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
