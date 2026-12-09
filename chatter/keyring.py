"""Thread-safe snapshot of connection passwords for the network threads.

Network threads must never touch the DB or Tk; the UI thread calls update()
with the current connections and threads read only this immutable snapshot.

Connection keys are opaque: an entry keeps the address and port exactly as
saved (rows saved by 2.3.1 and older were never validated, e.g. "MyPC" or
port 70000), and nothing here parses a key.

Hostname contacts are matched to a sender IP through an optional Resolver.
decode() may look names up (bounded by the resolver's timeout): from the Tk
thread call it with refresh=False.
"""

import ipaddress
import secrets
import threading
import time
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Literal

from chatter import crypto, wire
from chatter.address import is_ip, normalize_address
from chatter.resolver import Resolver


class UnreadablePasswordError(Exception):
    """A saved password could not be read; never fall back to plain text."""


class UnknownConnectionError(Exception):
    """The key is not a connection in the snapshot; never fall back to plain text."""


@dataclass(frozen=True)
class Decoded:
    status: Literal["success", "undecrypted", "unencrypted", "too_old"]
    text: str
    conn_key: str | None
    msg_id: str | None
    peer: str  # the contact's address the message is filed under, else the sender IP
    used_old: bool = False
    ts: int | None = None  # the sender's timestamp, from an opened frame
    port: int | None = None  # the contact's saved port, when a frame opened
    control: dict | None = None  # a control message's content (text is "" then)


@dataclass(frozen=True)
class _Entry:
    key: str
    address: str  # the connection's address as saved: what its messages are filed under
    port: int  # as saved
    password: str  # "" if none or unreadable
    old_password: str
    salt: bytes
    unreadable: bool
    ip: str | None  # the address as a normalized IP; None for a hostname or an invalid address
    host: str | None  # the normalized hostname to look up; None for an IP or an invalid address


@dataclass(frozen=True)
class _Snapshot:
    by_key: dict[str, _Entry]
    by_address: dict[str, tuple[_Entry, ...]]  # by saved address and by normalized IP
    hosts: dict[str, tuple[_Entry, ...]]  # by the hostname to look up
    v6: tuple[tuple[ipaddress.IPv6Network, _Entry], ...]  # the /64 of each IPv6 contact


def _normalized(address: str) -> str | None:
    try:
        return normalize_address(address)
    except ValueError:
        return None


def _net64(ip: str) -> ipaddress.IPv6Network | None:
    """The /64 an IPv6 address is in; None for anything else."""
    try:
        return ipaddress.IPv6Network(f"{ipaddress.IPv6Address(ip)}/64", strict=False)
    except ValueError:
        return None


class KeyRing:
    def __init__(self, resolver: Resolver | None = None) -> None:
        self.resolver = resolver  # None: hostname contacts never match a sender IP
        self._lock = threading.Lock()
        self._snap = _Snapshot({}, {}, {}, ())
        self._cache = wire.KeyCache()

    def update(self, connections: list) -> None:
        by_key: dict[str, _Entry] = {}
        by_address: dict[str, list[_Entry]] = {}
        hosts: dict[str, list[_Entry]] = {}
        v6: list[tuple[ipaddress.IPv6Network, _Entry]] = []
        for c in connections:
            unreadable = bool(c.password_unreadable)
            normalized = _normalized(c.ip)
            ip = normalized if normalized is not None and is_ip(normalized) else None
            entry = _Entry(
                key=c.key,
                address=c.ip,
                port=int(c.port),
                password="" if unreadable else (c.password or ""),
                old_password="" if unreadable else (c.old_password or ""),
                salt=bytes(c.send_salt or b""),
                unreadable=unreadable,
                ip=ip,
                host=normalized if normalized is not None and ip is None else None,
            )
            by_key[c.key] = entry
            for address in dict.fromkeys(a for a in (c.ip, ip) if a):
                by_address.setdefault(address, []).append(entry)
            if entry.host:
                hosts.setdefault(entry.host, []).append(entry)
            if ip and (net := _net64(ip)) is not None:
                v6.append((net, entry))
        snap = _Snapshot(by_key, {a: tuple(v) for a, v in by_address.items()},
                         {h: tuple(v) for h, v in hosts.items()}, tuple(v6))
        with self._lock:
            self._snap = snap

    def forget(self) -> None:
        """Erase and reset: drop every connection and every key derived from a connection
        password. New objects replace the old ones (a thread still using them finishes on
        its own copy), so no old password or key stays reachable from here."""
        with self._lock:
            self._snap = _Snapshot({}, {}, {}, ())
            self._cache = wire.KeyCache()

    def _snapshot(self) -> _Snapshot:
        with self._lock:
            return self._snap

    def has_unreadable(self, conn_key: str) -> bool:
        entry = self._snapshot().by_key.get(conn_key)
        return entry is not None and entry.unreadable

    def encode(self, conn_key: str, text: str) -> tuple[bytes, str | None]:
        """The frame to send to `conn_key`. Plain text only for a connection in the
        snapshot that has no password; raises for an unknown key or an unreadable password."""
        entry = self._snapshot().by_key.get(conn_key)
        if entry is None:
            raise UnknownConnectionError(f"{conn_key} is not in your connections")
        if entry.unreadable:
            raise UnreadablePasswordError(conn_key)
        if not entry.password:
            return text.encode("utf-8"), None
        msg_id = secrets.token_hex(16)
        data = wire.seal_message(text, entry.password, entry.salt, self._cache, msg_id, int(time.time()))
        return data, msg_id

    def _sealing_entry(self, conn_key: str) -> _Entry:
        """The contact to seal something for; never falls back to plain text."""
        entry = self._snapshot().by_key.get(conn_key)
        if entry is None:
            raise UnknownConnectionError(f"{conn_key} is not in your connections")
        if entry.unreadable:
            raise UnreadablePasswordError(conn_key)
        if not entry.password:
            raise ValueError("no password")
        return entry

    def encode_control(self, conn_key: str, ctl: dict) -> tuple[bytes, str]:
        """The sealed frame for a control message to `conn_key`, and its message id."""
        entry = self._sealing_entry(conn_key)
        msg_id = secrets.token_hex(16)
        data = wire.seal_control(ctl, entry.password, entry.salt, self._cache, msg_id, int(time.time()))
        return data, msg_id

    def file_send_key(self, conn_key: str) -> tuple[bytes, bytes]:
        """(salt, key) for sealing a file to `conn_key`."""
        entry = self._sealing_entry(conn_key)
        return entry.salt, self._cache.get(entry.password, entry.salt)

    def open_file_header(self, ip: str, conn_keys: Iterable[str], salt: bytes, aad: bytes,
                         blob: bytes) -> tuple[str, bytes, bytes] | None:
        """Open a file header received from `ip` (a normalized IP address) with the current,
        then old, password of each listed connection that the sender matches as for messages
        (see _matches). Returns (conn_key, key, plaintext) of the first that opens, else None.

        A sender no listed connection matches is refused before any key is derived, so a
        stranger can't make this side run scrypt or flush the key cache. When nothing opens
        and hostname contacts are stale, they are looked up once (blocks, bounded by the
        resolver's timeout: network threads only) and the newly matched ones are tried."""
        wanted = list(dict.fromkeys(conn_keys))
        tried: set[str] = set()
        snap = self._snapshot()
        opened = self._open_header(snap, ip, wanted, tried, salt, aad, blob)
        if opened is None and self._refresh_stale(snap):
            snap = self._snapshot()  # a reset during the lookup: never use the old passwords
            opened = self._open_header(snap, ip, wanted, tried, salt, aad, blob)
        return opened

    def _open_header(self, snap: _Snapshot, ip: str, wanted: list[str], tried: set[str], salt: bytes,
                     aad: bytes, blob: bytes) -> tuple[str, bytes, bytes] | None:
        """Try the wanted connections `ip` matches and that aren't in `tried` (added to it)."""
        matched = {e.key for e in self._matches(snap, ip)}
        for conn_key in wanted:
            entry = snap.by_key.get(conn_key)
            if entry is None or conn_key not in matched or conn_key in tried:
                continue
            tried.add(conn_key)
            for password in (entry.password, entry.old_password):
                if not password:
                    continue
                key = self._cache.get(password, salt)
                try:
                    return conn_key, key, crypto.open_(key, blob, aad)
                except crypto.DecryptionError:
                    continue
        return None

    def _matches(self, snap: _Snapshot, ip: str) -> list[_Entry]:
        """Contacts whose address is `ip`, then hostname contacts whose cached IPs include it.

        An IPv6 sender matches on its /64: Windows sends from temporary privacy
        addresses, so the exact address rarely equals the one a contact gave."""
        entries = list(snap.by_address.get(ip, ()))
        net = _net64(ip)
        if net is not None:
            entries += [e for n, e in snap.v6 if n == net]
        if self.resolver is not None:
            for host, host_entries in snap.hosts.items():
                cached = self.resolver.cached(host)
                if ip in cached or (net is not None and any(_net64(c) == net for c in cached)):
                    entries += host_entries
        return list(dict.fromkeys(entries))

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
        """Open a frame received from `ip` (a normalized IP address, or on retry the
        address a saved row is filed under).

        With refresh=True (network threads): when a sealed frame opens with none
        of the matching contacts' passwords (or no contact matches), the stale
        hostname contacts are looked up once (bounded by the resolver's timeout)
        and the match is retried. Plain text or junk never causes a lookup. Pass
        refresh=False on the Tk thread: only cached answers are used and nothing blocks.
        """
        snap = self._snapshot()
        sealed = wire.is_sealed(data)
        entries = self._matches(snap, ip)
        result = self._decode(snap, ip, entries, data, now, sealed)
        if refresh and sealed and result.conn_key is None and self._refresh_stale(snap):
            snap = self._snapshot()  # a reset during the lookup: never use the old passwords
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
        entry = snap.by_key[opened.conn_key]
        too_old = opened.ts < now - wire.MAX_AGE_SECONDS
        return Decoded("too_old" if too_old else "success", "" if too_old else opened.text, opened.conn_key,
                       opened.msg_id, entry.address, opened.used_old, opened.ts, entry.port,
                       None if too_old else opened.control)

    def host_for(self, key: str) -> str | None:
        """The hostname to look up for the connection `key`; None for an IP contact,
        an address that isn't a valid name, or a key that isn't a connection."""
        entry = self._snapshot().by_key.get(key)
        return entry.host if entry is not None else None

    def addresses_for(self, key: str, refresh: bool = False) -> list[str]:
        """What the connection's messages may be filed under: its saved address (and
        that address normalized, if it differs), then for a hostname its cached IPs,
        sorted. [] for a key that isn't a connection.

        For the undecrypted retry. refresh=True first looks the name up if its
        entry is stale: that blocks, so never pass it on the Tk thread.
        """
        entry = self._snapshot().by_key.get(key)
        if entry is None:
            return []
        addresses = list(dict.fromkeys(a for a in (entry.address, entry.ip) if a))
        if self.resolver is None or entry.host is None:
            return addresses
        if refresh:
            self.resolver.refresh([entry.host])
        return [*addresses, *sorted(self.resolver.cached(entry.host))]

    def note_sent(self, key: str, ips: Iterable[str]) -> None:
        """A send to `key` connected to `ips`: for a hostname contact, add them to its
        cached IPs (without making a stale entry fresh)."""
        host = self.host_for(key)
        if self.resolver is None or host is None:
            return
        normalized = set()
        for ip in ips:
            ip = _normalized(ip)
            if ip is not None and is_ip(ip):
                normalized.add(ip)
        self.resolver.remember(host, normalized)
