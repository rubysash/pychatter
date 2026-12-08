import gc
import os
from tkinter import messagebox

import pytest
import ttkbootstrap as tb

from chatter.storage import ChatStore
from chatter.vault import DB_KEY_SETTING, Vault

TEST_PW = "Test-Password-123"


@pytest.fixture(autouse=True)
def fast_kdf(monkeypatch):
    """Cheap scrypt cost so key derivation is fast in tests."""
    monkeypatch.setattr("chatter.crypto.KDF_N", 2**10)


@pytest.fixture
def store(tmp_path):
    s = ChatStore(tmp_path / "chat.db")
    s.init_schema()
    s.vault, setting = Vault.create(TEST_PW)
    s.set_setting(DB_KEY_SETTING, setting)
    s.set_setting("server_port", "0")  # apps auto-start on a free port, never a real app's
    return s


@pytest.fixture(scope="session")
def _tk_session_root():
    # ttkbootstrap's Style is a singleton bound to the first root, so one
    # root is shared by all tests (ruling R1).
    root = tb.Window(themename="darkly")
    root.withdraw()
    # Keep test windows off the user's screen when tests deiconify them.
    root.geometry("+-32000+-32000")
    yield root
    root.destroy()


@pytest.fixture
def tk_root(_tk_session_root):
    root = _tk_session_root
    yield root
    for child in root.winfo_children():
        child.destroy()
    root.unbind("<Return>")
    root.withdraw()
    root.update_idletasks()
    # Destroyed widgets sit in reference cycles holding Fonts/Variables whose
    # __del__ calls Tcl. Collect them here, on the main thread: if a later
    # automatic collection runs them on a worker thread (e.g. a ChatServer
    # accept thread) while no mainloop runs, each Tcl call stalls ~1 s.
    gc.collect()


def pytest_collection_modifyitems(config, items):
    """Tests marked `focus` grab keyboard focus from whatever the user is doing,
    so they only run when PYCHATTER_FOCUS_TESTS=1."""
    if os.environ.get("PYCHATTER_FOCUS_TESTS") == "1":
        return
    skip = pytest.mark.skip(reason="steals keyboard focus; set PYCHATTER_FOCUS_TESTS=1")
    for item in items:
        if "focus" in item.keywords:
            item.add_marker(skip)


@pytest.fixture
def dialogs(monkeypatch):
    """Record messagebox calls instead of opening (blocking) dialogs.
    askyesno answers yes."""
    calls = []

    def recorder(name, result=None):
        def record(*args, **kwargs):
            calls.append((name, *args))
            return result
        return record

    monkeypatch.setattr(messagebox, "showerror", recorder("showerror"))
    monkeypatch.setattr(messagebox, "showinfo", recorder("showinfo"))
    monkeypatch.setattr(messagebox, "askyesno", recorder("askyesno", True))
    return calls
