import socket
import threading
import time

import pytest

from chatter import resolver as resolver_mod
from chatter.resolver import RESOLVE_TIMEOUT_SECONDS, RESOLVE_TTL_SECONDS, Resolver, lookup_host


class FakeClock:
    def __init__(self, t: float = 1000.0) -> None:
        self.t = t

    def __call__(self) -> float:
        return self.t


class FakeLookup:
    """Answers from a dict (or raises what it holds); counts calls per host."""

    def __init__(self, answers: dict) -> None:
        self.answers = answers
        self.calls: list[str] = []

    def __call__(self, host: str) -> frozenset[str]:
        self.calls.append(host)
        answer = self.answers[host]
        if isinstance(answer, BaseException):
            raise answer
        return frozenset(answer)


def test_constants():
    assert RESOLVE_TTL_SECONDS == 600
    assert RESOLVE_TIMEOUT_SECONDS == 3


def test_resolver_caches_until_ttl():
    clock = FakeClock()
    lookup = FakeLookup({"carl.example.net": {"1.1.1.1"}})
    r = Resolver(lookup=lookup, clock=clock)
    assert r.is_stale("carl.example.net") and r.cached("carl.example.net") == frozenset()
    r.refresh(["carl.example.net"])
    assert r.cached("carl.example.net") == {"1.1.1.1"} and lookup.calls == ["carl.example.net"]
    clock.t += 599
    assert not r.is_stale("carl.example.net")
    r.refresh(["carl.example.net"])
    assert len(lookup.calls) == 1
    clock.t += 1
    assert r.is_stale("carl.example.net")
    lookup.answers["carl.example.net"] = {"2.2.2.2"}
    r.refresh(["carl.example.net"])
    assert r.cached("carl.example.net") == {"2.2.2.2"} and len(lookup.calls) == 2


def test_cached_never_looks_up():
    lookup = FakeLookup({})
    r = Resolver(lookup=lookup, clock=FakeClock())
    assert r.cached("nobody.example") == frozenset()
    assert lookup.calls == []


def test_resolver_timeout_keeps_old_answer():
    clock = FakeClock()
    release = threading.Event()
    answers = {"carl.example.net": {"1.1.1.1"}}
    release_needed = [False]

    def lookup(host):
        if release_needed[0]:
            release.wait(10)
        return frozenset(answers[host])

    r = Resolver(lookup=lookup, timeout=0.2, clock=clock)
    r.refresh(["carl.example.net"])
    assert r.cached("carl.example.net") == {"1.1.1.1"}
    clock.t += RESOLVE_TTL_SECONDS
    release_needed[0] = True
    answers["carl.example.net"] = {"2.2.2.2"}
    try:
        start = time.monotonic()
        r.refresh(["carl.example.net"])  # hangs in the lookup: abandoned after the timeout
        elapsed = time.monotonic() - start
        assert elapsed < 2
        assert r.cached("carl.example.net") == {"1.1.1.1"}
        start = time.monotonic()
        r.refresh(["carl.example.net"])  # just gave up: not tried again at once
        assert time.monotonic() - start < 0.1
    finally:
        release.set()


def test_hung_lookups_run_side_by_side():
    release = threading.Event()

    def lookup(host):
        release.wait(10)
        return frozenset()

    r = Resolver(lookup=lookup, timeout=0.3, clock=FakeClock())
    try:
        start = time.monotonic()
        r.refresh([f"h{i}.example" for i in range(5)])
        assert time.monotonic() - start < 1.2  # one timeout for all, not five in a row
    finally:
        release.set()


def test_late_answer_from_an_abandoned_lookup_is_kept():
    clock = FakeClock()
    release = threading.Event()
    done = threading.Event()

    def lookup(host):
        release.wait(10)
        try:
            return frozenset({"3.3.3.3"})
        finally:
            done.set()

    r = Resolver(lookup=lookup, timeout=0.1, clock=clock)
    r.refresh(["late.example"])
    assert r.cached("late.example") == frozenset()
    release.set()
    done.wait(5)
    deadline = time.monotonic() + 5
    while r.cached("late.example") != {"3.3.3.3"} and time.monotonic() < deadline:
        time.sleep(0.01)
    assert r.cached("late.example") == {"3.3.3.3"}
    assert not r.is_stale("late.example")


def test_failed_lookup_keeps_old_answer():
    clock = FakeClock()
    lookup = FakeLookup({"carl.example.net": {"1.1.1.1"}})
    r = Resolver(lookup=lookup, clock=clock)
    r.refresh(["carl.example.net"])
    clock.t += RESOLVE_TTL_SECONDS
    lookup.answers["carl.example.net"] = socket.gaierror(11001, "host not found")
    r.refresh(["carl.example.net"])  # nothing raised
    assert r.cached("carl.example.net") == {"1.1.1.1"}
    assert len(lookup.calls) == 2


def test_failed_lookup_retried_after_a_short_pause():
    clock = FakeClock()
    lookup = FakeLookup({"dyn.example": OSError("down")})
    r = Resolver(lookup=lookup, clock=clock)
    r.refresh(["dyn.example"])
    r.refresh(["dyn.example"])
    assert len(lookup.calls) == 1  # a failing name is not hammered on every message
    clock.t += resolver_mod.RESOLVE_RETRY_SECONDS
    assert r.is_stale("dyn.example")
    lookup.answers["dyn.example"] = {"4.4.4.4"}
    r.refresh(["dyn.example"])
    assert r.cached("dyn.example") == {"4.4.4.4"}


def test_unexpected_lookup_error_is_contained():
    lookup = FakeLookup({"bad.example": UnicodeError("label too long")})
    r = Resolver(lookup=lookup, clock=FakeClock())
    r.refresh(["bad.example"])
    assert r.cached("bad.example") == frozenset()


def test_remember_with_no_answer_stores_it_but_stays_stale():
    clock = FakeClock()
    lookup = FakeLookup({"carl.example.net": {"1.1.1.1", "2001:db8::5"}})
    r = Resolver(lookup=lookup, clock=clock)
    r.remember("carl.example.net", {"2001:db8::5"})
    assert r.cached("carl.example.net") == {"2001:db8::5"}
    assert r.is_stale("carl.example.net")  # the next unmatched sender still triggers a real lookup
    r.refresh(["carl.example.net"])
    assert lookup.calls == ["carl.example.net"]
    assert r.cached("carl.example.net") == {"1.1.1.1", "2001:db8::5"}


def test_remember_merges_into_a_fresh_answer_without_freshening_it():
    clock = FakeClock()
    lookup = FakeLookup({"carl.example.net": {"1.1.1.1", "2001:db8::5"}})
    r = Resolver(lookup=lookup, clock=clock)
    r.refresh(["carl.example.net"])
    clock.t += 500
    r.remember("carl.example.net", {"2001:db8::5", "3.3.3.3"})
    assert r.cached("carl.example.net") == {"1.1.1.1", "2001:db8::5", "3.3.3.3"}
    assert not r.is_stale("carl.example.net")
    clock.t += 100  # 600 s after the lookup: stale, as if remember() had not run
    assert r.is_stale("carl.example.net")


def test_remember_on_a_stale_answer_leaves_it_stale():
    clock = FakeClock()
    lookup = FakeLookup({"carl.example.net": {"1.1.1.1"}})
    r = Resolver(lookup=lookup, clock=clock)
    r.refresh(["carl.example.net"])
    clock.t += 600
    r.remember("carl.example.net", {"2.2.2.2"})
    assert r.cached("carl.example.net") == {"2.2.2.2"}
    assert r.is_stale("carl.example.net")


def test_refresh_from_many_threads_looks_up_once():
    gate = threading.Event()
    lookup_calls = []

    def lookup(host):
        lookup_calls.append(host)
        gate.wait(5)
        return frozenset({"1.1.1.1"})

    r = Resolver(lookup=lookup, timeout=5, clock=FakeClock())
    threads = [threading.Thread(target=r.refresh, args=(["carl.example.net"],)) for _ in range(8)]
    for t in threads:
        t.start()
    time.sleep(0.1)
    gate.set()
    for t in threads:
        t.join(5)
    assert lookup_calls == ["carl.example.net"]
    assert r.cached("carl.example.net") == {"1.1.1.1"}


def test_forget_drops_every_answer():
    clock = FakeClock()
    lookup = FakeLookup({"carl.example.net": {"1.1.1.1"}})
    r = Resolver(lookup=lookup, clock=clock)
    r.refresh(["carl.example.net"])
    r.remember("other.example", {"2.2.2.2"})
    r.forget()
    assert r.cached("carl.example.net") == frozenset() and r.cached("other.example") == frozenset()
    assert r.is_stale("carl.example.net")
    r.refresh(["carl.example.net"])  # looked up afresh
    assert r.cached("carl.example.net") == {"1.1.1.1"} and len(lookup.calls) == 2


def test_lookup_in_flight_when_forgotten_is_dropped():
    release = threading.Event()

    def lookup(host):
        release.wait(10)
        return frozenset({"3.3.3.3"})

    r = Resolver(lookup=lookup, timeout=0.1, clock=FakeClock())
    r.refresh(["late.example"])  # abandoned after the timeout
    r.forget()
    release.set()
    for thread in threading.enumerate():
        if thread.name == "resolve late.example":
            thread.join(5)
    assert r.cached("late.example") == frozenset() and r.is_stale("late.example")


def test_lookup_host_normalizes(monkeypatch):
    def fake_getaddrinfo(host, port, *args, **kwargs):
        assert host == "carl.example.net" and port is None
        assert kwargs.get("type") == socket.SOCK_STREAM
        return [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("1.2.3.4", 0)),
            (socket.AF_INET6, socket.SOCK_STREAM, 6, "", ("2001:DB8::5", 0, 0, 0)),
            (socket.AF_INET6, socket.SOCK_STREAM, 6, "", ("::ffff:5.6.7.8", 0, 0, 0)),
            (socket.AF_INET6, socket.SOCK_STREAM, 6, "", ("fe80::1%12", 0, 0, 12)),
        ]

    monkeypatch.setattr(resolver_mod.socket, "getaddrinfo", fake_getaddrinfo)
    assert lookup_host("carl.example.net") == {"1.2.3.4", "2001:db8::5", "5.6.7.8"}


def test_lookup_host_without_usable_addresses_raises(monkeypatch):
    monkeypatch.setattr(resolver_mod.socket, "getaddrinfo", lambda *a, **k: [])
    with pytest.raises(OSError):
        lookup_host("empty.example")
