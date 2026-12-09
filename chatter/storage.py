"""All SQLite access for the chat app."""
import os
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from chatter.address import format_key
from chatter.crypto import DecryptionError
from chatter.vault import DB_KEY_SETTING, Vault


@dataclass(frozen=True)
class Connection:
    ip: str
    port: int
    color: str
    nickname: str = ""
    password: str = ""
    old_password: str = ""
    send_salt: bytes = b""
    password_unreadable: bool = False

    @property
    def key(self) -> str:
        return format_key(self.ip, self.port)

    @property
    def name(self) -> str:
        """What the UI shows: the nickname, or "ip:port" when there is none."""
        return self.nickname or self.key

    @property
    def encrypted(self) -> bool:
        return bool(self.password) and not self.password_unreadable


@dataclass(frozen=True)
class Message:
    timestamp: str
    ip: str
    port: int
    text: str
    direction: Literal["in", "out"]
    status: str = "success"  # success | failure | undecrypted | unencrypted
    id: int | None = None
    payload: bytes | None = None
    peer: str = ""  # the contact's address (or the sender IP); "" means the same as ip


class ResetScrubError(Exception):
    """The reset deleted the encrypted data but could not scrub the file afterwards."""


V1_NOTE_SETTING = "v1_backup"
UNREADABLE_TEXT = "[unreadable]"
LOG_SEARCH_LIMIT = 500  # the most matches the log search shows

_SCHEMA = """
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

_MSG_COLS = "id, timestamp, ip, port, message, delivery_status, direction, payload, peer"
_CONN_COLS = "ip, port, color, nickname, password, old_password, send_salt"


def _conn_aad(col: str, ip: str, port: int) -> bytes:
    return f"connections.{col}|{ip}:{port}".encode()


def _msg_aad(col: str, ts: str, ip: str, port: int, direction: str) -> bytes:
    return f"messages.{col}|{ts}|{ip}:{port}|{direction}".encode()


def set_aside_v1(db_path: Path) -> Path | None:
    """Move an unencrypted v1 database out of the way; return its new path."""
    db_path = Path(db_path)
    if not db_path.exists():
        return None
    conn = sqlite3.connect(db_path)
    try:
        def columns(table: str) -> list[str]:
            return [r[1] for r in conn.execute(f"PRAGMA table_info({table})")]

        conns, msgs = columns("connections"), columns("messages")
        is_v1 = bool(conns) and "password" not in conns or bool(msgs) and "payload" not in msgs
        if not is_v1 and columns("settings"):
            keys = {r[0] for r in conn.execute(
                "SELECT key FROM settings WHERE key IN (?, 'lock_password_hash')", (DB_KEY_SETTING,))}
            is_v1 = "lock_password_hash" in keys and DB_KEY_SETTING not in keys
    except sqlite3.DatabaseError:
        return None
    finally:
        conn.close()
    if not is_v1:
        return None
    target = db_path.with_name("chat_app-v1-unencrypted.db")
    n = 2
    while target.exists():
        target = db_path.with_name(f"chat_app-v1-unencrypted-{n}.db")
        n += 1
    db_path.rename(target)
    return target


class ChatStore:
    def __init__(self, db_path: Path):
        self.db_path = Path(db_path)
        self.vault: Vault | None = None

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(self.db_path)
        try:
            yield conn
            conn.commit()
        except BaseException:
            conn.rollback()
            raise
        finally:
            conn.close()

    def init_schema(self) -> None:
        with self._connect() as conn:
            conn.executescript(_SCHEMA)
            if "peer" not in {r[1] for r in conn.execute("PRAGMA table_info(messages)")}:
                conn.execute("ALTER TABLE messages ADD COLUMN peer TEXT")
            conn.execute("UPDATE messages SET peer = ip WHERE peer IS NULL")
            conn.execute("CREATE INDEX IF NOT EXISTS messages_peer ON messages (peer)")

    # Encryption helpers
    def _enc(self, plaintext: str | bytes, aad: bytes) -> str:
        if self.vault is None:
            raise RuntimeError("database is locked")
        return self.vault.encrypt(plaintext, aad)

    def _dec(self, field: str | None, aad: bytes) -> bytes | None:
        """Plaintext bytes, or None when the field is empty, locked or unreadable."""
        if not field or self.vault is None:
            return None
        try:
            return self.vault.decrypt(field, aad)
        except DecryptionError:
            return None

    def _dec_text(self, field: str | None, aad: bytes) -> str | None:
        data = self._dec(field, aad)
        if data is None:
            return None
        try:
            return data.decode("utf-8")
        except UnicodeDecodeError:
            return None

    def _to_connection(self, row: tuple) -> Connection:
        ip, port, color, nickname, password, old_password, salt = row
        port = int(port)
        pw = self._dec_text(password, _conn_aad("password", ip, port))
        return Connection(
            ip, port, color,
            self._dec_text(nickname, _conn_aad("nickname", ip, port)) or "",
            pw or "",
            self._dec_text(old_password, _conn_aad("old_password", ip, port)) or "",
            bytes(salt or b""),
            password_unreadable=bool(password) and pw is None,
        )

    def _to_message(self, row: tuple) -> Message:
        id_, ts, ip, port, text, status, direction, payload, peer = row
        port = int(port)
        shown = self._dec_text(text, _msg_aad("message", ts, ip, port, direction)) if text else ""
        raw = self._dec(payload, _msg_aad("payload", ts, ip, port, direction)) if payload else None
        return Message(ts, ip, port, UNREADABLE_TEXT if shown is None else shown, direction,
                       status or "success", id_, raw, peer or ip)

    # Connections
    def connections(self) -> list[Connection]:
        with self._connect() as conn:
            rows = conn.execute(f"SELECT {_CONN_COLS} FROM connections ORDER BY id").fetchall()
        return [self._to_connection(r) for r in rows]

    def connection_colors(self) -> dict[str, str]:
        return {c.key: c.color for c in self.connections()}

    def connection_names(self) -> dict[str, str]:
        """Nicknames by "ip:port", for connections that have one."""
        return {c.key: c.nickname for c in self.connections() if c.nickname}

    def save_connection(self, ip: str, port: int, color: str, nickname: str | None = None) -> None:
        """Add or update a connection. A nickname of None keeps the saved one."""
        stored = self._enc(nickname, _conn_aad("nickname", ip, port)) if nickname else nickname
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO connections (ip, port, color, nickname) VALUES (?, ?, ?, ?) "
                "ON CONFLICT(ip, port) DO UPDATE SET color = excluded.color, "
                "nickname = COALESCE(excluded.nickname, nickname)",
                (ip, port, color, stored),
            )

    def set_nickname(self, ip: str, port: int, nickname: str) -> None:
        stored = self._enc(nickname, _conn_aad("nickname", ip, port)) if nickname else None
        with self._connect() as conn:
            conn.execute("UPDATE connections SET nickname = ? WHERE ip = ? AND port = ?",
                         (stored, ip, port))

    def set_password(self, ip: str, port: int, password: str) -> None:
        """Set the connection password ("" clears it); the current one becomes the old one."""
        with self._connect() as conn:
            if not password:
                conn.execute(
                    "UPDATE connections SET password = NULL, old_password = NULL, send_salt = NULL "
                    "WHERE ip = ? AND port = ?", (ip, port))
                return
            new = self._enc(password, _conn_aad("password", ip, port))
            row = conn.execute("SELECT password, old_password FROM connections WHERE ip = ? AND port = ?",
                               (ip, port)).fetchone()
            if row is None:
                return
            current = self._dec_text(row[0], _conn_aad("password", ip, port))
            old = row[1]
            if current and current != password:
                old = self._enc(current, _conn_aad("old_password", ip, port))
            conn.execute(
                "UPDATE connections SET password = ?, old_password = ?, send_salt = ? "
                "WHERE ip = ? AND port = ?", (new, old, os.urandom(16), ip, port))

    def forget_old_password(self, ip: str, port: int) -> None:
        with self._connect() as conn:
            conn.execute("UPDATE connections SET old_password = NULL WHERE ip = ? AND port = ?", (ip, port))

    def delete_connection(self, ip: str, port: int) -> None:
        with self._connect() as conn:
            conn.execute("DELETE FROM connections WHERE ip = ? AND port = ?", (ip, port))

    def endpoint(self, key: str) -> tuple[str, int] | None:
        """The (ip, port) saved for the connection whose key is `key`, exactly as stored;
        None if there is none. Keys are never parsed: rows saved by 2.3.1 and older were
        not validated ("MyPC", "my host", port 70000) and are matched as they are."""
        with self._connect() as conn:
            rows = conn.execute("SELECT ip, port FROM connections ORDER BY id").fetchall()
        return next(((ip, int(port)) for ip, port in rows if format_key(ip, int(port)) == key), None)

    def key_for_peer(self, peer: str) -> str | None:
        """The key of the first contact (by id) with this address."""
        with self._connect() as conn:
            row = conn.execute(
                "SELECT ip, port FROM connections WHERE ip = ? ORDER BY id LIMIT 1", (peer,)
            ).fetchone()
        return format_key(row[0], int(row[1])) if row else None

    # Messages
    def save_message(self, msg: Message) -> int:
        text = self._enc(msg.text, _msg_aad("message", msg.timestamp, msg.ip, msg.port, msg.direction))
        payload = None
        if msg.payload is not None:
            payload = self._enc(
                msg.payload, _msg_aad("payload", msg.timestamp, msg.ip, msg.port, msg.direction))
        with self._connect() as conn:
            cur = conn.execute(
                "INSERT INTO messages (timestamp, ip, port, message, delivery_status, direction, payload, "
                "peer) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (msg.timestamp, msg.ip, msg.port, text, msg.status, msg.direction, payload,
                 msg.peer or msg.ip),
            )
            return int(cur.lastrowid)

    def messages(self, peer: str | None = None, limit: int = 100) -> list[Message]:
        """The newest `limit` messages (optionally for one peer), oldest first."""
        where, args = ("WHERE peer = ?", (peer,)) if peer is not None else ("", ())
        with self._connect() as conn:
            rows = conn.execute(
                f"SELECT {_MSG_COLS} FROM messages {where} ORDER BY timestamp DESC, id DESC LIMIT ?",
                (*args, limit),
            ).fetchall()
        return [self._to_message(r) for r in reversed(rows)]

    def search_messages(self, needle: str, peer: str | None = None,
                        limit: int = LOG_SEARCH_LIMIT) -> tuple[list[Message], int]:
        """The newest `limit` messages (oldest first) of the view whose decrypted text contains
        `needle` (case-insensitive), and the total number of matches."""
        needle = needle.strip().casefold()
        if not needle:
            return [], 0
        where, args = ("WHERE peer = ?", (peer,)) if peer is not None else ("", ())
        found: list[Message] = []
        total = 0
        with self._connect() as conn:
            cur = conn.execute(
                f"SELECT {_MSG_COLS} FROM messages {where} ORDER BY timestamp DESC, id DESC", args)
            for row in cur:
                id_, ts, ip, port, text, status, direction, _payload, row_peer = row
                if status == "undecrypted" or not text:
                    continue
                port = int(port)
                shown = self._dec_text(text, _msg_aad("message", ts, ip, port, direction))
                if shown is None or needle not in shown.casefold():
                    continue  # unreadable text never matches (not even the placeholder)
                total += 1
                if len(found) < limit:
                    found.append(Message(ts, ip, port, shown, direction, status or "success", id_,
                                         None, row_peer or ip))
        found.reverse()
        return found, total

    def view_version(self, peer: str | None) -> tuple[int, int, int]:
        """(newest id, row count, undecrypted count) of the view; changes whenever a row is added,
        deleted or resolved (an undecrypted row becoming readable)."""
        where, args = ("WHERE peer = ?", (peer,)) if peer is not None else ("", ())
        with self._connect() as conn:
            top, count, undec = conn.execute(
                "SELECT COALESCE(MAX(id), 0), COUNT(*), "
                f"COALESCE(SUM(delivery_status = 'undecrypted'), 0) FROM messages {where}",
                args).fetchone()
        return int(top), int(count), int(undec)

    def undecrypted_messages(self, peers: list[str]) -> list[Message]:
        """Undecrypted messages whose peer is any of `peers`."""
        if not peers:
            return []
        marks = ", ".join("?" * len(peers))
        with self._connect() as conn:
            rows = conn.execute(
                f"SELECT {_MSG_COLS} FROM messages WHERE peer IN ({marks}) "
                "AND delivery_status = 'undecrypted' ORDER BY timestamp, id", tuple(peers)).fetchall()
        return [self._to_message(r) for r in rows]

    def resolve_message(self, msg_id: int, text: str, port: int, peer: str) -> None:
        """Store the decrypted text of an undecrypted message that came from `port`,
        and file it under `peer` (any other row is left as it is)."""
        with self._connect() as conn:
            row = conn.execute("SELECT timestamp, ip, direction FROM messages "
                               "WHERE id = ? AND delivery_status = 'undecrypted'", (msg_id,)).fetchone()
            if row is None:
                return
            ts, ip, direction = row
            conn.execute(
                "UPDATE messages SET port = ?, peer = ?, message = ?, delivery_status = 'success', "
                "payload = NULL "
                "WHERE id = ? AND delivery_status = 'undecrypted'",
                (port, peer, self._enc(text, _msg_aad("message", ts, ip, port, direction)), msg_id))

    def delete_message(self, msg_id: int) -> None:
        """Delete one undecrypted message (a replay found on retry); any other row is kept."""
        with self._connect() as conn:
            conn.execute("DELETE FROM messages WHERE id = ? AND delivery_status = 'undecrypted'", (msg_id,))

    def delete_messages_for_peer(self, peer: str) -> int:
        with self._connect() as conn:
            return conn.execute("DELETE FROM messages WHERE peer = ?", (peer,)).rowcount

    # Seen ids (replay protection)
    def is_seen(self, msg_id: str) -> bool:
        with self._connect() as conn:
            return conn.execute("SELECT 1 FROM seen_ids WHERE id = ?", (msg_id,)).fetchone() is not None

    def add_seen(self, msg_id: str, at: str) -> None:
        with self._connect() as conn:
            conn.execute("INSERT OR IGNORE INTO seen_ids (id, at) VALUES (?, ?)", (msg_id, at))

    def prune_seen(self, before: str) -> int:
        with self._connect() as conn:
            return conn.execute("DELETE FROM seen_ids WHERE at < ?", (before,)).rowcount

    def reset_encrypted_data(self) -> None:
        """Forgotten lock password: drop everything the data key protected.

        If the deletes fail nothing changes and the error is raised. Once they are
        committed the vault is closed (its key can't be unwrapped any more), and a
        failure to scrub the file afterwards raises ResetScrubError."""
        with self._connect() as conn:
            conn.execute("PRAGMA secure_delete = ON")
            conn.execute("DELETE FROM messages")
            conn.execute("DELETE FROM seen_ids")
            conn.execute("UPDATE connections SET nickname = NULL, password = NULL, "
                         "old_password = NULL, send_salt = NULL")
            conn.execute("DELETE FROM settings WHERE key = ?", (DB_KEY_SETTING,))
        self.vault = None
        try:
            self._vacuum()
        except Exception as e:  # e.g. a full disk: VACUUM needs room for a copy
            raise ResetScrubError(str(e)) from e

    def _vacuum(self) -> None:
        """Rewrite the file so the old ciphertext does not linger in free pages."""
        vacuum = sqlite3.connect(self.db_path, isolation_level=None)
        try:
            vacuum.execute("VACUUM")
        finally:
            vacuum.close()

    # Settings
    def get_setting(self, key: str, default: str | None = None) -> str | None:
        with self._connect() as conn:
            row = conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
        return row[0] if row else default

    def delete_setting(self, key: str) -> None:
        with self._connect() as conn:
            conn.execute("DELETE FROM settings WHERE key = ?", (key,))

    def set_setting(self, key: str, value: str) -> None:
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO settings (key, value) VALUES (?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (key, value),
            )
