import pytest

from chatter.connection_form import ConnectionForm

CORAL = "#FF7B72"
SKY = "#79C0FF"


def make_form(root, added):
    form = ConnectionForm(root, CORAL, lambda *a: added.append(a))
    form.pack()
    return form


@pytest.mark.focus
def test_enter_in_ip_field_adds_and_stops_there(tk_root):
    added, window_enter = [], []
    tk_root.bind("<Return>", lambda e: window_enter.append(1))
    form = make_form(tk_root, added)
    form.ip_entry.insert(0, "10.0.0.1")
    form.port_entry.insert(0, "7000")
    form.nickname_entry.insert(0, "77something")
    tk_root.deiconify()
    form.nickname_entry.focus_force()
    tk_root.update()
    form.nickname_entry.event_generate("<Return>")
    tk_root.update()
    assert added == [("10.0.0.1", "7000", "77something", CORAL)]
    assert window_enter == []


def test_add_button_calls_back(tk_root):
    added = []
    form = make_form(tk_root, added)
    form.port_entry.insert(0, "7001")
    form.nickname_entry.insert(0, "Bob")
    form.add_button.invoke()
    assert added == [("", "7001", "Bob", CORAL)]


def test_everything_on_one_row(tk_root):
    form = make_form(tk_root, [])
    rows = {int(w.grid_info()["row"]) for w in form.winfo_children()}
    assert rows == {0}


def test_clear_empties_fields_and_suggests_color(tk_root):
    form = make_form(tk_root, [])
    form.ip_entry.insert(0, "10.0.0.1")
    form.port_entry.insert(0, "7000")
    form.nickname_entry.insert(0, "Bob")
    form.clear(SKY)
    assert (form.ip_entry.get(), form.port_entry.get(), form.nickname_entry.get(),
            form.color.get()) == ("", "", "", SKY)
