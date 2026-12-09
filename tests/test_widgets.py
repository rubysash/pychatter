import tkinter as tk

import pytest

from chatter.theme import Palette
from chatter.widgets import NO_RECIPIENT, ColorPicker, MessageInput


def _focus(root, widget):
    root.deiconify()
    widget.focus_force()
    root.update()


def _input(root, sent):
    mi = MessageInput(root, sent.append)
    mi.pack()
    return mi


@pytest.mark.focus
def test_enter_sends_and_shift_enter_newlines(tk_root):
    sent = []
    mi = _input(tk_root, sent)
    _focus(tk_root, mi._text)
    mi._text.insert("end", "a")
    mi._text.event_generate("<Shift-Return>")
    mi._text.insert("end", "b")
    mi._text.event_generate("<Return>")
    tk_root.update()
    assert sent == ["a\nb"]
    assert mi.text == ""


@pytest.mark.focus
def test_enter_does_not_reach_window_binding(tk_root):
    record = []
    tk_root.bind("<Return>", lambda e: record.append(1))
    mi = _input(tk_root, [])
    _focus(tk_root, mi._text)
    mi._text.insert("end", "x")
    mi._text.event_generate("<Return>")
    tk_root.update()
    assert record == []


def test_blank_message_not_sent(tk_root):
    sent = []
    mi = _input(tk_root, sent)
    mi._text.insert("end", "  \n")
    mi.submit()
    assert sent == []


@pytest.mark.focus
def test_up_down_navigate_history(tk_root):
    sent = []
    mi = _input(tk_root, sent)
    for word in ("one", "two"):
        mi._text.insert("end", word)
        mi.submit()
    _focus(tk_root, mi._text)
    mi._text.event_generate("<Up>")
    tk_root.update()
    assert mi.text == "two"
    mi._text.event_generate("<Up>")
    tk_root.update()
    assert mi.text == "one"
    mi._text.event_generate("<Down>")
    mi._text.event_generate("<Down>")
    tk_root.update()
    assert mi.text == ""


def test_color_picker_shows_name_in_color(tk_root):
    var = tk.StringVar(tk_root, value="#79C0FF")
    p = ColorPicker(tk_root, var)
    assert p.cget("text") == "■ Sky"
    assert p.cget("fg") == "#79C0FF"
    var.set("#FF7B72")
    assert p.cget("text") == "■ Coral"


def test_refused_send_keeps_text_and_history(tk_root):
    mi = MessageInput(tk_root, lambda text: False)
    mi.pack()
    mi._text.insert("end", "keep me")
    mi.submit()
    assert mi.text == "keep me"
    assert len(mi._history) == 0


def test_color_picker_on_light_palette_darkens_text(tk_root):
    var = tk.StringVar(tk_root, value="#FFF27A")  # Lemon: unreadable on white as is
    p = ColorPicker(tk_root, var)
    p.set_palette(Palette(bg="#FFFFFF", fg="#000000"))
    assert p.cget("text") == "■ Lemon"
    assert p.cget("fg") != "#FFF27A"


def test_recipient_label(tk_root):
    mi = MessageInput(tk_root, lambda text: True)
    assert mi.recipient_label.cget("text") == NO_RECIPIENT
    mi.set_recipient("77something", "#79C0FF")
    assert mi.recipient_label.cget("text") == "To: 77something"
    assert str(mi.recipient_label.cget("foreground")) == "#79C0FF"
    mi.set_recipient(None)
    assert mi.recipient_label.cget("text") == NO_RECIPIENT


def test_attach_button_calls_back(tk_root):
    called = []
    mi = MessageInput(tk_root, lambda text: True, on_attach=lambda: called.append(1))
    mi.attach_button.invoke()
    assert called == [1]


def test_attach_disabled_with_tip(tk_root):
    mi = MessageInput(tk_root, lambda text: True, on_attach=lambda: None)
    mi.set_attach_state(False, "Set a password for this connection to send files.")
    assert str(mi.attach_button.cget("state")) == "disabled"
    assert mi._attach_tip_text == "Set a password for this connection to send files."
    mi.set_attach_state(True)
    assert str(mi.attach_button.cget("state")) == "normal"


def _paste(mi):
    """What Tk does for <<Paste>> on the box: our binding first, then (unless it said "break")
    the Text class binding. Run by hand because the off-screen test window gets no generated
    events."""
    assert mi._text.bind("<<Paste>>")  # the hook is installed on the box
    if mi._on_paste_event(None) != "break":
        mi._text.tk.call("tk_textPaste", mi._text)  # the class binding's command


def test_paste_hook_breaks_when_handled(tk_root):
    mi = MessageInput(tk_root, lambda text: True, on_paste=lambda: True)
    tk_root.clipboard_clear()
    tk_root.clipboard_append("hi")
    assert mi._on_paste_event(None) == "break"
    _paste(mi)
    assert mi.text == ""


def test_paste_falls_through(tk_root):
    mi = MessageInput(tk_root, lambda text: True, on_paste=lambda: False)
    tk_root.clipboard_clear()
    tk_root.clipboard_append("hi")
    assert mi._on_paste_event(None) is None
    _paste(mi)
    assert mi.text == "hi"
