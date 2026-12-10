import datetime
import sqlite3
from dataclasses import replace

import pytest
from conftest import TEST_PW

from chatter import config, storage
from chatter.auth import IDLE_KEY
from chatter.rows import RowCipher
from chatter.storage import (
    AUTO_DELETE_UNKNOWN_KEY,
    LOG_SEARCH_LIMIT,
    MAX_AUTO_DELETE_DAYS,
    V1_NOTE_SETTING,
    ChatStore,
    FileInfo,
    Message,
    ResetScrubError,
    set_aside_v1,
)
from chatter.vault import DB_KEY_SETTING, Vault


def msg(ip, port, text, ts, direction="in"):
    return Message(timestamp=ts, ip=ip, port=port, text=text, direction=direction)


def raw(store, sql, *args):
    conn = sqlite3.connect(store.db_path)
    try:
        rows = conn.execute(sql, args).fetchall()
        conn.commit()
        return rows
    finally:
        conn.close()


def reseal_contact(store, key, **changes):
    """Rewrite one contact's sealed row behind the store's back, with `changes` applied."""
    rows = RowCipher(store.vault)
    fp = rows.fingerprint("conn", key)
    [(row_id, blob)] = raw(store, "SELECT id, data FROM connections2 WHERE fp = ?", fp)
    data = rows.open("connections2", row_id, fp, blob) | changes
    raw(store, "UPDATE connections2 SET data = ? WHERE id = ?", rows.seal("connections2", row_id, fp, data),
        row_id)
    store.vault = store.vault  # drop the store's cached contacts: the file changed under it


def message_blob(store, msg_id):
    """What one message row's sealed blob holds, read behind the store's back."""
    rows = RowCipher(store.vault)
    [(fp, blob)] = raw(store, "SELECT peer_fp, data FROM messages2 WHERE id = ?", msg_id)
    return rows.open("messages2", msg_id, fp, blob)


def reseal_message(store, msg_id, **changes):
    """Rewrite one message's sealed row behind the store's back, with `changes` applied."""
    rows = RowCipher(store.vault)
    [(fp, blob)] = raw(store, "SELECT peer_fp, data FROM messages2 WHERE id = ?", msg_id)
    data = rows.open("messages2", msg_id, fp, blob) | changes
    raw(store, "UPDATE messages2 SET data = ? WHERE id = ?", rows.seal("messages2", msg_id, fp, data),
        msg_id)
    store.vault = store.vault  # drop the store's cached messages: the file changed under it


def test_save_and_list_connections(store):
    store.save_connection("1.2.3.4", 6443, "#FF7B72")
    store.save_connection("5.6.7.8", 6444, "#56D364")
    conns = store.connections()
    assert len(conns) == 2
    assert {c.key for c in conns} == {"1.2.3.4:6443", "5.6.7.8:6444"}
    assert store.connection_colors()["1.2.3.4:6443"] == "#FF7B72"


def test_upsert_changes_color(store):
    store.save_connection("1.2.3.4", 6443, "#FF7B72")
    store.save_connection("1.2.3.4", 6443, "#56D364")
    conns = store.connections()
    assert len(conns) == 1
    assert conns[0].color == "#56D364"


def test_delete_connection_keeps_messages(store):
    store.save_connection("1.2.3.4", 6443, "#FF7B72")
    store.save_message(msg("1.2.3.4", 6443, "hi", "2026-01-01 00:00:01", "out"))
    store.delete_connection("1.2.3.4", 6443)
    assert store.connections() == []
    assert len(store.messages(peer="1.2.3.4")) == 1


def test_messages_filter_and_order(store):
    store.save_message(msg("1.1.1.1", 1, "a", "2026-01-01 00:00:01"))
    store.save_message(msg("2.2.2.2", 1, "other", "2026-01-01 00:00:02"))
    store.save_message(msg("1.1.1.1", 1, "b", "2026-01-01 00:00:03"))
    store.save_message(msg("1.1.1.1", 1, "c", "2026-01-01 00:00:04"))
    assert [m.text for m in store.messages(peer="1.1.1.1")] == ["a", "b", "c"]
    assert [m.text for m in store.messages(peer="1.1.1.1", limit=2)] == ["b", "c"]
    assert len(store.messages()) == 4


def test_delete_messages_for_peer_returns_count(store):
    store.save_message(msg("1.1.1.1", 1, "a", "2026-01-01 00:00:01"))
    store.save_message(msg("1.1.1.1", 2, "b", "2026-01-01 00:00:02"))
    store.save_message(msg("2.2.2.2", 1, "c", "2026-01-01 00:00:03"))
    assert store.delete_messages_for_peer("1.1.1.1") == 2
    assert len(store.messages()) == 1


def test_key_for_peer(store):
    assert store.key_for_peer("1.2.3.4") is None
    store.save_connection("1.2.3.4", 6443, "#FF7B72")
    assert store.key_for_peer("1.2.3.4") == "1.2.3.4:6443"


def test_settings_roundtrip(store):
    assert store.get_setting("x") is None
    assert store.get_setting("x", "d") == "d"
    store.set_setting("x", "1")
    assert store.get_setting("x") == "1"
    store.set_setting("x", "2")
    assert store.get_setting("x") == "2"


def test_db_path_independent_of_cwd(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    assert config.DB_PATH.is_absolute()
    assert config.DB_PATH.parent == config.APP_DIR


def test_nickname_saved_kept_on_recolor_and_renamed(store):
    store.save_connection("1.2.3.4", 6443, "#FF7B72", "77something")
    store.save_connection("1.2.3.4", 6443, "#56D364")  # recolor: None keeps the nickname
    [conn] = store.connections()
    assert (conn.nickname, conn.name, conn.color) == ("77something", "77something", "#56D364")
    store.set_nickname("1.2.3.4", 6443, "")
    [conn] = store.connections()
    assert (conn.nickname, conn.name) == ("", "1.2.3.4:6443")
    assert store.connection_names() == {}


def test_connection_names_only_nicknamed(store):
    store.save_connection("1.1.1.1", 1, "#FF7B72", "Bob")
    store.save_connection("2.2.2.2", 1, "#56D364")
    assert store.connection_names() == {"1.1.1.1:1": "Bob"}


def test_sensitive_columns_encrypted_on_disk(store):
    store.save_connection("1.2.3.4", 6443, "#FF7B72", "Bob")
    store.set_password("1.2.3.4", 6443, "hunter2-hunter2")
    store.save_message(msg("1.2.3.4", 6443, "secret text", "2026-01-01 00:00:01"))
    [(fp, data)] = raw(store, "SELECT fp, data FROM connections2")
    assert data.startswith("r1:") and len(fp) == 32
    [(peer_fp, data)] = raw(store, "SELECT peer_fp, data FROM messages2")
    assert data.startswith("r1:") and len(peer_fp) == 32


def test_messages_not_readable_on_disk(store):
    store.save_message(Message("2026-03-04 05:06:07", "10.9.8.7", 6443, "hello alice", "in",
                               peer="carl.example.net"))
    store.save_message(Message("2026-03-04 05:06:08", "10.9.8.7", 6443, "reply bob", "out",
                               peer="carl.example.net"))
    store.save_message(Message("2026-03-04 05:06:09", "10.9.8.7", 51000, "", "in", "undecrypted",
                               payload=b"FRAME-BYTES"))
    raw(store, "VACUUM")
    data = store.db_path.read_bytes()
    for text in ("10.9.8.7", "carl.example.net", "2026-03-04", "05:06", "hello alice", "reply bob",
                 "FRAME-BYTES"):
        assert text.encode() not in data, text
    shown = [(m.timestamp, m.ip, m.port, m.peer, m.text, m.direction, m.status, m.payload)
             for m in store.messages()]
    assert shown == [
        ("2026-03-04 05:06:07", "10.9.8.7", 6443, "carl.example.net", "hello alice", "in", "success", None),
        ("2026-03-04 05:06:08", "10.9.8.7", 6443, "carl.example.net", "reply bob", "out", "success", None),
        ("2026-03-04 05:06:09", "10.9.8.7", 51000, "10.9.8.7", "", "in", "undecrypted", b"FRAME-BYTES")]


def test_messages_in_save_order(store):
    store.save_message(msg("1.1.1.1", 1, "saved first", "2026-01-01 00:00:05"))
    store.save_message(msg("1.1.1.1", 1, "saved second", "2026-01-01 00:00:01"))
    assert [m.text for m in store.messages()] == ["saved first", "saved second"]
    assert [m.text for m in store.messages(peer="1.1.1.1", limit=1)] == ["saved second"]
    found, total = store.search_messages("saved")
    assert [m.text for m in found] == ["saved first", "saved second"] and total == 2


def test_messages_not_redecrypted_every_poll(store, monkeypatch):
    _fill(store, 100)
    opened = []
    real_open = RowCipher.open

    def spy(self, table, row_id, fp, blob):
        opened.append(table)
        return real_open(self, table, row_id, fp, blob)

    monkeypatch.setattr(RowCipher, "open", spy)
    assert len(store.messages(limit=100)) == 100
    assert opened == ["messages2"] * 100
    opened.clear()
    assert len(store.messages(limit=100)) == 100
    assert opened == []  # all from the cache
    store.save_message(msg("1.1.1.1", 1, "new one", "2026-01-01 00:59:59"))
    assert store.messages(limit=100)[-1].text == "new one"
    assert opened == ["messages2"]


def test_message_cache_is_bounded(store, monkeypatch):
    monkeypatch.setattr(storage, "MESSAGE_CACHE_SIZE", 3)
    _fill(store, 5)
    store.messages()
    assert len(store._message_cache) == 3


def test_message_blob_bound_to_its_row(store):
    first = store.save_message(msg("1.1.1.1", 1, "first", "2026-01-01 00:00:01"))
    second = store.save_message(msg("2.2.2.2", 1, "second", "2026-01-01 00:00:02"))
    third = store.save_message(msg("1.1.1.1", 1, "third", "2026-01-01 00:00:03"))
    [(blob,)] = raw(store, "SELECT data FROM messages2 WHERE id = ?", first)
    raw(store, "UPDATE messages2 SET data = ? WHERE id = ?", blob, second)  # same table, other row
    [(fp,)] = raw(store, "SELECT peer_fp FROM messages2 WHERE id = ?", second)
    raw(store, "UPDATE messages2 SET peer_fp = ? WHERE id = ?", fp, third)  # filed under another peer
    store.save_connection("3.3.3.3", 1, "#FF7B72")
    [(contact,)] = raw(store, "SELECT data FROM connections2")
    fourth = store.save_message(msg("1.1.1.1", 1, "fourth", "2026-01-01 00:00:04"))
    raw(store, "UPDATE messages2 SET data = ? WHERE id = ?", contact, fourth)  # other table
    store.vault = store.vault  # drop the cache: the file changed under the store
    assert [m.text for m in store.messages()] == ["first"]
    assert store.messages(peer="2.2.2.2") == []
    assert store.search_messages("first") == ([store.messages()[0]], 1)
    assert store.search_messages("third") == ([], 0)


def test_contacts_not_readable_on_disk(store):
    store.save_connection("1.2.3.4", 6443, "#FF7B72", "Alice")
    store.set_password("1.2.3.4", 6443, "hunter2-hunter2")
    store.add_seen("m-1", "2026-01-01 00:00:01")
    raw(store, "VACUUM")
    data = store.db_path.read_bytes()
    for text in ("1.2.3.4", "Alice", "#FF7B72", "hunter2", "m-1", "2026-01-01"):
        assert text.encode() not in data, text
    [c] = store.connections()
    assert (c.key, c.nickname, c.color, c.password) == ("1.2.3.4:6443", "Alice", "#FF7B72", "hunter2-hunter2")
    assert store.is_seen("m-1")


def test_contact_blob_bound_to_its_row(store):
    store.save_connection("1.1.1.1", 1, "#FF7B72", "Alice")
    store.save_connection("2.2.2.2", 2, "#56D364", "Bob")
    [(alice,)] = raw(store, "SELECT data FROM connections2 ORDER BY id LIMIT 1")
    raw(store, "UPDATE connections2 SET data = ? WHERE id = (SELECT MAX(id) FROM connections2)", alice)
    assert [c.key for c in store.connections()] == ["1.1.1.1:1"]
    assert store.connection_names() == {"1.1.1.1:1": "Alice"}
    assert store.endpoint("2.2.2.2:2") is None and store.key_for_peer("2.2.2.2") is None


def test_contacts_not_redecrypted_every_call(store, monkeypatch):
    store.save_connection("1.1.1.1", 1, "#FF7B72", "Alice")
    store.save_connection("2.2.2.2", 2, "#56D364")
    opened = []
    real_open = RowCipher.open

    def spy(self, table, row_id, fp, blob):
        opened.append(table)
        return real_open(self, table, row_id, fp, blob)

    monkeypatch.setattr(RowCipher, "open", spy)
    assert len(store.connections()) == 2
    assert opened == ["connections2"] * 2
    store.connections()
    assert store.connection_names() == {"1.1.1.1:1": "Alice"}
    assert store.connection_colors() == {"1.1.1.1:1": "#FF7B72", "2.2.2.2:2": "#56D364"}
    assert store.endpoint("2.2.2.2:2") == ("2.2.2.2", 2)
    assert store.key_for_peer("1.1.1.1") == "1.1.1.1:1"
    assert opened == ["connections2"] * 2  # all from the cache
    store.set_nickname("1.1.1.1", 1, "Al")
    opened.clear()
    assert store.connection_names() == {"1.1.1.1:1": "Al"}
    assert opened == ["connections2"] * 2  # the write dropped the cache


def test_legacy_key_kept_as_saved(store):
    store.save_connection("MyPC", 70000, "#FF7B72")
    assert store.endpoint("MyPC:70000") == ("MyPC", 70000)
    assert store.key_for_peer("MyPC") == "MyPC:70000"
    store.set_nickname("MyPC", 70000, "Den")
    assert store.connection_names() == {"MyPC:70000": "Den"}


def test_locked_store_reads_blank_and_refuses_writes(store):
    store.save_connection("1.2.3.4", 6443, "#FF7B72", "Bob")
    store.set_password("1.2.3.4", 6443, "hunter2-hunter2")
    mid = store.save_message(msg("1.2.3.4", 6443, "secret", "2026-01-01 00:00:01"))
    store.add_seen("a", "2026-01-01 00:00:00")
    assert len(store.connections()) == 1  # cached while open
    assert len(store.messages()) == 1
    vault = store.vault
    store.vault = None
    assert store.connections() == [] and store.connection_names() == {} and store.connection_colors() == {}
    assert store.endpoint("1.2.3.4:6443") is None and store.key_for_peer("1.2.3.4") is None
    assert not store.is_seen("a")
    assert store.messages() == [] and store.messages(peer="1.2.3.4") == []
    assert store.search_messages("secret") == ([], 0)
    assert store.undecrypted_messages(["1.2.3.4"]) == []
    assert store.view_version(None)[:2] == (0, 0)
    writes = [
        lambda: store.resolve_message(mid, "x", 1, "1.2.3.4"),
        lambda: store.delete_message(mid),
        lambda: store.delete_messages_for_peer("1.2.3.4"),
        lambda: store.save_message(msg("1.2.3.4", 6443, "x", "2026-01-01 00:00:02")),
        lambda: store.save_connection("1.2.3.4", 6443, "#000000"),
        lambda: store.set_nickname("1.2.3.4", 6443, "Zed"),
        lambda: store.set_password("1.2.3.4", 6443, "another-password"),
        lambda: store.forget_old_password("1.2.3.4", 6443),
        lambda: store.delete_connection("1.2.3.4", 6443),
        lambda: store.add_seen("b", "2026-01-01 00:00:00"),
        lambda: store.prune_seen("2027-01-01 00:00:00"),
    ]
    for write in writes:
        with pytest.raises(RuntimeError, match="database is locked"):
            write()
    store.vault = vault
    [conn] = store.connections()
    assert (conn.color, conn.nickname, conn.password) == ("#FF7B72", "Bob", "hunter2-hunter2")
    assert store.is_seen("a") and not store.is_seen("b")
    assert [m.text for m in store.messages()] == ["secret"]


def test_set_password_moves_current_to_old_and_new_salt(store):
    store.save_connection("1.2.3.4", 6443, "#FF7B72")
    [c] = store.connections()
    assert (c.password, c.old_password, c.send_salt, c.encrypted) == ("", "", b"", False)
    store.set_password("1.2.3.4", 6443, "first-password-1")
    [c1] = store.connections()
    assert (c1.password, c1.old_password, len(c1.send_salt), c1.encrypted) == (
        "first-password-1", "", 16, True)
    store.set_password("1.2.3.4", 6443, "second-password-2")
    [c2] = store.connections()
    assert (c2.password, c2.old_password) == ("second-password-2", "first-password-1")
    assert c2.send_salt != c1.send_salt
    store.forget_old_password("1.2.3.4", 6443)
    assert store.connections()[0].old_password == ""
    store.set_password("1.2.3.4", 6443, "second-password-2")
    assert store.connections()[0].old_password == ""
    store.set_password("1.2.3.4", 6443, "")
    [c3] = store.connections()
    assert (c3.password, c3.old_password, c3.send_salt) == ("", "", b"")


def test_unreadable_password_flag(store):
    store.save_connection("1.2.3.4", 6443, "#FF7B72")
    store.set_password("1.2.3.4", 6443, "first-password-1")
    reseal_contact(store, "1.2.3.4:6443", password="", pw_unreadable=True)
    [c] = store.connections()
    assert c.password == "" and c.password_unreadable and c.encrypted is False
    store.set_password("1.2.3.4", 6443, "second-password-2")
    [c] = store.connections()
    assert (c.password, c.old_password, c.password_unreadable, c.encrypted) == (
        "second-password-2", "", False, True)
    reseal_contact(store, "1.2.3.4:6443", pw_unreadable=True)
    store.set_password("1.2.3.4", 6443, "")
    assert not store.connections()[0].password_unreadable


def test_missing_blob_keys_read_as_defaults(store):
    store.save_connection("1.2.3.4", 6443, "#FF7B72", "Bob")
    rows = RowCipher(store.vault)
    fp = rows.fingerprint("conn", "1.2.3.4:6443")
    [(row_id,)] = raw(store, "SELECT id FROM connections2")
    raw(store, "UPDATE connections2 SET data = ?", rows.seal("connections2", row_id, fp,
                                                             {"ip": "1.2.3.4", "port": 6443}))
    [c] = store.connections()
    assert (c.key, c.color, c.nickname, c.password, c.old_password, c.send_salt, c.password_unreadable,
            c.auto_delete_days) == ("1.2.3.4:6443", "", "", "", "", b"", False, 0)


def test_undecrypted_roundtrip_and_resolve(store):
    data = bytes(range(40))
    mid = store.save_message(Message("2026-01-01 00:00:01", "9.9.9.9", 5555, "", "in", "undecrypted",
                                     payload=data))
    store.save_message(msg("9.9.9.9", 5555, "normal", "2026-01-01 00:00:02"))
    [m] = store.undecrypted_messages(["9.9.9.9"])
    assert (m.id, m.payload, m.status) == (mid, data, "undecrypted")
    assert store.undecrypted_messages(["1.1.1.1"]) == []
    store.resolve_message(mid, "now readable", 6000, "9.9.9.9")
    assert store.undecrypted_messages(["9.9.9.9"]) == []
    resolved = store.messages(peer="9.9.9.9")[0]
    assert (resolved.text, resolved.port, resolved.status, resolved.payload) == (
        "now readable", 6000, "success", None)
    assert message_blob(store, mid)["payload"] is None


def test_delete_message_only_deletes_undecrypted_rows(store):
    bad = store.save_message(Message("2026-12-07 10:00:00", "10.0.0.1", 5555, "", "in", "undecrypted",
                                     payload=b"PCE2junk"))
    good = store.save_message(Message("2026-12-07 10:00:01", "10.0.0.1", 5555, "keep", "in"))
    store.delete_message(bad)
    store.delete_message(good)  # a success row is never deleted this way
    assert [(m.id, m.text, m.status) for m in store.messages()] == [(good, "keep", "success")]


def test_resolve_message_only_updates_undecrypted_rows(store):
    good = store.save_message(Message("2026-12-07 10:00:01", "10.0.0.1", 5555, "keep", "in"))
    store.resolve_message(good, "overwritten", 6000, "10.0.0.1")
    [m] = store.messages()
    assert (m.id, m.text, m.port, m.status) == (good, "keep", 5555, "success")


def test_keep_roundtrip_and_generation(store):
    mid = store.save_message(msg("10.0.0.1", 5555, "hello", "2026-12-08 10:00:00"))
    assert store.messages()[0].keep is False
    before = store.view_version(None)
    store.set_keep(mid, True)
    assert store.messages()[0].keep is True
    assert message_blob(store, mid)["keep"] is True
    assert store.view_version(None) != before  # the log search cache must see it
    assert store.search_messages("hello")[0][0].keep is True
    store.set_keep(mid, False)
    assert store.messages()[0].keep is False


def test_set_keep_ignores_missing_rows_and_keeps_unreadable_text_null(store):
    store.set_keep(999, True)  # no such row: nothing happens
    mid = store.save_message(msg("10.0.0.1", 5555, "hello", "2026-12-08 10:00:00"))
    reseal_message(store, mid, text=None)
    store.set_keep(mid, True)
    blob = message_blob(store, mid)
    assert blob["text"] is None and blob["keep"] is True
    assert store.messages()[0].text == storage.UNREADABLE_TEXT


def test_set_keep_survives_resolve(store):
    mid = store.save_message(Message("2026-12-08 10:00:00", "9.9.9.9", 5555, "", "in", "undecrypted",
                                     payload=b"PCE2x"))
    store.set_keep(mid, True)
    store.resolve_message(mid, "now", 6000, "9.9.9.9")
    assert store.messages(peer="9.9.9.9")[0].keep is True


def test_count_kept_per_peer(store):
    a = store.save_message(msg("10.0.0.1", 5555, "a", "2026-12-08 10:00:00"))
    store.save_message(msg("10.0.0.1", 5555, "b", "2026-12-08 10:00:01"))
    c = store.save_message(msg("10.0.0.2", 5555, "c", "2026-12-08 10:00:02"))
    store.set_keep(a, True)
    store.set_keep(c, True)
    counts = [store.count_kept(ip) for ip in ("10.0.0.1", "10.0.0.2", "10.0.0.3")]
    assert counts == [1, 1, 0]
    store.delete_messages_for_peer("10.0.0.1")  # Delete Logs removes kept messages too
    assert store.count_kept("10.0.0.1") == 0


def test_seen_ids_and_prune(store):
    assert not store.is_seen("a")
    store.add_seen("a", "2026-01-01 00:00:00")
    store.add_seen("a", "2026-01-01 00:00:00")  # duplicate is harmless
    store.add_seen("b", "2026-02-01 00:00:00")
    assert store.is_seen("a") and store.is_seen("b")
    raw(store, "INSERT INTO seen2 (fp, data) VALUES ('junk', 'r1:AAAA')")  # won't open: pruned too
    assert store.prune_seen("2026-01-15 00:00:00") == 2
    assert not store.is_seen("a") and store.is_seen("b")
    assert raw(store, "SELECT COUNT(*) FROM seen2") == [(1,)]


def test_reset_removes_contacts_keeps_settings(store):
    store.save_connection("1.2.3.4", 6443, "#FF7B72", "Bob")
    store.set_password("1.2.3.4", 6443, "first-password-1")
    store.save_message(msg("1.2.3.4", 6443, "secret", "2026-01-01 00:00:01"))
    store.add_seen("a", "2026-01-01 00:00:00")
    store.set_setting("theme", "dark")
    assert len(store.connections()) == 1
    store.reset_encrypted_data()
    assert store.vault is None
    assert store.get_setting(DB_KEY_SETTING) is None
    assert store.get_setting("theme") == "dark"
    assert raw(store, "SELECT COUNT(*) FROM connections2") == [(0,)]
    assert raw(store, "SELECT COUNT(*) FROM seen2") == [(0,)]
    assert raw(store, "SELECT COUNT(*) FROM messages2") == [(0,)]
    store.vault, setting = Vault.create(TEST_PW)
    store.set_setting(DB_KEY_SETTING, setting)
    assert store.connections() == [] and store.messages() == [] and not store.is_seen("a")
    assert store.get_setting("theme") == "dark"


def test_reset_vacuum_failure_still_closes_the_vault(store, monkeypatch):
    store.save_message(msg("1.2.3.4", 1, "secret", "2026-01-01 00:00:01"))

    def disk_full(self):
        raise sqlite3.OperationalError("database or disk is full")

    monkeypatch.setattr(ChatStore, "_vacuum", disk_full)
    with pytest.raises(ResetScrubError, match="disk is full"):
        store.reset_encrypted_data()
    assert store.vault is None  # the data key's wrapped copy is gone: nothing saved under it
    assert store.get_setting(DB_KEY_SETTING) is None
    assert raw(store, "SELECT COUNT(*) FROM messages2") == [(0,)]


def test_reset_failing_before_commit_keeps_everything(store, monkeypatch):
    store.save_message(msg("1.2.3.4", 1, "secret", "2026-01-01 00:00:01"))
    vault = store.vault
    real_connect = sqlite3.connect

    class Failing:
        def __init__(self, conn):
            self._conn = conn

        def execute(self, sql, *args):
            if sql.startswith("DELETE FROM settings"):
                raise sqlite3.OperationalError("disk I/O error")
            return self._conn.execute(sql, *args)

        def __getattr__(self, name):
            return getattr(self._conn, name)

    monkeypatch.setattr(sqlite3, "connect", lambda *a, **k: Failing(real_connect(*a, **k)))
    with pytest.raises(sqlite3.OperationalError):
        store.reset_encrypted_data()
    monkeypatch.setattr(sqlite3, "connect", real_connect)
    assert store.vault is vault
    assert store.get_setting(DB_KEY_SETTING)
    assert [m.text for m in store.messages()] == ["secret"]


def make_v1_db(path, lock_hash=True, with_data=True):
    conn = sqlite3.connect(path)
    conn.execute("CREATE TABLE connections (id INTEGER PRIMARY KEY AUTOINCREMENT, ip TEXT, port INTEGER, "
                 "color TEXT, nickname TEXT, UNIQUE(ip, port))")
    conn.execute("CREATE TABLE messages (id INTEGER PRIMARY KEY AUTOINCREMENT, timestamp TEXT, ip TEXT, "
                 "port INTEGER, message TEXT, delivery_status TEXT DEFAULT 'success', "
                 "direction TEXT NOT NULL DEFAULT 'in')")
    conn.execute("CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT)")
    if lock_hash:
        conn.execute("INSERT INTO settings VALUES ('lock_password_hash', 'x')")
    if with_data:
        conn.execute("INSERT INTO messages (timestamp, ip, port, message) VALUES ('t', '10.0.0.1', 1, 'hi')")
    conn.commit()
    conn.close()


def test_set_aside_v1(tmp_path):
    db = tmp_path / "chat_app.db"
    make_v1_db(db)
    moved = set_aside_v1(db)
    assert moved == tmp_path / "chat_app-v1-unencrypted.db"
    assert moved.exists() and not db.exists()
    assert set_aside_v1(db) is None  # nothing there now
    make_v1_db(db)
    assert set_aside_v1(db) == tmp_path / "chat_app-v1-unencrypted-2.db"
    make_v1_db(db)
    assert set_aside_v1(db) == tmp_path / "chat_app-v1-unencrypted-3.db"
    assert V1_NOTE_SETTING == "v1_backup"


def test_set_aside_v1_by_schema_or_lock_hash(tmp_path):
    db = tmp_path / "chat_app.db"
    for kwargs in ({"lock_hash": False}, {"with_data": False}, {"lock_hash": False, "with_data": False}):
        make_v1_db(db, **kwargs)  # v1 schema: renamed with or without data / lock hash
        assert set_aside_v1(db) is not None
        assert not db.exists()
    conn = sqlite3.connect(db)  # lock hash alone, nothing else
    conn.execute("CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT)")
    conn.execute("INSERT INTO settings VALUES ('lock_password_hash', 'x')")
    conn.commit()
    conn.close()
    assert set_aside_v1(db) is not None
    assert not db.exists()


def test_set_aside_v1_leaves_v2_databases(tmp_path, store):
    assert set_aside_v1(store.db_path) is None  # v2 schema with db_key
    store.save_connection("1.2.3.4", 1, "#FF7B72")
    store.reset_encrypted_data()  # no db_key now, but still v2
    assert set_aside_v1(store.db_path) is None
    assert store.db_path.exists()
    assert set_aside_v1(tmp_path / "missing.db") is None


def test_reset_scrubs_old_ciphertext_from_the_file(store):
    store.save_message(msg("1.2.3.4", 1, "secret", "2026-01-01 00:00:01"))
    [(cipher,)] = raw(store, "SELECT data FROM messages2")
    [(wrapped,)] = raw(store, "SELECT value FROM settings WHERE key = ?", DB_KEY_SETTING)
    assert cipher.encode() in store.db_path.read_bytes()
    store.reset_encrypted_data()
    data = store.db_path.read_bytes()
    assert cipher.encode() not in data and wrapped.encode() not in data


def test_init_schema_leaves_old_messages_table_alone(tmp_path):
    """The old table is converted at unlock (its NULL peers too), never by init_schema."""
    path = tmp_path / "old.db"
    db = sqlite3.connect(path)
    db.execute("CREATE TABLE messages (id INTEGER PRIMARY KEY AUTOINCREMENT, timestamp TEXT, ip TEXT, "
               "port INTEGER, message TEXT, delivery_status TEXT DEFAULT 'success', "
               "direction TEXT NOT NULL DEFAULT 'in', payload TEXT)")
    db.execute("INSERT INTO messages (timestamp, ip, port, message) VALUES ('t', '1.1.1.1', 5, 'x')")
    db.commit()
    db.close()
    s = ChatStore(path)
    s.init_schema()
    s.init_schema()  # idempotent
    assert [r[1] for r in raw(s, "PRAGMA table_info(messages)")] == [
        "id", "timestamp", "ip", "port", "message", "delivery_status", "direction", "payload"]
    assert raw(s, "SELECT COUNT(*) FROM messages2") == [(0,)]
    assert raw(s, "SELECT name FROM sqlite_master WHERE type = 'index' AND tbl_name = 'messages2'") == [
        ("messages2_peer",)]


def test_peer_defaults_to_ip_and_can_differ(store):
    store.save_message(Message("2026-01-01 00:00:01", "73.1.2.3", 5, "a", "in", peer="carl.example.net"))
    store.save_message(msg("73.1.2.3", 5, "b", "2026-01-01 00:00:02"))
    assert [m.text for m in store.messages(peer="carl.example.net")] == ["a"]
    assert [m.text for m in store.messages(peer="73.1.2.3")] == ["b"]
    assert {m.ip for m in store.messages()} == {"73.1.2.3"}
    assert {m.peer for m in store.messages()} == {"carl.example.net", "73.1.2.3"}


def test_undecrypted_by_peers_and_resolve_sets_peer(store):
    mid = store.save_message(Message("2026-01-01 00:00:01", "73.1.2.3", 5555, "", "in", "undecrypted",
                                     payload=b"frame", peer="73.1.2.3"))
    assert [m.id for m in store.undecrypted_messages(["carl.example.net", "73.1.2.3"])] == [mid]
    assert store.undecrypted_messages([]) == []
    store.resolve_message(mid, "hi", 7000, "carl.example.net")
    [m] = store.messages(peer="carl.example.net")
    assert (m.text, m.port, m.peer, m.ip, m.status) == ("hi", 7000, "carl.example.net", "73.1.2.3", "success")


def test_ipv6_connection_key(store):
    store.save_connection("2001:db8::5", 6443, "#FF7B72")
    assert store.connections()[0].key == "[2001:db8::5]:6443"
    assert store.key_for_peer("2001:db8::5") == "[2001:db8::5]:6443"


def _fill(store, n, text=lambda i: f"hello {i}", ip="1.1.1.1"):
    for i in range(n):
        store.save_message(msg(ip, 1, text(i), f"2026-01-01 00:{i // 60:02d}:{i % 60:02d}"))


def test_search_finds_older_than_newest_100(store):
    _fill(store, 150, lambda i: "needleword" if i == 2 else f"filler {i}")
    found, total = store.search_messages("needleword")
    assert [m.text for m in found] == ["needleword"]
    assert total == 1
    assert store.search_messages("   ") == ([], 0)


def test_search_case_insensitive_and_per_peer(store):
    store.save_message(msg("1.1.1.1", 1, "Hello World", "2026-01-01 00:00:01"))
    store.save_message(msg("2.2.2.2", 1, "say HELLO", "2026-01-01 00:00:02"))
    found, total = store.search_messages("  hello ")
    assert [m.text for m in found] == ["Hello World", "say HELLO"] and total == 2
    found, total = store.search_messages("hello", peer="2.2.2.2")
    assert [m.text for m in found] == ["say HELLO"] and total == 1


def test_search_limit_keeps_newest_and_counts_all(store):
    _fill(store, 600, lambda i: f"match {i}")
    found, total = store.search_messages("match")
    assert total == 600 and len(found) == LOG_SEARCH_LIMIT == 500
    assert [m.text for m in found] == [f"match {i}" for i in range(100, 600)]
    found, total = store.search_messages("match", limit=3)
    assert [m.text for m in found] == ["match 597", "match 598", "match 599"] and total == 600


def test_search_skips_undecrypted(store):
    store.save_message(Message("2026-01-01 00:00:01", "9.9.9.9", 5, "", "in", "undecrypted",
                               payload=b"PCE2junk"))
    store.save_message(msg("9.9.9.9", 5, "visible", "2026-01-01 00:00:02"))
    found, total = store.search_messages("visible")
    assert len(found) == 1 and total == 1
    assert store.search_messages("undecrypted") == ([], 0)


def test_view_version_changes_on_insert_and_delete(store):
    empty = store.view_version(None)
    a = store.save_message(msg("1.1.1.1", 1, "a", "2026-01-01 00:00:01"))
    store.save_message(msg("2.2.2.2", 1, "b", "2026-01-01 00:00:02"))
    both, one = store.view_version(None), store.view_version("1.1.1.1")
    assert empty != both and one != both and one[:2] == (a, 1)
    store.save_message(msg("2.2.2.2", 1, "c", "2026-01-01 00:00:03"))
    assert store.view_version("1.1.1.1") == one and store.view_version(None) != both
    store.delete_messages_for_peer("1.1.1.1")
    assert store.view_version("1.1.1.1")[:2] == (0, 0)


def test_search_never_matches_unreadable_rows(store):
    store.save_message(msg("1.1.1.1", 1, "first secret", "2026-01-01 00:00:01"))
    second = store.save_message(msg("1.1.1.1", 1, "second visible", "2026-01-01 00:00:02"))
    store.save_message(msg("1.1.1.1", 1, "[unreadable] typed by hand", "2026-01-01 00:00:03"))
    reseal_message(store, second, text=None)
    third = store.save_message(msg("1.1.1.1", 1, "third", "2026-01-01 00:00:04"))
    reseal_message(store, third, text=None, payload="not base64!")  # a bad payload alone reads as none
    assert [(m.text, m.payload) for m in store.messages()] == [
        ("first secret", None), ("[unreadable]", None), ("[unreadable] typed by hand", None),
        ("[unreadable]", None)]
    found, total = store.search_messages("unreadable")
    assert [m.text for m in found] == ["[unreadable] typed by hand"] and total == 1
    assert store.search_messages("visible") == ([], 0)
    found, total = store.search_messages("secret")
    assert [m.text for m in found] == ["first secret"] and total == 1
    assert found[0].payload is None


def test_message_blob_keys_read_as_defaults(store):
    mid = store.save_message(msg("1.1.1.1", 1, "x", "2026-01-01 00:00:01", "out"))
    rows = RowCipher(store.vault)
    [(fp,)] = raw(store, "SELECT peer_fp FROM messages2")
    raw(store, "UPDATE messages2 SET data = ?",
        rows.seal("messages2", mid, fp, {"ts": "2026-01-01 00:00:01", "ip": "1.1.1.1", "port": 1}))
    no_time = store.save_message(msg("1.1.1.1", 1, "y", "2026-01-01 00:00:02"))
    reseal_message(store, no_time, ts=None)
    [m] = store.messages()  # a row with no time is skipped
    assert (m.id, m.timestamp, m.ip, m.port, m.peer, m.direction, m.status, m.text, m.payload) == (
        mid, "2026-01-01 00:00:01", "1.1.1.1", 1, "1.1.1.1", "in", "success", "[unreadable]", None)


def test_view_version_changes_on_resolve_and_delete(store):
    mid = store.save_message(Message("2026-01-01 00:00:01", "9.9.9.9", 5, "", "in", "undecrypted",
                                     payload=b"PCE2junk"))
    before = store.view_version(None)
    assert before[:2] == (mid, 1)
    store.resolve_message(mid, "now readable", 6000, "9.9.9.9")
    resolved = store.view_version(None)
    assert resolved[:2] == (mid, 1) and resolved != before
    store.resolve_message(mid, "again", 6000, "9.9.9.9")  # not undecrypted now: nothing changes
    assert store.view_version(None) == resolved
    bad = store.save_message(Message("2026-01-01 00:00:02", "9.9.9.9", 5, "", "in", "undecrypted",
                                     payload=b"PCE2junk"))
    before = store.view_version(None)
    store.delete_message(bad)
    again = store.save_message(msg("9.9.9.9", 5, "new", "2026-01-01 00:00:03"))
    assert again == bad  # the newest id is used again: the count and top id alone would not change
    after = store.view_version(None)
    assert after[:2] == before[:2] and after != before
    assert [m.text for m in store.messages()] == ["now readable", "new"]


# Auto-delete
NOW = datetime.datetime(2026, 6, 1, 12, 0, 0)


def ago(days):
    return (NOW - datetime.timedelta(days=days)).strftime(config.TIME_FORMAT)


def test_auto_delete_days_roundtrip_and_bad_values(store):
    store.save_connection("10.0.0.1", 5000, "#FF7B72", "A")
    assert store.connections()[0].auto_delete_days == 0  # Never by default
    store.set_auto_delete("10.0.0.1", 5000, 7)
    assert store.connections()[0].auto_delete_days == 7
    store.save_connection("10.0.0.1", 5000, "#56D364")  # a recolor keeps it
    store.set_password("10.0.0.1", 5000, "Good-Password-123")
    assert store.connections()[0].auto_delete_days == 7
    store.set_auto_delete("10.0.0.9", 5000, 3)  # no such contact: nothing happens
    assert len(store.connections()) == 1
    for bad in (-1, MAX_AUTO_DELETE_DAYS + 1):
        with pytest.raises(ValueError):
            store.set_auto_delete("10.0.0.1", 5000, bad)
    for stored in ("x", -3, MAX_AUTO_DELETE_DAYS + 1, None, 2.5):
        reseal_contact(store, "10.0.0.1:5000", auto_delete_days=stored)
        assert store.connections()[0].auto_delete_days == 0
    reseal_contact(store, "10.0.0.1:5000", auto_delete_days=MAX_AUTO_DELETE_DAYS)
    assert store.connections()[0].auto_delete_days == MAX_AUTO_DELETE_DAYS


def test_unknown_senders_setting(store):
    assert store.unknown_auto_delete_days() == 0
    store.set_unknown_auto_delete_days(30)
    assert store.get_setting(AUTO_DELETE_UNKNOWN_KEY) == "30"
    assert store.unknown_auto_delete_days() == 30
    for bad in ("junk", "-1", str(MAX_AUTO_DELETE_DAYS + 1), ""):
        store.set_setting(AUTO_DELETE_UNKNOWN_KEY, bad)
        assert store.unknown_auto_delete_days() == 0
    with pytest.raises(ValueError):
        store.set_unknown_auto_delete_days(MAX_AUTO_DELETE_DAYS + 1)


def test_delete_expired_rules(store):
    store.save_connection("10.0.0.1", 5000, "#FF7B72", "A")
    store.save_connection("10.0.0.2", 5000, "#79C0FF", "B")
    store.save_connection("10.0.0.3", 5000, "#56D364", "C")
    store.set_auto_delete("10.0.0.1", 5000, 7)
    store.set_auto_delete("10.0.0.3", 5000, 365)
    store.delete_connection("10.0.0.3", 5000)  # its messages now follow Unknown senders
    store.set_unknown_auto_delete_days(30)
    ids = {}
    for name, ip, port, days in (("a10", "10.0.0.1", 5000, 10), ("a3", "10.0.0.1", 5000, 3),
                                 ("b10", "10.0.0.2", 5000, 10), ("b3", "10.0.0.2", 5000, 3),
                                 ("a_other_port10", "10.0.0.1", 6000, 10),  # first contact by address
                                 ("unknown40", "10.9.9.9", 7000, 40), ("unknown10", "10.9.9.9", 7000, 10),
                                 ("deleted40", "10.0.0.3", 5000, 40), ("b400", "10.0.0.2", 5000, 400)):
        ids[name] = store.save_message(msg(ip, port, name, ago(days)))
    ids["kept"] = store.save_message(Message(ago(10), "10.0.0.1", 5000, "kept", "in", keep=True))
    ids["yesterday"] = store.save_message(msg("10.0.0.1", 5000, "yesterday", "yesterday"))
    store.messages()  # cached rows must leave the cache when deleted
    before = store.view_version(None)
    assert store.delete_expired(NOW) == (None, 4)
    assert sorted(m.text for m in store.messages()) == sorted(
        ["a3", "b10", "b3", "unknown10", "b400", "kept", "yesterday"])
    gone = ("a10", "a_other_port10", "unknown40", "deleted40")
    assert not any(store._message_cache.get(ids[name]) for name in gone)
    assert store.view_version(None) != before
    after = store.view_version(None)
    assert store.delete_expired(NOW) == (None, 0)
    assert store.view_version(None) == after  # nothing deleted: the generation stays


def test_delete_expired_skips_rows_that_wont_open(store):
    store.set_unknown_auto_delete_days(1)
    bad = store.save_message(msg("10.9.9.9", 1, "bad", ago(10)))
    raw(store, "UPDATE messages2 SET data = 'r1:garbage' WHERE id = ?", bad)
    store.vault = store.vault
    assert store.delete_expired(NOW) == (None, 0)
    assert raw(store, "SELECT id FROM messages2") == [(bad,)]


def test_delete_expired_bounded_batches(store, monkeypatch):
    store.set_unknown_auto_delete_days(1)
    rows = store._cipher()
    with store._connect() as conn:
        for i in range(2500):
            ChatStore._insert_message(conn, rows, msg("10.9.9.9", 1, f"old {i}", ago(10)))
    looked_at = []
    real_open = RowCipher.open

    def spy(self, table, row_id, fp, blob):
        if table == "messages2":
            looked_at[-1].append(row_id)
        return real_open(self, table, row_id, fp, blob)

    monkeypatch.setattr(RowCipher, "open", spy)
    results, after_id = [], 0
    while after_id is not None:
        looked_at.append([])
        after_id, deleted = store.delete_expired(NOW, after_id, batch=1000)
        results.append((after_id, deleted))
    assert len(results) == 3
    assert [deleted for _, deleted in results] == [1000, 1000, 500]
    assert results[0][0] < results[1][0] and results[2][0] is None
    assert [len(batch) for batch in looked_at] == [1000, 1000, 500]
    assert max(looked_at[0]) == results[0][0] and min(looked_at[1]) > results[0][0]
    assert raw(store, "SELECT COUNT(*) FROM messages2") == [(0,)]


def test_delete_expired_scrubs_the_deleted_rows(store):
    store.set_unknown_auto_delete_days(1)
    mid = store.save_message(msg("10.9.9.9", 1, "old", ago(10)))
    store.save_message(msg("10.9.9.9", 1, "new", ago(0)))
    [(blob,)] = raw(store, "SELECT data FROM messages2 WHERE id = ?", mid)
    assert store.delete_expired(NOW) == (None, 1)
    assert blob.encode("ascii") not in store.db_path.read_bytes()  # secure_delete zeroed it


def test_delete_messages_for_peer_scrubs_the_deleted_rows(store):
    first = store.save_message(msg("10.9.9.9", 1, "going", ago(0)))
    second = store.save_message(msg("10.9.9.9", 1, "going too", ago(0)))
    store.save_message(msg("10.8.8.8", 1, "staying", ago(0)))
    blobs = [raw(store, "SELECT data FROM messages2 WHERE id = ?", i)[0][0] for i in (first, second)]
    assert store.delete_messages_for_peer("10.9.9.9") == 2
    data = store.db_path.read_bytes()
    assert all(blob.encode("ascii") not in data for blob in blobs)  # secure_delete zeroed them


def test_delete_connection_scrubs_the_deleted_row(store):
    store.save_connection("10.9.9.9", 1, "#FF7B72", "Ann")
    store.set_password("10.9.9.9", 1, "first-password-1")
    store.save_connection("10.8.8.8", 1, "#FF7B72", "Bob")
    [(blob,)] = raw(store, "SELECT data FROM connections2 ORDER BY id LIMIT 1")
    store.delete_connection("10.9.9.9", 1)
    assert [c.nickname for c in store.connections()] == ["Bob"]
    assert blob.encode("ascii") not in store.db_path.read_bytes()


def test_delete_expired_refused_while_locked(store):
    store.vault = None
    with pytest.raises(RuntimeError):
        store.delete_expired(NOW)


# Erase everything (v2.6.0)
OLD_TEXTS = ("10.99.88.77", "Bartholomew", "2032-08-09 10:11:12")  # readable in a 2.5 table


def fill_for_erase(store):
    """A contact with a password, a message, a seen id, settings, and a 2.5 table left behind."""
    store.save_connection("10.20.30.40", 6443, "#FF7B72", "Zebedee")
    store.set_password("10.20.30.40", 6443, "first-password-1")
    store.save_message(msg("10.20.30.40", 6443, "secret", "2031-07-04 05:06:07"))
    store.add_seen("a" * 32, "2031-07-04 05:06:07")
    store.set_setting("theme", "flatly")
    store.set_setting(V1_NOTE_SETTING, "chat_app-v1-unencrypted.db")
    store.set_unknown_auto_delete_days(30)
    store.set_setting(IDLE_KEY, "7")
    raw(store, "CREATE TABLE connections (ip TEXT, port INTEGER, nickname TEXT)")
    raw(store, "INSERT INTO connections VALUES ('10.99.88.77', 5000, 'Bartholomew')")
    raw(store, "CREATE TABLE messages (timestamp TEXT, ip TEXT)")
    raw(store, "INSERT INTO messages VALUES ('2032-08-09 10:11:12', '10.99.88.77')")


def sealed_blobs(store):
    return [blob for table in ("connections2", "messages2", "seen2")
            for (blob,) in raw(store, f"SELECT data FROM {table}")]


def test_erase_everything_leaves_only_the_new_key_and_idle_minutes(store):
    fill_for_erase(store)
    blobs = sealed_blobs(store)
    [(old_wrapped,)] = raw(store, "SELECT value FROM settings WHERE key = ?", DB_KEY_SETTING)
    before = store.db_path.read_bytes()
    assert len(blobs) == 3 and all(text.encode() in before for text in OLD_TEXTS)
    new_vault, wrapped = Vault.create(TEST_PW)
    store.erase_everything(new_vault, wrapped)
    assert store.vault is new_vault
    assert store.connections() == [] and store.messages() == [] and not store.is_seen("a" * 32)
    assert sealed_blobs(store) == []
    assert raw(store, "SELECT key, value FROM settings ORDER BY key") == [
        (DB_KEY_SETTING, wrapped), (IDLE_KEY, "7")]
    tables = {name for (name,) in raw(store, "SELECT name FROM sqlite_master WHERE type = 'table'")}
    assert not tables & set(storage.LEGACY_TABLES)
    after = store.db_path.read_bytes()
    for text in (*OLD_TEXTS, "flatly", old_wrapped, *blobs):
        assert text.encode() not in after


def test_erase_everything_destroys_the_old_key(store):
    old_vault = store.vault
    new_vault, wrapped = Vault.create(TEST_PW)
    store.erase_everything(new_vault, wrapped)
    store.save_connection("1.2.3.4", 5, "#FF7B72", "Ann")
    unlocked = Vault.unlock(TEST_PW, store.get_setting(DB_KEY_SETTING))
    assert unlocked is not None
    [(row_id, fp, blob)] = raw(store, "SELECT id, fp, data FROM connections2")
    assert RowCipher(unlocked).open("connections2", row_id, fp, blob)["nickname"] == "Ann"
    assert RowCipher(old_vault).open("connections2", row_id, fp, blob) is None


def test_erase_vacuum_failure_raises_after_erasing(store, monkeypatch):
    store.save_message(msg("1.2.3.4", 1, "secret", "2026-01-01 00:00:01"))

    def disk_full(self):
        raise sqlite3.OperationalError("database or disk is full")

    monkeypatch.setattr(ChatStore, "_vacuum", disk_full)
    new_vault, wrapped = Vault.create(TEST_PW)
    with pytest.raises(ResetScrubError, match="disk is full"):
        store.erase_everything(new_vault, wrapped)
    assert store.vault is new_vault
    assert store.get_setting(DB_KEY_SETTING) == wrapped
    assert raw(store, "SELECT COUNT(*) FROM messages2") == [(0,)]


def test_erase_failing_before_commit_changes_nothing(store, monkeypatch):
    store.save_message(msg("1.2.3.4", 1, "secret", "2026-01-01 00:00:01"))
    store.set_setting("theme", "flatly")
    vault, setting = store.vault, store.get_setting(DB_KEY_SETTING)
    real_connect = sqlite3.connect

    class Failing:
        def __init__(self, conn):
            self._conn = conn

        def execute(self, sql, *args):
            if sql.startswith("DELETE FROM settings"):
                raise sqlite3.OperationalError("disk I/O error")
            return self._conn.execute(sql, *args)

        def __getattr__(self, name):
            return getattr(self._conn, name)

    monkeypatch.setattr(sqlite3, "connect", lambda *a, **k: Failing(real_connect(*a, **k)))
    with pytest.raises(sqlite3.OperationalError):
        store.erase_everything(*Vault.create(TEST_PW))
    monkeypatch.setattr(sqlite3, "connect", real_connect)
    assert store.vault is vault
    assert store.get_setting(DB_KEY_SETTING) == setting and store.get_setting("theme") == "flatly"
    assert [m.text for m in store.messages()] == ["secret"]


def test_delete_v1_backups(tmp_path, monkeypatch):
    db = tmp_path / "chat_app.db"
    names = ("chat_app.db", "chat_app-v1-unencrypted.db", "chat_app-v1-unencrypted-2.db", "notes.db")
    for name in names:
        (tmp_path / name).write_bytes(b"x")
    assert [p.name for p in storage.v1_backups(db)] == [
        "chat_app-v1-unencrypted-2.db", "chat_app-v1-unencrypted.db"]
    assert storage.delete_v1_backups(db) == []
    assert sorted(p.name for p in tmp_path.iterdir()) == ["chat_app.db", "notes.db"]
    assert storage.v1_backups(db) == [] and storage.delete_v1_backups(db) == []
    (tmp_path / "chat_app-v1-unencrypted.db").write_bytes(b"x")

    def in_use(self, missing_ok=False):
        raise PermissionError("in use")

    monkeypatch.setattr(type(db), "unlink", in_use)
    assert storage.delete_v1_backups(db) == ["Couldn't delete chat_app-v1-unencrypted.db: in use"]


# File rows
def _file_msg(store, name="a.jpg", disk="", ts="2026-12-09 10:00:00", **kw):
    """A saved incoming file row; with `disk`, a stored file of that name exists too."""
    if disk:
        store.files_dir.mkdir(exist_ok=True)
        store.stored_path(disk).write_bytes(b"sealed")
    info = FileInfo("f" * 32, name, 10, "0" * 64, disk=disk, key=b"k" * 32 if disk else None, **kw)
    m = Message(ts, "10.0.0.2", 6443, name, "in", peer="10.0.0.2", file=info)
    return store.save_message(m), info


def test_file_message_roundtrip(store):
    row_id, info = _file_msg(store, thumb=b"\xff\xd8thumb", state="done", reason="r", disk="d1",
                             path="C:/x/a.jpg", mtime_ns=5, offered_at="2026-12-09 10:00:00")
    got = store.message(row_id)
    assert got.file == info and got.text == "a.jpg" and got.id == row_id
    assert store.messages("10.0.0.2")[0].file == info
    assert store.message(row_id + 1) is None


def test_malformed_file_data_opens_without_file(store):
    row_id, _ = _file_msg(store)
    data = storage._message_data(store.message(row_id))
    data["file"] = {"id": 5}
    assert storage._message_from(row_id, data).message.file is None
    data["file"] = "junk"
    assert storage._message_from(row_id, data).message.file is None


def test_search_matches_file_name(store):
    row_id, _ = _file_msg(store)
    found, total = store.search_messages("a.jp")
    assert total == 1 and found[0].id == row_id


def test_update_file_keeps_keep_and_text(store):
    row_id, info = _file_msg(store)
    store.set_keep(row_id, True)
    updated = store.update_file(row_id, replace(info, state="done"))
    assert updated.file.state == "done"
    got = store.message(row_id)
    assert got.keep is True and got.text == "a.jpg" and got.file.state == "done"


def test_update_file_on_text_row_is_none(store):
    row_id = store.save_message(msg("10.0.0.2", 6443, "hi", "2026-12-09 10:00:00"))
    assert store.update_file(row_id, FileInfo("f" * 32, "a", 1, "0" * 64)) is None
    assert store.update_file(row_id + 5, FileInfo("f" * 32, "a", 1, "0" * 64)) is None


# Delete messages
def _three(store):
    return [store.save_message(msg("10.0.0.1", 5555, t, f"2026-12-08 10:00:0{i}"))
            for i, t in enumerate("abc")]


def test_delete_messages_deletes_the_given_rows_only(store):
    a, b, c = _three(store)
    before = store.view_version(None)
    assert store.delete_messages([a, c]) == 2
    assert [m.id for m in store.messages()] == [b]
    assert store.view_version(None) != before


def test_delete_messages_skips_kept(store):
    a, b = _three(store)[:2]
    store.set_keep(a, True)
    assert store.delete_messages([a, b]) == 1
    assert store.message(a) is not None
    assert store.message(b) is None


def test_delete_messages_rechecks_keep_from_the_row(store):
    a = _three(store)[0]
    store.set_keep(a, True)  # after whatever the caller saw
    assert store.delete_messages([a]) == 0
    assert store.message(a) is not None


def test_delete_messages_leaves_rows_that_wont_open(store):
    bad = _three(store)[0]
    raw(store, "UPDATE messages2 SET data = 'r1:garbage' WHERE id = ?", bad)
    store.vault = store.vault
    assert store.delete_messages([bad]) == 0
    assert raw(store, "SELECT id FROM messages2 WHERE id = ?", bad) == [(bad,)]


def test_delete_messages_removes_stored_files(store):
    gone, _ = _file_msg(store, "a.jpg", disk="d1")
    kept, _ = _file_msg(store, "b.jpg", disk="d2")
    store.set_keep(kept, True)
    assert store.delete_messages([gone, kept]) == 1
    assert not store.stored_path("d1").exists()
    assert store.stored_path("d2").exists()


def test_delete_messages_ignores_missing_ids_and_empty(store):
    assert store.delete_messages([]) == 0
    assert store.delete_messages([999]) == 0


def test_file_messages_lists_only_files(store):
    store.save_message(msg("10.0.0.2", 6443, "hi", "2026-12-09 10:00:00"))
    first, _ = _file_msg(store, "a.jpg")
    second, _ = _file_msg(store, "b.jpg")
    assert [m.id for m in store.file_messages()] == [first, second]
    assert store._message_cache == {}  # a pass over the table leaves the cache alone
    store.vault = None
    assert store.file_messages() == []


def test_auto_file_counter_rolls_per_day(store):
    store.save_connection("10.0.0.2", 6443, "#FF7B72")
    store.note_auto_file("10.0.0.2", 6443, "2026-12-09")
    store.note_auto_file("10.0.0.2", 6443, "2026-12-09")
    assert store.connections()[0].auto_files_count == 2
    store.note_auto_file("10.0.0.2", 6443, "2026-12-10")
    c = store.connections()[0]
    assert (c.auto_files_day, c.auto_files_count) == ("2026-12-10", 1)


def test_counter_survives_set_password(store):
    store.save_connection("10.0.0.2", 6443, "#FF7B72")
    store.note_auto_file("10.0.0.2", 6443, "2026-12-09")
    store.set_password("10.0.0.2", 6443, "Another-Password-1")
    c = store.connections()[0]
    assert (c.auto_files_day, c.auto_files_count) == ("2026-12-09", 1)


def test_file_settings_defaults_and_bounds(store):
    assert store.file_settings() == (200, 10)
    store.set_file_settings(0, 0)
    assert store.file_settings() == (0, 0)
    with pytest.raises(ValueError):
        store.set_file_settings(-1, 5)
    with pytest.raises(ValueError):
        store.set_file_settings(5, storage.MAX_DAILY_AUTO + 1)
    assert store.file_settings() == (0, 0)
    store.set_setting(storage.FILE_AUTO_MB_KEY, "lots")
    store.set_setting(storage.FILE_DAILY_KEY, "-3")
    assert store.file_settings() == (200, 10)


def test_delete_logs_removes_stored_file(store):
    _file_msg(store, disk="d1")
    assert store.stored_path("d1").exists()
    assert store.delete_messages_for_peer("10.0.0.2") == 1
    assert not store.stored_path("d1").exists()


def test_auto_delete_removes_stored_file_but_not_kept(store):
    store.save_connection("10.0.0.2", 6443, "#FF7B72")
    store.set_auto_delete("10.0.0.2", 6443, 1)
    gone, _ = _file_msg(store, "a.jpg", disk="d1", ts="2026-01-01 00:00:00")
    kept, _ = _file_msg(store, "b.jpg", disk="d2", ts="2026-01-01 00:00:00")
    store.set_keep(kept, True)
    assert store.delete_expired(datetime.datetime(2026, 12, 9)) == (None, 1)
    assert store.message(gone) is None
    assert not store.stored_path("d1").exists() and store.stored_path("d2").exists()


def test_erase_and_reset_remove_files_dir(store):
    _file_msg(store, disk="d1")
    new_vault, wrapped = Vault.create(TEST_PW)
    store.erase_everything(new_vault, wrapped)
    assert not store.files_dir.exists()
    _file_msg(store, disk="d2")
    store.reset_encrypted_data()
    assert not store.files_dir.exists()


def test_sweep_removes_orphans_only(store):
    _file_msg(store, disk="d1")
    store.stored_path("orphan").write_bytes(b"x")
    assert store.sweep_files() == 1
    assert store.stored_path("d1").exists() and not store.stored_path("orphan").exists()
    store.vault = None
    store.stored_path("orphan2").write_bytes(b"x")
    assert store.sweep_files() == 0 and store.stored_path("orphan2").exists()


def test_sweep_reads_no_rows_without_stored_files(store, monkeypatch):
    """The hourly sweep runs on the Tk thread: with nothing in files/ it doesn't decrypt every row."""
    _file_msg(store, disk="d1")
    store.stored_path("d1").unlink()

    def no_rows():
        raise AssertionError("read the rows")

    monkeypatch.setattr(store, "file_messages", no_rows)
    assert store.sweep_files() == 0  # files/ is empty
    store.files_dir.rmdir()
    assert store.sweep_files() == 0  # files/ is missing
