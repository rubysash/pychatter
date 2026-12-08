from chatter.config import UI_COLORS
from chatter.encryption_badge import EncryptionBadge
from chatter.theme import Palette

PAL = Palette(bg="#222222", fg="#EEEEEE")


def _badge(root):
    b = EncryptionBadge(root)
    b.set_palette(PAL)
    return b


def _fg(b):
    return str(b.label.cget("foreground")).lower()


def test_texts_and_green_when_all_encrypted(tk_root):
    b = _badge(tk_root)
    b.set_state(True)
    assert b.label.cget("text") == "All chats encrypted"
    assert _fg(b) == UI_COLORS["server_running"].lower()
    b.set_state(False)
    assert b.label.cget("text") == "Some chats NOT encrypted"


def test_flash_only_dims_when_not_all_encrypted(tk_root):
    b = _badge(tk_root)
    b.set_state(False)
    b.set_flash(True)
    assert _fg(b) == UI_COLORS["server_stopped"].lower()
    b.set_flash(False)
    assert _fg(b) == PAL.muted.lower()
    b.set_state(True)
    b.set_flash(False)
    assert _fg(b) == UI_COLORS["server_running"].lower()


def test_canvas_is_16_square_and_drawn(tk_root):
    b = _badge(tk_root)
    assert int(b.canvas.cget("width")) == 16 and int(b.canvas.cget("height")) == 16
    b.set_state(True)
    assert b.canvas.find_all()
    b.set_state(False)
    assert b.canvas.find_all()
