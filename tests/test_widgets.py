import tkinter as tk

import pytest

from chatter.storage import Connection
from chatter.widgets import ColorPicker, ConnectionDropdown, MessageInput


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


def test_dropdown_selected_and_color(tk_root):
    d = ConnectionDropdown(tk_root)
    d.set_connections([Connection("1.2.3.4", 6443, "#79C0FF")])
    assert d.selected() is None
    d.variable.set("1.2.3.4:6443")
    assert d.selected() == ("1.2.3.4", 6443)
    assert d.cget("fg") == "#79C0FF"


def test_dropdown_resets_when_selection_deleted(tk_root):
    d = ConnectionDropdown(tk_root)
    d.set_connections([Connection("1.2.3.4", 6443, "#79C0FF")])
    d.variable.set("1.2.3.4:6443")
    d.set_connections([Connection("1.2.3.4", 6443, "#FF7B72")])
    assert d.variable.get() == "1.2.3.4:6443"
    assert d.cget("fg") == "#FF7B72"
    d.set_connections([])
    assert d.variable.get() == "Select Connection"
    assert d.selected() is None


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
