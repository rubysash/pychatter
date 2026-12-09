"""All SQLite access for the chat app."""
import base64
import os
import sqlite3
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Literal

from chatter.address import format_key
from chatter.crypto import DecryptionError
from chatter.rows import RowCipher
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

_CONTACTS = "connections2"
_SEEN = "seen2"

# Contacts and seen ids are sealed rows (chatter.rows): an opaque fingerprint to look a row up
# by, and one encrypted blob holding everything else, bound to its table, id and fingerprint.
_SCHEMA = """
CREATE TABLE IF NOT EXISTS connections2 (
    id INTEGER PRIMARY KEY,
    fp TEXT UNIQUE,
    data TEXT
);
CREATE TABLE IF NOT EXISTS seen2 (
    fp TEXT PRIMARY KEY,
    data TEXT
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
"""

_MSG_COLS = "id, timestamp, ip, port, message, delivery_status, direction, payload, peer"


def _contact_data(c: Connection) -> dict:
    return {"ip": c.ip, "port": c.port, "color": c.color, "nickname": c.nickname,
            "password": c.password, "old_password": c.old_password,
            "send_salt": base64.b64encode(c.send_salt).decode("ascii"),
            "pw_unreadable": c.password_unreadable}


def _contact_from(data: dict) -> Connection | None:
    """The contact an opened row holds (missing keys read as their defaults); None
    when it has no usable address."""
    try:
        ip, port = str(data["ip"]), int(data["port"])
        salt = base64.b64decode(data.get("send_salt", ""), validate=True)
    except (KeyError, TypeError, ValueError):  # ValueError covers bad base64
        return None
    return Connection(ip, port, data.get("color", ""), data.get("nickname", ""), data.get("password", ""),
                      data.get("old_password", ""), salt,
                      password_unreadable=bool(data.get("pw_unreadable", False)))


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
        self.vault = None

    @property
    def vault(self) -> Vault | None:
        return self._vault

    @vault.setter
    def vault(self, vault: Vault | None) -> None:
        """Opening or closing the vault rebuilds the row cipher and drops every cache."""
        self._vault = vault
        self._rows: RowCipher | None = RowCipher(vault) if vault is not None else None
        self._contacts: list[Connection] | None = None

    def _cipher(self) -> RowCipher:
        if self._rows is None:
            raise RuntimeError("database is locked")
        return self._rows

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

    # Sealed contact rows: a write finds the row by fingerprint, inserts (fp, '') to get an id
    # when it is new, then seals the blob under that id, all in one transaction.
    @staticmethod
    def _contact_fp(rows: RowCipher, ip: str, port: int) -> str:
        return rows.fingerprint("conn", format_key(ip, port))

    @staticmethod
    def _find_contact(conn: sqlite3.Connection, rows: RowCipher,
                      fp: str) -> tuple[int | None, Connection | None]:
        """(row id, contact) of the row with this fingerprint: (None, None) when there is
        none, (id, None) when its blob won't open."""
        row = conn.execute(f"SELECT id, data FROM {_CONTACTS} WHERE fp = ?", (fp,)).fetchone()
        if row is None:
            return None, None
        data = rows.open(_CONTACTS, row[0], fp, row[1])
        return row[0], _contact_from(data) if data is not None else None

    @staticmethod
    def _write_contact(conn: sqlite3.Connection, rows: RowCipher, row_id: int | None, fp: str,
                       contact: Connection) -> None:
        if row_id is None:
            cur = conn.execute(f"INSERT INTO {_CONTACTS} (fp, data) VALUES (?, '')", (fp,))
            row_id = int(cur.lastrowid)
        conn.execute(f"UPDATE {_CONTACTS} SET data = ? WHERE id = ?",
                     (rows.seal(_CONTACTS, row_id, fp, _contact_data(contact)), row_id))

    @contextmanager
    def _contact_write(self) -> Iterator[tuple[sqlite3.Connection, RowCipher]]:
        """A transaction that changes contacts; the cached ones are dropped afterwards."""
        rows = self._cipher()
        try:
            with self._connect() as conn:
                yield conn, rows
        finally:
            self._contacts = None

    def _update_contact(self, ip: str, port: int, change: Callable[[Connection], Connection]) -> None:
        """Save `change(contact)` in place of the saved contact; nothing if there is none."""
        with self._contact_write() as (conn, rows):
            fp = self._contact_fp(rows, ip, port)
            row_id, current = self._find_contact(conn, rows, fp)
            if current is not None:
                self._write_contact(conn, rows, row_id, fp, change(current))

    def _cached_contacts(self) -> list[Connection]:
        """The readable contacts in id order, decrypted once and kept until a contact
        write or a vault change; [] while locked. A row that won't open is skipped."""
        rows = self._rows
        if rows is None:
            return []
        if self._contacts is None:
            with self._connect() as conn:
                found = conn.execute(f"SELECT id, fp, data FROM {_CONTACTS} ORDER BY id").fetchall()
            contacts = []
            for row_id, fp, blob in found:
                data = rows.open(_CONTACTS, row_id, fp, blob)
                contact = _contact_from(data) if data is not None else None
                if contact is not None:
                    contacts.append(contact)
            self._contacts = contacts
        return self._contacts

    @staticmethod
    def _insert_seen(conn: sqlite3.Connection, rows: RowCipher, msg_id: str, at: str) -> None:
        fp = rows.fingerprint("seen", msg_id)
        conn.execute(f"INSERT OR IGNORE INTO {_SEEN} (fp, data) VALUES (?, ?)",
                     (fp, rows.seal(_SEEN, 0, fp, {"at": at})))

    def _to_message(self, row: tuple) -> Message:
        id_, ts, ip, port, text, status, direction, payload, peer = row
        port = int(port)
        shown = self._dec_text(text, _msg_aad("message", ts, ip, port, direction)) if text else ""
        raw = self._dec(payload, _msg_aad("payload", ts, ip, port, direction)) if payload else None
        return Message(ts, ip, port, UNREADABLE_TEXT if shown is None else shown, direction,
                       status or "success", id_, raw, peer or ip)

    # Connections
    def connections(self) -> list[Connection]:
        """The saved contacts in id order; [] while locked."""
        return list(self._cached_contacts())

    def connection_colors(self) -> dict[str, str]:
        return {c.key: c.color for c in self._cached_contacts()}

    def connection_names(self) -> dict[str, str]:
        """Nicknames by "ip:port", for connections that have one."""
        return {c.key: c.nickname for c in self._cached_contacts() if c.nickname}

    def save_connection(self, ip: str, port: int, color: str, nickname: str | None = None) -> None:
        """Add or update a connection. A nickname of None keeps the saved one."""
        with self._contact_write() as (conn, rows):
            fp = self._contact_fp(rows, ip, port)
            row_id, current = self._find_contact(conn, rows, fp)
            # A row that won't open is replaced: it was not shown as a contact anyway.
            current = current or Connection(ip, port, color)
            self._write_contact(conn, rows, row_id, fp, replace(
                current, color=color, nickname=current.nickname if nickname is None else nickname))

    def set_nickname(self, ip: str, port: int, nickname: str) -> None:
        self._update_contact(ip, port, lambda c: replace(c, nickname=nickname))

    def set_password(self, ip: str, port: int, password: str) -> None:
        """Set the connection password ("" clears it); the current one becomes the old one."""
        def change(c: Connection) -> Connection:
            if not password:
                return replace(c, password="", old_password="", send_salt=b"", password_unreadable=False)
            old = c.password if c.password and c.password != password else c.old_password
            return replace(c, password=password, old_password=old, send_salt=os.urandom(16),
                           password_unreadable=False)

        self._update_contact(ip, port, change)

    def forget_old_password(self, ip: str, port: int) -> None:
        self._update_contact(ip, port, lambda c: replace(c, old_password=""))

    def delete_connection(self, ip: str, port: int) -> None:
        with self._contact_write() as (conn, rows):
            conn.execute(f"DELETE FROM {_CONTACTS} WHERE fp = ?", (self._contact_fp(rows, ip, port),))

    def endpoint(self, key: str) -> tuple[str, int] | None:
        """The (ip, port) saved for the connection whose key is `key`, exactly as stored;
        None if there is none. Keys are never parsed: rows saved by 2.3.1 and older were
        not validated ("MyPC", "my host", port 70000) and are matched as they are."""
        return next(((c.ip, c.port) for c in self._cached_contacts() if c.key == key), None)

    def key_for_peer(self, peer: str) -> str | None:
        """The key of the first contact (by id) with this address."""
        return next((c.key for c in self._cached_contacts() if c.ip == peer), None)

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
        """False while locked."""
        rows = self._rows
        if rows is None:
            return False
        with self._connect() as conn:
            return conn.execute(f"SELECT 1 FROM {_SEEN} WHERE fp = ?",
                                (rows.fingerprint("seen", msg_id),)).fetchone() is not None

    def add_seen(self, msg_id: str, at: str) -> None:
        """Remember an id (the first `at` is kept)."""
        rows = self._cipher()
        with self._connect() as conn:
            self._insert_seen(conn, rows, msg_id, at)

    def prune_seen(self, before: str) -> int:
        """Forget ids seen before `before`, and rows that won't open; returns how many.
        Each `at` is sealed, so every row is opened (the table holds about 30 days of ids)."""
        rows = self._cipher()
        with self._connect() as conn:
            stale = []
            for fp, blob in conn.execute(f"SELECT fp, data FROM {_SEEN}").fetchall():
                data = rows.open(_SEEN, 0, fp, blob)
                at = data.get("at") if data is not None else None
                if not isinstance(at, str) or at < before:
                    stale.append((fp,))
            conn.executemany(f"DELETE FROM {_SEEN} WHERE fp = ?", stale)
        return len(stale)

    def reset_encrypted_data(self) -> None:
        """Forgotten lock password: drop everything the data key protected, contacts
        included; every setting but the wrapped key is kept.

        If the deletes fail nothing changes and the error is raised. Once they are
        committed the vault is closed (its key can't be unwrapped any more), and a
        failure to scrub the file afterwards raises ResetScrubError."""
        with self._connect() as conn:
            conn.execute("PRAGMA secure_delete = ON")
            conn.execute("DELETE FROM messages")
            conn.execute(f"DELETE FROM {_SEEN}")
            conn.execute(f"DELETE FROM {_CONTACTS}")
            conn.execute("DELETE FROM settings WHERE key = ?", (DB_KEY_SETTING,))
        self.vault = None  # also drops the cached contacts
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
