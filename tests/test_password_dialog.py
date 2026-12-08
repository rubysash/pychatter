from tkinter import messagebox

import pytest

from chatter import crypto
from chatter.password_dialog import PasswordDialog

GOOD = "Good-Password-123"


@pytest.fixture
def made(tk_root):
    saved, asked = [], []
    holder = {"answer": True}

    def confirm(name):
        asked.append(name)
        return holder["answer"]

    d = PasswordDialog(tk_root, "Bob", saved.append, confirm_remove=confirm)
    d.withdraw()  # never shown on screen
    yield d, saved, asked, holder
    if d.winfo_exists():
        d.destroy()


def fill(d, password="", confirm=None):
    for entry, text in ((d.password_entry, password),
                        (d.confirm_entry, password if confirm is None else confirm)):
        entry.delete(0, "end")
        entry.insert(0, text)


def test_weak_password_shows_error_and_keeps_open(made):
    d, saved, _, _ = made
    fill(d, "short")
    assert d.save() is False
    assert d.error_label.cget("text") == crypto.PW_TOO_SHORT
    assert d.winfo_exists() and saved == []


def test_non_ascii_rejected(made):
    d, saved, _, _ = made
    fill(d, "Pässword-1234")
    assert d.save() is False
    assert d.error_label.cget("text") == crypto.PW_NOT_ASCII
    assert saved == []


def test_mismatch_rejected(made):
    d, saved, _, _ = made
    fill(d, GOOD, GOOD + "x")
    assert d.save() is False
    assert d.error_label.cget("text") == crypto.PW_MISMATCH


def test_good_password_saves_and_closes(made):
    d, saved, _, _ = made
    fill(d, GOOD)
    assert d.save() is True
    assert saved == [GOOD]
    assert not d.winfo_exists()


def test_empty_asks_to_remove(made):
    d, saved, asked, holder = made
    holder["answer"] = False
    assert d.save() is False
    assert saved == [] and asked == ["Bob"] and d.winfo_exists()
    holder["answer"] = True
    assert d.save() is True
    assert saved == [""]
    assert not d.winfo_exists()


def test_masked_fields_and_escape(made):
    d, *_ = made
    assert d.password_entry.cget("show") == "•" and d.confirm_entry.cget("show") == "•"
    d._on_escape()
    assert not d.winfo_exists()


def test_declining_removal_clears_an_earlier_error(made):
    d, saved, _, holder = made
    fill(d, "short")
    assert d.save() is False
    assert d.error_label.cget("text") == crypto.PW_TOO_SHORT
    fill(d, "")
    holder["answer"] = False
    assert d.save() is False
    assert d.error_label.cget("text") == ""
    assert saved == []


def test_default_remove_confirmation_is_parented_to_the_dialog(tk_root, monkeypatch):
    parents = []

    def ask(*args, **kwargs):
        parents.append(kwargs.get("parent"))
        return False

    monkeypatch.setattr(messagebox, "askyesno", ask)
    d = PasswordDialog(tk_root, "Bob", lambda _: None)
    d.withdraw()
    try:
        assert d.save() is False
        assert parents == [d]
    finally:
        d.destroy()
