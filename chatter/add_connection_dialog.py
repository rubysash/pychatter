"""The Add Connection dialog (Settings -> Add Connection...)."""
import tkinter as tk
from collections.abc import Callable
from tkinter import ttk

from chatter.widgets import ColorPicker


class AddConnectionDialog(tk.Toplevel):
    """Address (an IP or a hostname) / Port / Nickname / Color and Add.
    `on_add(address, port_text, nickname, color)` returns True when the connection
    was added (the dialog then closes) or False to keep it open with the fields as
    typed. Enter in a text field adds."""

    def __init__(self, master: tk.Misc, color: str,
                 on_add: Callable[[str, str, str, str], bool]) -> None:
        super().__init__(master)
        self._on_add = on_add
        self.title("Add Connection")
        self.resizable(False, False)
        self.transient(master)
        body = ttk.Frame(self, padding=15)
        body.pack(fill="both", expand=True)
        for row, text in enumerate(("Address:", "Port:", "Nickname:", "Color:")):
            ttk.Label(body, text=text).grid(row=row, column=0, padx=(0, 10), pady=4, sticky="w")
        self.address_entry = ttk.Entry(body, width=28)  # room for IPv6 and hostnames
        self.address_entry.grid(row=0, column=1, pady=4, sticky="ew")
        self.port_entry = ttk.Entry(body, width=8)
        self.port_entry.grid(row=1, column=1, pady=4, sticky="w")
        self.nickname_entry = ttk.Entry(body, width=18)
        self.nickname_entry.grid(row=2, column=1, pady=4, sticky="ew")
        self.color = tk.StringVar(self, value=color)
        self.color_picker = ColorPicker(body, self.color)
        self.color_picker.grid(row=3, column=1, pady=4, sticky="w")
        self.add_button = ttk.Button(body, text="Add", command=self._add)
        self.add_button.grid(row=4, column=1, pady=(10, 0), sticky="e")
        for entry in (self.address_entry, self.port_entry, self.nickname_entry):
            entry.bind("<Return>", self._on_enter)
            entry.bind("<KP_Enter>", self._on_enter)
        self.bind("<Escape>", self._on_escape)
        self.address_entry.focus_set()

    def _add(self) -> None:
        if self._on_add(self.address_entry.get(), self.port_entry.get(),
                        self.nickname_entry.get(), self.color.get()):
            self.destroy()

    def _on_enter(self, _event: tk.Event | None = None) -> str:
        self.add_button.invoke()
        return "break"

    def _on_escape(self, _event: tk.Event | None = None) -> None:
        self.destroy()
