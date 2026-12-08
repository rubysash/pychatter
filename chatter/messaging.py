"""Hand-off from network threads to the Tk thread.

Server handler threads and send workers never touch Tk or the DB. They only
put events on `MessageEvents.queue`, which the Tk thread drains:
    ("received", Message)   ("sent", Message)
    ("send_failed", Message, error)   ("server_error", text)
"""
import datetime
import queue
import threading
import time

from chatter.network import send_message
from chatter.storage import Message


def now() -> str:
    return datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")


class MessageEvents:
    def __init__(self) -> None:
        self.queue: queue.Queue = queue.Queue()
        self._senders: list[threading.Thread] = []  # only touched by the Tk thread

    def send(self, ip: str, port: int, text: str) -> None:
        """Send on a daemon worker thread; the outcome arrives as an event.
        The timestamp is taken now, when the user pressed Send."""
        worker = threading.Thread(target=self._send, args=(ip, port, text, now()), daemon=True)
        self._senders = [t for t in self._senders if t.is_alive()] + [worker]
        worker.start()

    def received(self, ip: str, port: int, text: str) -> None:
        """ChatServer on_message callback (server handler thread)."""
        self.queue.put(("received", Message(now(), ip, port, text, "in")))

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
        """Wait up to `timeout` seconds in total for in-flight sends to finish."""
        deadline = time.monotonic() + timeout
        for worker in self._senders:
            worker.join(max(0.0, deadline - time.monotonic()))

    def _send(self, ip: str, port: int, text: str, timestamp: str) -> None:
        try:
            send_message(ip, port, text)
        except (OSError, UnicodeError) as e:
            self.queue.put(("send_failed", Message(timestamp, ip, port, text, "out", "failure"), e))
        else:
            self.queue.put(("sent", Message(timestamp, ip, port, text, "out")))
