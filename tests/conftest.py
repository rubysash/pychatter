import pytest
import ttkbootstrap as tb

from chatter.storage import ChatStore


@pytest.fixture
def store(tmp_path):
    s = ChatStore(tmp_path / "chat.db")
    s.init_schema()
    return s


@pytest.fixture
def tk_root():
    root = tb.Window(themename="darkly")
    root.withdraw()
    yield root
    root.destroy()
