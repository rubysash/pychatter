"""The "Their Connection" group: Send To dropdown, delete, and the add-connection form."""
import tkinter as tk
from collections.abc import Callable
from tkinter import ttk

from chatter.widgets import ColorPicker, ConnectionDropdown


class ConnectionForm(ttk.Labelframe):
    """Send To dropdown with Delete Connection, and New IP / Port / Color with
    Add Connection. Enter in the New IP or Port field adds the connection (and
    does not reach the window-level Enter binding).
    `on_add(ip, port_text, color)` and `on_delete()` do the work."""

    def __init__(self, parent, color: str, on_add: Callable[[str, str, str], None],
                 on_delete: Callable[[], None]):
        super().__init__(parent, text=" Their Connection ", padding=10)
        ttk.Label(self, text="Send To:").grid(row=0, column=0, padx=(0, 5), pady=5, sticky="w")
        self.dropdown = ConnectionDropdown(self)
        self.dropdown.grid(row=0, column=1, columnspan=5, pady=5, sticky="ew")
        ttk.Button(self, text="Delete Connection", bootstyle="danger-outline",
                   command=on_delete).grid(row=0, column=6, padx=(10, 0), pady=5, sticky="ew")

        ttk.Label(self, text="New IP:").grid(row=1, column=0, padx=(0, 5), pady=5, sticky="w")
        self.ip_entry = ttk.Entry(self, width=18)
        self.ip_entry.grid(row=1, column=1, pady=5, sticky="ew")
        ttk.Label(self, text="Port:").grid(row=1, column=2, padx=(10, 5), pady=5, sticky="w")
        self.port_entry = ttk.Entry(self, width=8)
        self.port_entry.grid(row=1, column=3, pady=5, sticky="w")
        ttk.Label(self, text="Color:").grid(row=1, column=4, padx=(10, 5), pady=5, sticky="w")
        self.color = tk.StringVar(self, value=color)
        ColorPicker(self, self.color).grid(row=1, column=5, pady=5, sticky="w")

        self.add_button = ttk.Button(self, text="Add Connection", command=lambda: on_add(
            self.ip_entry.get(), self.port_entry.get(), self.color.get()))
        self.add_button.grid(row=1, column=6, padx=(10, 0), pady=5, sticky="ew")
        self.grid_columnconfigure(1, weight=1)
        for entry in (self.ip_entry, self.port_entry):
            entry.bind("<Return>", self._on_enter)

    def clear(self, next_color: str) -> None:
        """Empty the New IP / Port fields and suggest `next_color` for the next one."""
        self.ip_entry.delete(0, "end")
        self.port_entry.delete(0, "end")
        self.color.set(next_color)

    def _on_enter(self, _event) -> str:
        self.add_button.invoke()
        return "break"
