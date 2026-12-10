"""All SQLite access for the chat app."""
import base64
import datetime
import os
import shutil
import sqlite3
from collections import OrderedDict
from collections.abc import Callable, Iterable, Iterator
from contextlib import contextmanager, suppress
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Literal, NamedTuple

from chatter.address import format_key
from chatter.auth import IDLE_KEY
from chatter.config import TIME_FORMAT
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
    auto_delete_days: int = 0  # messages older than this many days are deleted; 0 = never
    auto_files_day: str = ""  # the day (YYYY-MM-DD) auto_files_count counts files on
    auto_files_count: int = 0  # files this contact sent that were downloaded automatically that day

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
class FileInfo:
    """A file sent or received, carried by a message row. Its bytes are never in the row:
    a received file is encrypted under `key` in files/<disk>; a sent one is read from `path`."""
    id: str
    name: str
    size: int
    sha256: str
    mime: str = "application/octet-stream"
    thumb: bytes | None = None
    state: str = "offered"
    reason: str = ""
    key: bytes | None = None  # per-file storage key
    disk: str = ""  # the name of the stored file in files/
    path: str = ""  # the sender's original file
    mtime_ns: int = 0  # its modification time when offered (a change fails the transfer)
    offered_at: str = ""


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
    keep: bool = False  # never auto-deleted (Delete Logs and Erase still remove it)
    file: FileInfo | None = None  # a file message: its text is the file name


class ResetScrubError(Exception):
    """The reset deleted the encrypted data but could not scrub the file afterwards."""


V1_NOTE_SETTING = "v1_backup"
UNREADABLE_TEXT = "[unreadable]"
LOG_SEARCH_LIMIT = 500  # the most matches the log search shows
MESSAGE_CACHE_SIZE = 5000  # decrypted messages kept by row id (the least recently used go first)
MAX_AUTO_DELETE_DAYS = 3650
AUTO_DELETE_UNKNOWN_KEY = "auto_delete_unknown_days"  # the Unknown senders rule (0 = never)
AUTO_DELETE_BATCH = 1000  # message rows one delete_expired call looks at
FILE_AUTO_MB_KEY = "file_auto_mb"  # files up to this many MB from contacts download by themselves
FILE_DAILY_KEY = "file_daily_auto"  # at most this many such downloads per contact per day
DEFAULT_AUTO_MB = 200
DEFAULT_DAILY_AUTO = 10
MAX_AUTO_MB = 100_000
MAX_DAILY_AUTO = 1000

_CONTACTS = "connections2"
_SEEN = "seen2"
_MESSAGES = "messages2"
# The 2.5 tables (readable addresses and times), converted at the first unlock (chatter.upgrade).
LEGACY_TABLES = ("connections", "messages", "seen_ids")

# Contacts, messages and seen ids are sealed rows (chatter.rows): an opaque fingerprint to look
# a row up by, and one encrypted blob holding everything else, bound to its table, id and
# fingerprint. A message's fingerprint is its peer's, so one contact's history is one lookup.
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
CREATE TABLE IF NOT EXISTS messages2 (
    id INTEGER PRIMARY KEY,
    peer_fp TEXT,
    data TEXT
);
CREATE INDEX IF NOT EXISTS messages2_peer ON messages2 (peer_fp);
CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT
);
"""


def _contact_data(c: Connection) -> dict:
    return {"ip": c.ip, "port": c.port, "color": c.color, "nickname": c.nickname,
            "password": c.password, "old_password": c.old_password,
            "send_salt": base64.b64encode(c.send_salt).decode("ascii"),
            "pw_unreadable": c.password_unreadable, "auto_delete_days": c.auto_delete_days,
            "auto_files_day": c.auto_files_day, "auto_files_count": c.auto_files_count}


def _valid_days(value: object) -> int:
    """`value` when it is a whole number of days auto-delete accepts, else 0 (never)."""
    if isinstance(value, int) and not isinstance(value, bool) and 0 <= value <= MAX_AUTO_DELETE_DAYS:
        return value
    return 0


def _whole(value: object, low: int, high: int, default: int = 0) -> int:
    """`value` when it is a whole number from `low` to `high`, else `default`."""
    if isinstance(value, int) and not isinstance(value, bool) and low <= value <= high:
        return value
    return default


def _file_data(f: FileInfo) -> dict:
    def b64(raw: bytes | None) -> str | None:
        return base64.b64encode(raw).decode("ascii") if raw is not None else None

    return {"id": f.id, "name": f.name, "size": f.size, "sha256": f.sha256, "mime": f.mime,
            "thumb": b64(f.thumb), "state": f.state, "reason": f.reason, "key": b64(f.key),
            "disk": f.disk, "path": f.path, "mtime_ns": f.mtime_ns, "offered_at": f.offered_at}


def _file_from(data: object) -> FileInfo | None:
    """The FileInfo an opened row holds; None when it is missing or malformed (the row still opens)."""
    if not isinstance(data, dict):
        return None
    try:
        thumb, key = data.get("thumb"), data.get("key")
        strings = [data[k] for k in ("id", "name", "sha256")]
        size, mtime_ns = data["size"], data.get("mtime_ns", 0)
        if not all(isinstance(s, str) for s in strings):
            return None
        if any(isinstance(n, bool) or not isinstance(n, int) for n in (size, mtime_ns)):
            return None
        extras = {k: data.get(k, default) for k, default in (
            ("mime", "application/octet-stream"), ("state", "offered"), ("reason", ""), ("disk", ""),
            ("path", ""), ("offered_at", ""))}
        if not all(isinstance(v, str) for v in extras.values()):
            return None
        return FileInfo(strings[0], strings[1], size, strings[2], extras["mime"],
                        base64.b64decode(thumb, validate=True) if thumb is not None else None,
                        extras["state"], extras["reason"],
                        base64.b64decode(key, validate=True) if key is not None else None,
                        extras["disk"], extras["path"], mtime_ns, extras["offered_at"])
    except (KeyError, TypeError, ValueError):  # ValueError covers bad base64
        return None


def _check_days(days: int) -> None:
    if _valid_days(days) != days:
        raise ValueError(f"auto-delete days must be a whole number from 0 to {MAX_AUTO_DELETE_DAYS}")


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
                      password_unreadable=bool(data.get("pw_unreadable", False)),
                      auto_delete_days=_valid_days(data.get("auto_delete_days", 0)),
                      auto_files_day=str(data.get("auto_files_day") or ""),
                      auto_files_count=_whole(data.get("auto_files_count"), 0, MAX_DAILY_AUTO * 1000))


class _Opened(NamedTuple):
    """A decrypted message row. `readable` is False when its text could not be read: the
    message then shows UNREADABLE_TEXT, and never matches a search."""
    message: Message
    readable: bool


def _message_data(m: Message, readable: bool = True) -> dict:
    """The blob of a message; its text is null when it is unreadable."""
    payload = base64.b64encode(m.payload).decode("ascii") if m.payload is not None else None
    return {"ts": m.timestamp, "ip": m.ip, "port": m.port, "peer": m.peer or m.ip, "dir": m.direction,
            "status": m.status or "success", "text": m.text if readable else None, "payload": payload,
            "keep": m.keep, "file": _file_data(m.file) if m.file is not None else None}


def _message_from(row_id: int, data: dict) -> _Opened | None:
    """The message an opened row holds (missing keys read as their defaults, a missing or
    null text as unreadable, a bad payload as none); None when it has no time or sender."""
    ts, ip = data.get("ts"), data.get("ip")
    try:
        port = int(data["port"])
    except (KeyError, TypeError, ValueError):
        return None
    if not isinstance(ts, str) or not isinstance(ip, str):
        return None
    payload = data.get("payload")
    try:
        raw = base64.b64decode(payload, validate=True) if payload is not None else None
    except (TypeError, ValueError):  # ValueError covers bad base64
        raw = None
    text = data.get("text")
    readable = isinstance(text, str)
    direction: Literal["in", "out"] = "out" if data.get("dir") == "out" else "in"
    message = Message(ts, ip, port, text if readable else UNREADABLE_TEXT, direction,
                      str(data.get("status") or "success"), row_id, raw, str(data.get("peer") or ip),
                      data.get("keep") is True, _file_from(data.get("file")))
    return _Opened(message, readable)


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


def v1_backups(db_path: Path) -> list[Path]:
    """The unencrypted v1 databases set_aside_v1 left next to the database, sorted."""
    return sorted(Path(db_path).parent.glob("chat_app-v1-unencrypted*.db"))


def delete_v1_backups(db_path: Path) -> list[str]:
    """Delete the v1 backups next to the database (Erase everything); one description per
    file that could not be deleted."""
    problems = []
    for path in v1_backups(db_path):
        try:
            path.unlink(missing_ok=True)
        except OSError as e:
            problems.append(f"Couldn't delete {path.name}: {e}")
    return problems


class ChatStore:
    def __init__(self, db_path: Path):
        self.db_path = Path(db_path)
        # Moves on whenever message rows change in place or go, so view_version changes even
        # when the newest id and the row count come out the same.
        self._generation = 0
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
        self._message_cache: OrderedDict[int, _Opened | None] = OrderedDict()
        self._generation += 1  # what can be read may have changed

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

    def open(self, vault: Vault) -> str | None:
        """Open the vault, converting a 2.5 database first (chatter.upgrade). Returns the notice
        for the log when it converted (UPGRADED, or UPGRADE_SCRUB when only the scrub failed),
        else None. A failed conversion changes nothing, leaves the vault closed and raises
        UpgradeError."""
        from chatter import upgrade  # here, not at the top: it builds on this module's helpers

        converted = upgrade.convert(self.db_path, vault)
        self.vault = vault
        if not converted:
            return None
        try:
            self._vacuum()  # the old readable rows must not linger in free pages
        except Exception as e:  # e.g. a full disk: VACUUM needs room for a copy
            return upgrade.UPGRADE_SCRUB.format(error=e)
        return upgrade.UPGRADED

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

    # Sealed message rows: peer_fp is the fingerprint of the peer the message is filed under.
    @staticmethod
    def _peer_fp(rows: RowCipher, peer: str) -> str:
        return rows.fingerprint("peer", peer)

    def _peer_where(self, rows: RowCipher, peer: str | None) -> tuple[str, tuple[str, ...]]:
        return ("WHERE peer_fp = ?", (self._peer_fp(rows, peer),)) if peer is not None else ("", ())

    def _open_message(self, rows: RowCipher, row_id: int, fp: str, blob: str | None) -> _Opened | None:
        """The message a row holds, decrypted once and then kept by id until the row changes
        or the vault does; None when it won't open."""
        cache = self._message_cache
        if row_id in cache:
            cache.move_to_end(row_id)
            return cache[row_id]
        data = rows.open(_MESSAGES, row_id, fp, blob)
        opened = _message_from(row_id, data) if data is not None else None
        cache[row_id] = opened
        if len(cache) > MESSAGE_CACHE_SIZE:
            cache.popitem(last=False)
        return opened

    def _open_messages(self, rows: RowCipher, found: Iterable[tuple[int, str, str]]) -> Iterator[_Opened]:
        """The messages of these (id, peer_fp, data) rows in the same order, skipping rows
        that won't open."""
        for row_id, fp, blob in found:
            opened = self._open_message(rows, row_id, fp, blob)
            if opened is not None:
                yield opened

    def _peek_message(self, rows: RowCipher, row_id: int, fp: str, blob: str | None) -> _Opened | None:
        """Like _open_message, but a row that is not cached stays out of the cache: a pass over
        the whole table must not push out the rows the log shows."""
        if row_id in self._message_cache:
            return self._message_cache[row_id]
        data = rows.open(_MESSAGES, row_id, fp, blob)
        return _message_from(row_id, data) if data is not None else None

    @staticmethod
    def _insert_message(conn: sqlite3.Connection, rows: RowCipher, msg: Message,
                        readable: bool = True) -> int:
        """Insert (peer_fp, '') for the id, then seal the blob under it; returns the id."""
        fp = ChatStore._peer_fp(rows, msg.peer or msg.ip)
        cur = conn.execute(f"INSERT INTO {_MESSAGES} (peer_fp, data) VALUES (?, '')", (fp,))
        row_id = int(cur.lastrowid)
        conn.execute(f"UPDATE {_MESSAGES} SET data = ? WHERE id = ?",
                     (rows.seal(_MESSAGES, row_id, fp, _message_data(msg, readable)), row_id))
        return row_id

    def _find_message(self, conn: sqlite3.Connection, rows: RowCipher, msg_id: int) -> _Opened | None:
        row = conn.execute(f"SELECT peer_fp, data FROM {_MESSAGES} WHERE id = ?", (msg_id,)).fetchone()
        return self._open_message(rows, msg_id, row[0], row[1]) if row is not None else None

    @contextmanager
    def _message_write(self) -> Iterator[tuple[sqlite3.Connection, RowCipher, list[int]]]:
        """A transaction that changes or deletes message rows. The ids the caller adds to the
        list leave the cache afterwards, and the generation moves on."""
        rows = self._cipher()
        changed: list[int] = []
        try:
            with self._connect() as conn:
                yield conn, rows, changed
        finally:
            if changed:
                for row_id in changed:
                    self._message_cache.pop(row_id, None)
                self._generation += 1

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

    def set_auto_delete(self, ip: str, port: int, days: int) -> None:
        """Delete this contact's messages older than `days` days (0 = never); ValueError
        outside 0..MAX_AUTO_DELETE_DAYS."""
        _check_days(days)
        self._update_contact(ip, port, lambda c: replace(c, auto_delete_days=days))

    def note_auto_file(self, ip: str, port: int, day: str) -> None:
        """Count one automatic file download from this contact on `day` (YYYY-MM-DD): the
        count starts again at 1 when the saved day differs."""
        self._update_contact(ip, port, lambda c: replace(
            c, auto_files_day=day, auto_files_count=c.auto_files_count + 1 if c.auto_files_day == day else 1))

    def delete_connection(self, ip: str, port: int) -> None:
        with self._contact_write() as (conn, rows):
            conn.execute("PRAGMA secure_delete = ON")  # before the DELETE opens the transaction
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
        """Save a message (filed under its peer, or its ip when that is empty); returns its id."""
        rows = self._cipher()
        with self._connect() as conn:
            row_id = self._insert_message(conn, rows, msg)
        self._message_cache.pop(row_id, None)  # ids come back once the newest row is deleted
        return row_id

    def message(self, row_id: int) -> Message | None:
        """The message in this row; None when it is gone, won't open, or the vault is locked."""
        rows = self._rows
        if rows is None:
            return None
        with self._connect() as conn:
            opened = self._find_message(conn, rows, row_id)
        return opened.message if opened is not None else None

    def update_file(self, row_id: int, file: FileInfo) -> Message | None:
        """Seal `file` into this file row, everything else (text, keep, ...) unchanged; None
        when the row is gone or is not a file."""
        with self._message_write() as (conn, rows, changed):
            row = conn.execute(f"SELECT peer_fp, data FROM {_MESSAGES} WHERE id = ?", (row_id,)).fetchone()
            current = self._open_message(rows, row_id, row[0], row[1]) if row is not None else None
            if current is None or current.message.file is None:
                return None
            updated = replace(current.message, file=file)
            conn.execute(f"UPDATE {_MESSAGES} SET data = ? WHERE id = ?",
                         (rows.seal(_MESSAGES, row_id, row[0], _message_data(updated, current.readable)),
                          row_id))
            changed.append(row_id)
        return updated

    def file_messages(self) -> list[Message]:
        """Every file message in id order; [] while locked. Does not fill the cache."""
        rows = self._rows
        if rows is None:
            return []
        with self._connect() as conn:
            found = conn.execute(f"SELECT id, peer_fp, data FROM {_MESSAGES} ORDER BY id").fetchall()
        peeked = (self._peek_message(rows, row_id, fp, blob) for row_id, fp, blob in found)
        return [o.message for o in peeked if o is not None and o.message.file is not None]

    # Stored files: encrypted received files live in files/ next to the database.
    @property
    def files_dir(self) -> Path:
        return self.db_path.parent / "files"

    def stored_path(self, name: str) -> Path:
        return self.files_dir / name

    def _remove_stored(self, disks: Iterable[str]) -> None:
        """Delete stored files after the rows that named them are gone; best effort, because
        sweep_files picks up whatever is left."""
        for disk in disks:
            if disk:
                with suppress(OSError):
                    self.stored_path(disk).unlink(missing_ok=True)

    def sweep_files(self) -> int:
        """Delete every file in files/ that no file row names (errors are ignored and retried
        at the next sweep); returns how many went. Does nothing while locked."""
        if self._rows is None:
            return 0
        try:
            stored = [p for p in self.files_dir.iterdir() if p.is_file()]
        except OSError:  # no files/ yet
            return 0
        if not stored:  # the usual case: don't decrypt every file row on the Tk thread for nothing
            return 0
        keep = {m.file.disk for m in self.file_messages() if m.file is not None}
        deleted = 0
        for path in (p for p in stored if p.name not in keep):
            try:
                path.unlink()
                deleted += 1
            except OSError:
                pass
        return deleted

    # Settings for automatic downloads
    def file_settings(self) -> tuple[int, int]:
        """(largest file in MB that downloads by itself, downloads per contact per day);
        a missing or bad setting reads as its default."""
        def read(key: str, high: int, default: int) -> int:
            try:
                return _whole(int(self.get_setting(key, "") or ""), 0, high, default)
            except ValueError:
                return default

        return (read(FILE_AUTO_MB_KEY, MAX_AUTO_MB, DEFAULT_AUTO_MB),
                read(FILE_DAILY_KEY, MAX_DAILY_AUTO, DEFAULT_DAILY_AUTO))

    def set_file_settings(self, auto_mb: int, daily: int) -> None:
        """ValueError unless 0 <= auto_mb <= MAX_AUTO_MB and 0 <= daily <= MAX_DAILY_AUTO."""
        if _whole(auto_mb, 0, MAX_AUTO_MB, -1) < 0 or _whole(daily, 0, MAX_DAILY_AUTO, -1) < 0:
            raise ValueError(f"file settings must be 0..{MAX_AUTO_MB} MB and 0..{MAX_DAILY_AUTO} a day")
        self.set_setting(FILE_AUTO_MB_KEY, str(auto_mb))
        self.set_setting(FILE_DAILY_KEY, str(daily))

    def messages(self, peer: str | None = None, limit: int = 100) -> list[Message]:
        """The newest `limit` messages in save order (optionally for one peer), oldest first;
        [] while locked. A row that won't open is skipped."""
        rows = self._rows
        if rows is None:
            return []
        where, args = self._peer_where(rows, peer)
        with self._connect() as conn:
            found = conn.execute(
                f"SELECT id, peer_fp, data FROM {_MESSAGES} {where} ORDER BY id DESC LIMIT ?",
                (*args, limit)).fetchall()
        return [opened.message for opened in self._open_messages(rows, reversed(found))]

    def search_messages(self, needle: str, peer: str | None = None,
                        limit: int = LOG_SEARCH_LIMIT) -> tuple[list[Message], int]:
        """The newest `limit` messages (oldest first) of the view whose decrypted text contains
        `needle` (case-insensitive), and the total number of matches; nothing while locked."""
        rows = self._rows
        needle = needle.strip().casefold()
        if rows is None or not needle:
            return [], 0
        where, args = self._peer_where(rows, peer)
        found: list[Message] = []
        total = 0
        with self._connect() as conn:
            cur = conn.execute(f"SELECT id, peer_fp, data FROM {_MESSAGES} {where} ORDER BY id DESC", args)
            for opened in self._open_messages(rows, cur):
                m = opened.message
                # Unreadable text never matches (not even the placeholder), nor an undecrypted frame.
                if not opened.readable or m.status == "undecrypted" or needle not in m.text.casefold():
                    continue
                total += 1
                if len(found) < limit:
                    found.append(replace(m, payload=None))
        found.reverse()
        return found, total

    def view_version(self, peer: str | None) -> tuple[int, int, int]:
        """(newest id, row count, generation) of the view; changes whenever a row is added,
        changed (resolved) or deleted."""
        rows = self._rows
        if rows is None:
            return 0, 0, self._generation
        where, args = self._peer_where(rows, peer)
        with self._connect() as conn:
            top, count = conn.execute(
                f"SELECT COALESCE(MAX(id), 0), COUNT(*) FROM {_MESSAGES} {where}", args).fetchone()
        return int(top), int(count), self._generation

    def undecrypted_messages(self, peers: list[str]) -> list[Message]:
        """Undecrypted messages whose peer is any of `peers`, in save order; [] while locked."""
        rows = self._rows
        if rows is None or not peers:
            return []
        marks = ", ".join("?" * len(peers))
        with self._connect() as conn:
            found = conn.execute(
                f"SELECT id, peer_fp, data FROM {_MESSAGES} WHERE peer_fp IN ({marks}) ORDER BY id",
                tuple(self._peer_fp(rows, p) for p in peers)).fetchall()
        return [o.message for o in self._open_messages(rows, found) if o.message.status == "undecrypted"]

    def resolve_message(self, msg_id: int, text: str, port: int, peer: str) -> None:
        """Store the decrypted text of an undecrypted message that came from `port`,
        and file it under `peer` (any other row is left as it is)."""
        with self._message_write() as (conn, rows, changed):
            current = self._find_message(conn, rows, msg_id)
            if current is None or current.message.status != "undecrypted":
                return
            resolved = replace(current.message, port=port, peer=peer, text=text, status="success",
                               payload=None)
            fp = self._peer_fp(rows, peer)
            conn.execute(f"UPDATE {_MESSAGES} SET peer_fp = ?, data = ? WHERE id = ?",
                         (fp, rows.seal(_MESSAGES, msg_id, fp, _message_data(resolved)), msg_id))
            changed.append(msg_id)

    def set_keep(self, msg_id: int, keep: bool) -> None:
        """Mark a message to be kept (or not) by auto-delete; nothing if the row is missing or
        won't open. An unreadable message stays unreadable (its text stays null)."""
        with self._message_write() as (conn, rows, changed):
            row = conn.execute(f"SELECT peer_fp, data FROM {_MESSAGES} WHERE id = ?", (msg_id,)).fetchone()
            current = self._open_message(rows, msg_id, row[0], row[1]) if row is not None else None
            if current is None:
                return
            fp = row[0]
            data = _message_data(replace(current.message, keep=keep), current.readable)
            conn.execute(f"UPDATE {_MESSAGES} SET data = ? WHERE id = ?",
                         (rows.seal(_MESSAGES, msg_id, fp, data), msg_id))
            changed.append(msg_id)

    def count_kept(self, peer: str) -> int:
        """How many of this peer's messages are marked to keep; 0 while locked."""
        rows = self._rows
        if rows is None:
            return 0
        where, args = self._peer_where(rows, peer)
        with self._connect() as conn:
            found = conn.execute(f"SELECT id, peer_fp, data FROM {_MESSAGES} {where}", args).fetchall()
        return sum(o.message.keep for o in self._open_messages(rows, found))

    def delete_message(self, msg_id: int) -> None:
        """Delete one undecrypted message (a replay found on retry); any other row is kept."""
        with self._message_write() as (conn, rows, changed):
            current = self._find_message(conn, rows, msg_id)
            if current is not None and current.message.status == "undecrypted":
                conn.execute("PRAGMA secure_delete = ON")  # before the DELETE opens the transaction
                conn.execute(f"DELETE FROM {_MESSAGES} WHERE id = ?", (msg_id,))
                changed.append(msg_id)

    def delete_messages(self, ids: Iterable[int]) -> int:
        """Delete the given message rows, and the stored files of deleted file messages; returns
        how many rows went. Keep is read from each stored row: kept rows, rows that won't open
        (so can't be known to be unkept) and ids that no longer exist are left."""
        disks: list[str] = []
        with self._message_write() as (conn, rows, changed):
            for msg_id in dict.fromkeys(ids):
                current = self._find_message(conn, rows, msg_id)
                if current is None or current.message.keep:
                    continue
                changed.append(msg_id)
                if current.message.file is not None:
                    disks.append(current.message.file.disk)
            if changed:
                conn.execute("PRAGMA secure_delete = ON")  # before the DELETE opens the transaction
                conn.executemany(f"DELETE FROM {_MESSAGES} WHERE id = ?", [(i,) for i in changed])
        self._remove_stored(disks)
        return len(changed)

    def delete_messages_for_peer(self, peer: str) -> int:
        """Delete every message filed under `peer`, and the stored files of its file messages."""
        disks: list[str] = []
        with self._message_write() as (conn, rows, changed):
            fp = self._peer_fp(rows, peer)
            found = conn.execute(f"SELECT id, data FROM {_MESSAGES} WHERE peer_fp = ?", (fp,)).fetchall()
            changed.extend(row_id for row_id, _ in found)
            for row_id, blob in found:
                opened = self._peek_message(rows, row_id, fp, blob)
                if opened is not None and opened.message.file is not None:
                    disks.append(opened.message.file.disk)
            conn.execute("PRAGMA secure_delete = ON")  # before the DELETE opens the transaction
            conn.execute(f"DELETE FROM {_MESSAGES} WHERE peer_fp = ?", (fp,))
        self._remove_stored(disks)
        return len(changed)

    # Auto-delete
    def unknown_auto_delete_days(self) -> int:
        """The Unknown senders rule: messages no contact owns go after this many days (0 = never)."""
        text = self.get_setting(AUTO_DELETE_UNKNOWN_KEY, "") or ""
        try:
            return _valid_days(int(text))
        except ValueError:
            return 0

    def set_unknown_auto_delete_days(self, days: int) -> None:
        _check_days(days)
        self.set_setting(AUTO_DELETE_UNKNOWN_KEY, str(days))

    def delete_expired(self, now: datetime.datetime, after_id: int = 0,
                       batch: int = AUTO_DELETE_BATCH) -> tuple[int | None, int]:
        """Look at up to `batch` message rows after `after_id` (in id order) and delete those
        older than their rule's days: the contact whose key is format_key(peer, port), else the
        first contact (by id) with that address, else Unknown senders. Kept messages, rows whose
        time doesn't parse and rows that won't open stay. Returns (the last id looked at, or
        None when no rows are left, how many were deleted). Deleted rows are scrubbed."""
        contacts = self._cached_contacts()
        unknown = self.unknown_auto_delete_days()
        by_key = {c.key: c.auto_delete_days for c in contacts}
        by_address: dict[str, int] = {}
        for c in contacts:
            by_address.setdefault(c.ip, c.auto_delete_days)
        disks: list[str] = []
        with self._message_write() as (conn, rows, changed):
            found = conn.execute(
                f"SELECT id, peer_fp, data FROM {_MESSAGES} WHERE id > ? ORDER BY id LIMIT ?",
                (after_id, batch)).fetchall()
            expired = []
            for row_id, fp, blob in found:
                opened = self._peek_message(rows, row_id, fp, blob)
                if opened is None or opened.message.keep:
                    continue
                m = opened.message
                days = by_key.get(format_key(m.peer, m.port))
                if days is None:
                    days = by_address.get(m.peer, unknown)
                if not days:
                    continue
                try:
                    sent = datetime.datetime.strptime(m.timestamp, TIME_FORMAT)
                except ValueError:
                    continue
                if sent < now - datetime.timedelta(days=days):
                    expired.append(row_id)
                    if m.file is not None:
                        disks.append(m.file.disk)
            if expired:
                conn.execute("PRAGMA secure_delete = ON")  # before the DELETE opens the transaction
                conn.executemany(f"DELETE FROM {_MESSAGES} WHERE id = ?", [(i,) for i in expired])
                changed.extend(expired)
        self._remove_stored(disks)
        last = found[-1][0] if len(found) == batch else None
        return last, len(expired)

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
        included, and any 2.5 tables never converted; every setting but the wrapped key
        is kept.

        If the deletes fail nothing changes and the error is raised. Once they are
        committed the vault is closed (its key can't be unwrapped any more), and a
        failure to scrub the file afterwards raises ResetScrubError."""
        with self._connect() as conn:
            conn.execute("PRAGMA secure_delete = ON")
            conn.execute(f"DELETE FROM {_MESSAGES}")  # opens the transaction the drops below join
            conn.execute(f"DELETE FROM {_SEEN}")
            conn.execute(f"DELETE FROM {_CONTACTS}")
            conn.execute("DELETE FROM settings WHERE key = ?", (DB_KEY_SETTING,))
            for table in LEGACY_TABLES:  # their addresses and times are who/when data too
                conn.execute(f"DROP TABLE IF EXISTS {table}")
        shutil.rmtree(self.files_dir, ignore_errors=True)  # their keys are gone with the rows
        self.vault = None  # also drops the cached contacts and messages
        self._scrub()

    def erase_everything(self, new_vault: Vault, wrapped: str) -> None:
        """Erase everything (unlocked): drop contacts, messages, seen ids, any 2.5 tables and
        every setting but the wrapped key and the idle-lock minutes, and store `wrapped` (the
        fresh `new_vault`'s key) in place of the old one, so the old key is gone.

        If the deletes fail nothing changes and the error is raised. Once they are committed
        the store uses `new_vault`, and a failure to scrub the file afterwards raises
        ResetScrubError."""
        with self._connect() as conn:
            conn.execute("PRAGMA secure_delete = ON")
            conn.execute(f"DELETE FROM {_MESSAGES}")  # opens the transaction the rest joins
            conn.execute(f"DELETE FROM {_SEEN}")
            conn.execute(f"DELETE FROM {_CONTACTS}")
            for table in LEGACY_TABLES:
                conn.execute(f"DROP TABLE IF EXISTS {table}")
            conn.execute("DELETE FROM settings WHERE key NOT IN (?, ?)", (DB_KEY_SETTING, IDLE_KEY))
            conn.execute("INSERT INTO settings (key, value) VALUES (?, ?) "
                         "ON CONFLICT(key) DO UPDATE SET value = excluded.value", (DB_KEY_SETTING, wrapped))
        shutil.rmtree(self.files_dir, ignore_errors=True)
        self.vault = new_vault  # also drops the cached contacts and messages
        self._scrub()

    def _scrub(self) -> None:
        """VACUUM after a reset or an erase; ResetScrubError when it fails."""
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
