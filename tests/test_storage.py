import sqlite3

from chatter import config
from chatter.storage import Message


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


def test_latest_message_id(store):
    assert store.latest_message_id() == 0
    new_id = store.save_message(msg("1.1.1.1", 1, "a", "2026-01-01 00:00:01"))
    assert store.latest_message_id() == new_id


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


def test_migrates_v110_database(tmp_path):
    from chatter.storage import ChatStore

    path = tmp_path / "old.db"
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
    conn.execute("INSERT INTO messages (timestamp, ip, port, message) VALUES ('t1', '10.0.0.1', 6443, 'sent')")
    conn.execute("INSERT INTO messages (timestamp, ip, port, message) VALUES ('t2', '10.0.0.1', 51000, 'got')")
    conn.commit()
    conn.close()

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
