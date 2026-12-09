"""Hostname -> IP cache with on-demand, time-bounded lookups.

Lookups block the calling thread for up to `timeout` seconds: call refresh()
from a network thread (the server's handler thread) or a background thread,
never from the Tk thread. cached() and is_stale() never look anything up and
are safe anywhere.
"""

import socket
import threading
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass

from chatter.address import normalize_address

RESOLVE_TTL_SECONDS = 600  # a good answer is trusted this long
RESOLVE_TIMEOUT_SECONDS = 3  # a lookup is abandoned after this long
RESOLVE_RETRY_SECONDS = 60  # after a failed or abandoned lookup, wait this long before trying again


def lookup_host(host: str) -> frozenset[str]:
    """The host's addresses from the OS resolver, normalized; raises OSError on failure."""
    ips = set()
    for *_, sockaddr in socket.getaddrinfo(host, None, type=socket.SOCK_STREAM):
        try:
            ips.add(normalize_address(str(sockaddr[0])))
        except ValueError:  # e.g. a link-local address with a zone id
            continue
    if not ips:
        raise OSError(f"No usable address for {host}")
    return frozenset(ips)


@dataclass(frozen=True)
class _Answer:
    ips: frozenset[str]
    next_check: float  # clock time after which the entry is stale


class Resolver:
    """Thread-safe cache; each host is looked up by at most one thread at a time."""

    def __init__(self, lookup: Callable[[str], frozenset[str]] = lookup_host,
                 ttl: float = RESOLVE_TTL_SECONDS, timeout: float = RESOLVE_TIMEOUT_SECONDS,
                 clock: Callable[[], float] = time.monotonic, retry: float = RESOLVE_RETRY_SECONDS) -> None:
        self._lookup = lookup
        self._ttl = ttl
        self._timeout = timeout
        self._clock = clock
        self._retry = min(retry, ttl)
        self._lock = threading.Lock()
        self._answers: dict[str, _Answer] = {}
        self._inflight: dict[str, threading.Thread] = {}
        self._generation = 0  # moves on at forget(): answers to older lookups are dropped

    def cached(self, host: str) -> frozenset[str]:
        """The last answer for `host` (possibly stale; empty if none). Never looks up."""
        with self._lock:
            answer = self._answers.get(host)
        return answer.ips if answer else frozenset()

    def is_stale(self, host: str) -> bool:
        with self._lock:
            return self._is_stale_locked(host)

    def _is_stale_locked(self, host: str) -> bool:
        answer = self._answers.get(host)
        return answer is None or self._clock() >= answer.next_check

    def remember(self, host: str, ips: Iterable[str]) -> None:
        """Add addresses learned elsewhere (e.g. the one a connect used) without
        making the entry fresh: a connect shows one address of the name, not all of
        them (a dual-stack name has an IPv4 and an IPv6 one). A fresh entry gets them
        added and keeps its expiry; a missing or stale one holds just them and stays
        stale, so the next unmatched sealed frame still looks the name up."""
        ips = frozenset(ips)
        if not ips:
            return
        with self._lock:
            old = self._answers.get(host)
            if old is not None and not self._is_stale_locked(host):
                self._answers[host] = _Answer(old.ips | ips, old.next_check)
            else:
                self._answers[host] = _Answer(ips, old.next_check if old else self._clock())

    def refresh(self, hosts: Iterable[str]) -> None:
        """Look up the stale ones among `hosts`, side by side; returns within about `timeout`.

        A lookup that fails keeps the old answer; one that hangs is abandoned (its
        thread finishes on its own and a late answer is still recorded). Either way
        the host is not tried again for RESOLVE_RETRY_SECONDS. Blocks: never call
        from the Tk thread.
        """
        waiting: dict[str, threading.Thread] = {}
        with self._lock:
            generation = self._generation
            for host in dict.fromkeys(hosts):
                if not self._is_stale_locked(host):
                    continue
                thread = self._inflight.get(host)
                if thread is None:
                    thread = threading.Thread(target=self._resolve, args=(host, generation), daemon=True,
                                              name=f"resolve {host}")
                    self._inflight[host] = thread
                    thread.start()
                waiting[host] = thread
        deadline = time.monotonic() + self._timeout
        for thread in waiting.values():
            thread.join(max(0.0, deadline - time.monotonic()))
        with self._lock:
            if generation != self._generation:  # forgotten meanwhile
                return
            for host, thread in waiting.items():
                if thread.is_alive() and self._is_stale_locked(host):  # abandoned: keep the old answer
                    self._set_failed_locked(host)

    def forget(self) -> None:
        """Drop every cached answer (Erase everything); lookups still running are not recorded."""
        with self._lock:
            self._answers.clear()
            self._inflight.clear()
            self._generation += 1

    def _resolve(self, host: str, generation: int) -> None:
        try:
            ips = frozenset(self._lookup(host))
        except Exception:  # OSError from the resolver; anything else is no better
            ips = frozenset()
        with self._lock:
            if self._inflight.get(host) is threading.current_thread():
                del self._inflight[host]
            if generation != self._generation:
                return
            if ips:
                self._answers[host] = _Answer(ips, self._clock() + self._ttl)
            else:
                self._set_failed_locked(host)

    def _set_failed_locked(self, host: str) -> None:
        old = self._answers.get(host)
        self._answers[host] = _Answer(old.ips if old else frozenset(), self._clock() + self._retry)
