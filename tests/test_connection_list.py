from chatter.connection_list import ConnectionList
from chatter.storage import Connection

CORAL = "#FF7B72"
SKY = "#79C0FF"
CONNS = [Connection("10.0.0.1", 5000, CORAL), Connection("10.0.0.2", 5000, SKY)]


def _make(root, selected, colored):
    root.deiconify()
    cl = ConnectionList(root, selected.append, lambda key, color: colored.append((key, color)))
    cl.pack(fill="both", expand=True)
    cl.set_connections(CONNS)
    root.update()
    return cl


def _row_point(cl, index):
    x, y, _w, h = cl.listbox.bbox(index)
    return x + 2, y + h // 2


def test_set_connections_colors_items_and_keeps_selection(tk_root):
    cl = _make(tk_root, [], [])
    cl.select("10.0.0.2:5000")
    cl.set_connections(list(reversed(CONNS)))
    assert cl.selected() == "10.0.0.2:5000"
    assert cl.listbox.itemcget(0, "fg") == SKY
    cl.set_connections(CONNS[:1])
    assert cl.selected() is None


def test_click_selected_row_again_clears_selection(tk_root):
    selected = []
    cl = _make(tk_root, selected, [])
    cl.select("10.0.0.1:5000")
    x, y = _row_point(cl, 0)
    cl.listbox.event_generate("<Button-1>", x=x, y=y)
    tk_root.update()
    assert cl.selected() is None
    assert selected[-1] is None


def test_right_click_selects_row_and_menu_sets_color(tk_root):
    selected, colored = [], []
    cl = _make(tk_root, selected, colored)
    cl._menu.tk_popup = lambda x, y: None  # a real popup would block the test
    x, y = _row_point(cl, 1)
    cl.listbox.event_generate("<Button-3>", x=x, y=y)
    tk_root.update()
    assert cl.selected() == "10.0.0.2:5000"
    assert selected[-1] == "10.0.0.2:5000"
    cl._menu.invoke(0)
    assert colored == [("10.0.0.2:5000", CORAL)]
