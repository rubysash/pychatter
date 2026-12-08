import sqlite3

import pytest

from chatter import config, storage
from chatter.storage import ChatStore, Message


def msg(ip, port, text, ts, direction="in"):
    return Message(timestamp=ts, ip=ip, port=port, text=text, direction=direction)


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
    assert len(store.messages("1.2.3.4")) == 1


def test_messages_filter_and_order(store):
    store.save_message(msg("1.1.1.1", 1, "a", "2026-01-01 00:00:01"))
    store.save_message(msg("2.2.2.2", 1, "other", "2026-01-01 00:00:02"))
    store.save_message(msg("1.1.1.1", 1, "b", "2026-01-01 00:00:03"))
    store.save_message(msg("1.1.1.1", 1, "c", "2026-01-01 00:00:04"))
    assert [m.text for m in store.messages("1.1.1.1")] == ["a", "b", "c"]
    assert [m.text for m in store.messages("1.1.1.1", limit=2)] == ["b", "c"]
    assert len(store.messages()) == 4


def test_delete_messages_for_ip_returns_count(store):
    store.save_message(msg("1.1.1.1", 1, "a", "2026-01-01 00:00:01"))
    store.save_message(msg("1.1.1.1", 2, "b", "2026-01-01 00:00:02"))
    store.save_message(msg("2.2.2.2", 1, "c", "2026-01-01 00:00:03"))
    assert store.delete_messages_for_ip("1.1.1.1") == 2
    assert len(store.messages()) == 1


def test_key_for_ip(store):
    assert store.key_for_ip("1.2.3.4") is None
    store.save_connection("1.2.3.4", 6443, "#FF7B72")
    assert store.key_for_ip("1.2.3.4") == "1.2.3.4:6443"


def test_settings_roundtrip(store):
    assert store.get_setting("x") is None
    assert store.get_setting("x", "d") == "d"
    store.set_setting("x", "1")
    assert store.get_setting("x") == "1"
    store.set_setting("x", "2")
    assert store.get_setting("x") == "2"


def make_v110_db(path):
    conn = sqlite3.connect(path)
    conn.execute("""
    CREATE TABLE connections (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        ip TEXT,
        port INTEGER,
        color TEXT,
        UNIQUE(ip, port)
    )""")
    conn.execute("""
    CREATE TABLE messages (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        timestamp TEXT,
        ip TEXT,
        port INTEGER,
        message TEXT,
        delivery_status TEXT DEFAULT 'success'
    )""")
    conn.execute("INSERT INTO connections (ip, port, color) VALUES ('10.0.0.1', 6443, 'red')")
    insert = "INSERT INTO messages (timestamp, ip, port, message) VALUES "
    conn.execute(insert + "('t1', '10.0.0.1', 6443, 'sent')")
    conn.execute(insert + "('t2', '10.0.0.1', 51000, 'got')")
    conn.commit()
    conn.close()


def test_migrates_v110_database(tmp_path):
    path = tmp_path / "old.db"
    make_v110_db(path)
    store = ChatStore(path)
    store.init_schema()
    by_port = {m.port: m for m in store.messages()}
    assert by_port[6443].direction == "out"
    assert by_port[51000].direction == "in"
    store.init_schema()  # idempotent
    assert {m.port: m.direction for m in store.messages()} == {6443: "out", 51000: "in"}


def test_db_path_independent_of_cwd(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    assert config.DB_PATH.is_absolute()
    assert config.DB_PATH.parent == config.APP_DIR


class _BackfillFails(sqlite3.Connection):
    def execute(self, sql, *args):
        if sql.lstrip().startswith("UPDATE messages SET direction"):
            raise sqlite3.OperationalError("disk I/O error")
        return super().execute(sql, *args)


def test_failed_backfill_rolls_back_the_new_column(tmp_path, monkeypatch):
    path = tmp_path / "old.db"
    make_v110_db(path)
    rows_before = sqlite3.connect(path).execute(
        "SELECT id, timestamp, ip, port, message, delivery_status FROM messages ORDER BY id").fetchall()
    real_connect = sqlite3.connect
    with monkeypatch.context() as patch:
        patch.setattr(storage.sqlite3, "connect", lambda p: real_connect(p, factory=_BackfillFails))
        with pytest.raises(sqlite3.OperationalError):
            ChatStore(path).init_schema()
    check = sqlite3.connect(path)
    assert "direction" not in [r[1] for r in check.execute("PRAGMA table_info(messages)")]
    check.close()

    store = ChatStore(path)
    store.init_schema()
    assert {m.port: m.direction for m in store.messages()} == {6443: "out", 51000: "in"}
    check = sqlite3.connect(path)
    rows_after = check.execute(
        "SELECT id, timestamp, ip, port, message, delivery_status FROM messages ORDER BY id").fetchall()
    check.close()
    assert rows_after == rows_before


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


def test_migrates_v14_connections_table_to_add_nickname(tmp_path):
    path = tmp_path / "v14.db"
    make_v110_db(path)  # its connections table has no nickname column either
    store = ChatStore(path)
    store.init_schema()
    store.init_schema()  # idempotent
    [conn] = store.connections()
    assert (conn.key, conn.nickname) == ("10.0.0.1:6443", "")
    store.set_nickname("10.0.0.1", 6443, "Old Friend")
    assert store.connection_names() == {"10.0.0.1:6443": "Old Friend"}
