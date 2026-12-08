"""The "Their Connection" group: one row to add a connection."""
import tkinter as tk
from collections.abc import Callable
from tkinter import ttk

from chatter.theme import Palette
from chatter.widgets import ColorPicker


class ConnectionForm(ttk.Labelframe):
    """IP / Port / Nickname / Color and Add Connection, on one row. Enter in a
    text field adds the connection (and does not reach the window-level Enter
    binding). `on_add(ip, port_text, nickname, color)` does the work."""

    def __init__(self, parent, color: str, on_add: Callable[[str, str, str, str], None]):
        super().__init__(parent, text=" Their Connection ", padding=10)
        ttk.Label(self, text="IP:").grid(row=0, column=0, padx=(0, 5), sticky="w")
        self.ip_entry = ttk.Entry(self, width=15)
        self.ip_entry.grid(row=0, column=1, sticky="ew")
        ttk.Label(self, text="Port:").grid(row=0, column=2, padx=(10, 5), sticky="w")
        self.port_entry = ttk.Entry(self, width=6)
        self.port_entry.grid(row=0, column=3, sticky="w")
        ttk.Label(self, text="Nickname:").grid(row=0, column=4, padx=(10, 5), sticky="w")
        self.nickname_entry = ttk.Entry(self, width=14)
        self.nickname_entry.grid(row=0, column=5, sticky="ew")
        ttk.Label(self, text="Color:").grid(row=0, column=6, padx=(10, 5), sticky="w")
        self.color = tk.StringVar(self, value=color)
        self.color_picker = ColorPicker(self, self.color)
        self.color_picker.grid(row=0, column=7, sticky="w")

        self.add_button = ttk.Button(self, text="Add Connection", command=lambda: on_add(
            self.ip_entry.get(), self.port_entry.get(), self.nickname_entry.get(), self.color.get()))
        self.add_button.grid(row=0, column=8, padx=(10, 0), sticky="ew")
        self.grid_columnconfigure(1, weight=2)
        self.grid_columnconfigure(5, weight=1)
        for entry in (self.ip_entry, self.port_entry, self.nickname_entry):
            entry.bind("<Return>", self._on_enter)

    def set_palette(self, palette: Palette) -> None:
        self.color_picker.set_palette(palette)

    def clear(self, next_color: str) -> None:
        """Empty the text fields and suggest `next_color` for the next connection."""
        for entry in (self.ip_entry, self.port_entry, self.nickname_entry):
            entry.delete(0, "end")
        self.color.set(next_color)

    def _on_enter(self, _event) -> str:
        self.add_button.invoke()
        return "break"
