"""One-time conversion of a 2.5 database to sealed rows, at the first unlock.

2.5 kept addresses, ports, times and colors readable, and encrypted the nickname, the passwords,
the text and the payload one field at a time (Vault.encrypt under the data key, with an AAD that
names the column and the row). The conversion reads every old row the way 2.5 read it, writes it
as a sealed row with the storage helpers, and drops the old tables, all in one transaction with
secure_delete on. If anything fails, nothing has changed and UpgradeError is raised; after a
success the caller scrubs the file (VACUUM)."""
import contextlib
import sqlite3
import traceback
from pathlib import Path

from chatter.crypto import DecryptionError
from chatter.rows import RowCipher
from chatter.storage import LEGACY_TABLES, ChatStore, Connection, Message
from chatter.vault import Vault

UPGRADED = "Your history is now encrypted on disk."
UPGRADE_SCRUB = ("Your history is now encrypted on disk, but old addresses and times may remain in the "
                 "file's free space ({error})")

# Older files lack some of these columns; they read as NULL.
_CONTACT_COLUMNS = ("ip", "port", "color", "nickname", "password", "old_password", "send_salt")
_MESSAGE_COLUMNS = ("timestamp", "ip", "port", "message", "delivery_status", "direction", "payload", "peer")


class UpgradeError(Exception):
    """The conversion failed and changed nothing."""


# 2.5's AAD for an encrypted field (col: nickname, password, old_password / message, payload).
def _conn_aad(col: str, ip: str, port: int) -> bytes:
    return f"connections.{col}|{ip}:{port}".encode()


def _msg_aad(col: str, ts: str, ip: str, port: int, direction: str) -> bytes:
    return f"messages.{col}|{ts}|{ip}:{port}|{direction}".encode()


def needs_upgrade(db_path: Path) -> bool:
    """True if any 2.5 table is still in the file (never creates the file)."""
    db_path = Path(db_path)
    if not db_path.exists():
        return False
    conn = sqlite3.connect(db_path)
    try:
        return bool(_legacy_tables(conn))
    finally:
        conn.close()


def convert(db_path: Path, vault: Vault) -> bool:
    """Convert a 2.5 database with the data key of `vault`; False when there was nothing to
    convert. Any failure raises UpgradeError, with nothing changed."""
    try:
        if not needs_upgrade(db_path):
            return False
        _convert(Path(db_path), vault)
    except Exception as e:
        traceback.print_exc()  # to stderr; a bug in the conversion shouldn't pass for a full disk
        raise UpgradeError(str(e) or type(e).__name__) from e
    return True


def _legacy_tables(conn: sqlite3.Connection) -> list[str]:
    marks = ", ".join("?" * len(LEGACY_TABLES))
    found = {name for (name,) in conn.execute(
        f"SELECT name FROM sqlite_master WHERE type = 'table' AND name IN ({marks})", LEGACY_TABLES)}
    return [table for table in LEGACY_TABLES if table in found]


def _convert(db_path: Path, vault: Vault) -> None:
    conn = sqlite3.connect(db_path, isolation_level=None)  # the transaction is managed here
    # A damaged text cell reads as replacement characters rather than failing every unlock.
    conn.text_factory = lambda raw: raw.decode("utf-8", "replace")
    try:
        conn.execute("PRAGMA secure_delete = ON")  # what the transaction deletes is zeroed
        conn.execute("BEGIN IMMEDIATE")
        tables = _legacy_tables(conn)
        rows = RowCipher(vault)
        if "connections" in tables:
            _convert_contacts(conn, rows, vault)
        if "messages" in tables:
            _convert_messages(conn, rows, vault)
        if "seen_ids" in tables:
            _convert_seen(conn, rows)
        for table in tables:
            conn.execute(f"DROP TABLE {table}")
        conn.execute("COMMIT")
    except BaseException:
        with contextlib.suppress(sqlite3.Error):  # closing rolls back anyway
            conn.rollback()
        raise
    finally:
        conn.close()


def _select(conn: sqlite3.Connection, table: str, columns: tuple[str, ...], order: str) -> sqlite3.Cursor:
    """An old table's `columns` in `order`, NULL for any column the file lacks."""
    present = {row[1] for row in conn.execute(f"PRAGMA table_info({table})")}
    picked = ", ".join(col if col in present else "NULL" for col in columns)
    return conn.execute(f"SELECT {picked} FROM {table} ORDER BY {order}")


def _as_int(value: object) -> int | None:
    """The port as 2.5 read it (int()); None when it has none."""
    try:
        return int(value)
    except (TypeError, ValueError, OverflowError):
        return None


def _field(vault: Vault, field: object, aad: bytes) -> bytes | None:
    """An encrypted field as 2.5 read it: None when it is empty or won't decrypt."""
    if not field or not isinstance(field, str):
        return None
    try:
        return vault.decrypt(field, aad)
    except DecryptionError:
        return None


def _text(vault: Vault, field: object, aad: bytes) -> str | None:
    data = _field(vault, field, aad)
    if data is None:
        return None
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return None


def _convert_contacts(conn: sqlite3.Connection, rows: RowCipher, vault: Vault) -> None:
    """Every contact as 2.5 showed it, in id order: an unreadable nickname or old password
    as "", an unreadable password as "" marked unreadable. A key already taken (by an earlier
    row, or one saved by 2.6) keeps that first contact."""
    for ip, port, color, nickname, password, old_password, salt in _select(
            conn, "connections", _CONTACT_COLUMNS, "id"):
        port = _as_int(port)
        if not isinstance(ip, str) or port is None:
            continue  # no address to show or reach: 2.5 could not show it either
        fp = ChatStore._contact_fp(rows, ip, port)
        if ChatStore._find_contact(conn, rows, fp)[0] is not None:
            continue
        pw = _text(vault, password, _conn_aad("password", ip, port))
        ChatStore._write_contact(conn, rows, None, fp, Connection(
            ip, port, color if isinstance(color, str) else "",
            _text(vault, nickname, _conn_aad("nickname", ip, port)) or "",
            pw or "",
            _text(vault, old_password, _conn_aad("old_password", ip, port)) or "",
            bytes(salt) if isinstance(salt, bytes | bytearray | memoryview) else b"",
            password_unreadable=bool(password) and pw is None))


def _convert_messages(conn: sqlite3.Connection, rows: RowCipher, vault: Vault) -> None:
    """Every message as 2.5 showed it, written in 2.5's display order (time, then id) so the
    save order shows the same history: unreadable text stays unreadable (null), an unreadable
    payload becomes none, a missing peer is the ip and a missing status success."""
    for ts, ip, port, text, status, direction, payload, peer in _select(
            conn, "messages", _MESSAGE_COLUMNS, "timestamp, id"):
        port = _as_int(port)
        if not isinstance(ts, str) or not isinstance(ip, str) or port is None:
            continue  # the new rows need a time and a sender, as 2.5's display did
        # 2.5 read an empty text as "" and kept the direction as stored in the AAD.
        shown = _text(vault, text, _msg_aad("message", ts, ip, port, direction)) if text else ""
        raw = _field(vault, payload, _msg_aad("payload", ts, ip, port, direction)) if payload else None
        message = Message(ts, ip, port, shown or "", "out" if direction == "out" else "in",
                          status if isinstance(status, str) and status else "success",
                          payload=raw, peer=peer if isinstance(peer, str) and peer else ip)
        ChatStore._insert_message(conn, rows, message, readable=shown is not None)


def _convert_seen(conn: sqlite3.Connection, rows: RowCipher) -> None:
    for msg_id, at in _select(conn, "seen_ids", ("id", "at"), "rowid"):
        if msg_id is not None:
            ChatStore._insert_seen(conn, rows, str(msg_id), at if isinstance(at, str) else None)
