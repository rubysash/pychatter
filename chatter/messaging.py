"""Hand-off from network threads to the Tk thread.

Server handler threads and the send worker never touch Tk or the DB. They only
put events on `MessageEvents.queue`, which the Tk thread drains:
    ("received", Message, Decoded)   ("sent", Message, msg_id | None)
    ("send_failed", Message, error)   ("server_error", text)
"""
import datetime
import queue
import threading
import time

from chatter.keyring import KeyRing
from chatter.network import send_message
from chatter.storage import Message


def now() -> str:
    return datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")


class MessageEvents:
    def __init__(self, keyring: KeyRing) -> None:
        self.keyring = keyring
        self.queue: queue.Queue = queue.Queue()
        self._outbox: queue.Queue = queue.Queue()  # (ip, port, text, timestamp); None = stop
        self._worker: threading.Thread | None = None  # only touched by the Tk thread

    def send(self, ip: str, port: int, text: str) -> None:
        """Queue a send for the single worker thread, which sends in submission
        order; the outcome arrives as an event. The timestamp is taken now,
        when the user pressed Send."""
        if self._worker is None or not self._worker.is_alive():
            self._worker = threading.Thread(target=self._run, daemon=True)
            self._worker.start()
        self._outbox.put((ip, port, text, now()))

    def received(self, ip: str, port: int, data: bytes) -> None:
        """ChatServer on_message callback (server handler thread): opens the
        frame here, off the Tk thread."""
        decoded = self.keyring.decode(ip, data, time.time())
        if decoded.status == "success" and decoded.conn_key:
            port = int(decoded.conn_key.rpartition(":")[2])
        payload = data if decoded.status == "undecrypted" else None
        self.queue.put(("received", Message(now(), ip, port, decoded.text, "in", decoded.status,
                                            payload=payload), decoded))

    def server_error(self, text: str) -> None:
        """ChatServer on_error callback (server thread)."""
        self.queue.put(("server_error", text))

    def take(self) -> list[tuple]:
        """Everything queued so far, oldest first."""
        batch = []
        while True:
            try:
                batch.append(self.queue.get_nowait())
            except queue.Empty:
                return batch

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
                ip, port, text, timestamp = item
                self.queue.put(("send_failed", Message(timestamp, ip, port, text, "out", "failure"),
                                TimeoutError("not sent before closing")))

    def _run(self) -> None:
        while (item := self._outbox.get()) is not None:
            self._send(*item)

    def _send(self, ip: str, port: int, text: str, timestamp: str) -> None:
        try:
            data, msg_id = self.keyring.encode(f"{ip}:{port}", text)
            send_message(ip, port, data)
        except Exception as e:  # the worker must outlive any one bad send
            self.queue.put(("send_failed", Message(timestamp, ip, port, text, "out", "failure"), e))
        else:
            self.queue.put(("sent", Message(timestamp, ip, port, text, "out"), msg_id))
