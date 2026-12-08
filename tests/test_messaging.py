import threading
import time

from chatter import messaging
from chatter.messaging import MessageEvents


def test_server_callbacks_queue_events():
    events = MessageEvents()
    worker = threading.Thread(target=events.received, args=("1.2.3.4", 5555, "hi"))
    worker.start()
    worker.join()
    events.server_error("boom")
    (kind, msg), error_event = events.take()
    assert kind == "received"
    assert (msg.ip, msg.port, msg.text, msg.direction, msg.status) == ("1.2.3.4", 5555, "hi", "in", "success")
    assert error_event == ("server_error", "boom")
    assert events.take() == []


def test_send_success_queues_sent(monkeypatch):
    calls = []
    monkeypatch.setattr(messaging, "send_message", lambda *a, **k: calls.append(a))
    events = MessageEvents()
    events.send("10.0.0.1", 7000, "hello")
    events.join_senders(2)
    [(kind, msg)] = events.take()
    assert calls == [("10.0.0.1", 7000, "hello")]
    assert kind == "sent"
    assert (msg.ip, msg.port, msg.text, msg.direction, msg.status) == (
        "10.0.0.1", 7000, "hello", "out", "success")


def test_send_failures_queue_send_failed(monkeypatch):
    errors = iter([OSError("no route"), UnicodeEncodeError("utf-8", "x", 0, 1, "surrogate")])

    def boom(*args, **kwargs):
        raise next(errors)

    monkeypatch.setattr(messaging, "send_message", boom)
    events = MessageEvents()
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
    events = MessageEvents()
    start = time.monotonic()
    events.send("10.0.0.1", 7000, "slow")
    assert time.monotonic() - start < 0.1
    assert events.take() == []
    events.join_senders(2)
    assert [e[0] for e in events.take()] == ["sent"]


def test_join_senders_gives_up_after_timeout(monkeypatch):
    release = threading.Event()
    monkeypatch.setattr(messaging, "send_message", lambda *a, **k: release.wait(5))
    events = MessageEvents()
    events.send("10.0.0.1", 7000, "stuck")
    start = time.monotonic()
    events.join_senders(0.2)
    assert time.monotonic() - start < 1
    release.set()


def test_sends_are_delivered_and_reported_in_submission_order(monkeypatch):
    def slow_then_fast(ip, port, text):
        if text == "first":
            time.sleep(0.3)

    monkeypatch.setattr(messaging, "send_message", slow_then_fast)
    events = MessageEvents()
    events.send("10.0.0.1", 7000, "first")
    events.send("10.0.0.1", 7000, "second")
    events.join_senders(3)
    assert [(kind, msg.text) for kind, msg in events.take()] == [("sent", "first"), ("sent", "second")]


def test_join_timeout_hands_back_queued_sends_as_failures(monkeypatch):
    release = threading.Event()
    calls = []

    def stuck_send(ip, port, text):
        calls.append(text)
        release.wait(5)

    monkeypatch.setattr(messaging, "send_message", stuck_send)
    events = MessageEvents()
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
    assert calls == ["in flight"]  # handed-back sends are never sent later


def test_join_without_timeout_hands_back_nothing(monkeypatch):
    monkeypatch.setattr(messaging, "send_message", lambda *a, **k: None)
    events = MessageEvents()
    events.send("10.0.0.1", 7000, "a")
    events.join_senders(2)
    assert [kind for kind, *_ in events.take()] == ["sent"]
