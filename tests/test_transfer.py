import contextlib
import hashlib
import json
import os
import queue
import socket
import struct
import threading
import time
from pathlib import Path

import pytest

from chatter import crypto, file_store, transfer, wire
from chatter.file_store import EncryptedFile, piece_count
from chatter.keyring import KeyRing
from chatter.network import ChatServer
from chatter.storage import Connection
from chatter.transfer import (
    DONE,
    FAILED,
    FILE_MAGIC,
    MAX_UPLOADS,
    NEXT,
    REFUSED,
    Expected,
    InboundRegistry,
    PlainSource,
    UploadJob,
    upload,
)

REAL_PIECE_SIZE = file_store.PIECE_SIZE
PW = "Correct-Horse-9!"
DELAYS = (0.05, 0.05)


@pytest.fixture(autouse=True)
def small_pieces(monkeypatch):
    monkeypatch.setattr(file_store, "PIECE_SIZE", 1024)
    monkeypatch.setattr(transfer, "CONNECT_SECONDS", 0.5)
    monkeypatch.setattr(transfer, "FILE_IDLE_SECONDS", 5.0)


class Env:
    """A receiver (real ChatServer + InboundRegistry) and a sender keyring, both knowing each other."""

    def __init__(self, tmp_path: Path, receiver_password: str = PW):
        self.tmp = tmp_path
        self.server_keys = KeyRing()
        self.client_keys = KeyRing()
        self.registry = InboundRegistry(self.server_keys)
        self.server = ChatServer(lambda ip, port, data: None, lambda text: None,
                                 on_file=self.registry.handle_connection)
        self.port = self.server.start(0)
        sender_side = Connection("127.0.0.1", self.port, "#ffffff", password=PW, send_salt=os.urandom(16))
        self.client_keys.update([sender_side])
        self.send_key = sender_side.key
        receiver_side = Connection("127.0.0.1", 6000, "#ffffff", password=receiver_password)
        self.server_keys.update([receiver_side])
        self.recv_key = receiver_side.key
        self.inbox: queue.Queue = queue.Queue()  # receiver events
        self.outbox: queue.Queue = queue.Queue()  # sender events
        self.slots = threading.Semaphore(MAX_UPLOADS)
        self.jobs: list[UploadJob] = []
        self.threads: list[threading.Thread] = []

    def source_file(self, size: int, name: str = "src.bin") -> tuple[Path, bytes]:
        data = os.urandom(size)
        path = self.tmp / name
        path.write_bytes(data)
        return path, data

    def plain_source(self, path: Path) -> PlainSource:
        st = path.stat()
        return PlainSource(path, st.st_size, st.st_mtime_ns)

    def expect(self, file_id: str, data: bytes, sha256: str | None = None) -> Expected:
        e = Expected(file_id=file_id, conn_key=self.recv_key, size=len(data),
                     sha256=sha256 or hashlib.sha256(data).hexdigest(), file_key=os.urandom(32),
                     path=self.tmp / f"{file_id}.part", post=lambda *ev: self.inbox.put(ev))
        self.registry.expect(e)
        return e

    def upload(self, file_id: str, size: int, source, port: int | None = None) -> UploadJob:
        job = UploadJob(file_id=file_id, conn_key=self.send_key, address="127.0.0.1",
                        port=self.port if port is None else port, size=size, source=source,
                        post=lambda *ev: self.outbox.put(ev), cancel=threading.Event())
        t = threading.Thread(target=upload, args=(job, self.client_keys, self.slots, DELAYS), daemon=True)
        self.jobs.append(job)
        self.threads.append(t)
        t.start()
        return job

    def join(self) -> None:
        for t in self.threads:
            t.join(5)
            assert not t.is_alive()

    def close(self) -> None:
        for job in self.jobs:
            job.cancel.set()
        self.registry.cancel_all()
        for t in self.threads:
            t.join(5)
        self.server.stop()


@pytest.fixture
def env(tmp_path):
    e = Env(tmp_path)
    yield e
    e.close()


def collect(q: queue.Queue, timeout: float = 5.0) -> list[tuple]:
    """Events up to and including the first file_finished."""
    deadline = time.monotonic() + timeout
    events = []
    while True:
        ev = q.get(timeout=max(0.01, deadline - time.monotonic()))
        events.append(ev)
        if ev[0] == "file_finished":
            return events


def wait_progress(q: queue.Queue, n: int, timeout: float = 5.0) -> None:
    deadline = time.monotonic() + timeout
    while True:
        ev = q.get(timeout=max(0.01, deadline - time.monotonic()))
        assert ev[0] == "file_progress", ev
        if ev[2] == n:
            return


def drain(q: queue.Queue) -> list[tuple]:
    out = []
    while True:
        try:
            out.append(q.get_nowait())
        except queue.Empty:
            return out


def progress(events: list[tuple]) -> list[int]:
    return [ev[2] for ev in events if ev[0] == "file_progress"]


class RecordingSource:
    def __init__(self, inner):
        self.inner = inner
        self.reads: list[int] = []

    def problem(self):
        return self.inner.problem()

    def read(self, index):
        self.reads.append(index)
        return self.inner.read(index)


class GatedSource(RecordingSource):
    """Blocks reading piece `at` (and later ones) until `gate` is set."""

    def __init__(self, inner, at: int):
        super().__init__(inner)
        self.at = at
        self.gate = threading.Event()

    def read(self, index):
        if index >= self.at:
            self.gate.wait(5)
        return super().read(index)


def stored(e: Expected) -> bytes:
    ef = EncryptedFile(e.path, e.file_key, e.file_id)
    return b"".join(ef.read_piece(i) for i in range(piece_count(e.size)))


def open_raw(env: Env, file_id: str, size: int) -> tuple[socket.socket, bytes]:
    """A hand-written sender: connect and send a valid header; returns the socket and connection key."""
    salt, key = env.client_keys.file_send_key(env.send_key)
    body = json.dumps({"v": 1, "file_id": file_id, "size": size, "count": piece_count(size)}).encode()
    sealed = crypto.seal(key, body, FILE_MAGIC + salt)
    sock = socket.create_connection(("127.0.0.1", env.port), timeout=5)
    sock.sendall(FILE_MAGIC + salt + struct.pack(">I", len(sealed)) + sealed)
    return sock, key


def read_reply(sock: socket.socket) -> tuple[int, int]:
    buf = b""
    while len(buf) < 8:
        chunk = sock.recv(8 - len(buf))
        assert chunk, "connection closed before a reply"
        buf += chunk
    return struct.unpack(">II", buf)


def test_multi_piece_transfer_completes(env):
    path, data = env.source_file(10 * 1024 + 512)
    e = env.expect("f1", data)
    env.upload("f1", len(data), env.plain_source(path))
    sent = collect(env.outbox)
    received = collect(env.inbox)
    assert sent[-1] == ("file_finished", "f1", "done", "")
    assert received[-1] == ("file_finished", "f1", "done", "")
    assert progress(received) == list(range(1, 12))
    assert progress(sent)[-1] == 11
    assert stored(e) == data
    env.join()
    assert not env.registry.is_active("f1")


def test_real_piece_size_file(env, monkeypatch):
    monkeypatch.setattr(file_store, "PIECE_SIZE", REAL_PIECE_SIZE)
    path, data = env.source_file(3 * REAL_PIECE_SIZE + REAL_PIECE_SIZE // 2)
    e = env.expect("big", data)
    env.upload("big", len(data), env.plain_source(path))
    assert collect(env.outbox, 20)[-1] == ("file_finished", "big", "done", "")
    received = collect(env.inbox, 20)
    assert received[-1] == ("file_finished", "big", "done", "")
    assert progress(received) == [1, 2, 3, 4]
    assert stored(e) == data


def test_zero_byte_file(env):
    path, data = env.source_file(0)
    e = env.expect("empty", data)
    env.upload("empty", 0, env.plain_source(path))
    sent = collect(env.outbox)
    received = collect(env.inbox)
    assert sent == [("file_finished", "empty", "done", "")]
    assert received == [("file_finished", "empty", "done", "")]
    assert e.path.exists() and e.path.stat().st_size == 0


def test_resume_from_pieces_on_disk(env):
    path, data = env.source_file(10 * 1024 + 512)
    e = env.expect("res", data)
    ef = EncryptedFile(e.path, e.file_key, "res")
    for i in range(4):
        ef.append(i, data[i * 1024:(i + 1) * 1024])
    source = RecordingSource(env.plain_source(path))
    env.upload("res", len(data), source)
    assert collect(env.outbox)[-1] == ("file_finished", "res", "done", "")
    received = collect(env.inbox)
    assert received[-1] == ("file_finished", "res", "done", "")
    assert progress(received) == list(range(5, 12))
    assert source.reads == list(range(4, 11))
    assert stored(e) == data


def test_resume_drops_a_torn_last_record(env):
    path, data = env.source_file(5 * 1024)
    e = env.expect("torn", data)
    ef = EncryptedFile(e.path, e.file_key, "torn")
    for i in range(2):
        ef.append(i, data[i * 1024:(i + 1) * 1024])
    with open(e.path, "ab") as f:
        f.write(b"\0" * 100)  # half a record: a write cut short
    source = RecordingSource(env.plain_source(path))
    env.upload("torn", len(data), source)
    assert collect(env.outbox)[-1] == ("file_finished", "torn", "done", "")
    assert collect(env.inbox)[-1] == ("file_finished", "torn", "done", "")
    assert source.reads == [2, 3, 4]
    assert stored(e) == data


def test_unexpected_file_refused(env):
    path, data = env.source_file(3000)
    env.upload("nope", len(data), env.plain_source(path))
    assert collect(env.outbox) == [("file_finished", "nope", "refused", "")]
    env.join()
    assert drain(env.inbox) == []


def test_wrong_password_refused(tmp_path):
    env = Env(tmp_path, receiver_password="Another-Pass-77?")
    try:
        path, data = env.source_file(3000)
        env.expect("wp", data)
        env.upload("wp", len(data), env.plain_source(path))
        assert collect(env.outbox) == [("file_finished", "wp", "refused", "")]
        env.join()
        assert drain(env.inbox) == []
    finally:
        env.close()


def test_size_mismatch_refused(env):
    path, data = env.source_file(3000)
    env.expect("sz", data + b"x")
    env.upload("sz", len(data), env.plain_source(path))
    assert collect(env.outbox) == [("file_finished", "sz", "refused", "")]


def test_checksum_mismatch_fails(env):
    path, data = env.source_file(3000)
    env.expect("cs", data, sha256="0" * 64)
    env.upload("cs", len(data), env.plain_source(path))
    assert collect(env.outbox)[-1] == ("file_finished", "cs", "failed", "the other side couldn't save it")
    assert collect(env.inbox)[-1] == ("file_finished", "cs", "failed", "checksum mismatch")


def test_write_error_fails_both_sides(env, monkeypatch):
    def no_space(self, index, data):
        raise OSError(28, "No space")

    monkeypatch.setattr(EncryptedFile, "append", no_space)
    path, data = env.source_file(3000)
    env.expect("we", data)
    env.upload("we", len(data), env.plain_source(path))
    assert collect(env.outbox)[-1] == ("file_finished", "we", "failed", "the other side couldn't save it")
    kind, file_id, outcome, reason = collect(env.inbox)[-1]
    assert (kind, file_id, outcome) == ("file_finished", "we", "failed")
    assert reason.startswith("couldn't save the file") and "No space" in reason


def test_source_changed_before_attempt(env):
    path, data = env.source_file(3000)
    source = env.plain_source(path)
    st = path.stat()
    os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns + 5_000_000_000))
    env.expect("ch", data)
    env.upload("ch", len(data), source)
    assert collect(env.outbox) == [("file_finished", "ch", "source_failed", "the file changed")]
    env.join()
    assert drain(env.inbox) == []


def test_source_gone(env):
    path, data = env.source_file(3000)
    source = env.plain_source(path)
    path.unlink()
    env.upload("gone", len(data), source)
    assert collect(env.outbox) == [("file_finished", "gone", "source_failed", "the file is gone")]


def test_source_read_error(env):
    class Unreadable:
        def problem(self):
            return None

        def read(self, index):
            raise OSError(13, "Permission denied")

    env.expect("ro", b"x" * 3000)
    env.upload("ro", 3000, Unreadable())
    kind, file_id, outcome, reason = collect(env.outbox)[-1]
    assert (kind, file_id, outcome) == ("file_finished", "ro", "source_failed")
    assert reason.startswith("can't read the file (") and "Permission denied" in reason


def test_server_down_retries_then_interrupted(env, monkeypatch):
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        closed_port = probe.getsockname()[1]
    attempts = []
    real_connect = socket.create_connection

    def counting(address, *args, **kwargs):
        attempts.append(address)
        return real_connect(address, *args, **kwargs)

    monkeypatch.setattr(transfer.socket, "create_connection", counting)
    path, data = env.source_file(3000)
    env.upload("down", len(data), env.plain_source(path), port=closed_port)
    assert collect(env.outbox) == [("file_finished", "down", "interrupted", "")]
    assert attempts == [("127.0.0.1", closed_port)] * 3


def test_cancel_by_receiver_stops_sender(env):
    path, data = env.source_file(10 * 1024)
    env.expect("cr", data)
    source = GatedSource(env.plain_source(path), at=3)
    env.upload("cr", len(data), source)
    wait_progress(env.inbox, 3)
    env.registry.cancel("cr")
    source.gate.set()
    kind, file_id, outcome, _ = collect(env.outbox)[-1]
    assert (kind, file_id) == ("file_finished", "cr")
    assert outcome in ("refused", "interrupted")
    env.join()
    assert drain(env.inbox) == []
    assert not env.registry.is_active("cr")


def test_cancel_by_sender_posts_nothing(env):
    path, data = env.source_file(10 * 1024)
    env.expect("cs2", data)
    source = GatedSource(env.plain_source(path), at=3)
    job = env.upload("cs2", len(data), source)
    wait_progress(env.inbox, 3)
    job.cancel.set()
    before = drain(env.outbox)
    source.gate.set()
    env.join()
    assert all(ev[0] == "file_progress" for ev in before)
    assert drain(env.outbox) == []
    # The receiver only sees the connection end.
    assert collect(env.inbox) == [("file_finished", "cs2", "interrupted", "")]


def test_second_connection_for_active_file_refused(env):
    path, data = env.source_file(10 * 1024)
    env.expect("dup", data)
    source = GatedSource(env.plain_source(path), at=3)
    env.upload("dup", len(data), source)
    wait_progress(env.inbox, 3)
    assert env.registry.is_active("dup")
    sock, _ = open_raw(env, "dup", len(data))
    with sock:
        assert read_reply(sock) == (REFUSED, 0)
    source.gate.set()
    assert collect(env.outbox)[-1] == ("file_finished", "dup", "done", "")
    assert collect(env.inbox)[-1] == ("file_finished", "dup", "done", "")


def test_tampered_piece_fails(env):
    data = os.urandom(3000)
    env.expect("tp", data)
    sock, key = open_raw(env, "tp", len(data))
    with sock:
        assert read_reply(sock) == (NEXT, 0)
        frame = bytearray(crypto.seal(wire.file_piece_key(key, "tp"), data[:1024], b"tp|0|3"))
        frame[20] ^= 1
        sock.sendall(struct.pack(">I", len(frame)) + bytes(frame))
        assert read_reply(sock) == (FAILED, 0)
    assert collect(env.inbox) == [("file_finished", "tp", "failed", "received damaged data")]


def test_oversized_frame_closes(env):
    env.expect("big", b"x" * 3000)
    with socket.create_connection(("127.0.0.1", env.port), timeout=5) as sock:
        sock.sendall(FILE_MAGIC + os.urandom(16) + struct.pack(">I", 1 << 30))
        with contextlib.suppress(ConnectionResetError):  # a reset is a close too
            assert sock.recv(8) == b""
    # The socket closes only when the handler returns, so anything it posted is queued by now.
    assert drain(env.inbox) == []
    assert not env.registry.is_active("big")


def test_done_replies_at_once_when_nothing_is_missing(env):
    data = os.urandom(3000)
    e = env.expect("all", data)
    EncryptedFile(e.path, e.file_key, "all").write_all(data)
    sock, _ = open_raw(env, "all", len(data))
    with sock:
        assert read_reply(sock) == (DONE, 0)
    assert collect(env.inbox) == [("file_finished", "all", "done", "")]


# --- final review fixes ---

def test_header_from_an_address_no_contact_has_is_refused_without_deriving(env, monkeypatch):
    """The file's contact is saved as 10.9.8.7: a header from 127.0.0.1 is refused before any
    password is tried, so a stranger can't make this side run scrypt."""
    contact = Connection("10.9.8.7", 6000, "#ffffff", password=PW)
    env.server_keys.update([contact])
    env.recv_key = contact.key
    data = os.urandom(3000)
    env.expect("far", data)
    env.client_keys.file_send_key(env.send_key)  # the sender's own key, derived beforehand
    derived = []
    real = crypto.derive_key
    monkeypatch.setattr(crypto, "derive_key", lambda *a, **kw: derived.append(a) or real(*a, **kw))
    sock, _ = open_raw(env, "far", len(data))
    with sock:
        assert read_reply(sock) == (REFUSED, 0)
    assert derived == []
    assert drain(env.inbox) == []


def test_slow_resume_check_does_not_time_the_sender_out(env, monkeypatch):
    """The receiver re-hashes the pieces it already has before its first reply; the sender's
    wait for that reply grows with the file's size, so a slow disk can't make it give up."""
    monkeypatch.setattr(transfer, "FILE_IDLE_SECONDS", 0.5)
    monkeypatch.setattr(transfer, "VERIFY_RATE", 5000)  # 10.5 KB: the first and last waits get 2 s more
    path, data = env.source_file(10 * 1024 + 512)
    e = env.expect("slow", data)
    ef = EncryptedFile(e.path, e.file_key, "slow")
    for i in range(4):
        ef.append(i, data[i * 1024:(i + 1) * 1024])
    real = EncryptedFile.read_piece

    def slow(self, index):
        time.sleep(0.2)
        return real(self, index)

    monkeypatch.setattr(EncryptedFile, "read_piece", slow)
    env.upload("slow", len(data), env.plain_source(path))
    assert collect(env.outbox)[-1] == ("file_finished", "slow", "done", "")
    assert collect(env.inbox)[-1] == ("file_finished", "slow", "done", "")


def test_resume_over_a_wrong_piece_on_disk_fails_the_checksum(env):
    path, data = env.source_file(5 * 1024)
    e = env.expect("bad", data)
    ef = EncryptedFile(e.path, e.file_key, "bad")
    ef.append(0, data[:1024])
    ef.append(1, os.urandom(1024))  # sealed fine, but not the sender's piece
    source = RecordingSource(env.plain_source(path))
    env.upload("bad", len(data), source)
    assert collect(env.outbox)[-1] == ("file_finished", "bad", "failed", "the other side couldn't save it")
    assert collect(env.inbox)[-1] == ("file_finished", "bad", "failed", "checksum mismatch")
    assert source.reads == [2, 3, 4]


def test_error_without_a_message_names_its_type(env):
    class Broken:
        def problem(self):
            return None

        def read(self, index):
            raise ValueError()

    env.expect("bug", b"x" * 3000)
    env.upload("bug", 3000, Broken())
    assert collect(env.outbox)[-1] == ("file_finished", "bug", "interrupted", "unexpected error (ValueError)")
    env.join()


def test_cancel_during_resume_check_stops_quietly(env, monkeypatch):
    path, data = env.source_file(6 * 1024)
    e = env.expect("chk", data)
    ef = EncryptedFile(e.path, e.file_key, "chk")
    for i in range(4):
        ef.append(i, data[i * 1024:(i + 1) * 1024])
    real = EncryptedFile.read_piece
    reads: list[int] = []
    at_one, gate = threading.Event(), threading.Event()

    def gated(self, index):
        reads.append(index)
        if index == 1:
            at_one.set()
            gate.wait(5)
        return real(self, index)

    monkeypatch.setattr(EncryptedFile, "read_piece", gated)
    env.upload("chk", len(data), env.plain_source(path))
    assert at_one.wait(5)
    env.registry.cancel("chk")
    gate.set()
    env.join()
    assert reads == [0, 1]
    assert drain(env.inbox) == []
    assert collect(env.outbox)[-1][2] in ("refused", "interrupted")


@pytest.mark.parametrize("where", ["problem", "read"])
def test_unexpected_error_in_an_upload_still_ends_it(env, where):
    class Broken:
        def problem(self):
            if where == "problem":
                raise ValueError("bad state")
            return None

        def read(self, index):
            raise ValueError("bad state")

    env.expect("bug", b"x" * 3000)
    env.upload("bug", 3000, Broken())
    kind, file_id, outcome, reason = collect(env.outbox)[-1]
    assert (kind, file_id, outcome) == ("file_finished", "bug", "interrupted")
    assert "bad state" in reason
    env.join()
