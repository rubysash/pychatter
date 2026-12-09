"""File connections: stream a file in sealed pieces from sender to receiver, with resume and cancel.

Protocol (all integers big-endian; strictly request/reply, so neither side ever has
unread bytes in flight when the other closes after a final reply):
  1. sender -> PCF1 || salt(16) || u32 len || seal(key, json{"v":1,"file_id","size","count"}, aad=PCF1||salt)
  2. receiver -> 8-byte reply (code, value): NEXT(first missing piece), DONE/FAILED at once when
     nothing is missing, or REFUSED.
  3. sender -> per piece: u32 len || seal(file_piece_key(key, file_id), piece, aad="file_id|i|count");
     receiver stores it re-sealed in an EncryptedFile and replies NEXT(i+1).
  4. after the last piece the receiver checks the SHA-256 and replies DONE or FAILED.

The receiver hashes the plaintext as pieces arrive; on a resume it first re-hashes the pieces it
already has, before its first reply. The sender's waits for that first reply and for the final
one grow with the file's size (see _reply_wait), so a big resume can't time it out.

Upload threads and server handler threads never touch Tk or the DB: they only call `post`.
"""

import contextlib
import hashlib
import json
import socket
import struct
import threading
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol

from chatter import crypto, file_store, wire
from chatter.file_store import EncryptedFile, piece_count, piece_len
from chatter.keyring import KeyRing, UnknownConnectionError, UnreadablePasswordError

FILE_MAGIC = b"PCF1"
FILE_IDLE_SECONDS = 60.0
CONNECT_SECONDS = 10.0
RETRY_DELAYS = (2.0, 10.0, 30.0)
MAX_UPLOADS = 3
MAX_HEADER = 4096
VERIFY_RATE = 20 << 20  # bytes a second the receiver is assumed to re-read and hash, at the least

NEXT = 0
DONE = 1
REFUSED = 2
FAILED = 3

SLOT_POLL_SECONDS = 0.5
_FRAME_SLACK = 64  # a sealed piece is PIECE_SIZE + nonce + tag (28 bytes)
_REPLY = struct.Struct(">II")
_LEN = struct.Struct(">I")
_THEY_FAILED = "the other side couldn't save it"


class _Stream:
    """Exact reads and whole writes on a socket, starting with bytes already read."""

    def __init__(self, sock: socket.socket, initial: bytes = b""):
        self._sock = sock
        self._buf = bytearray(initial)

    def read_exact(self, n: int) -> bytes:
        while len(self._buf) < n:
            chunk = self._sock.recv(n - len(self._buf))
            if not chunk:
                raise ConnectionError("connection closed")
            self._buf += chunk
        data = bytes(self._buf[:n])
        del self._buf[:n]
        return data

    def read_frame(self, limit: int) -> bytes:
        (n,) = _LEN.unpack(self.read_exact(_LEN.size))
        if n > limit:
            raise ConnectionError("frame too long")
        return self.read_exact(n)

    def read_reply(self) -> tuple[int, int]:
        return _REPLY.unpack(self.read_exact(_REPLY.size))

    def send(self, data: bytes) -> None:
        self._sock.sendall(data)

    def reply(self, code: int, value: int = 0) -> None:
        self.send(_REPLY.pack(code, value))


def _piece_aad(file_id: str, index: int, count: int) -> bytes:
    return f"{file_id}|{index}|{count}".encode()


def _header_aad(salt: bytes) -> bytes:
    return FILE_MAGIC + salt


def _reply_wait(size: int) -> float:
    """Seconds the sender waits for the receiver's first and final replies: before its first
    reply a resuming receiver re-hashes the pieces it already has, up to the whole file."""
    return FILE_IDLE_SECONDS + size / VERIFY_RATE


def _parse_header(plaintext: bytes) -> tuple[str, int, int] | None:
    """(file_id, size, count) from an opened header; None if malformed."""
    try:
        obj = json.loads(plaintext.decode("utf-8"))
    except ValueError:
        return None
    if not isinstance(obj, dict) or obj.get("v") != 1:
        return None
    file_id, size, count = obj.get("file_id"), obj.get("size"), obj.get("count")
    if not isinstance(file_id, str) or type(size) is not int or type(count) is not int:
        return None
    return file_id, size, count


# ---- sender ----

class PieceSource(Protocol):
    def problem(self) -> str | None:
        """Why the file can't be sent now, or None."""

    def read(self, index: int) -> bytes:
        """The plaintext of piece `index`; raises OSError."""


class PlainSource:
    """The original file on disk, read where it is (never copied)."""

    def __init__(self, path: Path, size: int, mtime_ns: int):
        self.path = Path(path)
        self.size = size
        self.mtime_ns = mtime_ns

    def problem(self) -> str | None:
        try:
            st = self.path.stat()
        except FileNotFoundError:
            return "the file is gone"
        except OSError as e:
            return f"can't read the file ({e})"
        if st.st_size != self.size or st.st_mtime_ns != self.mtime_ns:
            return "the file changed"
        return None

    def read(self, index: int) -> bytes:
        size = file_store.PIECE_SIZE
        with open(self.path, "rb") as f:
            f.seek(index * size)
            return f.read(size)


class StoredSource:
    """A copy kept in the encrypted store (e.g. a pasted screenshot)."""

    def __init__(self, ef: EncryptedFile):
        self.ef = ef

    def problem(self) -> str | None:
        return None if self.ef.path.exists() else "the stored copy is gone"

    def read(self, index: int) -> bytes:
        try:
            return self.ef.read_piece(index)
        except crypto.DecryptionError as e:
            raise OSError("the stored copy is damaged") from e


@dataclass
class UploadJob:
    file_id: str
    conn_key: str
    address: str
    port: int
    size: int
    source: PieceSource
    post: Callable[..., None]
    cancel: threading.Event


class _SourceError(Exception):
    """The sender can't read its own file; not a connection problem, so never retried."""


def upload(job: UploadJob, keyring: KeyRing, slots: threading.Semaphore,
           delays: tuple[float, ...] = RETRY_DELAYS) -> None:
    """Send one file (run on its own thread). Waits for one of the upload slots first."""
    while not slots.acquire(timeout=SLOT_POLL_SECONDS):
        if job.cancel.is_set():
            return
    try:
        if not job.cancel.is_set():
            _upload(job, keyring, delays)
    except Exception as e:  # a bug or an odd source: the line must never stay "sending"
        if not job.cancel.is_set():
            reason = f"unexpected error ({str(e) or type(e).__name__})"
            job.post("file_finished", job.file_id, "interrupted", reason)
    finally:
        slots.release()


def _upload(job: UploadJob, keyring: KeyRing, delays: tuple[float, ...]) -> None:
    def post(*event) -> None:
        if not job.cancel.is_set():
            job.post(*event)

    for delay in (None, *delays):
        if delay is not None and job.cancel.wait(delay):
            return
        if job.cancel.is_set():
            return
        problem = job.source.problem()
        if problem is not None:
            post("file_finished", job.file_id, "source_failed", problem)
            return
        try:
            salt, key = keyring.file_send_key(job.conn_key)  # each attempt: the password may have changed
        except (UnknownConnectionError, UnreadablePasswordError, ValueError) as e:
            # No usable password for the contact any more (deleted, reset, unreadable): retrying won't help.
            post("file_finished", job.file_id, "interrupted", str(e))
            return
        try:
            result = _attempt(job, salt, key, post)
        except _SourceError as e:
            post("file_finished", job.file_id, "source_failed", str(e))
            return
        except OSError:
            continue  # connection refused / lost / timed out: try again after the next delay
        if result is not None:
            post("file_finished", job.file_id, *result)
        return
    post("file_finished", job.file_id, "interrupted", "")


def _attempt(job: UploadJob, salt: bytes, key: bytes,
             post: Callable[..., None]) -> tuple[str, str] | None:
    """One connection. Returns (outcome, reason), or None when cancelled.
    Raises OSError for connection problems and _SourceError when the file can't be read."""
    count = piece_count(job.size)
    header = json.dumps({"v": 1, "file_id": job.file_id, "size": job.size, "count": count}).encode()
    sealed = crypto.seal(key, header, _header_aad(salt))
    piece_key = wire.file_piece_key(key, job.file_id)
    with socket.create_connection((job.address, job.port), timeout=CONNECT_SECONDS) as sock:
        sock.settimeout(_reply_wait(job.size))  # the first reply may follow a resume's re-hash
        stream = _Stream(sock)
        stream.send(FILE_MAGIC + salt + _LEN.pack(len(sealed)) + sealed)
        sent_any = False
        while True:
            code, value = stream.read_reply()
            sock.settimeout(FILE_IDLE_SECONDS)
            if job.cancel.is_set():
                return None
            if code == DONE:
                if sent_any:
                    post("file_progress", job.file_id, count)
                return "done", ""
            if code == REFUSED:
                return "refused", ""
            if code == FAILED:
                return "failed", _THEY_FAILED
            if code != NEXT or not 0 <= value < count:
                raise ConnectionError(f"unexpected reply {code} {value}")
            post("file_progress", job.file_id, value)  # the first NEXT is the receiver's resume point
            try:
                piece = job.source.read(value)
            except OSError as e:
                raise _SourceError(f"can't read the file ({e})") from e
            if len(piece) != piece_len(job.size, value):
                raise _SourceError("the file changed")
            if job.cancel.is_set():
                return None
            frame = crypto.seal(piece_key, piece, _piece_aad(job.file_id, value, count))
            stream.send(_LEN.pack(len(frame)) + frame)
            sent_any = True
            if value == count - 1:  # the final reply comes after the receiver's checksum
                sock.settimeout(_reply_wait(job.size))


# ---- receiver ----

@dataclass
class Expected:
    file_id: str
    conn_key: str
    size: int
    sha256: str
    file_key: bytes
    path: Path
    post: Callable[..., None]
    cancel: threading.Event = field(default_factory=threading.Event)


class InboundRegistry:
    """The files this side has accepted, and the file connections streaming them."""

    def __init__(self, keyring: KeyRing):
        self._keyring = keyring
        self._lock = threading.Lock()
        self._expected: dict[str, Expected] = {}
        self._active: dict[str, socket.socket] = {}

    def expect(self, e: Expected) -> None:
        """Accept connections for `e.file_id`, replacing (and cancelling) an older entry."""
        with self._lock:
            conn = self._drop(e.file_id)
            self._expected[e.file_id] = e
        _shut(conn)

    def cancel(self, file_id: str) -> None:
        with self._lock:
            conn = self._drop(file_id)
        _shut(conn)

    def cancel_all(self) -> None:
        with self._lock:
            conns = [self._drop(file_id) for file_id in {*self._expected, *self._active}]
        for conn in conns:
            _shut(conn)

    def is_active(self, file_id: str) -> bool:
        with self._lock:
            return file_id in self._active

    def _drop(self, file_id: str) -> socket.socket | None:
        """Cancel and forget `file_id`; returns its active socket to shut. Hold the lock."""
        e = self._expected.pop(file_id, None)
        if e is not None:
            e.cancel.set()
        return self._active.pop(file_id, None)

    def _post(self, e: Expected, *event) -> None:
        # Under the lock: once cancel() returns, nothing more is posted for that entry.
        with self._lock:
            if not e.cancel.is_set():
                e.post(*event)

    def handle_connection(self, conn: socket.socket, ip: str, port: int, initial: bytes) -> None:
        """ChatServer's on_file callback: runs on the server's handler thread, inside `with conn`."""
        conn.settimeout(FILE_IDLE_SECONDS)
        stream = _Stream(conn, initial)
        try:
            opened = self._open_header(stream, conn, ip)
        except OSError:
            return  # closed, timed out or oversized before any expectation matched: nothing to report
        if opened is None:
            with contextlib.suppress(OSError):
                stream.reply(REFUSED)
            return
        e, key = opened
        try:
            self._receive(stream, e, key)
        finally:
            with self._lock:
                if self._active.get(e.file_id) is conn:
                    del self._active[e.file_id]

    def _open_header(self, stream: _Stream, conn: socket.socket, ip: str) -> tuple[Expected, bytes] | None:
        """Read and open the header sent from `ip`; on success the file is marked active on `conn`.
        None means refuse: no expectation, a sender none of the expected contacts matches (no key
        is derived then), wrong contact, size/count mismatch or already active."""
        if stream.read_exact(len(FILE_MAGIC)) != FILE_MAGIC:
            raise ConnectionError("not a file connection")
        salt = stream.read_exact(crypto.SALT_LEN)
        blob = stream.read_frame(MAX_HEADER)
        aad = _header_aad(salt)
        with self._lock:
            conn_keys = list(dict.fromkeys(e.conn_key for e in self._expected.values()))
        opened = self._keyring.open_file_header(ip, conn_keys, salt, aad, blob)
        if opened is None:
            return None
        conn_key, key, plaintext = opened
        header = _parse_header(plaintext)
        if header is None:
            return None
        file_id, size, count = header
        with self._lock:
            e = self._expected.get(file_id)
        if e is None:
            return None
        if e.conn_key != conn_key:
            # Two contacts may share a password: only this file's contact may send it.
            again = self._keyring.open_file_header(ip, [e.conn_key], salt, aad, blob)
            if again is None:
                return None
            key = again[1]
        if size != e.size or count != piece_count(e.size):
            return None
        with self._lock:
            if self._expected.get(file_id) is not e or file_id in self._active:
                return None
            self._active[file_id] = conn
        return e, key

    def _finish(self, stream: _Stream, e: Expected, code: int, outcome: str, reason: str = "") -> None:
        """Report a final outcome, forget the file and tell the sender."""
        self._post(e, "file_finished", e.file_id, outcome, reason)
        with self._lock:
            if self._expected.get(e.file_id) is e:
                del self._expected[e.file_id]
        with contextlib.suppress(OSError):  # the outcome stands; the sender sees a lost connection
            stream.reply(code)

    def _receive(self, stream: _Stream, e: Expected, key: bytes) -> None:
        file_id, size = e.file_id, e.size
        count = piece_count(size)
        ef = EncryptedFile(e.path, e.file_key, file_id)
        digest = hashlib.sha256()  # of the plaintext so far: no whole-file re-read at the end
        try:
            have = ef.pieces_on_disk(size)
            ef.truncate(have, size)  # drop a record cut short after the last whole piece
            for i in range(have):  # a resume: before the first reply (the sender waits longer for it)
                if e.cancel.is_set():  # quit, Erase or reset: stop quietly, nothing to report
                    return
                digest.update(ef.read_piece(i))
        except (OSError, crypto.DecryptionError) as ex:
            self._finish(stream, e, FAILED, "failed", f"couldn't save the file ({ex})")
            return
        piece_key = wire.file_piece_key(key, file_id)
        limit = file_store.PIECE_SIZE + _FRAME_SLACK
        try:
            for i in range(have, count):
                stream.reply(NEXT, i)
                frame = stream.read_frame(limit)
                try:
                    piece = crypto.open_(piece_key, frame, _piece_aad(file_id, i, count))
                except crypto.DecryptionError:
                    piece = None
                if piece is None or len(piece) != piece_len(size, i):
                    self._finish(stream, e, FAILED, "failed", "received damaged data")
                    return
                try:
                    ef.append(i, piece)
                except OSError as ex:
                    self._finish(stream, e, FAILED, "failed", f"couldn't save the file ({ex})")
                    return
                digest.update(piece)
                self._post(e, "file_progress", file_id, i + 1)
        except OSError:
            self._post(e, "file_finished", file_id, "interrupted", "")
            return
        if digest.hexdigest() == e.sha256:
            self._finish(stream, e, DONE, "done")
        else:
            self._finish(stream, e, FAILED, "failed", "checksum mismatch")


def _shut(conn: socket.socket | None) -> None:
    """Wake a handler blocked on `conn`; its own thread closes it."""
    if conn is not None:
        with contextlib.suppress(OSError):  # already closed by its handler
            conn.shutdown(socket.SHUT_RDWR)
