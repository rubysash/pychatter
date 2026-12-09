"""TCP transport: one connection per message, raw bytes, sender closes."""
import errno
import socket
import threading
import time
from collections.abc import Callable

from chatter.address import normalize_address

ACCEPT_POLL_SECONDS = 0.5
READ_TIMEOUT_SECONDS = 10.0
JOIN_TIMEOUT_SECONDS = 2.0
FILE_PREFIX = b"PCF1"  # first bytes of a file connection (same value as transfer.FILE_MAGIC)
_ADDR_IN_USE = {errno.EADDRINUSE, getattr(errno, "WSAEADDRINUSE", errno.EADDRINUSE), 10048}


def _normalized(ip: str) -> str:
    try:
        return normalize_address(ip)
    except ValueError:
        return ip


def send_message(host: str, port: int, data: bytes, timeout: float = 5.0) -> str:
    """Send one message; return the (normalized) IP actually connected to.
    Raises OSError on failure (including timeout)."""
    with socket.create_connection((host, port), timeout=timeout) as conn:
        peer = conn.getpeername()[0]
        conn.sendall(data)
    return _normalized(peer)


class ChatServer:
    def __init__(self, on_message: Callable[[str, int, bytes], None],
                 on_error: Callable[[str], None],
                 on_file: Callable[[socket.socket, str, int, bytes], None] | None = None):
        self._on_message = on_message
        self._on_file = on_file
        self._on_error = on_error
        self._sock = None
        self._thread = None
        self._stop_event = None
        self._handlers = []
        self._handlers_lock = threading.Lock()
        self.ipv6 = False  # True while listening dual-stack

    @property
    def is_running(self) -> bool:
        return self._thread is not None

    def start(self, port: int) -> int:
        """Bind synchronously and return the bound port. Raises OSError if busy."""
        if self.is_running:
            raise OSError("Server is already running")
        sock, ipv6 = self._bind(port)
        try:
            sock.listen(10)
            sock.settimeout(ACCEPT_POLL_SECONDS)
        except (OSError, OverflowError):
            sock.close()
            raise
        self._sock = sock
        self.ipv6 = ipv6
        self._stop_event = threading.Event()
        self._thread = threading.Thread(
            target=self._accept_loop, args=(sock, self._stop_event), daemon=True)
        self._thread.start()
        return sock.getsockname()[1]

    @staticmethod
    def _bind(port: int):
        """Bind dual-stack `::`; fall back to IPv4 unless the port is busy.
        Returns (socket, is_ipv6). No SO_REUSEADDR: on Windows it would allow double binds."""
        sock = None
        try:
            sock = socket.socket(socket.AF_INET6, socket.SOCK_STREAM)
            sock.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 0)
            if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
                # Windows lets a `::` bind coexist with an IPv4 listener on the same
                # port; exclusive use makes that clash report "address in use".
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            sock.bind(("::", port))
            return sock, True
        except (OSError, AttributeError, OverflowError) as e:
            if sock is not None:
                sock.close()
            if isinstance(e, OverflowError) or (
                    isinstance(e, OSError) and e.errno in _ADDR_IN_USE):
                raise
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            sock.bind(("0.0.0.0", port))
        except (OSError, OverflowError):
            sock.close()
            raise
        return sock, False

    def stop(self) -> None:
        if not self.is_running:
            return
        self._stop_event.set()
        # Close first: the accept loop treats errors after stop as a normal exit.
        self._sock.close()
        deadline = time.monotonic() + JOIN_TIMEOUT_SECONDS
        self._thread.join(max(0.0, deadline - time.monotonic()))
        with self._handlers_lock:
            handlers = list(self._handlers)
            self._handlers.clear()
        for t in handlers:
            t.join(max(0.0, deadline - time.monotonic()))
        self._sock = self._thread = self._stop_event = None

    def _accept_loop(self, sock, stop_event):
        while not stop_event.is_set():
            try:
                conn, addr = sock.accept()
            except TimeoutError:
                continue
            except OSError as e:
                if stop_event.is_set():
                    return
                self._on_error(f"Error accepting client: {e}")
                stop_event.wait(0.1)  # avoid a hot spin on a persistent error
                continue
            t = threading.Thread(target=self._handle, args=(conn, addr), daemon=True)
            with self._handlers_lock:
                self._handlers = [h for h in self._handlers if h.is_alive()]
                self._handlers.append(t)
            t.start()

    def _handle(self, conn, addr):
        try:
            with conn:
                conn.settimeout(READ_TIMEOUT_SECONDS)
                chunks = []
                head = b""
                # The first 4 bytes decide: a file stream or an ordinary message.
                while len(head) < len(FILE_PREFIX):
                    chunk = conn.recv(len(FILE_PREFIX) - len(head))
                    if not chunk:
                        break
                    head += chunk
                if head:
                    chunks.append(head)
                if head == FILE_PREFIX and self._on_file is not None:
                    # The handler sets its own timeout; the socket closes when it returns.
                    self._on_file(conn, _normalized(addr[0]), addr[1], head)
                    return
                while len(head) == len(FILE_PREFIX):  # fewer bytes means EOF already hit
                    chunk = conn.recv(4096)
                    if not chunk:
                        break
                    chunks.append(chunk)
            data = b"".join(chunks)
            if data:
                self._on_message(_normalized(addr[0]), addr[1], data)
        except Exception as e:
            self._on_error(f"Error handling client {addr}: {e}")
