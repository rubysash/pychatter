import sqlite3

import pytest

from chatter import config
from chatter.storage import (
    LOG_SEARCH_LIMIT,
    V1_NOTE_SETTING,
    ChatStore,
    Message,
    ResetScrubError,
    set_aside_v1,
)
from chatter.vault import DB_KEY_SETTING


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
    [(nickname, password)] = raw(store, "SELECT nickname, password FROM connections")
    assert nickname.startswith("e1:") and password.startswith("e1:")
    [(message, ip, ts)] = raw(store, "SELECT message, ip, timestamp FROM messages")
    assert message.startswith("e1:")
    assert (ip, ts) == ("1.2.3.4", "2026-01-01 00:00:01")


def test_row_binding(store):
    store.save_connection("1.1.1.1", 1, "#FF7B72", "Alice")
    store.save_connection("2.2.2.2", 2, "#56D364", "Bob")
    [(alice,)] = raw(store, "SELECT nickname FROM connections WHERE ip = '1.1.1.1'")
    raw(store, "UPDATE connections SET nickname = ? WHERE ip = '2.2.2.2'", alice)
    assert store.connection_names() == {"1.1.1.1:1": "Alice"}
    assert [c.nickname for c in store.connections()] == ["Alice", ""]


def test_locked_store_reads_blank_and_refuses_writes(store):
    store.save_connection("1.2.3.4", 6443, "#FF7B72", "Bob")
    store.set_password("1.2.3.4", 6443, "hunter2-hunter2")
    store.save_message(msg("1.2.3.4", 6443, "secret", "2026-01-01 00:00:01"))
    store.vault = None
    [conn] = store.connections()
    assert (conn.nickname, conn.password) == ("", "")
    assert conn.password_unreadable and not conn.encrypted
    assert [m.text for m in store.messages()] == ["[unreadable]"]
    with pytest.raises(RuntimeError, match="database is locked"):
        store.save_message(msg("1.2.3.4", 6443, "x", "2026-01-01 00:00:02"))
    with pytest.raises(RuntimeError, match="database is locked"):
        store.set_nickname("1.2.3.4", 6443, "Zed")
    with pytest.raises(RuntimeError, match="database is locked"):
        store.set_password("1.2.3.4", 6443, "another-password")
    store.save_connection("1.2.3.4", 6443, "#000000")  # nothing encrypted: allowed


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
    raw(store, "UPDATE connections SET password = 'e1:AAAA'")
    [c] = store.connections()
    assert c.password == "" and c.password_unreadable and c.encrypted is False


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
    assert raw(store, "SELECT payload FROM messages WHERE id = ?", mid) == [(None,)]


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


def test_seen_ids_and_prune(store):
    assert not store.is_seen("a")
    store.add_seen("a", "2026-01-01 00:00:00")
    store.add_seen("a", "2026-01-01 00:00:00")  # duplicate is harmless
    store.add_seen("b", "2026-02-01 00:00:00")
    assert store.is_seen("a") and store.is_seen("b")
    assert store.prune_seen("2026-01-15 00:00:00") == 1
    assert not store.is_seen("a") and store.is_seen("b")


def test_reset_encrypted_data(store):
    store.save_connection("1.2.3.4", 6443, "#FF7B72", "Bob")
    store.set_password("1.2.3.4", 6443, "first-password-1")
    store.save_message(msg("1.2.3.4", 6443, "secret", "2026-01-01 00:00:01"))
    store.add_seen("a", "2026-01-01 00:00:00")
    store.set_setting("theme", "dark")
    store.reset_encrypted_data()
    assert store.vault is None
    assert store.messages() == [] and not store.is_seen("a")
    assert store.get_setting(DB_KEY_SETTING) is None
    assert store.get_setting("theme") == "dark"
    [c] = store.connections()
    assert (c.key, c.color, c.nickname, c.password, c.old_password, c.send_salt) == (
        "1.2.3.4:6443", "#FF7B72", "", "", "", b"")
    assert not c.password_unreadable


def test_reset_vacuum_failure_still_closes_the_vault(store, monkeypatch):
    store.save_message(msg("1.2.3.4", 1, "secret", "2026-01-01 00:00:01"))

    def disk_full(self):
        raise sqlite3.OperationalError("database or disk is full")

    monkeypatch.setattr(ChatStore, "_vacuum", disk_full)
    with pytest.raises(ResetScrubError, match="disk is full"):
        store.reset_encrypted_data()
    assert store.vault is None  # the data key's wrapped copy is gone: nothing saved under it
    assert store.get_setting(DB_KEY_SETTING) is None
    assert raw(store, "SELECT COUNT(*) FROM messages") == [(0,)]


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
    [(cipher,)] = raw(store, "SELECT message FROM messages")
    [(wrapped,)] = raw(store, "SELECT value FROM settings WHERE key = ?", DB_KEY_SETTING)
    assert cipher.encode() in store.db_path.read_bytes()
    store.reset_encrypted_data()
    data = store.db_path.read_bytes()
    assert cipher.encode() not in data and wrapped.encode() not in data


def test_upgrade_fills_peer_from_ip(tmp_path):
    from chatter.storage import ChatStore
    path = tmp_path / "old.db"
    db = sqlite3.connect(path)
    db.execute("CREATE TABLE messages (id INTEGER PRIMARY KEY AUTOINCREMENT, timestamp TEXT, ip TEXT, "
               "port INTEGER, message TEXT, delivery_status TEXT DEFAULT 'success', "
               "direction TEXT NOT NULL DEFAULT 'in', payload TEXT)")
    for i, ip in enumerate(["1.1.1.1", "2.2.2.2", "1.1.1.1"]):
        db.execute("INSERT INTO messages (timestamp, ip, port, message, direction) "
                   "VALUES (?, ?, 5, 'x', 'in')",
                   (f"2026-01-01 00:00:0{i}", ip))
    db.commit()
    db.close()
    s = ChatStore(path)
    s.init_schema()
    s.init_schema()  # idempotent
    assert raw(s, "SELECT COUNT(*) FROM messages WHERE peer = ip") == [(3,)]
    assert len(s.messages(peer="1.1.1.1")) == 2
    assert len(s.messages(peer="2.2.2.2")) == 1
    assert s.delete_messages_for_peer("1.1.1.1") == 2
    assert [m.ip for m in s.messages()] == ["2.2.2.2"]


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
    assert empty != both and one != both and one == (a, 1, 0)
    store.save_message(msg("2.2.2.2", 1, "c", "2026-01-01 00:00:03"))
    assert store.view_version("1.1.1.1") == one and store.view_version(None) != both
    store.delete_messages_for_peer("1.1.1.1")
    assert store.view_version("1.1.1.1") == (0, 0, 0)


def test_search_never_matches_unreadable_rows(store):
    store.save_message(msg("1.1.1.1", 1, "first secret", "2026-01-01 00:00:01"))
    store.save_message(msg("1.1.1.1", 1, "second visible", "2026-01-01 00:00:02"))
    [(blob,)] = raw(store, "SELECT message FROM messages WHERE timestamp = '2026-01-01 00:00:01'")
    raw(store, "UPDATE messages SET message = ? WHERE timestamp = '2026-01-01 00:00:02'", blob)
    assert [m.text for m in store.messages()][1] == "[unreadable]"
    assert store.search_messages("unreadable") == ([], 0)
    assert store.search_messages("readable") == ([], 0)
    assert store.search_messages("visible") == ([], 0)
    found, total = store.search_messages("secret")
    assert [m.text for m in found] == ["first secret"] and total == 1
    assert found[0].payload is None


def test_view_version_changes_on_resolve(store):
    mid = store.save_message(Message("2026-01-01 00:00:01", "9.9.9.9", 5, "", "in", "undecrypted",
                                     payload=b"PCE2junk"))
    before = store.view_version(None)
    assert before == (mid, 1, 1)
    store.resolve_message(mid, "now readable", 6000, "9.9.9.9")
    assert store.view_version(None) == (mid, 1, 0) != before
