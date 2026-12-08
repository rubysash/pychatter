"""TCP transport: one connection per message, UTF-8 bytes, sender closes."""
import socket
import threading
from typing import Callable

ACCEPT_POLL_SECONDS = 0.5
READ_TIMEOUT_SECONDS = 10.0
JOIN_TIMEOUT_SECONDS = 2.0


def send_message(ip: str, port: int, text: str, timeout: float = 5.0) -> None:
    """Send one message. Raises OSError on failure (including timeout)."""
    with socket.create_connection((ip, port), timeout=timeout) as conn:
        conn.sendall(text.encode("utf-8"))


class ChatServer:
    def __init__(self, on_message: Callable[[str, int, str], None],
                 on_error: Callable[[str], None]):
        self._on_message = on_message
        self._on_error = on_error
        self._sock = None
        self._thread = None
        self._stop_event = None

    @property
    def is_running(self) -> bool:
        return self._thread is not None

    def start(self, port: int) -> int:
        """Bind synchronously and return the bound port. Raises OSError if busy."""
        if self.is_running:
            raise OSError("Server is already running")
        # No SO_REUSEADDR: on Windows it would allow double binds.
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            sock.bind(("0.0.0.0", port))
            sock.listen(10)
            sock.settimeout(ACCEPT_POLL_SECONDS)
        except OSError:
            sock.close()
            raise
        self._sock = sock
        self._stop_event = threading.Event()
        self._thread = threading.Thread(
            target=self._accept_loop, args=(sock, self._stop_event), daemon=True)
        self._thread.start()
        return sock.getsockname()[1]

    def stop(self) -> None:
        if not self.is_running:
            return
        self._stop_event.set()
        self._thread.join(JOIN_TIMEOUT_SECONDS)
        self._sock.close()
        self._sock = self._thread = self._stop_event = None

    def _accept_loop(self, sock, stop_event):
        while not stop_event.is_set():
            try:
                conn, addr = sock.accept()
            except socket.timeout:
                continue
            except OSError as e:
                if stop_event.is_set():
                    return
                self._on_error(f"Error accepting client: {e}")
                stop_event.wait(0.1)  # avoid a hot spin on a persistent error
                continue
            threading.Thread(target=self._handle, args=(conn, addr), daemon=True).start()

    def _handle(self, conn, addr):
        try:
            with conn:
                conn.settimeout(READ_TIMEOUT_SECONDS)
                chunks = []
                while True:
                    chunk = conn.recv(4096)
                    if not chunk:
                        break
                    chunks.append(chunk)
            text = b"".join(chunks).decode("utf-8", errors="replace")
            if text:
                self._on_message(addr[0], addr[1], text)
        except Exception as e:
            self._on_error(f"Error handling client {addr}: {e}")
