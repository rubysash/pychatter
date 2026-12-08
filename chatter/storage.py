"""All SQLite access for the chat app."""
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Literal


@dataclass(frozen=True)
class Connection:
    ip: str
    port: int
    color: str
    nickname: str = ""

    @property
    def key(self) -> str:
        return f"{self.ip}:{self.port}"

    @property
    def name(self) -> str:
        """What the UI shows: the nickname, or "ip:port" when there is none."""
        return self.nickname or self.key


@dataclass(frozen=True)
class Message:
    timestamp: str
    ip: str
    port: int
    text: str
    direction: Literal["in", "out"]
    status: str = "success"
    id: int | None = None


_SCHEMA = """
CREATE TABLE IF NOT EXISTS connections (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ip TEXT,
    port INTEGER,
    color TEXT,
    nickname TEXT,
    UNIQUE(ip, port)
);
CREATE TABLE IF NOT EXISTS messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    timestamp TEXT,
    ip TEXT,
    port INTEGER,
    message TEXT,
    delivery_status TEXT DEFAULT 'success',
    direction TEXT NOT NULL DEFAULT 'in'
);
CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT
);
"""

_MSG_COLS = "id, timestamp, ip, port, message, delivery_status, direction"


def _to_message(row: tuple) -> Message:
    id_, ts, ip, port, text, status, direction = row
    return Message(ts, ip, int(port), text, direction, status or "success", id_)


class ChatStore:
    def __init__(self, db_path: Path):
        self.db_path = Path(db_path)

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
            if "nickname" not in [r[1] for r in conn.execute("PRAGMA table_info(connections)")]:
                conn.execute("ALTER TABLE connections ADD COLUMN nickname TEXT")  # v1.5.0
            columns = [r[1] for r in conn.execute("PRAGMA table_info(messages)")]
            if "direction" not in columns:
                # v1.1.0 database: add the column, then apply the old
                # "port belongs to a saved connection => outgoing" rule once.
                # One transaction (sqlite3 runs DDL in autocommit unless BEGIN
                # is explicit), so a failed backfill also undoes the ALTER.
                conn.execute("BEGIN")
                conn.execute("ALTER TABLE messages ADD COLUMN direction TEXT NOT NULL DEFAULT 'in'")
                conn.execute(
                    "UPDATE messages SET direction = 'out' "
                    "WHERE port IN (SELECT port FROM connections)"
                )

    # Connections
    def connections(self) -> list[Connection]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT ip, port, color, nickname FROM connections ORDER BY id").fetchall()
        return [Connection(ip, int(port), color, nickname or "") for ip, port, color, nickname in rows]

    def connection_colors(self) -> dict[str, str]:
        return {c.key: c.color for c in self.connections()}

    def connection_names(self) -> dict[str, str]:
        """Nicknames by "ip:port", for connections that have one."""
        return {c.key: c.nickname for c in self.connections() if c.nickname}

    def save_connection(self, ip: str, port: int, color: str, nickname: str | None = None) -> None:
        """Add or update a connection. A nickname of None keeps the saved one."""
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO connections (ip, port, color, nickname) VALUES (?, ?, ?, ?) "
                "ON CONFLICT(ip, port) DO UPDATE SET color = excluded.color, "
                "nickname = COALESCE(excluded.nickname, nickname)",
                (ip, port, color, nickname),
            )

    def set_nickname(self, ip: str, port: int, nickname: str) -> None:
        with self._connect() as conn:
            conn.execute("UPDATE connections SET nickname = ? WHERE ip = ? AND port = ?",
                         (nickname, ip, port))

    def delete_connection(self, ip: str, port: int) -> None:
        with self._connect() as conn:
            conn.execute("DELETE FROM connections WHERE ip = ? AND port = ?", (ip, port))

    def key_for_ip(self, ip: str) -> str | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT ip, port FROM connections WHERE ip = ? ORDER BY id LIMIT 1", (ip,)
            ).fetchone()
        return f"{row[0]}:{row[1]}" if row else None

    # Messages
    def save_message(self, msg: Message) -> int:
        with self._connect() as conn:
            cur = conn.execute(
                "INSERT INTO messages (timestamp, ip, port, message, delivery_status, direction) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (msg.timestamp, msg.ip, msg.port, msg.text, msg.status, msg.direction),
            )
            return int(cur.lastrowid)

    def messages(self, ip: str | None = None, limit: int = 100) -> list[Message]:
        """The newest `limit` messages (optionally for one IP), oldest first."""
        where, args = ("WHERE ip = ?", (ip,)) if ip is not None else ("", ())
        with self._connect() as conn:
            rows = conn.execute(
                f"SELECT {_MSG_COLS} FROM messages {where} ORDER BY timestamp DESC, id DESC LIMIT ?",
                (*args, limit),
            ).fetchall()
        return [_to_message(r) for r in reversed(rows)]

    def delete_messages_for_ip(self, ip: str) -> int:
        with self._connect() as conn:
            return conn.execute("DELETE FROM messages WHERE ip = ?", (ip,)).rowcount

    # Settings
    def get_setting(self, key: str, default: str | None = None) -> str | None:
        with self._connect() as conn:
            row = conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
        return row[0] if row else default

    def set_setting(self, key: str, value: str) -> None:
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO settings (key, value) VALUES (?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (key, value),
            )
