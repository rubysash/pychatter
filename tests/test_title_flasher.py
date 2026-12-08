import pytest

from chatter.title_flasher import ALERT, TitleFlasher

TITLE = "Chat"


@pytest.fixture
def flasher(tk_root):
    f = TitleFlasher(tk_root, TITLE)
    f.has_focus = lambda: False  # instance override: the test controls focus
    yield f
    f.stop()
    tk_root.title("tk")


def test_start_flashes_until_stopped(flasher, tk_root):
    flasher.start()
    assert tk_root.title() == ALERT
    assert flasher.flashing
    flasher.stop()
    assert tk_root.title() == TITLE
    assert not flasher.flashing


def test_start_twice_does_not_stack(flasher):
    flasher.start()
    job = flasher._job
    flasher.start()
    assert flasher._job == job


def test_alternates_title(flasher, tk_root):
    flasher.start()
    flasher._tick(False)
    assert tk_root.title() == TITLE
    flasher._tick(True)
    assert tk_root.title() == ALERT


def test_no_flash_when_focused(flasher, tk_root):
    tk_root.title(TITLE)
    flasher.has_focus = lambda: True
    flasher.start()
    assert not flasher.flashing
    assert tk_root.title() == TITLE


def test_stops_when_focus_returns(flasher, tk_root):
    flasher.start()
    flasher.has_focus = lambda: True
    flasher._tick(False)
    assert not flasher.flashing
    assert tk_root.title() == TITLE
