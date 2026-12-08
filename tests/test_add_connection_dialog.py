import pytest

from chatter.add_connection_dialog import AddConnectionDialog

CORAL = "#FF7B72"


def make(root, results):
    calls = []

    def on_add(*args):
        calls.append(args)
        return results.pop(0) if results else True

    return AddConnectionDialog(root, CORAL, on_add), calls


def fill(dialog):
    dialog.address_entry.insert(0, "10.0.0.5")
    dialog.port_entry.insert(0, "7000")
    dialog.nickname_entry.insert(0, "Bob")


def test_add_calls_back_and_closes_on_success(tk_root):
    dialog, calls = make(tk_root, [True])
    fill(dialog)
    dialog.add_button.invoke()
    assert calls == [("10.0.0.5", "7000", "Bob", CORAL)]
    assert not dialog.winfo_exists()


def test_failed_add_keeps_dialog_and_fields(tk_root):
    dialog, calls = make(tk_root, [False])
    fill(dialog)
    dialog.add_button.invoke()
    assert len(calls) == 1
    assert dialog.winfo_exists()
    assert (dialog.address_entry.get(), dialog.port_entry.get(), dialog.nickname_entry.get(),
            dialog.color.get()) == ("10.0.0.5", "7000", "Bob", CORAL)
    dialog.destroy()


def test_enter_binding_adds_and_breaks(tk_root):
    dialog, calls = make(tk_root, [False])
    fill(dialog)
    for entry in (dialog.address_entry, dialog.port_entry, dialog.nickname_entry):
        assert entry.bind("<Return>")
    assert dialog._on_enter() == "break"
    assert len(calls) == 1
    dialog.destroy()


@pytest.mark.focus
def test_enter_in_field_adds(tk_root):
    dialog, calls = make(tk_root, [False])
    fill(dialog)
    tk_root.deiconify()
    dialog.lift()
    dialog.update()
    dialog.port_entry.focus_force()
    dialog.update()
    dialog.port_entry.event_generate("<Return>")
    dialog.update()
    assert len(calls) == 1
    dialog.destroy()


def test_rows_and_labels(tk_root):
    dialog, _calls = make(tk_root, [])
    body = dialog.winfo_children()[0]
    labels = sorted((w for w in body.winfo_children() if w.winfo_class() == "TLabel"),
                    key=lambda w: int(w.grid_info()["row"]))
    assert [w.cget("text") for w in labels] == ["Address:", "Port:", "Nickname:", "Color:"]
    assert dialog.add_button.cget("text") == "Add"
    assert dialog.color.get() == CORAL
    assert dialog.title() == "Add Connection"
    dialog.destroy()


def test_escape_closes(tk_root):
    dialog, _calls = make(tk_root, [])
    assert dialog.bind("<Escape>")
    dialog._on_escape()
    assert not dialog.winfo_exists()
