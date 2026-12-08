import pytest

from chatter.connection_form import ConnectionForm

CORAL = "#FF7B72"
SKY = "#79C0FF"


def make_form(root, added, deleted):
    form = ConnectionForm(root, CORAL, lambda *a: added.append(a), lambda: deleted.append(True))
    form.pack()
    return form


@pytest.mark.focus
def test_enter_in_ip_field_adds_and_stops_there(tk_root):
    added, window_enter = [], []
    tk_root.bind("<Return>", lambda e: window_enter.append(1))
    form = make_form(tk_root, added, [])
    form.ip_entry.insert(0, "10.0.0.1")
    form.port_entry.insert(0, "7000")
    tk_root.deiconify()
    form.ip_entry.focus_force()
    tk_root.update()
    form.ip_entry.event_generate("<Return>")
    tk_root.update()
    assert added == [("10.0.0.1", "7000", CORAL)]
    assert window_enter == []


def test_add_and_delete_buttons_call_back(tk_root):
    added, deleted = [], []
    form = make_form(tk_root, added, deleted)
    form.port_entry.insert(0, "7001")
    form.add_button.invoke()
    delete = next(w for w in form.winfo_children()
                  if w.winfo_class() == "TButton" and str(w.cget("text")) == "Delete Connection")
    delete.invoke()
    assert added == [("", "7001", CORAL)]
    assert deleted == [True]


def test_clear_empties_fields_and_suggests_color(tk_root):
    form = make_form(tk_root, [], [])
    form.ip_entry.insert(0, "10.0.0.1")
    form.port_entry.insert(0, "7000")
    form.clear(SKY)
    assert (form.ip_entry.get(), form.port_entry.get(), form.color.get()) == ("", "", SKY)
