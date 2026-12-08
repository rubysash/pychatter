import threading
import time
from types import SimpleNamespace

from chatter import messaging, wire
from chatter.address import format_key
from chatter.keyring import KeyRing, UnreadablePasswordError
from chatter.messaging import MessageEvents
from chatter.resolver import Resolver


def test_server_callbacks_queue_events():
    events = MessageEvents(KeyRing())
    worker = threading.Thread(target=events.received, args=("1.2.3.4", 5555, b"hi"))
    worker.start()
    worker.join()
    events.server_error("boom")
    (kind, msg, decoded), error_event = events.take()
    assert kind == "received"
    assert (msg.ip, msg.port, msg.text, msg.direction, msg.status) == ("1.2.3.4", 5555, "hi", "in", "success")
    assert decoded.status == "success"
    assert error_event == ("server_error", "boom")
    assert events.take() == []


def test_send_success_queues_sent(monkeypatch):
    calls = []
    monkeypatch.setattr(messaging, "send_message", lambda *a, **k: calls.append(a))
    events = MessageEvents(KeyRing())
    events.send("10.0.0.1", 7000, "hello")
    events.join_senders(2)
    [(kind, msg, msg_id)] = events.take()
    assert calls == [("10.0.0.1", 7000, b"hello")]
    assert kind == "sent" and msg_id is None
    assert (msg.ip, msg.port, msg.text, msg.direction, msg.status) == (
        "10.0.0.1", 7000, "hello", "out", "success")


def test_send_failures_queue_send_failed(monkeypatch):
    errors = iter([OSError("no route"), UnicodeEncodeError("utf-8", "x", 0, 1, "surrogate")])

    def boom(*args, **kwargs):
        raise next(errors)

    monkeypatch.setattr(messaging, "send_message", boom)
    events = MessageEvents(KeyRing())
    events.send("10.0.0.1", 7000, "a")
    events.join_senders(2)
    events.send("10.0.0.1", 7000, "b")
    events.join_senders(2)
    batch = events.take()
    assert [(kind, msg.text, msg.status, type(err)) for kind, msg, err in batch] == [
        ("send_failed", "a", "failure", OSError),
        ("send_failed", "b", "failure", UnicodeEncodeError),
    ]


def test_send_returns_at_once_and_join_waits(monkeypatch):
    monkeypatch.setattr(messaging, "send_message", lambda *a, **k: time.sleep(0.3))
    events = MessageEvents(KeyRing())
    start = time.monotonic()
    events.send("10.0.0.1", 7000, "slow")
    assert time.monotonic() - start < 0.1
    assert events.take() == []
    events.join_senders(2)
    assert [e[0] for e in events.take()] == ["sent"]


def test_join_senders_gives_up_after_timeout(monkeypatch):
    release = threading.Event()
    monkeypatch.setattr(messaging, "send_message", lambda *a, **k: release.wait(5))
    events = MessageEvents(KeyRing())
    events.send("10.0.0.1", 7000, "stuck")
    start = time.monotonic()
    events.join_senders(0.2)
    assert time.monotonic() - start < 1
    release.set()


def test_sends_are_delivered_and_reported_in_submission_order(monkeypatch):
    def slow_then_fast(ip, port, data):
        if data == b"first":
            time.sleep(0.3)

    monkeypatch.setattr(messaging, "send_message", slow_then_fast)
    events = MessageEvents(KeyRing())
    events.send("10.0.0.1", 7000, "first")
    events.send("10.0.0.1", 7000, "second")
    events.join_senders(3)
    assert [(kind, msg.text) for kind, msg, _ in events.take()] == [("sent", "first"), ("sent", "second")]


def test_join_timeout_hands_back_queued_sends_as_failures(monkeypatch):
    release = threading.Event()
    calls = []

    def stuck_send(ip, port, data):
        calls.append(data)
        release.wait(5)

    monkeypatch.setattr(messaging, "send_message", stuck_send)
    events = MessageEvents(KeyRing())
    events.send("10.0.0.1", 7000, "in flight")
    events.send("10.0.0.1", 7000, "queued 1")
    events.send("10.0.0.2", 7001, "queued 2")
    deadline = time.monotonic() + 2
    while not calls and time.monotonic() < deadline:
        time.sleep(0.01)
    events.join_senders(0.2)
    batch = events.take()
    assert [(kind, msg.ip, msg.port, msg.text, msg.direction, msg.status) for kind, msg, _ in batch] == [
        ("send_failed", "10.0.0.1", 7000, "queued 1", "out", "failure"),
        ("send_failed", "10.0.0.2", 7001, "queued 2", "out", "failure"),
    ]
    release.set()
    time.sleep(0.2)
    assert calls == [b"in flight"]  # handed-back sends are never sent later


def test_join_without_timeout_hands_back_nothing(monkeypatch):
    monkeypatch.setattr(messaging, "send_message", lambda *a, **k: None)
    events = MessageEvents(KeyRing())
    events.send("10.0.0.1", 7000, "a")
    events.join_senders(2)
    assert [kind for kind, *_ in events.take()] == ["sent"]


def test_received_plain_non_utf8_replaced():
    events = MessageEvents(KeyRing())
    events.received("1.2.3.4", 5555, b"caf\xe9")
    [(kind, msg, decoded)] = events.take()
    assert (msg.text, msg.status, msg.port, msg.payload) == ("caf�", "success", 5555, None)


def _conn(ip, port, password):
    return SimpleNamespace(ip=ip, port=port, key=format_key(ip, port), password=password, old_password="",
                           send_salt=b"s" * 16, password_unreadable=False)


def test_received_sealed_with_known_password():
    sender = KeyRing()
    sender.update([_conn("9.9.9.9", 1, "pw")])
    sealed, mid = sender.encode("9.9.9.9:1", "secret")
    ring = KeyRing()
    ring.update([_conn("1.2.3.4", 6000, "pw")])
    events = MessageEvents(ring)
    events.received("1.2.3.4", 54321, sealed)
    [(kind, msg, decoded)] = events.take()
    assert kind == "received"
    assert (msg.text, msg.port, msg.status, msg.payload) == ("secret", 6000, "success", None)
    assert decoded.msg_id == mid and decoded.conn_key == "1.2.3.4:6000"


def test_received_undecrypted_keeps_payload():
    events = MessageEvents(KeyRing())
    data = wire.MAGIC + b"garbage"
    events.received("1.2.3.4", 54321, data)
    [(kind, msg, decoded)] = events.take()
    assert (msg.status, msg.port, msg.payload) == ("undecrypted", 54321, data)


def test_send_to_password_connection_is_sealed(monkeypatch):
    calls = []
    monkeypatch.setattr(messaging, "send_message", lambda *a, **k: calls.append(a))
    ring = KeyRing()
    ring.update([_conn("10.0.0.1", 7000, "pw")])
    events = MessageEvents(ring)
    events.send("10.0.0.1", 7000, "hello")
    events.join_senders(2)
    [(kind, msg, msg_id)] = events.take()
    assert calls[0][2].startswith(b"PCE2")
    assert kind == "sent" and len(msg_id) == 32 and msg.text == "hello"


def test_send_unreadable_password_reports_failure(monkeypatch):
    calls = []
    monkeypatch.setattr(messaging, "send_message", lambda *a, **k: calls.append(a))
    ring = KeyRing()
    c = _conn("10.0.0.1", 7000, "")
    c.password_unreadable = True
    ring.update([c])
    events = MessageEvents(ring)
    events.send("10.0.0.1", 7000, "hello")
    events.send("10.0.0.2", 7000, "after")
    events.join_senders(2)
    batch = events.take()
    assert calls == [("10.0.0.2", 7000, b"after")]
    assert [(k, m.text, m.status) for k, m, _ in batch] == [
        ("send_failed", "hello", "failure"), ("sent", "after", "success")]
    assert isinstance(batch[0][2], UnreadablePasswordError)


# Hostname and IPv6 contacts (v2.4.0)
def _resolving_ring(answers, *conns, gate=None):
    threads = []

    def lookup(host):
        threads.append(threading.current_thread())
        if gate is not None:
            gate.wait(5)
        if host not in answers:
            raise OSError("unknown host")
        return frozenset(answers[host])

    ring = KeyRing(Resolver(lookup=lookup))
    ring.update(list(conns))
    return ring, threads


def _wait_for(cond, timeout=2.0):
    deadline = time.monotonic() + timeout
    while not cond() and time.monotonic() < deadline:
        time.sleep(0.01)
    return cond()


def test_received_from_unknown_sender_filed_under_its_ip():
    events = MessageEvents(KeyRing())
    events.received("2001:db8::9", 54321, b"hi")
    [(kind, msg, decoded)] = events.take()
    assert (msg.ip, msg.peer, msg.port) == ("2001:db8::9", "2001:db8::9", 54321)


def test_received_from_hostname_contact_filed_under_its_name():
    ring, _threads = _resolving_ring({"carl.test": {"1.2.3.4"}}, _conn("carl.test", 7000, "pw"))
    sender = KeyRing()
    sender.update([_conn("9.9.9.9", 1, "pw")])
    sealed, _mid = sender.encode("9.9.9.9:1", "via dns")
    events = MessageEvents(ring)
    worker = threading.Thread(target=events.received, args=("1.2.3.4", 54321, sealed))
    worker.start()
    worker.join()
    [(kind, msg, decoded)] = events.take()
    assert (msg.text, msg.ip, msg.port, msg.peer) == ("via dns", "1.2.3.4", 7000, "carl.test")
    assert decoded.conn_key == "carl.test:7000"


def test_send_to_hostname_files_under_it_and_remembers_the_ip(monkeypatch):
    calls = []

    def fake_send(host, port, data):
        calls.append((host, port, data))
        return "203.0.113.7"

    monkeypatch.setattr(messaging, "send_message", fake_send)
    ring, threads = _resolving_ring({}, _conn("carl.test", 7000, "pw"))
    events = MessageEvents(ring)
    events.send("carl.test", 7000, "hello")
    events.join_senders(2)
    [(kind, msg, msg_id)] = events.take()
    assert [(h, p) for h, p, _ in calls] == [("carl.test", 7000)] and calls[0][2].startswith(b"PCE2")
    assert (kind, msg.ip, msg.peer, msg.port) == ("sent", "carl.test", "carl.test", 7000)
    assert ring.resolver.cached("carl.test") == {"203.0.113.7"}
    assert threads == []  # learned from the send: no lookup


def test_send_to_ipv6_contact_uses_its_key(monkeypatch):
    calls = []
    monkeypatch.setattr(messaging, "send_message", lambda *a, **k: calls.append(a) or "2001:db8::5")
    ring = KeyRing()
    ring.update([_conn("2001:db8::5", 6443, "pw")])
    events = MessageEvents(ring)
    events.send("2001:db8::5", 6443, "hello")
    events.join_senders(2)
    [(kind, msg, msg_id)] = events.take()
    assert calls[0][:2] == ("2001:db8::5", 6443) and calls[0][2].startswith(b"PCE2")
    assert (kind, msg.peer) == ("sent", "2001:db8::5") and msg_id


def test_refresh_addresses_looks_up_a_stale_name_off_the_calling_thread():
    gate = threading.Event()
    ring, threads = _resolving_ring({"carl.test": {"1.2.3.4"}}, _conn("carl.test", 7000, "pw"),
                                    _conn("10.0.0.1", 7000, "pw"), gate=gate)
    events = MessageEvents(ring)
    assert events.refresh_addresses("10.0.0.1:7000") is False  # an IP: nothing to look up
    start = time.monotonic()
    assert events.refresh_addresses("carl.test:7000") is True
    assert time.monotonic() - start < 0.5  # returns at once
    assert events.take() == []
    gate.set()
    assert _wait_for(lambda: events.queue.qsize())
    assert events.take() == [("resolved", "carl.test:7000")]
    assert threads and all(t is not threading.main_thread() for t in threads)
    assert ring.addresses_for("carl.test:7000") == ["carl.test", "1.2.3.4"]
    assert events.refresh_addresses("carl.test:7000") is False  # fresh now


def test_refresh_addresses_outcome_dropped_after_reset():
    gate = threading.Event()
    ring, _threads = _resolving_ring({"carl.test": {"1.2.3.4"}}, _conn("carl.test", 7000, "pw"), gate=gate)
    events = MessageEvents(ring)
    assert events.refresh_addresses("carl.test:7000") is True
    events.forget_sends()
    gate.set()
    assert _wait_for(lambda: events.queue.qsize())
    assert events.take() == []
