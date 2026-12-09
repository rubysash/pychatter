"""Hand-off from network threads to the Tk thread.

Server handler threads and the send worker never touch Tk or the DB. They only
put events on `MessageEvents.queue`, which the Tk thread drains:
    ("received", Message, Decoded)   ("sent", Message, msg_id | None)
    ("send_failed", Message, error)   ("server_error", text)
    ("resolved", key)  (refresh_addresses() finished looking the name up)
    ("control_sent", ctl, msg_id)   ("control_failed", ctl, error)  (a sealed file control)
    and the file events posted through poster(): file_progress, file_finished,
    file_prepared, file_save_progress, file_saved.
Send, resolved, control and file events carry the generation they were queued in
as a last element; take() drops those from before the latest forget_sends() (a
lock reset or Erase) and strips it from the rest.
"""
import datetime
import queue
import threading
import time
from collections.abc import Callable

from chatter.address import format_key
from chatter.keyring import KeyRing
from chatter.network import send_message
from chatter.storage import Message

# Events from upload / save / prepare threads: generation-tagged like sends.
FILE_EVENT_KINDS = ("file_progress", "file_finished", "file_prepared", "file_save_progress", "file_saved",
                    "control_sent", "control_failed")
_GENERATED_KINDS = ("sent", "send_failed", "resolved", *FILE_EVENT_KINDS)


def now() -> str:
    return datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")


class MessageEvents:
    def __init__(self, keyring: KeyRing) -> None:
        self.keyring = keyring
        self.queue: queue.Queue = queue.Queue()
        # (address, port, text | control dict, timestamp, generation); None = stop
        self._outbox: queue.Queue = queue.Queue()
        self._worker: threading.Thread | None = None  # only touched by the Tk thread
        self._generation = 0  # bumped by forget_sends(); only written by the Tk thread

    def send(self, address: str, port: int, text: str) -> None:
        """Queue a send to a contact for the single worker thread, which sends in
        submission order; the outcome arrives as an event. `address` and `port` are
        the connection's as saved (Connection.ip / .port, never re-normalized), so
        format_key(address, port) is its key. The timestamp is taken now, when the
        user pressed Send."""
        if self._worker is None or not self._worker.is_alive():
            self._worker = threading.Thread(target=self._run, daemon=True)
            self._worker.start()
        self._outbox.put((address, port, text, now(), self._generation))

    def send_control(self, address: str, port: int, ctl: dict) -> None:
        """Like send(), for a sealed file control message (offer, accept, decline,
        cancel): same outbox and worker, so it stays in order with texts. The outcome
        arrives as ("control_sent", ctl, msg_id) or ("control_failed", ctl, error)."""
        self.send(address, port, ctl)  # a dict in the text slot marks a control

    def poster(self) -> Callable[..., None]:
        """A post(kind, *args) for a network or upload thread, bound to the current
        generation: what it posts after a forget_sends() is dropped by take()."""
        generation = self._generation

        def post(kind: str, *args) -> None:
            self.queue.put((kind, *args, generation))
        return post

    def refresh_addresses(self, key: str) -> bool:
        """For a hostname contact whose cached IPs are stale: look the name up on a
        background thread (never the caller's: it may be the Tk thread) and queue
        ("resolved", key) when done, whether or not the lookup worked. Returns True
        when it started one; False when there is nothing to look up (an IP contact,
        an address that isn't a valid name, a fresh answer, no resolver)."""
        resolver = self.keyring.resolver
        host = self.keyring.host_for(key)
        if resolver is None or host is None or not resolver.is_stale(host):
            return False
        threading.Thread(target=self._refresh, args=(key, self._generation), daemon=True,
                         name=f"refresh {host}").start()
        return True

    def _refresh(self, key: str, generation: int) -> None:
        try:
            self.keyring.addresses_for(key, refresh=True)  # bounded by the resolver's timeout
        finally:  # the retry runs even if the lookup went wrong
            self.queue.put(("resolved", key, generation))

    def forget_sends(self) -> None:
        """Lock reset: sends queued so far are never sent, and the outcome of one
        already in flight (or of a lookup started by refresh_addresses) is discarded
        instead of being acted on under the new vault."""
        self._generation += 1
        stop = False
        while True:
            try:
                item = self._outbox.get_nowait()
            except queue.Empty:
                break
            stop = stop or item is None
        if stop:  # keep join_senders' stop request for the worker
            self._outbox.put(None)
        self.take()

    def received(self, ip: str, port: int, data: bytes) -> None:
        """ChatServer on_message callback (server handler thread): opens the
        frame here, off the Tk thread."""
        decoded = self.keyring.decode(ip, data, time.time())  # may look hostname contacts up
        if decoded.status == "success" and decoded.port is not None:
            port = decoded.port  # the contact's saved port
        payload = data if decoded.status == "undecrypted" else None
        self.queue.put(("received", Message(now(), ip, port, decoded.text, "in", decoded.status,
                                            payload=payload, peer=decoded.peer), decoded))

    def server_error(self, text: str) -> None:
        """ChatServer on_error callback (server thread)."""
        self.queue.put(("server_error", text))

    def take(self) -> list[tuple]:
        """Everything queued so far, oldest first, without send and file events
        from before the latest forget_sends()."""
        batch = []
        while True:
            try:
                event = self.queue.get_nowait()
            except queue.Empty:
                return batch
            if event[0] in _GENERATED_KINDS:
                *event, generation = event
                if generation != self._generation:
                    continue
            batch.append(tuple(event))

    def join_senders(self, timeout: float) -> None:
        """Wait up to `timeout` seconds for queued and in-flight sends to
        finish, then stop the worker (a later send() starts a new one).

        If the wait times out, sends still queued are taken back unsent and
        reported as "send_failed" events, so nothing is silently lost."""
        worker = self._worker
        if worker is None:
            return
        self._outbox.put(None)
        worker.join(timeout)
        if not worker.is_alive():
            self._worker = None
        else:
            self._hand_back_unsent()

    def _hand_back_unsent(self) -> None:
        """Take queued sends off the outbox and report them as failed. Queue.get
        is atomic, so each item is either sent by the worker or handed back,
        never both. The stuck worker keeps running and serves any later send()."""
        while True:
            try:
                item = self._outbox.get_nowait()
            except queue.Empty:
                return
            if item is not None:
                address, port, text, timestamp, generation = item
                failure = TimeoutError("not sent before closing")
                if isinstance(text, dict):
                    self.queue.put(("control_failed", text, failure, generation))
                else:
                    self.queue.put(("send_failed", _sent(timestamp, address, port, text, "failure"),
                                    failure, generation))

    def _run(self) -> None:
        while (item := self._outbox.get()) is not None:
            self._send(*item)

    def _send(self, address: str, port: int, text: str | dict, timestamp: str, generation: int) -> None:
        key = format_key(address, port)  # as Connection.key: the saved address and port, not parsed
        control = text if isinstance(text, dict) else None
        try:
            if control is None:
                data, msg_id = self.keyring.encode(key, text)
            else:
                data, msg_id = self.keyring.encode_control(key, control)
            if generation != self._generation:  # reset meanwhile: the keyring may be empty now
                return
            connected = send_message(address, port, data)
        except Exception as e:  # the worker must outlive any one bad send
            if control is None:
                self.queue.put(("send_failed", _sent(timestamp, address, port, text, "failure"), e,
                                generation))
            else:
                self.queue.put(("control_failed", control, e, generation))
        else:
            if connected:  # one of a hostname contact's current addresses, learned for free
                self.keyring.note_sent(key, [connected])
            if control is None:
                self.queue.put(("sent", _sent(timestamp, address, port, text), msg_id, generation))
            else:
                self.queue.put(("control_sent", control, msg_id, generation))


def _sent(timestamp: str, address: str, port: int, text: str, status: str = "success") -> Message:
    """An outgoing message: filed under the target address, which is also its ip."""
    return Message(timestamp, address, port, text, "out", status, peer=address)
