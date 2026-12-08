from tkinter import messagebox

import pytest
import ttkbootstrap as tb

from chatter.storage import ChatStore


@pytest.fixture
def store(tmp_path):
    s = ChatStore(tmp_path / "chat.db")
    s.init_schema()
    return s


@pytest.fixture(scope="session")
def _tk_session_root():
    # ttkbootstrap's Style is a singleton bound to the first root, so one
    # root is shared by all tests (ruling R1).
    root = tb.Window(themename="darkly")
    root.withdraw()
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
