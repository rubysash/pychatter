"""A PyChatter 2.5 database, written the way 2.5 wrote it.

This is its own copy of the 2.5 schema and field format (Vault.encrypt with 2.5's AAD), never
chatter.upgrade's, so the conversion is checked against what 2.5 really stored."""
import sqlite3
from pathlib import Path

from chatter.vault import Vault

SCHEMA = """
CREATE TABLE IF NOT EXISTS connections (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ip TEXT,
    port INTEGER,
    color TEXT,
    nickname TEXT,
    password TEXT,
    old_password TEXT,
    send_salt BLOB,
    UNIQUE(ip, port)
);
CREATE TABLE IF NOT EXISTS messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    timestamp TEXT,
    ip TEXT,
    port INTEGER,
    message TEXT,
    delivery_status TEXT DEFAULT 'success',
    direction TEXT NOT NULL DEFAULT 'in',
    payload TEXT,
    peer TEXT
);
CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT
);
CREATE TABLE IF NOT EXISTS seen_ids (
    id TEXT PRIMARY KEY,
    at TEXT
);
"""
LEGACY_TABLES = ("connections", "messages", "seen_ids")


def conn_aad(col: str, ip: str, port: int) -> bytes:
    return f"connections.{col}|{ip}:{port}".encode()


def msg_aad(col: str, ts: str, ip: str, port: int, direction: str) -> bytes:
    return f"messages.{col}|{ts}|{ip}:{port}|{direction}".encode()


class LegacyDb:
    """Adds 2.5 tables to the file at `path` (they may sit next to the 2.6 ones, as after
    init_schema) and writes rows into them. `vault` is the data key 2.5 used; None for a file
    after 2.5's "Forgot password?" (contacts with only an address and a color).
    `peer_column=False` writes the messages table of files from before 2.4."""

    def __init__(self, path: Path, vault: Vault | None = None, *, peer_column: bool = True):
        self.vault = vault
        self.peer_column = peer_column
        self.conn = sqlite3.connect(path)
        self.conn.executescript(SCHEMA if peer_column else SCHEMA.replace(",\n    peer TEXT", ""))

    def __enter__(self) -> "LegacyDb":
        return self

    def __exit__(self, *exc: object) -> None:
        self.conn.commit()
        self.conn.close()

    def _insert(self, table: str, row: dict) -> None:
        cols, marks = ", ".join(row), ", ".join("?" * len(row))
        self.conn.execute(f"INSERT INTO {table} ({cols}) VALUES ({marks})", tuple(row.values()))

    def contact(self, ip: str, port: int, color: str, nickname: str = "", password: str = "",
                old_password: str = "", send_salt: bytes = b"", *, raw: dict | None = None) -> None:
        """As 2.5's save_connection and set_password stored it: empty fields NULL, the others
        encrypted. `raw` replaces stored column values as they are (unreadable fields)."""
        def enc(col: str, text: str) -> str | None:
            return self.vault.encrypt(text, conn_aad(col, ip, port)) if text else None

        row = {"ip": ip, "port": port, "color": color, "nickname": enc("nickname", nickname),
               "password": enc("password", password), "old_password": enc("old_password", old_password),
               "send_salt": send_salt or None}
        self._insert("connections", row | (raw or {}))

    def message(self, ts: str, ip: str, port: int, text: str, direction: str = "in", status: str = "success",
                payload: bytes | None = None, peer: str = "", *, raw: dict | None = None) -> None:
        """As 2.5's save_message stored it: the text always encrypted, the payload when there is
        one, the peer or else the ip. `raw` replaces stored column values as they are."""
        row = {"timestamp": ts, "ip": ip, "port": port,
               "message": self.vault.encrypt(text, msg_aad("message", ts, ip, port, direction)),
               "delivery_status": status, "direction": direction,
               "payload": (self.vault.encrypt(payload, msg_aad("payload", ts, ip, port, direction))
                           if payload is not None else None)}
        if self.peer_column:
            row["peer"] = peer or ip
        self._insert("messages", row | (raw or {}))

    def seen(self, msg_id: str, at: str) -> None:
        self._insert("seen_ids", {"id": msg_id, "at": at})
