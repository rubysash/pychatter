import tkinter as tk

import pytest

from chatter.auto_delete_dialog import AUTO_DELETE_ERROR, AutoDeleteDialog, ContactAutoDeleteDialog

CONTACTS = [("10.0.0.1:5000", "Ann", 7), ("10.0.0.2:5000", "10.0.0.2:5000", 0)]


@pytest.fixture
def saved():
    return []


@pytest.fixture
def contact_dialog(tk_root, saved):
    d = ContactAutoDeleteDialog(tk_root, "Ann", 7, saved.append)
    d.withdraw()  # never shown on screen
    yield d
    if d.winfo_exists():
        d.destroy()


@pytest.fixture
def all_dialog(tk_root, saved):
    d = AutoDeleteDialog(tk_root, CONTACTS, 30, lambda days, unknown: saved.append((days, unknown)))
    d.withdraw()
    yield d
    if d.winfo_exists():
        d.destroy()


def labels(dialog):
    found = []

    def walk(widget):
        for child in widget.winfo_children():
            if child.winfo_class() == "TLabel":
                found.append(str(child.cget("text")))
            walk(child)

    walk(dialog)
    return found


def test_error_text():
    assert AUTO_DELETE_ERROR == "Days must be a whole number from 0 (never) to 3650."


def test_contact_dialog_fields(contact_dialog):
    assert isinstance(contact_dialog, tk.Toplevel)
    assert contact_dialog.title() == "Auto-delete"
    spin = contact_dialog.days_spinbox
    assert (float(spin.cget("from")), float(spin.cget("to"))) == (0, 3650)
    assert spin.get() == "7"
    assert "0 = never" in labels(contact_dialog)
    assert any("Ann" in text for text in labels(contact_dialog))
    assert str(contact_dialog.save_button.cget("text")) == "Save"
    assert contact_dialog.error_label.cget("text") == ""


@pytest.mark.parametrize("text", ["-1", "3651", "x", "", "2.5"])
def test_contact_dialog_refuses_bad_days(contact_dialog, saved, text):
    contact_dialog.days_spinbox.set(text)
    assert contact_dialog.save() is False
    assert contact_dialog.error_label.cget("text") == AUTO_DELETE_ERROR
    assert saved == []
    assert contact_dialog.winfo_exists()


@pytest.mark.parametrize(("text", "days"), [("0", 0), (" 30 ", 30), ("3650", 3650)])
def test_contact_dialog_saves_and_closes(contact_dialog, saved, text, days):
    contact_dialog.days_spinbox.set(text)
    assert contact_dialog.save() is True
    assert saved == [days]
    assert not contact_dialog.winfo_exists()


def test_contact_dialog_keys(contact_dialog, saved):
    for seq in ("<Return>", "<KP_Enter>", "<Escape>"):
        assert contact_dialog.bind(seq)
    contact_dialog.days_spinbox.set("3")
    contact_dialog._on_return()
    assert saved == [3] and not contact_dialog.winfo_exists()


def test_contact_dialog_escape_closes(tk_root, saved):
    d = ContactAutoDeleteDialog(tk_root, "Ann", 7, saved.append)
    d.withdraw()
    d._on_escape()
    assert not d.winfo_exists() and saved == []


def test_all_dialog_rows(all_dialog):
    assert all_dialog.title() == "Auto-delete"
    assert list(all_dialog.spinboxes) == ["10.0.0.1:5000", "10.0.0.2:5000"]
    assert [s.get() for s in all_dialog.spinboxes.values()] == ["7", "0"]
    assert all_dialog.unknown_spinbox.get() == "30"
    for spin in (*all_dialog.spinboxes.values(), all_dialog.unknown_spinbox, all_dialog.set_all_spinbox):
        assert (float(spin.cget("from")), float(spin.cget("to"))) == (0, 3650)
    texts = labels(all_dialog)
    assert {"Ann", "10.0.0.2:5000", "Unknown senders", "0 = never"} <= set(texts)
    assert any(text.startswith("Set all to") for text in texts)


def test_set_all_fills_every_row(all_dialog, saved):
    all_dialog.set_all_spinbox.set("14")
    all_dialog.set_all_button.invoke()
    assert [s.get() for s in all_dialog.spinboxes.values()] == ["14", "14"]
    assert all_dialog.unknown_spinbox.get() == "14"
    assert saved == []  # nothing saved until Save
    assert all_dialog.save() is True
    assert saved == [({"10.0.0.1:5000": 14, "10.0.0.2:5000": 14}, 14)]
    assert not all_dialog.winfo_exists()


def test_set_all_refuses_bad_days(all_dialog):
    all_dialog.set_all_spinbox.set("x")
    all_dialog.set_all_button.invoke()
    assert all_dialog.error_label.cget("text") == AUTO_DELETE_ERROR
    assert [s.get() for s in all_dialog.spinboxes.values()] == ["7", "0"]


def test_all_dialog_saves_each_value(all_dialog, saved):
    all_dialog.spinboxes["10.0.0.2:5000"].set("90")
    all_dialog.unknown_spinbox.set("0")
    assert all_dialog.save() is True
    assert saved == [({"10.0.0.1:5000": 7, "10.0.0.2:5000": 90}, 0)]


@pytest.mark.parametrize("text", ["-1", "3651", "x"])
@pytest.mark.parametrize("row", ["contact", "unknown"])
def test_all_dialog_refuses_bad_days(all_dialog, saved, text, row):
    spin = all_dialog.spinboxes["10.0.0.1:5000"] if row == "contact" else all_dialog.unknown_spinbox
    spin.set(text)
    assert all_dialog.save() is False
    assert all_dialog.error_label.cget("text") == AUTO_DELETE_ERROR
    assert saved == [] and all_dialog.winfo_exists()


def test_all_dialog_with_no_contacts(tk_root, saved):
    d = AutoDeleteDialog(tk_root, [], 0, lambda days, unknown: saved.append((days, unknown)))
    d.withdraw()
    d.set_all_spinbox.set("5")
    d.set_all_button.invoke()
    d._on_return()
    assert saved == [({}, 5)] and not d.winfo_exists()
