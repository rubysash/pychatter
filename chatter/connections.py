"""Saved connections: the add, delete and recolor flows, with the palette rules."""
import sqlite3
from collections.abc import Callable
from tkinter import messagebox

from chatter.colors import is_readable, is_valid_hex, next_unused_color
from chatter.config import CONNECTION_COLORS
from chatter.connection_form import ConnectionForm
from chatter.connection_list import ConnectionList
from chatter.keyring import KeyRing
from chatter.storage import ChatStore, Connection


class Connections:
    """Saves connections and keeps the connection list in sync.

    Call `attach()` once the widgets exist. `on_added(key)`, `on_deleted(key)`
    and `on_changed()` (a color or nickname changed) let the window update its
    log, heading and recipient. While `is_locked()` no confirmed delete or
    rename runs and no dialog naming a connection is shown. Every `reload()`
    hands the connections to `keyring` (for the network threads) and to
    `on_reload(conns)`."""

    def __init__(self, store: ChatStore, on_added: Callable[[str], None],
                 on_deleted: Callable[[str], None], on_changed: Callable[[], None],
                 is_locked: Callable[[], bool], keyring: KeyRing | None = None,
                 on_reload: Callable[[list[Connection]], None] | None = None):
        self.store = store
        self._is_locked = is_locked
        self._on_added = on_added
        self._on_deleted = on_deleted
        self._on_changed = on_changed
        self._keyring = keyring
        self._on_reload = on_reload or (lambda conns: None)
        self._list: ConnectionList | None = None
        self._form: ConnectionForm | None = None

    def attach(self, connection_list: ConnectionList, form: ConnectionForm) -> None:
        self._list, self._form = connection_list, form

    def add(self, ip: str, port_text: str, nickname: str, color: str) -> None:
        """Add a connection (or update the color, and the nickname if one is given,
        of an existing one)."""
        ip, port_text, nickname = ip.strip(), port_text.strip(), nickname.strip()
        if not (ip and port_text):
            messagebox.showerror("Error", "Enter both an IP and a port.")
            return
        try:
            port = int(port_text)
        except ValueError:
            messagebox.showerror("Error", "Port must be a number")
            return
        if not self.save(ip, port, color, nickname or None):
            return
        self.reload()
        key = f"{ip}:{port}"
        self._on_added(key)  # ready to send to the new connection
        self._form.clear(self.next_free_color())
        if not self._is_locked():
            messagebox.showinfo("Success", f"Connection {self.name_for(key)} added successfully.")

    def delete(self, key: str) -> None:
        """Delete a connection, after confirming. Its messages are kept."""
        ip, port = key.split(":")
        if not messagebox.askyesno(
            "Delete Connection",
            f"Delete {self.name_for(key)} ({key}) from your connections?\n\n"
            "Its message history is kept; use Delete Logs to remove that too.",
        ) or self._is_locked():  # the idle lock fired while the dialog was open
            return
        self.store.delete_connection(ip, int(port))
        self.reload()
        self._on_deleted(key)

    def rename(self, key: str, ask: Callable[[str, str], str | None]) -> None:
        """Set a connection's nickname to what `ask(prompt, current)` returns;
        None (cancelled) changes nothing and "" removes the nickname."""
        current = next((c.nickname for c in self.store.connections() if c.key == key), None)
        if current is None:
            return
        nickname = ask(f"Nickname for {key} (leave empty for none):", current)
        if nickname is None or self._is_locked():
            return
        ip, port = key.split(":")
        try:
            self.store.set_nickname(ip, int(port), nickname.strip())
        except sqlite3.Error as e:
            messagebox.showerror("Database Error", f"Failed to save nickname: {e}")
            return
        self.reload()
        self._on_changed()

    def set_password(self, key: str, password: str) -> bool:
        """Save the connection password ("" removes it). False on DB error."""
        ip, port = key.split(":")
        try:
            self.store.set_password(ip, int(port), password)
        except sqlite3.Error as e:
            messagebox.showerror("Database Error", f"Failed to save password: {e}")
            return False
        self.reload()
        return True

    def name_for(self, key: str) -> str:
        """The connection's nickname, else `key`."""
        return self.store.connection_names().get(key, key)

    def recolor(self, key: str, color: str) -> None:
        """Recolor a connection in the list, heading, recipient and chat at once."""
        ip, port = key.split(":")
        if not self.save(ip, int(port), color):
            return
        self.reload()
        self._on_changed()

    def save(self, ip: str, port: int, color: str | None, nickname: str | None = None) -> bool:
        """Save a connection; an invalid color becomes a palette color. A nickname
        of None keeps the saved one. False on DB error."""
        if not is_valid_hex(color):
            color = CONNECTION_COLORS.get(color) or self.next_free_color()
        try:
            self.store.save_connection(ip, port, color, nickname)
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
        conns = self.store.connections()  # in id order: the keyring tries passwords in this order
        if self._keyring is not None:
            self._keyring.update(conns)
        self._list.set_connections(conns)
        self._on_reload(conns)
