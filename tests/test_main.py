"""main()'s startup order, with fakes: no real window is created."""
import pychatter


class FakeWindow:
    def __init__(self, calls, **kwargs):
        self.calls = calls
        self.withdrawn = False

    def withdraw(self):
        self.withdrawn = True
        self.calls.append("withdraw")

    def deiconify(self):
        self.withdrawn = False
        self.calls.append("deiconify")

    def mainloop(self):
        self.calls.append("mainloop")


class FakeLock:
    def __init__(self, calls, root):
        self.calls, self.root = calls, root

    def start(self):
        self.calls.append(f"lock.start (withdrawn={self.root.withdrawn})")


class FakeSounds:
    def __init__(self, *args):
        pass

    def load(self):
        return False

    def close(self):
        pass


def test_window_stays_withdrawn_until_locked(monkeypatch, tmp_path):
    calls = []

    class FakeApp:
        def __init__(self, root, store, sounds):
            calls.append(f"ChatApp (withdrawn={root.withdrawn})")
            self.root = root
            self.lock = FakeLock(calls, root)

        def close(self):
            calls.append("close")

    monkeypatch.setattr(pychatter.tb, "Window", lambda **kw: FakeWindow(calls, **kw))
    monkeypatch.setattr(pychatter, "ChatApp", FakeApp)
    monkeypatch.setattr(pychatter, "Sounds", FakeSounds)
    monkeypatch.setattr(pychatter, "DB_PATH", tmp_path / "chat.db")  # never the real DB
    pychatter.main()
    assert calls == ["withdraw", "ChatApp (withdrawn=True)", "lock.start (withdrawn=True)",
                     "deiconify", "mainloop", "close"]


def _noting_app(seen):
    class FakeApp:
        def __init__(self, root, store, sounds):
            from chatter.storage import V1_NOTE_SETTING
            seen["note"] = store.get_setting(V1_NOTE_SETTING)
            self.lock = type("L", (), {"start": lambda self: None})()

        def close(self):
            pass

    return FakeApp


def test_v1_database_is_set_aside_and_noted(monkeypatch, tmp_path):
    import sqlite3

    from chatter.storage import V1_NOTE_SETTING, ChatStore

    db = tmp_path / "chat.db"
    conn = sqlite3.connect(db)
    conn.execute("CREATE TABLE connections (ip TEXT, port INTEGER, color TEXT, nickname TEXT)")
    conn.execute("CREATE TABLE messages (id INTEGER PRIMARY KEY, message TEXT)")
    conn.commit()
    conn.close()
    seen = {}
    monkeypatch.setattr(pychatter.tb, "Window", lambda **kw: FakeWindow([], **kw))
    monkeypatch.setattr(pychatter, "ChatApp", _noting_app(seen))
    monkeypatch.setattr(pychatter, "Sounds", FakeSounds)
    monkeypatch.setattr(pychatter, "DB_PATH", db)
    pychatter.main()
    moved = tmp_path / "chat_app-v1-unencrypted.db"
    assert moved.exists()
    assert seen["note"] == moved.name
    assert ChatStore(db).get_setting(V1_NOTE_SETTING) == moved.name


def test_no_note_without_v1_database(monkeypatch, tmp_path):
    seen = {}
    monkeypatch.setattr(pychatter.tb, "Window", lambda **kw: FakeWindow([], **kw))
    monkeypatch.setattr(pychatter, "ChatApp", _noting_app(seen))
    monkeypatch.setattr(pychatter, "Sounds", FakeSounds)
    monkeypatch.setattr(pychatter, "DB_PATH", tmp_path / "chat.db")
    pychatter.main()
    assert seen["note"] is None
