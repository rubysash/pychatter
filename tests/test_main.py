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
