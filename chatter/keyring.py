"""Thread-safe snapshot of connection passwords for the network threads.

Network threads must never touch the DB or Tk; the UI thread calls update()
with the current connections and threads read only this immutable snapshot.
"""

import secrets
import threading
import time
from dataclasses import dataclass
from typing import Literal

from chatter import wire


class UnreadablePasswordError(Exception):
    """A saved password could not be read; never fall back to plain text."""


@dataclass(frozen=True)
class Decoded:
    status: Literal["success", "undecrypted", "unencrypted", "too_old"]
    text: str
    conn_key: str | None
    msg_id: str | None
    used_old: bool = False
    ts: int | None = None  # the sender's timestamp, from an opened frame


@dataclass(frozen=True)
class _Entry:
    key: str
    password: str  # "" if none or unreadable
    old_password: str
    salt: bytes
    unreadable: bool


class KeyRing:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._by_key: dict[str, _Entry] = {}
        self._by_ip: dict[str, tuple[_Entry, ...]] = {}
        self._cache = wire.KeyCache()

    def update(self, connections: list) -> None:
        by_key: dict[str, _Entry] = {}
        by_ip: dict[str, list[_Entry]] = {}
        for c in connections:
            unreadable = bool(c.password_unreadable)
            entry = _Entry(
                key=c.key,
                password="" if unreadable else (c.password or ""),
                old_password="" if unreadable else (c.old_password or ""),
                salt=bytes(c.send_salt or b""),
                unreadable=unreadable,
            )
            by_key[c.key] = entry
            by_ip.setdefault(c.ip, []).append(entry)
        frozen_ip = {ip: tuple(v) for ip, v in by_ip.items()}
        with self._lock:
            self._by_key = by_key
            self._by_ip = frozen_ip

    def _snapshot(self) -> tuple[dict[str, _Entry], dict[str, tuple[_Entry, ...]]]:
        with self._lock:
            return self._by_key, self._by_ip

    def has_unreadable(self, conn_key: str) -> bool:
        entry = self._snapshot()[0].get(conn_key)
        return entry is not None and entry.unreadable

    def encode(self, conn_key: str, text: str) -> tuple[bytes, str | None]:
        entry = self._snapshot()[0].get(conn_key)
        if entry is not None and entry.unreadable:
            raise UnreadablePasswordError(conn_key)
        if entry is None or not entry.password:
            return text.encode("utf-8"), None
        msg_id = secrets.token_hex(16)
        data = wire.seal_message(text, entry.password, entry.salt, self._cache, msg_id, int(time.time()))
        return data, msg_id

    def decode(self, ip: str, data: bytes, now: float) -> Decoded:
        entries = self._snapshot()[1].get(ip, ())
        if not wire.is_sealed(data):
            text = data.decode("utf-8", errors="replace")
            if any(e.password or e.unreadable for e in entries):
                return Decoded("unencrypted", text, None, None)
            return Decoded("success", text, None, None)
        candidates = [wire.Candidate(e.key, e.password, False) for e in entries if e.password]
        candidates += [wire.Candidate(e.key, e.old_password, True) for e in entries if e.old_password]
        opened = wire.open_message(data, candidates, self._cache)
        if opened is None:
            return Decoded("undecrypted", "", None, None)
        if opened.ts < now - wire.MAX_AGE_SECONDS:
            return Decoded("too_old", "", opened.conn_key, opened.msg_id, opened.used_old, opened.ts)
        return Decoded("success", opened.text, opened.conn_key, opened.msg_id, opened.used_old, opened.ts)
