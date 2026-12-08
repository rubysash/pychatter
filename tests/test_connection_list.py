from chatter.config import UI_COLORS
from chatter.connection_list import ALL_LOGS, ConnectionList
from chatter.storage import Connection
from chatter.theme import Palette

CORAL = "#FF7B72"
SKY = "#79C0FF"
CONNS = [Connection("10.0.0.1", 5000, CORAL, "77something"), Connection("10.0.0.2", 5000, SKY),
         Connection("10.0.0.3", 5000, CORAL, "1977Mustang"), Connection("10.0.0.4", 5000, SKY, "Bob")]


def _make(root, selected=None, colored=None, renamed=None, deleted=None, set_password=None):
    root.deiconify()
    cl = ConnectionList(root, (selected if selected is not None else []).append,
                        lambda key, color: (colored if colored is not None else []).append((key, color)),
                        on_rename=(renamed if renamed is not None else []).append,
                        on_delete=(deleted if deleted is not None else []).append,
                        on_set_password=(set_password if set_password is not None else []).append)
    cl.pack(fill="both", expand=True)
    cl.set_connections(CONNS)
    root.update()
    return cl


def _row_point(cl, index):
    x, y, _w, h = cl.listbox.bbox(index)
    return x + 2, y + h // 2


def _right_click(cl, root, index):
    cl.menu.tk_popup = lambda x, y: None  # a real popup would block the test
    x, y = _row_point(cl, index)
    cl.listbox.event_generate("<Button-3>", x=x, y=y)
    root.update()


def test_shows_nickname_else_ip_port(tk_root):
    cl = _make(tk_root)
    assert cl.listbox.get(0, "end") == (ALL_LOGS, "77something", "10.0.0.2:5000", "1977Mustang", "Bob")


def test_set_connections_colors_items_and_keeps_selection(tk_root):
    cl = _make(tk_root)
    cl.select("10.0.0.2:5000")
    cl.set_connections(list(reversed(CONNS)))
    assert cl.selected() == "10.0.0.2:5000"
    assert cl.listbox.curselection() == (3,)
    assert cl.listbox.itemcget(1, "fg") == SKY
    cl.set_connections(CONNS[:1])
    assert cl.selected() is None


def test_click_selected_row_again_clears_selection(tk_root):
    selected = []
    cl = _make(tk_root, selected)
    cl.select("10.0.0.1:5000")
    x, y = _row_point(cl, 1)
    cl.listbox.event_generate("<Button-1>", x=x, y=y)
    tk_root.update()
    assert cl.selected() is None
    assert selected[-1] is None


def test_search_filters_after_pause_case_insensitive(tk_root, monkeypatch):
    cl = _make(tk_root)
    scheduled = []
    monkeypatch.setattr(cl, "after", lambda ms, fn: scheduled.append((ms, fn)) or "job")
    monkeypatch.setattr(cl, "after_cancel", lambda job: None)
    cl.search.set("77")
    assert len(cl.visible_names()) == 4  # nothing hidden until the pause
    ms, fn = scheduled[-1]
    assert ms == 1000
    fn()
    assert cl.visible_names() == ["77something", "1977Mustang"]
    cl.search.set("BOB")
    scheduled[-1][1]()
    assert cl.visible_names() == ["Bob"]


def test_search_keeps_hidden_selection_and_clear_shows_all(tk_root):
    cl = _make(tk_root)
    cl.select("10.0.0.4:5000")
    cl.search.set("77")
    cl.apply_filter()
    assert cl.selected() == "10.0.0.4:5000"  # still the log filter and recipient
    assert cl.listbox.curselection() == ()
    cl.clear_search()  # what Escape in the search box does
    assert len(cl.visible_names()) == 4
    assert cl.listbox.curselection() == (4,)


def test_clicking_filtered_row_selects_right_connection(tk_root):
    selected = []
    cl = _make(tk_root, selected)
    cl.search.set("mustang")
    cl.apply_filter()
    cl.listbox.selection_set(1)
    cl.listbox.event_generate("<<ListboxSelect>>")
    assert selected[-1] == "10.0.0.3:5000"


def test_right_click_menu_rename_color_delete(tk_root):
    selected, colored, renamed, deleted = [], [], [], []
    cl = _make(tk_root, selected, colored, renamed, deleted)
    _right_click(cl, tk_root, 2)
    assert cl.selected() == "10.0.0.2:5000"
    assert selected[-1] == "10.0.0.2:5000"
    labels = [cl.menu.entrycget(i, "label") for i in (0, 1, 2, 4)]
    assert labels == ["Rename…", "Set Password…", "Color", "Delete Connection…"]
    cl.menu.invoke(0)
    colors = tk_root.nametowidget(cl.menu.entrycget(2, "menu"))
    colors.invoke(0)
    cl.menu.invoke(4)
    assert renamed == ["10.0.0.2:5000"]
    assert colored == [("10.0.0.2:5000", CORAL)]
    assert deleted == ["10.0.0.2:5000"]


def test_light_palette_darkens_colors_and_font_size(tk_root):
    cl = _make(tk_root)
    cl.set_palette(Palette(bg="#FFFFFF", fg="#000000"))
    assert cl.listbox.cget("bg").upper() == "#FFFFFF"
    assert cl.listbox.itemcget(2, "fg") != SKY  # too light on white
    cl.set_font_size(16)
    assert cl.font.cget("size") == 16


def test_all_logs_row_first_and_never_filtered(tk_root):
    cl = _make(tk_root)
    assert cl.listbox.get(0) == ALL_LOGS
    cl.search.set("zzz-no-match")
    cl.apply_filter()
    assert cl.listbox.get(0, "end") == (ALL_LOGS,)
    assert cl.visible_names() == []
    cl.select(None)
    assert cl.listbox.curselection() == (0,)


def test_clicking_all_logs_selects_none(tk_root):
    selected = []
    cl = _make(tk_root, selected)
    cl.select("10.0.0.1:5000")
    x, y = _row_point(cl, 0)
    cl.listbox.event_generate("<Button-1>", x=x, y=y)
    tk_root.update()
    assert cl.selected() is None
    assert selected[-1] is None
    assert cl.listbox.curselection() == (0,)


def test_right_click_all_logs_does_nothing(tk_root):
    selected = []
    cl = _make(tk_root, selected)
    _right_click(cl, tk_root, 0)
    assert selected == []


def test_menu_has_set_password(tk_root):
    set_password = []
    cl = _make(tk_root, set_password=set_password)
    _right_click(cl, tk_root, 3)
    cl.menu.invoke(1)
    assert set_password == ["10.0.0.3:5000"]


def test_flash_turns_unencrypted_rows_red(tk_root):
    conns = [Connection("10.0.0.1", 5000, CORAL, "A", password="Good-Password-123"),
             Connection("10.0.0.2", 5000, SKY, "B", password="")]
    cl = _make(tk_root)
    cl.set_connections(conns)
    cl.select("10.0.0.2:5000")
    red = cl.palette.ink(UI_COLORS["server_stopped"])
    cl.set_flash(True)
    assert cl.listbox.itemcget(1, "fg") == CORAL
    assert cl.listbox.itemcget(2, "fg") == red
    assert cl.selected() == "10.0.0.2:5000"
    cl.set_flash(False)
    assert cl.listbox.itemcget(2, "fg") == cl.palette.ink(SKY)
    cl.set_flash(True)
    cl.set_connections(conns)  # a redraw keeps the flash colors
    assert cl.listbox.itemcget(2, "fg") == red
