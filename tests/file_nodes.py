"""Two apps without Tk, for file transfer tests: each Node has its own ChatStore and vault,
KeyRing, MessageEvents, ChatServer on 127.0.0.1 and FileManager, and pump() hands their
events to them the way the app's event loop will."""

import time
from collections.abc import Callable
from pathlib import Path

from chatter.address import format_key
from chatter.files import FileManager
from chatter.keyring import KeyRing
from chatter.messaging import FILE_EVENT_KINDS, MessageEvents, now
from chatter.network import ChatServer
from chatter.storage import ChatStore, Message
from chatter.vault import DB_KEY_SETTING, Vault

HOST = "127.0.0.1"
VAULT_PASSWORD = "Test-Password-123"
RETRY_DELAYS = (0.05, 0.05)
FREE = 10 << 40  # the disk space every node sees, whatever this machine has


class Node:
    def __init__(self, tmp_path: Path, name: str):
        self.name = name
        root = tmp_path / name
        root.mkdir()
        self.store = ChatStore(root / "chat.db")
        self.store.init_schema()
        self.store.vault, setting = Vault.create(VAULT_PASSWORD)
        self.store.set_setting(DB_KEY_SETTING, setting)
        self.keyring = KeyRing()
        self.received: list[Message] = []  # text messages that arrived
        self.errors: list[str] = []  # server errors
        self.port = 0
        self.start()

    def start(self) -> None:
        """Start like the app: a FileManager that loads the file rows, then the server (on the
        port used before, if any)."""
        self.events = MessageEvents(self.keyring)
        self.files = FileManager(self.store, self.keyring, self.events,
                                 lambda key: self.store.connection_names().get(key, key),
                                 disk_free=lambda path: FREE)
        self.files.retry_delays = RETRY_DELAYS
        self.files.load()
        self.server = ChatServer(self.events.received, self.events.server_error,
                                 on_file=self.files.registry.handle_connection)
        self.port = self.server.start(self.port)

    def stop(self) -> None:
        """Quit like the app: transfers stop, then the server and the send worker."""
        self.files.close(2.0)
        self.server.stop()
        self.events.join_senders(2.0)

    def key_for(self, other: "Node") -> str:
        """The key of `other` in this node's contacts."""
        return format_key(HOST, other.port)

    def row(self, file_id: str) -> Message | None:
        return next((m for m in self.store.file_messages() if m.file.id == file_id), None)

    def state(self, file_id: str) -> str:
        m = self.row(file_id)
        return m.file.state if m is not None else ""

    def dispatch(self, event: tuple) -> None:
        kind, *args = event
        if kind == "received":
            message, decoded = args
            if decoded.control is not None:
                self.files.on_control(message, decoded)
            else:
                self.received.append(message)
        elif kind == "control_sent":
            self.store.add_seen(args[1], now())
        elif kind in FILE_EVENT_KINDS:  # file events and control_failed
            self.files.on_event(kind, *args)
        elif kind == "server_error":
            self.errors.append(args[0])


def pair(a: Node, b: Node, password: str) -> None:
    """Save each node as the other's contact on 127.0.0.1, with the same password ("" for none)."""
    for me, other in ((a, b), (b, a)):
        me.store.save_connection(HOST, other.port, "#ffffff", other.name)
        if password:
            me.store.set_password(HOST, other.port, password)
        me.keyring.update(me.store.connections())


def pump(*nodes: Node, until: Callable[[], bool], timeout: float = 5.0) -> None:
    """Hand each node's queued events to it until `until()` holds; AssertionError on timeout."""
    deadline = time.monotonic() + timeout
    while True:
        for node in nodes:
            for event in node.events.take():
                node.dispatch(event)
        if until():
            return
        if time.monotonic() > deadline:
            raise AssertionError("timed out waiting: " + "; ".join(
                f"{n.name}: {[(m.file.state, m.file.reason) for m in n.store.file_messages()]} {n.errors}"
                for n in nodes))
        time.sleep(0.01)
