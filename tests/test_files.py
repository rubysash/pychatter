import base64
import datetime
import hashlib
import os
import secrets
import threading
import time
from dataclasses import replace

import pytest

from chatter import file_store
from chatter.file_store import EncryptedFile
from chatter.files import (
    BROKEN_OFFER,
    DISK_MARGIN,
    FileManager,
    auto_accept,
    parse_offer,
    safe_name,
)
from chatter.keyring import Decoded, KeyRing
from chatter.storage import Connection, FileInfo, Message

PW = "Correct-Horse-9!"
ADDR, PORT = "127.0.0.1", 6000
KEY = f"{ADDR}:{PORT}"
OTHER_ADDR, OTHER_PORT = "127.0.0.2", 6001
OTHER_KEY = f"{OTHER_ADDR}:{OTHER_PORT}"
TODAY = datetime.date.today().isoformat()


class FakeEvents:
    """Records sealed controls and what transfer/save threads post."""

    def __init__(self):
        self.sent: list[tuple[str, int, dict]] = []
        self.posted: list[tuple] = []

    def send_control(self, address, port, ctl):
        self.sent.append((address, port, ctl))

    def poster(self):
        def post(kind, *args):
            self.posted.append((kind, *args))
        return post


class Env:
    def __init__(self, store, free: int = 10 << 40):
        self.store = store
        store.save_connection(ADDR, PORT, "#ffffff", "Bob")
        store.set_password(ADDR, PORT, PW)
        store.save_connection(OTHER_ADDR, OTHER_PORT, "#ffffff", "Carol")
        store.set_password(OTHER_ADDR, OTHER_PORT, PW)
        self.keyring = KeyRing()
        self.keyring.update(store.connections())
        self.events = FakeEvents()
        self.free = free
        self.fm = self.manager()

    def manager(self) -> FileManager:
        names = {KEY: "Bob", OTHER_KEY: "Carol"}
        return FileManager(self.store, self.keyring, self.events, lambda key: names.get(key, key),
                           disk_free=lambda path: self.free)

    def offer(self, size: int = 1000, name: str = "a.txt", sha256: str | None = None,
              thumb: str | None = None, conn_key: str = KEY, **extra) -> tuple[str, bool]:
        ctl = {"kind": "file_offer", "file_id": secrets.token_hex(16), "name": name, "size": size,
               "sha256": sha256 or "ab" * 32, "mime": "text/plain", "thumb": thumb, **extra}
        return ctl["file_id"], self.control(ctl, conn_key)

    def control(self, ctl: dict, conn_key: str = KEY) -> bool:
        addr, port = (ADDR, PORT) if conn_key == KEY else (OTHER_ADDR, OTHER_PORT)
        message = Message("2026-12-09 10:00:00", addr, port, "", "in", "success", peer=addr)
        decoded = Decoded("success", "", conn_key, secrets.token_hex(16), addr, port=port, control=ctl)
        return self.fm.on_control(message, decoded)

    def row(self, file_id: str) -> Message:
        return next(m for m in self.store.file_messages() if m.file.id == file_id)

    def state(self, file_id: str) -> str:
        return self.row(file_id).file.state

    def stored(self, file_id: str):
        return self.store.stored_path(self.row(file_id).file.disk)

    def kinds(self) -> list[str]:
        return [ctl["kind"] for _, _, ctl in self.events.sent]

    def expected(self, fm: FileManager | None = None) -> set[str]:
        return set((fm or self.fm).registry._expected)

    def contact(self) -> Connection:
        return next(c for c in self.store.connections() if c.key == KEY)


@pytest.fixture
def env(store):
    e = Env(store)
    yield e
    e.fm.forget()


@pytest.fixture
def small_pieces(monkeypatch):
    monkeypatch.setattr(file_store, "PIECE_SIZE", 1024)


def test_safe_name_cases():
    assert safe_name(r"..\..\evil.exe") == "evil.exe"
    assert safe_name("../../etc/passwd") == "passwd"
    assert safe_name("CON.txt") == "_CON.txt"
    assert safe_name("lpt9") == "_lpt9"
    assert safe_name("CONSOLE.txt") == "CONSOLE.txt"
    assert safe_name("a\x00b\x1fc?.png") == "abc.png"
    assert safe_name('<a>:"b|*.png') == "ab.png"
    assert safe_name(" .. ") == "file"
    assert safe_name("") == "file"
    assert len(safe_name("x" * 500 + ".jpg")) == 200 and safe_name("x" * 500 + ".jpg").endswith(".jpg")
    assert safe_name("x" * 500) == "x" * 200


def good_offer(**changes) -> dict:
    ctl = {"kind": "file_offer", "file_id": "0f" * 16, "name": "a.txt", "size": 10, "sha256": "ab" * 32,
           "mime": "text/plain", "thumb": None}
    ctl.update(changes)
    return ctl


def test_parse_offer_rejects_bad_fields():
    offer = parse_offer(good_offer())
    assert offer is not None and offer.size == 10 and offer.name == "a.txt" and offer.thumb is None
    assert parse_offer(good_offer(size=-1)) is None
    assert parse_offer(good_offer(size=True)) is None
    assert parse_offer(good_offer(size=33 << 30)) is None
    assert parse_offer(good_offer(size="10")) is None
    assert parse_offer(good_offer(sha256="xyz")) is None
    assert parse_offer(good_offer(sha256="AB" * 32)) is None
    assert parse_offer(good_offer(file_id="ZZ")) is None
    assert parse_offer(good_offer(name=None)) is None
    assert parse_offer(good_offer(mime="x" * 101)).mime == "application/octet-stream"
    assert parse_offer(good_offer(name="..\\CON.txt")).name == "_CON.txt"


def test_parse_offer_drops_oversized_thumb():
    big = base64.b64encode(os.urandom(70 * 1024)).decode()
    offer = parse_offer(good_offer(thumb=big))
    assert offer is not None and offer.thumb is None
    assert parse_offer(good_offer(thumb="not base64!")).thumb is None
    small = parse_offer(good_offer(thumb=base64.b64encode(b"jpeg").decode()))
    assert small.thumb == b"jpeg"


def test_auto_accept_rules():
    contact = Connection(ADDR, PORT, "#fff", password=PW)
    mb = 1024 * 1024
    assert auto_accept(contact, 200 * mb, TODAY, 200, 10, 10 << 40)
    assert not auto_accept(contact, 200 * mb + 1, TODAY, 200, 10, 10 << 40)
    ninth = replace(contact, auto_files_day=TODAY, auto_files_count=9)
    assert auto_accept(ninth, mb, TODAY, 200, 10, 10 << 40)
    tenth = replace(contact, auto_files_day=TODAY, auto_files_count=10)
    assert not auto_accept(tenth, mb, TODAY, 200, 10, 10 << 40)
    assert auto_accept(replace(tenth, auto_files_day="2000-01-01"), mb, TODAY, 200, 10, 10 << 40)
    assert not auto_accept(contact, mb, TODAY, 200, 10, mb + DISK_MARGIN - 1)
    assert auto_accept(contact, mb, TODAY, 200, 10, mb + DISK_MARGIN)
    assert not auto_accept(replace(contact, password=""), mb, TODAY, 200, 10, 10 << 40)
    assert not auto_accept(replace(contact, password_unreadable=True), mb, TODAY, 200, 10, 10 << 40)


def test_small_offer_auto_accepts_and_counts(env):
    file_id, sound = env.offer(size=1000)
    assert sound is True
    row = env.row(file_id)
    assert row.file.state == "receiving" and row.text == "a.txt" and row.peer == ADDR
    assert row.file.key is not None and len(row.file.key) == 32 and len(row.file.disk) == 32
    assert env.events.sent == [(ADDR, PORT, {"kind": "file_accept", "file_id": file_id, "first": 0})]
    assert env.contact().auto_files_count == 1 and env.contact().auto_files_day == TODAY
    assert env.expected() == {file_id}
    assert env.store.files_dir.is_dir()
    assert env.fm.live() == {file_id: ("receiving", 0)}


def test_big_offer_waits_then_accept(env):
    file_id, sound = env.offer(size=300 * 1024 * 1024)
    assert sound is True and env.state(file_id) == "offered" and env.events.sent == []
    env.fm.accept(file_id)
    assert env.state(file_id) == "receiving"
    assert env.events.sent == [(ADDR, PORT, {"kind": "file_accept", "file_id": file_id, "first": 0})]
    assert env.contact().auto_files_count == 0  # a manual accept is not counted
    env.fm.accept(file_id)  # only in "offered"
    assert len(env.events.sent) == 1


def test_eleventh_file_waits_and_manual_accept_does_not_count(env):
    ids = [env.offer(size=10)[0] for _ in range(11)]
    assert [env.state(i) for i in ids] == ["receiving"] * 10 + ["offered"]
    assert env.contact().auto_files_count == 10
    env.fm.accept(ids[-1])
    assert env.state(ids[-1]) == "receiving"
    assert env.contact().auto_files_count == 10


def test_low_disk_space_keeps_waiting_with_notice(env):
    env.free = 5 * 1024 * 1024 + DISK_MARGIN - 1
    file_id, _ = env.offer(size=5 * 1024 * 1024, name="clip.mp4")
    assert env.state(file_id) == "offered"
    env.fm.accept(file_id)
    assert env.state(file_id) == "offered" and env.events.sent == []
    assert env.fm.take_notices() == ["Not enough disk space for clip.mp4"]
    assert env.fm.take_notices() == []
    assert env.expected() == set()


def test_broken_offer_notice(env):
    file_id, sound = env.offer(size=-1)
    assert sound is False
    assert env.fm.take_notices() == ["Ignored a broken file offer from Bob"]
    assert BROKEN_OFFER.format(name="Bob") == "Ignored a broken file offer from Bob"
    assert env.store.file_messages() == []


def test_duplicate_offer_ignored(env):
    ctl = {"kind": "file_offer", "file_id": secrets.token_hex(16), "name": "a.txt", "size": 10,
           "sha256": "ab" * 32, "mime": "text/plain", "thumb": None}
    assert env.control(ctl) is True
    assert env.control(dict(ctl)) is False
    assert len(env.store.file_messages()) == 1 and len(env.events.sent) == 1


def test_unknown_kinds_and_strangers_ignored(env):
    file_id, _ = env.offer(size=10)
    env.events.sent.clear()
    assert env.control({"kind": "file_cancel", "file_id": file_id}, conn_key=OTHER_KEY) is False
    assert env.state(file_id) == "receiving"  # only the file's own contact can cancel it
    assert env.control({"kind": "bogus", "file_id": file_id}) is False
    assert env.control({"kind": "file_cancel", "file_id": "0" * 32}) is False
    env.store.set_password(ADDR, PORT, "")  # a connection without a password
    env.keyring.update(env.store.connections())
    assert env.control({"kind": "file_cancel", "file_id": file_id}) is False
    assert env.offer(size=10)[1] is False
    assert env.state(file_id) == "receiving" and env.events.sent == []


def test_decline_sends_and_marks(env):
    file_id, _ = env.offer(size=300 * 1024 * 1024)
    env.fm.decline(file_id)
    assert env.state(file_id) == "declined"
    assert env.events.sent == [(ADDR, PORT, {"kind": "file_decline", "file_id": file_id})]
    env.fm.decline(file_id)
    env.fm.accept(file_id)
    assert len(env.events.sent) == 1


def test_finished_done_and_failed(env):
    done_id, _ = env.offer(size=10)
    env.fm.on_event("file_progress", done_id, 1)
    assert env.fm.live() == {done_id: ("receiving", 100)}
    env.fm.on_event("file_finished", done_id, "done", "")
    assert env.state(done_id) == "done" and env.fm.live() == {}

    failed_id, _ = env.offer(size=10)
    partial = env.stored(failed_id)
    partial.write_bytes(b"partial")
    env.fm.on_event("file_finished", failed_id, "failed", "checksum mismatch")
    row = env.row(failed_id)
    assert row.file.state == "failed" and row.file.reason == "checksum mismatch"
    assert not partial.exists() and row.file.disk == "" and row.file.key is None
    env.fm.on_event("file_progress", "f" * 32, 1)  # unknown ids are ignored
    env.fm.on_event("file_finished", "f" * 32, "done", "")


def test_stale_events_after_cancel_are_ignored(env):
    file_id, _ = env.offer(size=10)
    env.fm.cancel(file_id)
    assert env.state(file_id) == "cancelled" and env.kinds()[-1] == "file_cancel"
    env.fm.on_event("file_progress", file_id, 1)
    env.fm.on_event("file_finished", file_id, "done", "")
    env.fm.on_event("file_finished", file_id, "interrupted", "")
    assert env.state(file_id) == "cancelled" and env.fm.live() == {}


def test_interrupted_comes_back_to_receiving_on_progress(env, small_pieces):
    file_id, _ = env.offer(size=4000)
    env.fm.on_event("file_finished", file_id, "interrupted", "")
    assert env.state(file_id) == "interrupted" and env.fm.live() == {}
    assert env.expected() == {file_id}  # the sender's automatic retries may still connect
    env.fm.on_event("file_progress", file_id, 2)
    assert env.state(file_id) == "receiving"
    assert env.fm.live() == {file_id: ("receiving", 50)}
    env.fm.on_event("file_finished", file_id, "interrupted", "")
    env.fm.on_event("file_finished", file_id, "done", "")  # a retry that found nothing missing
    assert env.state(file_id) == "done"


def test_interrupted_then_resume_sends_first_missing_piece(env, small_pieces):
    data = os.urandom(3500)
    file_id, _ = env.offer(size=len(data), sha256=hashlib.sha256(data).hexdigest())
    row = env.row(file_id)
    ef = EncryptedFile(env.stored(file_id), row.file.key, file_id)
    for i in range(3):
        ef.append(i, data[i * 1024:(i + 1) * 1024])
    env.fm.on_event("file_finished", file_id, "interrupted", "")
    env.events.sent.clear()
    env.fm.resume(file_id)
    assert env.state(file_id) == "receiving"
    assert env.events.sent == [(ADDR, PORT, {"kind": "file_accept", "file_id": file_id, "first": 3})]
    assert env.expected() == {file_id}
    assert env.fm.live() == {file_id: ("receiving", 75)}
    env.fm.resume(file_id)  # only in "interrupted"
    assert len(env.events.sent) == 1


def test_delete_file_on_receiving_cancels_and_tells_sender(env):
    thumb = base64.b64encode(b"jpeg").decode()
    file_id, _ = env.offer(size=10, thumb=thumb)
    assert env.row(file_id).file.thumb == b"jpeg"
    partial = env.stored(file_id)
    partial.write_bytes(b"partial")
    env.fm.delete_file(file_id)
    assert env.events.sent[-1] == (ADDR, PORT, {"kind": "file_cancel", "file_id": file_id})
    row = env.row(file_id)
    assert row.file.state == "deleted" and row.file.thumb is None and row.file.key is None
    assert row.file.disk == "" and not partial.exists()
    assert env.expected() == set()
    count = len(env.events.sent)
    env.fm.delete_file(file_id)
    assert len(env.events.sent) == count


def test_delete_offered_file_declines(env):
    file_id, _ = env.offer(size=300 * 1024 * 1024)
    env.fm.delete_file(file_id)
    assert env.kinds() == ["file_decline"] and env.state(file_id) == "deleted"


def test_delete_kept_done_file(env):
    file_id, _ = env.offer(size=10)
    stored = env.stored(file_id)
    stored.write_bytes(b"sealed")
    env.fm.on_event("file_finished", file_id, "done", "")
    env.store.set_keep(env.row(file_id).id, True)
    env.events.sent.clear()
    env.fm.delete_file(file_id)
    row = env.row(file_id)
    assert row.keep is True and row.file.state == "deleted" and not stored.exists()
    assert env.events.sent == []


def test_cancel_from_sender_marks_failed_with_reason(env):
    file_id, _ = env.offer(size=10)
    partial = env.stored(file_id)
    partial.write_bytes(b"partial")
    env.events.sent.clear()
    assert env.control({"kind": "file_cancel", "file_id": file_id, "reason": "the file changed"}) is False
    row = env.row(file_id)
    assert row.file.state == "failed" and row.file.reason == "the file changed"
    assert not partial.exists() and env.expected() == set() and env.events.sent == []

    offered, _ = env.offer(size=300 * 1024 * 1024)
    env.control({"kind": "file_cancel", "file_id": offered, "reason": "x" * 500})
    assert env.row(offered).file.reason == "x" * 200
    plain, _ = env.offer(size=300 * 1024 * 1024)
    env.control({"kind": "file_cancel", "file_id": plain})
    assert env.state(plain) == "cancelled"


def test_load_marks_receiving_interrupted_and_registers(env):
    receiving, _ = env.offer(size=10)
    waiting, _ = env.offer(size=300 * 1024 * 1024)

    def out_row(state: str) -> str:
        info = FileInfo(secrets.token_hex(16), "o.bin", 10, "ab" * 32, state=state, path="C:/x/o.bin")
        env.store.save_message(Message("2026-12-09 10:00:00", ADDR, PORT, "o.bin", "out", peer=ADDR,
                                       file=info))
        return info.id

    preparing, sending = out_row("preparing"), out_row("sending")
    orphan = env.store.files_dir / ("0" * 32)
    orphan.write_bytes(b"orphan")
    env.fm.forget()
    fm = env.manager()
    fm.load()
    try:
        assert env.state(receiving) == "interrupted" and env.state(waiting) == "offered"
        assert env.expected(fm) == {receiving}
        assert env.row(preparing).file.state == "failed" and env.row(preparing).file.reason == "not sent"
        assert env.state(sending) == "interrupted"
        assert not orphan.exists()
        fm.resume(receiving)
        assert env.state(receiving) == "receiving" and env.kinds()[-1] == "file_accept"
    finally:
        fm.forget()


def test_prune_after_delete_logs_cancels_quietly(env):
    file_id, _ = env.offer(size=10)
    env.events.sent.clear()
    env.store.delete_messages_for_peer(ADDR)
    env.fm.prune()
    assert env.expected() == set() and env.events.sent == [] and env.fm.live() == {}
    env.fm.on_event("file_finished", file_id, "done", "")  # its row is gone: nothing happens


def test_forget_clears_everything_quietly(env):
    env.offer(size=10)
    env.offer(size=10)
    env.events.sent.clear()
    env.fm.forget()
    assert env.expected() == set() and env.fm.live() == {} and env.events.sent == []


def test_accept_failed_to_send_becomes_interrupted(env):
    file_id, _ = env.offer(size=10)
    ctl = env.events.sent[-1][2]
    env.fm.on_event("control_failed", ctl, OSError("refused"))
    assert env.state(file_id) == "interrupted"
    env.fm.resume(file_id)
    assert env.state(file_id) == "receiving" and env.kinds() == ["file_accept", "file_accept"]


def test_decline_failed_to_send_gives_notice(env):
    file_id, _ = env.offer(size=300 * 1024 * 1024)
    env.fm.decline(file_id)
    env.fm.on_event("control_failed", env.events.sent[-1][2], OSError("refused"))
    assert env.fm.take_notices() == ["Couldn't tell Bob about a.txt: refused"]
    assert env.state(file_id) == "declined"


def pump_until_saved(env, timeout: float = 5.0) -> None:
    deadline = time.monotonic() + timeout
    while not any(e[0] == "file_saved" for e in env.events.posted):
        assert time.monotonic() < deadline, "no file_saved"
        time.sleep(0.01)
    for t in threading.enumerate():
        if t.name.startswith("save "):
            t.join(timeout)
    events, env.events.posted = env.events.posted, []
    for event in events:
        env.fm.on_event(*event)


def test_save_as_exports_plaintext(env, small_pieces, tmp_path):
    data = os.urandom(2500)
    file_id, _ = env.offer(size=len(data), sha256=hashlib.sha256(data).hexdigest())
    row = env.row(file_id)
    EncryptedFile(env.stored(file_id), row.file.key, file_id).write_all(data)
    env.fm.on_event("file_finished", file_id, "done", "")
    dest = tmp_path / "out.bin"
    env.fm.save_as(file_id, dest)
    assert env.fm.live()[file_id][0] == "saving"
    pump_until_saved(env)
    assert dest.read_bytes() == data
    assert env.fm.take_notices() == ["Saved a.txt"] and env.fm.live() == {}
    assert env.fm.open_bytes(file_id) == data


def test_save_as_failure_notice(env, small_pieces, tmp_path):
    file_id, _ = env.offer(size=2500)
    env.fm.on_event("file_finished", file_id, "done", "")  # but nothing was stored
    env.fm.save_as(file_id, tmp_path / "out.bin")
    pump_until_saved(env)
    notices = env.fm.take_notices()
    assert len(notices) == 1 and notices[0].startswith("Couldn't save a.txt: ")
    assert not (tmp_path / "out.bin").exists()
    assert env.fm.open_bytes(file_id) is None


def test_zero_byte_save_writes_empty_file(env, tmp_path):
    file_id, _ = env.offer(size=0, sha256=hashlib.sha256(b"").hexdigest())
    env.stored(file_id).touch()
    env.fm.on_event("file_finished", file_id, "done", "")
    dest = tmp_path / "empty.bin"
    env.fm.save_as(file_id, dest)
    pump_until_saved(env)
    assert dest.exists() and dest.read_bytes() == b""
    assert env.fm.open_bytes(file_id) == b""
