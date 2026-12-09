import datetime
import os
import re
import threading
from pathlib import Path

import pytest
from file_nodes import Node, pair, pump
from PIL import Image

from chatter import file_store, files, transfer
from chatter.file_store import EncryptedFile
from chatter.thumbs import load_thumbnail, png_bytes
from chatter.transfer import PlainSource

REAL_PIECE_SIZE = file_store.PIECE_SIZE
PW = "Correct-Horse-9!"


class Gate:
    """PlainSource.read blocks at piece `at` and later ones until opened: a slow file."""

    def __init__(self, monkeypatch, at: int):
        self.reached = threading.Event()
        self.opened = threading.Event()
        real = PlainSource.read

        def read(source, index):
            if index >= at and not self.opened.is_set():
                self.reached.set()
                self.opened.wait(10)
            return real(source, index)

        monkeypatch.setattr(PlainSource, "read", read)


class Net:
    def __init__(self, tmp_path: Path, monkeypatch):
        self.tmp = tmp_path
        self.monkeypatch = monkeypatch
        self.nodes: list[Node] = []
        self.gates: list[Gate] = []

    def pair(self, password: str = PW) -> tuple[Node, Node]:
        for name in ("alice", "bob"):
            self.nodes.append(Node(self.tmp, name))
        a, b = self.nodes[-2:]
        pair(a, b, password)
        return a, b

    def gate(self, at: int = 3) -> Gate:
        g = Gate(self.monkeypatch, at)
        self.gates.append(g)
        return g

    def source(self, data: bytes, name: str = "doc.bin") -> Path:
        path = self.tmp / "src" / name
        path.parent.mkdir(exist_ok=True)
        path.write_bytes(data)
        return path

    def close(self) -> None:
        for g in self.gates:
            g.opened.set()
        for node in self.nodes:
            node.stop()
        left = [t.name for t in threading.enumerate() if t.name.startswith(("upload ", "prepare ", "save "))]
        assert left == [], f"threads outlived the test: {left}"


@pytest.fixture
def net(tmp_path, monkeypatch):
    monkeypatch.setattr(file_store, "PIECE_SIZE", 1024)
    monkeypatch.setattr(transfer, "CONNECT_SECONDS", 0.5)
    monkeypatch.setattr(transfer, "FILE_IDLE_SECONDS", 5.0)
    n = Net(tmp_path, monkeypatch)
    yield n
    n.close()


def send(net: Net, a: Node, b: Node, data: bytes, name: str = "doc.bin") -> tuple[str, Path]:
    path = net.source(data, name)
    assert a.files.send_file(a.key_for(b), path) is None
    return newest_out(a), path


def newest_out(node: Node) -> str:
    return [m for m in node.store.file_messages() if m.direction == "out"][-1].file.id


def both(a: Node, b: Node, file_id: str, state: str):
    return lambda: a.state(file_id) == state and b.state(file_id) == state


def stored(node: Node, file_id: str) -> Path:
    return node.store.stored_path(node.row(file_id).file.disk)


def no_auto(node: Node) -> None:
    node.store.set_file_settings(0, 10)


def test_send_small_file_end_to_end(net, tmp_path):
    a, b = net.pair()
    data = os.urandom(10 * 1024 + 512)
    file_id, path = send(net, a, b, data)
    out = a.row(file_id)
    assert out.text == "doc.bin" and out.file.path == str(path) and out.file.size == len(data)
    pump(a, b, until=both(a, b, file_id, "done"))
    f = b.row(file_id).file
    dest = tmp_path / "exported.bin"
    EncryptedFile(b.store.stored_path(f.disk), f.key, f.id).export(dest, f.size)
    assert dest.read_bytes() == data
    assert a.files.live() == {} and b.files.live() == {}
    assert b.row(file_id).text == "doc.bin" and b.row(file_id).file.mime == "application/octet-stream"


def test_send_image_carries_thumbnail(net):
    a, b = net.pair()
    png = png_bytes(Image.new("RGB", (640, 480), (200, 30, 30)))
    file_id, _ = send(net, a, b, png, "photo.png")
    pump(a, b, until=both(a, b, file_id, "done"))
    f = b.row(file_id).file
    assert f.mime == "image/png" and f.thumb is not None and load_thumbnail(f.thumb) is not None
    assert a.row(file_id).file.thumb == f.thumb


def test_big_file_waits_for_accept_then_completes(net):
    a, b = net.pair()
    no_auto(b)
    data = os.urandom(5000)
    file_id, _ = send(net, a, b, data)
    pump(a, b, until=both(a, b, file_id, "offered"))
    b.files.accept(file_id)
    pump(a, b, until=both(a, b, file_id, "done"))
    assert b.files.open_bytes(file_id) == data


def test_decline_reaches_sender(net):
    a, b = net.pair()
    no_auto(b)
    file_id, _ = send(net, a, b, os.urandom(5000))
    pump(a, b, until=both(a, b, file_id, "offered"))
    b.files.decline(file_id)
    pump(a, b, until=lambda: a.state(file_id) == "declined")
    assert b.state(file_id) == "declined"


def test_receiver_cancel_mid_transfer(net):
    a, b = net.pair()
    gate = net.gate(at=3)
    file_id, _ = send(net, a, b, os.urandom(10 * 1024))
    pump(a, b, until=lambda: gate.reached.is_set() and b.state(file_id) == "receiving")
    b.files.cancel(file_id)
    pump(a, b, until=both(a, b, file_id, "cancelled"))
    gate.opened.set()
    assert a.files.live() == {}


def test_sender_cancel_mid_transfer(net):
    a, b = net.pair()
    gate = net.gate(at=3)
    file_id, _ = send(net, a, b, os.urandom(10 * 1024))
    pump(a, b, until=lambda: gate.reached.is_set() and b.state(file_id) == "receiving")
    partial = stored(b, file_id)
    assert partial.exists()
    a.files.cancel(file_id)
    assert a.state(file_id) == "cancelled"
    pump(a, b, until=lambda: b.state(file_id) == "cancelled")
    assert not partial.exists() and list(b.store.files_dir.iterdir()) == []
    gate.opened.set()


def test_file_changed_before_accept(net):
    a, b = net.pair()
    no_auto(b)
    data = os.urandom(5000)
    file_id, path = send(net, a, b, data)
    pump(a, b, until=both(a, b, file_id, "offered"))
    path.write_bytes(data + b"more")
    b.files.accept(file_id)
    pump(a, b, until=both(a, b, file_id, "failed"))
    assert a.row(file_id).file.reason == "the file changed"
    assert b.row(file_id).file.reason == "the file changed"


def test_interrupted_then_resume_after_restart(net):
    a, b = net.pair()
    gate = net.gate(at=3)
    data = os.urandom(10 * 1024 + 100)
    file_id, _ = send(net, a, b, data)
    pump(a, b, until=lambda: gate.reached.is_set() and b.state(file_id) == "receiving")
    port = b.port
    b.stop()
    gate.opened.set()
    pump(a, until=lambda: a.state(file_id) == "interrupted", timeout=10)
    b.start()  # a new FileManager over the same store, the server on the same port
    assert b.port == port and b.state(file_id) == "interrupted"
    a.files.resume(file_id)
    assert a.state(file_id) == "sending"
    pump(a, b, until=both(a, b, file_id, "done"))
    assert b.files.open_bytes(file_id) == data


def test_screenshot_send_stored_encrypted_on_sender(net):
    a, b = net.pair()
    png = png_bytes(Image.new("RGB", (300, 200), (10, 120, 220)))
    assert a.files.send_screenshot(a.key_for(b), png) is None
    file_id = newest_out(a)
    out = a.row(file_id).file
    assert re.fullmatch(r"screenshot-\d{8}-\d{6}\.png", out.name) and out.mime == "image/png"
    assert out.state == "offered" and out.path == "" and out.thumb is not None and out.offered_at
    copy = stored(a, file_id)
    assert copy.exists() and b"\x89PNG" not in copy.read_bytes()
    pump(a, b, until=both(a, b, file_id, "done"))
    assert a.files.open_bytes(file_id) == png
    assert b.files.open_bytes(file_id) == png


def test_zero_byte_file_end_to_end(net):
    a, b = net.pair()
    file_id, _ = send(net, a, b, b"", "empty.txt")
    pump(a, b, until=both(a, b, file_id, "done"))
    assert b.files.open_bytes(file_id) == b""


def expired_offer(net: Net) -> tuple[Node, Node, str]:
    a, b = net.pair()
    no_auto(b)
    file_id, _ = send(net, a, b, os.urandom(5000))
    pump(a, b, until=both(a, b, file_id, "offered"))
    a.files.expire(datetime.datetime.now() + datetime.timedelta(days=29))
    assert a.state(file_id) == "offered"
    a.files.expire(datetime.datetime.now() + datetime.timedelta(days=31))
    out = a.row(file_id).file
    assert out.state == "not_accepted" and out.path == ""
    return a, b, file_id


def test_offer_expires_after_30_days(net):
    expired_offer(net)


def test_accept_after_expiry_gets_cancelled(net):
    a, b, file_id = expired_offer(net)
    b.files.accept(file_id)
    pump(a, b, until=lambda: b.state(file_id) == "failed")
    assert b.row(file_id).file.reason == "no longer available"
    assert a.state(file_id) == "not_accepted"


def test_no_password_contact_refused(net):
    a, b = net.pair(password="")
    path = net.source(b"hello")
    assert a.files.send_file(a.key_for(b), path) == "Set a password for bob to send files"
    assert a.files.send_screenshot(a.key_for(b), b"png") == "Set a password for bob to send files"
    assert a.files.send_file("127.0.0.1:1", path) == "Set a password for 127.0.0.1:1 to send files"
    assert a.store.file_messages() == []


def test_send_file_refusals(net, monkeypatch):
    a, b = net.pair()
    assert a.files.send_file(a.key_for(b), net.tmp) == "Pick a file to send"
    assert a.files.send_file(a.key_for(b), net.tmp / "missing.bin") == "Pick a file to send"
    monkeypatch.setattr(files, "MAX_FILE_SIZE", 10)
    assert a.files.send_file(a.key_for(b), net.source(b"x" * 11)) == "Files can be at most 32 GB"
    assert a.store.file_messages() == []


def test_messages_flow_during_transfer(net):
    a, b = net.pair()
    gate = net.gate(at=3)
    file_id, _ = send(net, a, b, os.urandom(10 * 1024))
    pump(a, b, until=lambda: gate.reached.is_set() and b.state(file_id) == "receiving")
    a.events.send("127.0.0.1", b.port, "still here")
    pump(a, b, until=lambda: [m.text for m in b.received] == ["still here"])
    assert b.state(file_id) == "receiving"
    gate.opened.set()
    pump(a, b, until=both(a, b, file_id, "done"))


def test_real_piece_size_end_to_end(net, monkeypatch):
    monkeypatch.setattr(file_store, "PIECE_SIZE", REAL_PIECE_SIZE)
    a, b = net.pair()
    data = os.urandom(3 * REAL_PIECE_SIZE + REAL_PIECE_SIZE // 2)
    file_id, _ = send(net, a, b, data)
    pump(a, b, until=both(a, b, file_id, "done"), timeout=30)
    assert b.files.open_bytes(file_id) == data
