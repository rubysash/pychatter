"""Keeps at most one of each dialog open, and closes them all on demand."""
import tkinter as tk
from collections.abc import Callable


class Dialogs:
    def __init__(self) -> None:
        self._open: dict[str, tk.Toplevel] = {}

    def open(self, key: str, make: Callable[[], tk.Toplevel]) -> tk.Toplevel:
        """Show the `key` dialog, making it with `make` unless one is already open."""
        dialog = self._open.get(key)
        if dialog is None or not dialog.winfo_exists():
            dialog = self._open[key] = make()
        dialog.lift()
        return dialog

    def get(self, key: str) -> tk.Toplevel | None:
        return self._open.get(key)

    def close_all(self) -> None:
        for dialog in self._open.values():
            if dialog.winfo_exists():
                dialog.destroy()
        self._open.clear()
