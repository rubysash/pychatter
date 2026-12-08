"""Saved connections: the add, delete and recolor flows, with the palette rules."""
import sqlite3
from collections.abc import Callable
from tkinter import messagebox

from chatter.colors import is_readable, is_valid_hex, next_unused_color
from chatter.config import CONNECTION_COLORS
from chatter.connection_form import ConnectionForm
from chatter.connection_list import ConnectionList
from chatter.storage import ChatStore


class Connections:
    """Saves connections and keeps the connection list and Send To in sync.

    Call `attach()` once the widgets exist. `on_deleted()` and `on_recolored()`
    let the window update its log and heading afterwards. While `is_locked()`
    no confirmed delete runs and no dialog naming a connection is shown."""

    def __init__(self, store: ChatStore, on_deleted: Callable[[], None],
                 on_recolored: Callable[[], None], is_locked: Callable[[], bool]):
        self.store = store
        self._is_locked = is_locked
        self._on_deleted = on_deleted
        self._on_recolored = on_recolored
        self._list: ConnectionList | None = None
        self._form: ConnectionForm | None = None

    def attach(self, connection_list: ConnectionList, form: ConnectionForm) -> None:
        self._list, self._form = connection_list, form

    def add(self, ip: str, port_text: str, color: str) -> None:
        ip, port_text = ip.strip(), port_text.strip()
        if not (ip and port_text):
            messagebox.showerror("Error", "Enter both an IP and a port.")
            return
        try:
            port = int(port_text)
        except ValueError:
            messagebox.showerror("Error", "Port must be a number")
            return
        if not self.save(ip, port, color):
            return
        self.reload()
        self._form.dropdown.variable.set(f"{ip}:{port}")  # ready to send to the new connection
        self._form.clear(self.next_free_color())
        if not self._is_locked():
            messagebox.showinfo("Success", f"Connection {ip}:{port} added successfully.")

    def delete_selected(self) -> None:
        """Delete the connection shown in Send To, after confirming. Its messages are kept."""
        selected = self._form.dropdown.selected()
        if selected is None:
            messagebox.showerror("Error", "Choose a connection under \"Send To\" to delete.")
            return
        ip, port = selected
        if not messagebox.askyesno(
            "Delete Connection",
            f"Delete {ip}:{port} from your connections?\n\n"
            "Its message history is kept; use Delete Logs to remove that too.",
        ) or self._is_locked():  # the idle lock fired while the dialog was open
            return
        self.store.delete_connection(ip, port)
        self.reload()  # Send To resets, as the connection is gone
        self._on_deleted()

    def recolor(self, key: str, color: str) -> None:
        """Recolor a connection in the list, heading, Send To and chat at once."""
        ip, port = key.split(":")
        if not self.save(ip, int(port), color):
            return
        self.reload()
        self._on_recolored()

    def save(self, ip: str, port: int, color: str | None) -> bool:
        """Save a connection; an invalid color becomes a palette color. False on DB error."""
        if not is_valid_hex(color):
            color = CONNECTION_COLORS.get(color) or self.next_free_color()
        try:
            self.store.save_connection(ip, port, color)
        except sqlite3.Error as e:
            messagebox.showerror("Database Error", f"Failed to save connection: {e}")
            return False
        return True

    def repair_colors(self) -> None:
        """Give connections with no, legacy or unreadable colors the next unused palette color."""
        for conn in self.store.connections():
            if not is_readable(conn.color):
                self.save(conn.ip, conn.port, self.next_free_color())

    def next_free_color(self) -> str:
        return next_unused_color(c.color for c in self.store.connections())

    def reload(self) -> None:
        connections = self.store.connections()
        self._list.set_connections(connections)
        self._form.dropdown.set_connections(connections)
