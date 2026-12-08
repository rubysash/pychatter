"""Thread-safe snapshot of connection passwords for the network threads.

Network threads must never touch the DB or Tk; the UI thread calls update()
with the current connections and threads read only this immutable snapshot.

Hostname contacts are matched to a sender IP through an optional Resolver.
decode() may look names up (bounded by the resolver's timeout): from the Tk
thread call it with refresh=False.
"""

import secrets
import threading
import time
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Literal

from chatter import wire
from chatter.address import is_ip, normalize_address, parse_key
from chatter.resolver import Resolver


class UnreadablePasswordError(Exception):
    """A saved password could not be read; never fall back to plain text."""


@dataclass(frozen=True)
class Decoded:
    status: Literal["success", "undecrypted", "unencrypted", "too_old"]
    text: str
    conn_key: str | None
    msg_id: str | None
    peer: str  # the contact's address the message is filed under, else the sender IP
    used_old: bool = False
    ts: int | None = None  # the sender's timestamp, from an opened frame


@dataclass(frozen=True)
class _Entry:
    key: str
    address: str  # the connection's address: an IP or a hostname
    password: str  # "" if none or unreadable
    old_password: str
    salt: bytes
    unreadable: bool


@dataclass(frozen=True)
class _Snapshot:
    by_key: dict[str, _Entry]
    by_address: dict[str, tuple[_Entry, ...]]
    hosts: tuple[str, ...]  # the addresses that are hostnames


class KeyRing:
    def __init__(self, resolver: Resolver | None = None) -> None:
        self.resolver = resolver  # None: hostname contacts never match a sender IP
        self._lock = threading.Lock()
        self._snap = _Snapshot({}, {}, ())
        self._cache = wire.KeyCache()

    def update(self, connections: list) -> None:
        by_key: dict[str, _Entry] = {}
        by_address: dict[str, list[_Entry]] = {}
        for c in connections:
            unreadable = bool(c.password_unreadable)
            entry = _Entry(
                key=c.key,
                address=c.ip,
                password="" if unreadable else (c.password or ""),
                old_password="" if unreadable else (c.old_password or ""),
                salt=bytes(c.send_salt or b""),
                unreadable=unreadable,
            )
            by_key[c.key] = entry
            by_address.setdefault(c.ip, []).append(entry)
        snap = _Snapshot(by_key, {a: tuple(v) for a, v in by_address.items()},
                         tuple(a for a in by_address if not is_ip(a)))
        with self._lock:
            self._snap = snap

    def _snapshot(self) -> _Snapshot:
        with self._lock:
            return self._snap

    def has_unreadable(self, conn_key: str) -> bool:
        entry = self._snapshot().by_key.get(conn_key)
        return entry is not None and entry.unreadable

    def encode(self, conn_key: str, text: str) -> tuple[bytes, str | None]:
        entry = self._snapshot().by_key.get(conn_key)
        if entry is not None and entry.unreadable:
            raise UnreadablePasswordError(conn_key)
        if entry is None or not entry.password:
            return text.encode("utf-8"), None
        msg_id = secrets.token_hex(16)
        data = wire.seal_message(text, entry.password, entry.salt, self._cache, msg_id, int(time.time()))
        return data, msg_id

    def _matches(self, snap: _Snapshot, ip: str) -> list[_Entry]:
        """Contacts whose address is `ip`, then hostname contacts whose cached IPs include it."""
        entries = list(snap.by_address.get(ip, ()))
        if self.resolver is not None:
            for host in snap.hosts:
                if ip in self.resolver.cached(host):
                    entries += snap.by_address[host]
        return entries

    def _refresh_stale(self, snap: _Snapshot) -> bool:
        """Look up the stale hostname contacts (blocks); False if none were stale."""
        if self.resolver is None:
            return False
        stale = [h for h in snap.hosts if self.resolver.is_stale(h)]
        if not stale:
            return False
        self.resolver.refresh(stale)
        return True

    def decode(self, ip: str, data: bytes, now: float, refresh: bool = True) -> Decoded:
        """Open a frame received from `ip` (a normalized IP address).

        With refresh=True (network threads): when no contact matches `ip`, or a
        sealed frame opens with none of the matching contacts' passwords, the
        stale hostname contacts are looked up once (bounded by the resolver's
        timeout) and the match is retried. Pass refresh=False on the Tk thread:
        only cached answers are used and nothing blocks.
        """
        snap = self._snapshot()
        sealed = wire.is_sealed(data)
        entries = self._matches(snap, ip)
        result = self._decode(snap, ip, entries, data, now, sealed)
        if refresh and (not entries or (sealed and result.conn_key is None)) and self._refresh_stale(snap):
            entries = self._matches(snap, ip)
            result = self._decode(snap, ip, entries, data, now, sealed)
        return result

    def _decode(self, snap: _Snapshot, ip: str, entries: list[_Entry], data: bytes, now: float,
                sealed: bool) -> Decoded:
        addresses = {e.address for e in entries}
        peer = next(iter(addresses)) if len(addresses) == 1 else ip  # none, or several: the sender IP
        if not sealed:
            text = data.decode("utf-8", errors="replace")
            if any(e.password or e.unreadable for e in entries):
                return Decoded("unencrypted", text, None, None, peer)
            return Decoded("success", text, None, None, peer)
        candidates = [wire.Candidate(e.key, e.password, False) for e in entries if e.password]
        candidates += [wire.Candidate(e.key, e.old_password, True) for e in entries if e.old_password]
        opened = wire.open_message(data, candidates, self._cache)
        if opened is None:
            return Decoded("undecrypted", "", None, None, peer)
        peer = snap.by_key[opened.conn_key].address
        too_old = opened.ts < now - wire.MAX_AGE_SECONDS
        return Decoded("too_old" if too_old else "success", "" if too_old else opened.text, opened.conn_key,
                       opened.msg_id, peer, opened.used_old, opened.ts)

    def addresses_for(self, key: str, refresh: bool = False) -> list[str]:
        """The connection's address, then (for a hostname) its cached IPs, sorted; [] for a bad key.

        For the undecrypted retry. refresh=True first looks the name up if its
        entry is stale: that blocks, so never pass it on the Tk thread.
        """
        try:
            address, _ = parse_key(key)
        except ValueError:
            return []
        if self.resolver is None or is_ip(address):
            return [address]
        if refresh:
            self.resolver.refresh([address])
        return [address, *sorted(self.resolver.cached(address))]

    def note_sent(self, key: str, ips: Iterable[str]) -> None:
        """A send to `key` connected to `ips`: for a hostname contact, remember them as a fresh answer."""
        try:
            address, _ = parse_key(key)
        except ValueError:
            return
        if self.resolver is None or is_ip(address):
            return
        normalized = set()
        for ip in ips:
            try:
                ip = normalize_address(ip)
            except ValueError:
                continue
            if is_ip(ip):
                normalized.add(ip)
        self.resolver.remember(address, normalized)
