"""Saved connections: the add, delete and recolor flows, with the palette rules."""
import sqlite3
from collections.abc import Callable
from tkinter import messagebox

from chatter.address import ADDRESS_ERROR, format_key, normalize_address
from chatter.colors import is_readable, is_valid_hex, next_unused_color
from chatter.config import CONNECTION_COLORS
from chatter.connection_list import ConnectionList
from chatter.keyring import KeyRing
from chatter.storage import ChatStore, Connection

PORT_ERROR = "Port must be a number from 1 to 65535."


class Connections:
    """Saves connections and keeps the connection list in sync.

    Call `attach()` once the connection list exists. `on_added(key)`, `on_deleted(key)`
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

    def attach(self, connection_list: ConnectionList) -> None:
        self._list = connection_list

    def add(self, address: str, port_text: str, nickname: str, color: str) -> bool:
        """Add a connection (or update the color, and the nickname if one is given,
        of an existing one). `address` is an IPv4 or IPv6 address or a hostname; it is
        saved normalized and never looked up here. True when it was saved; errors are
        shown here."""
        address, port_text, nickname = address.strip(), port_text.strip(), nickname.strip()
        if not (address and port_text):
            messagebox.showerror("Error", "Enter both an address and a port.")
            return False
        try:
            address = normalize_address(address)
        except ValueError:
            messagebox.showerror("Error", ADDRESS_ERROR)
            return False
        port = int(port_text) if port_text.isascii() and port_text.isdigit() else 0
        if not 1 <= port <= 65535:
            messagebox.showerror("Error", PORT_ERROR)
            return False
        if not self.save(address, port, color, nickname or None):
            return False
        self.reload()
        key = format_key(address, port)
        self._on_added(key)  # ready to send to the new connection
        if not self._is_locked():
            messagebox.showinfo("Success", f"Connection {self.name_for(key)} added successfully.")
        return True

    def delete(self, key: str) -> None:
        """Delete a connection, after confirming. Its messages are kept."""
        endpoint = self.endpoint(key)
        if endpoint is None:
            return
        if not messagebox.askyesno(
            "Delete Connection",
            f"Delete {self.name_for(key)} ({key}) from your connections?\n\n"
            "Its message history is kept; use Delete Logs to remove that too.",
        ) or self._is_locked():  # the idle lock fired while the dialog was open
            return
        self.store.delete_connection(*endpoint)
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
        endpoint = self.endpoint(key)
        if endpoint is None:
            return
        try:
            self.store.set_nickname(*endpoint, nickname.strip())
        except sqlite3.Error as e:
            messagebox.showerror("Database Error", f"Failed to save nickname: {e}")
            return
        self.reload()
        self._on_changed()

    def set_password(self, key: str, password: str) -> bool:
        """Save the connection password ("" removes it). False on DB error or when
        `key` is no longer a connection."""
        endpoint = self.endpoint(key)
        if endpoint is None:
            return False
        try:
            self.store.set_password(*endpoint, password)
        except sqlite3.Error as e:
            messagebox.showerror("Database Error", f"Failed to save password: {e}")
            return False
        self.reload()
        return True

    def endpoint(self, key: str) -> tuple[str, int] | None:
        """The connection's (address, port) exactly as saved, None if `key` is not a
        connection. Keys are never parsed: a row saved by 2.3.1 or older may hold an
        address or port that today's Add Connection would refuse, and the stored
        fields' encryption is bound to the saved values, so they are used as they are."""
        return self.store.endpoint(key)

    def name_for(self, key: str) -> str:
        """The connection's nickname, else `key`."""
        return self.store.connection_names().get(key, key)

    def recolor(self, key: str, color: str) -> None:
        """Recolor a connection in the list, heading, recipient and chat at once."""
        endpoint = self.endpoint(key)
        if endpoint is None or not self.save(*endpoint, color):
            return
        self.reload()
        self._on_changed()

    def save(self, address: str, port: int, color: str | None, nickname: str | None = None) -> bool:
        """Save a connection; an invalid color becomes a palette color. A nickname
        of None keeps the saved one. False on DB error."""
        if not is_valid_hex(color):
            color = CONNECTION_COLORS.get(color) or self.next_free_color()
        try:
            self.store.save_connection(address, port, color, nickname)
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
