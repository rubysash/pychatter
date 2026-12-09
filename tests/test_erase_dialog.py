import tkinter as tk

import pytest
from conftest import TEST_PW

from chatter import crypto
from chatter.erase_dialog import CHANGE_LABEL, ERASED_ITEMS, KEPT_TEXT, SSD_NOTE, V1_ITEM, EraseDialog

NEW_PW = "Brand-New-Pass-456"


@pytest.fixture
def calls():
    return []


@pytest.fixture
def make(tk_root, calls):
    made = []

    def make(v1_present=False, answer=None):
        def on_erase(*args):
            calls.append(args)
            return answer

        d = EraseDialog(tk_root, on_erase, v1_present)
        d.withdraw()  # never shown on screen
        made.append(d)
        return d

    yield make
    for d in made:
        if d.winfo_exists():
            d.destroy()


def texts(dialog, cls="TLabel"):
    found = []

    def walk(widget):
        for child in widget.winfo_children():
            if child.winfo_class() == cls:
                found.append(str(child.cget("text")))
            walk(child)

    walk(dialog)
    return found


def test_texts():
    assert CHANGE_LABEL == "Also change my lock password"
    assert "SSD" in SSD_NOTE and "destroyed key" in SSD_NOTE
    assert "lock password" in KEPT_TEXT


def test_says_what_goes_and_what_stays(make):
    d = make()
    assert isinstance(d, tk.Toplevel)
    assert d.title() == "Erase everything"
    labels = texts(d)
    assert set(ERASED_ITEMS) <= set(labels)
    assert KEPT_TEXT in labels and SSD_NOTE in labels
    assert V1_ITEM not in labels
    assert texts(d, "TCheckbutton") == [CHANGE_LABEL]
    assert str(d.erase_button.cget("text")) == "Erase"
    assert "danger" in str(d.erase_button.cget("style"))
    assert d.error_label.cget("text") == ""
    assert d.password_entry.cget("show") == "•"


def test_v1_line_only_when_a_backup_is_there(make):
    assert V1_ITEM in texts(make(v1_present=True))


def test_checkbox_shows_the_new_password_fields(make):
    d = make()
    fields = (d.new_entry, d.confirm_entry)
    assert [f.winfo_manager() for f in fields] == ["", ""]
    d.change_check.invoke()
    assert [f.winfo_manager() for f in fields] == ["grid", "grid"]
    d.change_check.invoke()
    assert [f.winfo_manager() for f in fields] == ["", ""]


def test_erase_passes_the_password_and_closes(make, calls):
    d = make()
    d.password_entry.insert(0, TEST_PW)
    assert d.erase() is True
    assert calls == [(TEST_PW, "", "")]
    assert not d.winfo_exists()


def test_new_password_passed_only_while_ticked(make, calls):
    d = make(answer="nope")
    d.password_entry.insert(0, TEST_PW)
    d.change_check.invoke()
    d.new_entry.insert(0, NEW_PW)
    d.confirm_entry.insert(0, NEW_PW)
    d.erase()
    d.change_check.invoke()  # unticked: the typed new password is not used
    d.erase()
    assert calls == [(TEST_PW, NEW_PW, NEW_PW), (TEST_PW, "", "")]


def test_error_shown_and_the_dialog_stays(make, calls):
    d = make(answer="Incorrect password.")
    d.password_entry.insert(0, "wrong")
    assert d.erase() is False
    assert d.error_label.cget("text") == "Incorrect password."
    assert d.winfo_exists() and calls == [("wrong", "", "")]


def test_ticked_with_no_new_password_is_refused(make, calls):
    d = make()
    d.password_entry.insert(0, TEST_PW)
    d.change_check.invoke()
    assert d.erase() is False
    assert d.error_label.cget("text") == crypto.validate_password("", "")
    assert calls == [] and d.winfo_exists()


def test_keys(make, calls):
    d = make()
    for seq in ("<Return>", "<KP_Enter>", "<Escape>"):
        assert d.bind(seq)
    d._on_escape()
    assert not d.winfo_exists() and calls == []
    d = make()
    d.password_entry.insert(0, TEST_PW)
    d._on_return()
    assert calls == [(TEST_PW, "", "")] and not d.winfo_exists()
