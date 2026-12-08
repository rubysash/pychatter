from chatter.colors import readable_on
from chatter.config import UI_COLORS
from chatter.encryption_badge import EncryptionBadge
from chatter.theme import Palette, frame_bg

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
    assert _fg(b) == readable_on(UI_COLORS["server_running"], frame_bg()).lower()
    b.set_state(False)
    assert b.label.cget("text") == "Some chats NOT encrypted"


def test_flash_only_dims_when_not_all_encrypted(tk_root):
    b = _badge(tk_root)
    b.set_state(False)
    b.set_flash(True)
    assert _fg(b) == readable_on(UI_COLORS["server_stopped"], frame_bg()).lower()
    b.set_flash(False)
    assert _fg(b) == readable_on("#ADB5BD", frame_bg()).lower()
    b.set_state(True)
    b.set_flash(False)
    assert _fg(b) == readable_on(UI_COLORS["server_running"], frame_bg()).lower()


def test_canvas_is_16_square_and_drawn(tk_root):
    b = _badge(tk_root)
    assert int(b.canvas.cget("width")) == 16 and int(b.canvas.cget("height")) == 16
    b.set_state(True)
    assert b.canvas.find_all()
    b.set_state(False)
    assert b.canvas.find_all()


def test_colors_readable_and_canvas_matches_frame_on_every_theme(tk_root):
    import ttkbootstrap as tb

    from chatter.colors import contrast_ratio
    from chatter.theme import THEMES, apply_theme, current_palette, frame_bg
    b = EncryptionBadge(tk_root)
    try:
        for name in THEMES:
            apply_theme(name)
            b.set_palette(current_palette())
            bg = frame_bg()
            assert bg.lower() == tb.Style().colors.bg.lower() or len(tb.Style().colors.bg) == 4
            assert str(b.canvas.cget("bg")).lower() == bg.lower(), name
            for all_enc, flash in ((True, False), (False, True), (False, False)):
                b.set_state(all_enc)
                b.set_flash(flash)
                assert contrast_ratio(_fg(b), bg) >= 4.5, (name, all_enc, flash)
    finally:
        apply_theme("darkly")
