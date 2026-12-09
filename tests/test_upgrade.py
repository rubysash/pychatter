"""Converting a 2.5 database to sealed rows at the first unlock (chatter.upgrade)."""
import re
import sqlite3
from dataclasses import replace

import pytest
from legacy_db import LEGACY_TABLES, LegacyDb

from chatter.rows import RowCipher
from chatter.storage import UNREADABLE_TEXT, ChatStore, Connection, Message
from chatter.upgrade import UPGRADE_SCRUB, UPGRADED, UpgradeError, needs_upgrade
from chatter.vault import Vault

OTHER = Vault(bytes(range(32)))  # another data key: its fields have the right format but won't open
SALT = bytes(range(16))
NEW_TABLES = ("connections2", "messages2", "seen2")


def tables(path):
    db = sqlite3.connect(path)
    try:
        return {name for (name,) in db.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    finally:
        db.close()


def snapshot(path):
    """Every row of the old and new tables."""
    db = sqlite3.connect(path)
    try:
        return {t: db.execute(f"SELECT * FROM {t} ORDER BY rowid").fetchall()
                for t in LEGACY_TABLES + NEW_TABLES}
    finally:
        db.close()


def closed(store):
    """The store as at startup: the vault is opened by the lock password."""
    vault = store.vault
    store.vault = None
    return vault


def test_upgrade_keeps_every_value(store):
    vault = store.vault
    contacts = [
        Connection("1.2.3.4", 6443, "#FF7B72", "Alice Liddell", "pw-alice-1", "pw-alice-0", SALT),
        Connection("2001:db8::1", 6443, "#79C0FF", "Bob Ross"),
        Connection("example.org", 7000, "#D2A8FF", "Carl Sagan", "pw-carl", send_salt=b"\x02" * 16),
        Connection("MyPC", 70000, "#FFA657"),  # saved by 2.3.1 and older: not validated
    ]
    t = "2026-01-01 10:00:0"  # + the second
    alice = ("1.2.3.4", 6443)
    # (what 2.5 was asked to save, stored column values that replace it, what it reads back as)
    written = [
        (Message(t + "5", *alice, "hello from alice", "in", peer="1.2.3.4"), None, None),
        (Message(t + "1", "2001:db8::1", 6443, "hi bob 👋", "out", peer="2001:db8::1"), None, None),
        (Message(t + "3", "example.org", 7000, "did not go", "out", "failure", peer="example.org"),
         None, None),
        (Message(t + "2", "10.9.9.9", 5000, "sent in the clear", "in", "unencrypted", peer="10.9.9.9"),
         None, None),
        (Message(t + "4", "73.1.2.3", 5555, "", "in", "undecrypted", payload=b"FRAME-BYTES",
                 peer="73.1.2.3"), None, None),
        (Message(t + "4", *alice, "lost text", "in", peer="1.2.3.4"),
         {"message": OTHER.encrypt("lost text", b"x"), "payload": "e1:not-base64"},
         Message(t + "4", *alice, UNREADABLE_TEXT, "in", peer="1.2.3.4")),
        (Message(t + "0", "10.0.0.7", 6000, "before 2.4", "in"), {"peer": None},
         Message(t + "0", "10.0.0.7", 6000, "before 2.4", "in", peer="10.0.0.7")),
        (Message(t + "6", *alice, "status was null", "in", peer="1.2.3.4"), {"delivery_status": None},
         Message(t + "6", *alice, "status was null", "in", "success", peer="1.2.3.4")),
    ]
    dora = {"nickname": "junk", "password": OTHER.encrypt("pw-dora", b"x"), "old_password": "e1:@@"}
    with LegacyDb(store.db_path, vault) as db:
        for c in contacts:
            db.contact(c.ip, c.port, c.color, c.nickname, c.password, c.old_password, c.send_salt)
        db.contact("10.9.9.9", 5000, "#7EE787", "Dora", "pw-dora", "pw-dora-0", b"\x03" * 16, raw=dora)
        for m, raw, _ in written:
            db.message(m.timestamp, m.ip, m.port, m.text, m.direction, m.status, m.payload, m.peer, raw=raw)
        db.seen("m-1", "2026-01-01 09:00:00")
        db.seen("m-2", "2026-01-02 09:00:00")
    contacts.append(
        Connection("10.9.9.9", 5000, "#7EE787", "", "", "", b"\x03" * 16, password_unreadable=True))
    # 2.5 showed messages by time, then id: the converted ids keep that order.
    order = sorted(range(len(written)), key=lambda i: (written[i][0].timestamp, i))
    expected = [written[i][2] or written[i][0] for i in order]
    assert needs_upgrade(store.db_path)

    assert store.open(closed(store)) == UPGRADED
    assert store.vault is vault
    assert store.connections() == contacts
    got = store.messages(limit=1000)
    assert [replace(m, id=None) for m in got] == expected
    assert [m.id for m in got] == sorted(m.id for m in got)
    assert store.is_seen("m-1") and store.is_seen("m-2") and not store.is_seen("m-3")
    assert store.prune_seen("2026-01-02 00:00:00") == 1
    assert not store.is_seen("m-1") and store.is_seen("m-2")
    assert not tables(store.db_path) & set(LEGACY_TABLES)
    assert not needs_upgrade(store.db_path)
    data = store.db_path.read_bytes()
    for word in ("1.2.3.4", "2001:db8::1", "example.org", "10.9.9.9", "73.1.2.3", "10.0.0.7",
                 "Alice Liddell", "Bob Ross", "Carl Sagan", "2026-01-0", "#FF7B72", "m-1", "FRAME-BYTES"):
        assert word.encode() not in data, word
    # Only base64 letters: look for it outside base64 text, where ciphertext can't produce it.
    assert not re.search(rb"[^A-Za-z0-9+/]MyPC[^A-Za-z0-9+/]", data)
    # Retrying the undecrypted frame still works on the converted row.
    [frame] = store.undecrypted_messages(["73.1.2.3"])
    assert frame.payload == b"FRAME-BYTES"
    store.resolve_message(frame.id, "decrypted later", 7000, "carl.example.net")
    [m] = store.messages(peer="carl.example.net")
    assert (m.text, m.status, m.port, m.ip) == ("decrypted later", "success", 7000, "73.1.2.3")
    assert m.payload is None


def write_sample(path, vault):
    with LegacyDb(path, vault) as db:
        db.contact("1.2.3.4", 6443, "#FF7B72", "Alice Liddell", "pw-alice")
        db.contact("example.org", 7000, "#79C0FF", "Carl Sagan")
        db.contact("MyPC", 70000, "#D2A8FF")
        db.message("2026-01-01 10:00:01", "1.2.3.4", 6443, "one")
        db.message("2026-01-01 10:00:02", "example.org", 7000, "two", "out")
        db.message("2026-01-01 10:00:03", "1.2.3.4", 6443, "three")
        db.seen("m-1", "2026-01-01 09:00:00")


def test_upgrade_failure_changes_nothing(store, monkeypatch):
    write_sample(store.db_path, store.vault)
    vault = closed(store)
    before = snapshot(store.db_path)
    real_seal, calls = RowCipher.seal, []

    def seal(self, *args):
        calls.append(1)
        if len(calls) == 5:  # half-way: the contacts and one message are already written
            raise sqlite3.OperationalError("disk full")
        return real_seal(self, *args)

    monkeypatch.setattr(RowCipher, "seal", seal)
    with pytest.raises(UpgradeError) as failed:
        store.open(vault)
    assert str(failed.value) == "disk full"
    assert store.vault is None
    after = snapshot(store.db_path)
    assert after == before
    assert all(after[t] == [] for t in NEW_TABLES)
    assert all(after[t] for t in LEGACY_TABLES)
    monkeypatch.setattr(RowCipher, "seal", real_seal)
    assert store.open(vault) == UPGRADED  # the next unlock converts
    assert [c.name for c in store.connections()] == ["Alice Liddell", "Carl Sagan", "MyPC:70000"]
    assert [m.text for m in store.messages()] == ["one", "two", "three"]
    assert store.is_seen("m-1")
    assert not tables(store.db_path) & set(LEGACY_TABLES)


def test_upgrade_programming_error_prints_a_traceback(store, monkeypatch, capsys):
    write_sample(store.db_path, store.vault)
    vault = closed(store)

    def broken(self, *args):
        raise KeyError("oops")

    monkeypatch.setattr(RowCipher, "seal", broken)
    with pytest.raises(UpgradeError):
        store.open(vault)
    err = capsys.readouterr().err
    assert "Traceback (most recent call last)" in err and "KeyError" in err


def test_upgrade_whose_scrub_fails_says_so(store, monkeypatch):
    write_sample(store.db_path, store.vault)
    vault = closed(store)

    def disk_full(self):
        raise sqlite3.OperationalError("database or disk is full")

    monkeypatch.setattr(ChatStore, "_vacuum", disk_full)
    notice = store.open(vault)
    assert notice == UPGRADE_SCRUB.format(error="database or disk is full")
    assert "database or disk is full" in notice
    assert store.vault is vault  # converted: only the scrub failed
    assert len(store.connections()) == 3
    assert not needs_upgrade(store.db_path)


def test_open_without_old_tables_just_opens(store):
    store.save_connection("1.2.3.4", 6443, "#FF7B72", "Alice Liddell")
    vault = closed(store)
    assert not needs_upgrade(store.db_path)
    assert store.open(vault) is None
    assert store.vault is vault
    assert [c.nickname for c in store.connections()] == ["Alice Liddell"]


def test_needs_upgrade_never_creates_a_file(tmp_path):
    path = tmp_path / "missing.db"
    assert not needs_upgrade(path)
    assert not path.exists()


def test_upgrade_of_a_file_from_before_2_4(store):
    """No peer column at all: every message is filed under its ip."""
    with LegacyDb(store.db_path, store.vault, peer_column=False) as db:
        db.message("2026-01-01 10:00:01", "1.2.3.4", 6443, "old one")
        db.message("2026-01-01 10:00:02", "5.6.7.8", 6443, "other one")
    assert store.open(closed(store)) == UPGRADED
    assert [m.peer for m in store.messages()] == ["1.2.3.4", "5.6.7.8"]
    assert [m.text for m in store.messages(peer="1.2.3.4")] == ["old one"]
    assert store.delete_messages_for_peer("5.6.7.8") == 1


def test_duplicate_keys_keep_the_first(store):
    store.save_connection("1.2.3.4", 6443, "#79C0FF", "Saved by 2.6")  # e.g. after running 2.5 again
    with LegacyDb(store.db_path, store.vault) as db:
        db.contact("1.2.3.4", 6443, "#FF7B72", "From 2.5")
        db.contact("5.6.7.8", 6443, "#D2A8FF", "First")
        db.contact("5.6.7.8", 6443.5, "#7EE787", "Second")  # 2.5 read the port as int(): the same key
    assert store.open(closed(store)) == UPGRADED
    assert [(c.key, c.nickname) for c in store.connections()] == [
        ("1.2.3.4:6443", "Saved by 2.6"), ("5.6.7.8:6443", "First")]


def test_reset_drops_old_tables(store):
    """A never-converted 2.5 file: a reset leaves no address or time readable either."""
    with LegacyDb(store.db_path, store.vault) as db:
        db.contact("1.2.3.4", 6443, "#FF7B72", "Alice Liddell")
        db.message("2026-01-01 10:00:01", "1.2.3.4", 6443, "one")
        db.seen("m-1", "2026-01-01 09:00:00")
    store.reset_encrypted_data()
    assert not needs_upgrade(store.db_path)
    data = store.db_path.read_bytes()
    assert b"1.2.3.4" not in data and b"2026-01-01" not in data and b"m-1" not in data
