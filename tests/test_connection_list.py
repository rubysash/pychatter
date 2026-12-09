from tkinter import ttk

from chatter.colors import contrast_ratio
from chatter.config import UI_COLORS
from chatter.connection_list import ALL_LOGS, ICON_GAP, TREE_STYLE, ConnectionList
from chatter.storage import Connection
from chatter.theme import Palette

CORAL = "#FF7B72"
SKY = "#79C0FF"
CONNS = [Connection("10.0.0.1", 5000, CORAL, "77something"), Connection("10.0.0.2", 5000, SKY),
         Connection("10.0.0.3", 5000, CORAL, "1977Mustang"), Connection("10.0.0.4", 5000, SKY, "Bob")]
A = Connection("10.0.0.1", 5000, CORAL, "A", password="x")
B = Connection("10.0.0.2", 5000, SKY, "B")


def _make(root, selected=None, colored=None, renamed=None, deleted=None, set_password=None, conns=CONNS,
          auto_delete=None):
    root.deiconify()
    cl = ConnectionList(root, (selected if selected is not None else []).append,
                        lambda key, color: (colored if colored is not None else []).append((key, color)),
                        on_rename=(renamed if renamed is not None else []).append,
                        on_delete=(deleted if deleted is not None else []).append,
                        on_set_password=(set_password if set_password is not None else []).append,
                        on_auto_delete=(auto_delete if auto_delete is not None else []).append)
    cl.pack(fill="both", expand=True)
    cl.set_connections(conns)
    root.update()
    return cl


def _row_point(cl, item):
    x, y, _w, h = cl.tree.bbox(item)
    return x + 2, y + h // 2


def _click(cl, root, item):
    x, y = _row_point(cl, item)
    cl.tree.event_generate("<Button-1>", x=x, y=y)
    root.update()


def _right_click(cl, root, item):
    cl.menu.tk_popup = lambda x, y: None  # a real popup would block the test
    x, y = _row_point(cl, item)
    cl.tree.event_generate("<Button-3>", x=x, y=y)
    root.update()


def _style(option):
    return ttk.Style().lookup(TREE_STYLE, option)


def test_shows_nickname_else_ip_port(tk_root):
    cl = _make(tk_root)
    assert cl.row_names() == [ALL_LOGS, "77something", "10.0.0.2:5000", "1977Mustang", "Bob"]
    assert cl.tree.get_children() == ("all", "10.0.0.1:5000", "10.0.0.2:5000", "10.0.0.3:5000",
                                      "10.0.0.4:5000")
    assert str(cl.tree.cget("style")) == TREE_STYLE
    assert [str(v) for v in cl.tree.cget("show")] == ["tree"]
    assert str(cl.tree.cget("selectmode")) == "browse"


def test_numeric_nickname_reads_back_as_text(tk_root):
    cl = _make(tk_root, conns=[Connection("10.0.0.9", 5000, SKY, "1977")])
    assert cl.row_names() == [ALL_LOGS, "1977"]


def test_set_connections_colors_items_and_keeps_selection(tk_root):
    cl = _make(tk_root)
    cl.select("10.0.0.2:5000")
    cl.set_connections(list(reversed(CONNS)))
    assert cl.selected() == "10.0.0.2:5000"
    assert cl.tree.selection() == ("10.0.0.2:5000",)
    assert cl.tree.index("10.0.0.2:5000") == 3
    assert cl.row_color("10.0.0.4:5000") == SKY
    cl.set_connections(CONNS[:1])
    assert cl.selected() is None


def test_click_selected_row_again_clears_selection(tk_root):
    selected = []
    cl = _make(tk_root, selected)
    cl.select("10.0.0.1:5000")
    _click(cl, tk_root, "10.0.0.1:5000")
    assert cl.selected() is None
    assert selected == [None]
    assert cl.tree.selection() == ("all",)


def test_click_unselected_row_selects_it(tk_root):
    selected = []
    cl = _make(tk_root, selected)
    _click(cl, tk_root, "10.0.0.3:5000")
    assert cl.selected() == "10.0.0.3:5000"
    assert selected == ["10.0.0.3:5000"]
    assert cl.tree.selection() == ("10.0.0.3:5000",)


def test_click_empty_space_shows_all(tk_root):
    selected = []
    cl = _make(tk_root, selected)
    cl.select("10.0.0.1:5000")
    x, y, _w, h = cl.tree.bbox("10.0.0.4:5000")
    assert cl.tree.identify_row(y + h + 5) == ""  # below the last row
    cl.tree.event_generate("<Button-1>", x=x + 2, y=y + h + 5)
    tk_root.update()
    assert cl.selected() is None
    assert selected == [None]
    assert cl.tree.selection() == ("all",)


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
    assert cl.row_names() == [ALL_LOGS, "77something", "1977Mustang"]
    cl.search.set("BOB")
    scheduled[-1][1]()
    assert cl.visible_names() == ["Bob"]


def test_search_keeps_hidden_selection_and_clear_shows_all(tk_root):
    cl = _make(tk_root)
    cl.select("10.0.0.4:5000")
    cl.search.set("77")
    cl.apply_filter()
    tk_root.update()
    assert cl.selected() == "10.0.0.4:5000"  # still the log filter and recipient
    assert cl.tree.selection() == ()
    cl.clear_search()  # what Escape in the search box does
    tk_root.update()
    assert len(cl.visible_names()) == 4
    assert cl.tree.selection() == ("10.0.0.4:5000",)
    assert cl.selected() == "10.0.0.4:5000"


def test_clicking_filtered_row_selects_right_connection(tk_root):
    selected = []
    cl = _make(tk_root, selected)
    cl.search.set("mustang")
    cl.apply_filter()
    tk_root.update()
    cl.tree.selection_set(cl.tree.get_children()[1])  # as the keyboard or a click would
    tk_root.update()
    assert selected == ["10.0.0.3:5000"]
    assert cl.selected() == "10.0.0.3:5000"


def test_code_selection_changes_do_not_call_on_select(tk_root):
    selected = []
    cl = _make(tk_root, selected)
    cl.select("10.0.0.2:5000")
    cl.set_connections(list(reversed(CONNS)))
    cl.search.set("77")
    cl.apply_filter()
    cl.select(None)
    tk_root.update()
    assert selected == []


def test_right_click_menu_rename_color_delete(tk_root):
    selected, colored, renamed, deleted = [], [], [], []
    cl = _make(tk_root, selected, colored, renamed, deleted)
    _right_click(cl, tk_root, "10.0.0.2:5000")
    assert cl.selected() == "10.0.0.2:5000"
    assert selected == ["10.0.0.2:5000"]  # once, not again from the selection event
    assert cl.tree.selection() == ("10.0.0.2:5000",)
    labels = [cl.menu.entrycget(i, "label") for i in (0, 1, 2, 3, 5)]
    assert labels == ["Rename…", "Set Password…", "Auto-delete…", "Color", "Delete Connection…"]
    cl.menu.invoke(0)
    colors = tk_root.nametowidget(cl.menu.entrycget(3, "menu"))
    colors.invoke(0)
    cl.menu.invoke(5)
    assert renamed == ["10.0.0.2:5000"]
    assert colored == [("10.0.0.2:5000", CORAL)]
    assert deleted == ["10.0.0.2:5000"]


def test_light_palette_darkens_colors_and_font_size(tk_root):
    cl = _make(tk_root)
    cl.set_palette(Palette(bg="#FFFFFF", fg="#000000"))
    assert _style("background").upper() == "#FFFFFF"
    assert _style("fieldbackground").upper() == "#FFFFFF"
    assert _style("foreground").upper() == "#000000"
    assert cl.row_color("10.0.0.2:5000") != SKY  # too light on white
    assert cl.row_color("all") == "#000000"
    cl.set_font_size(16)
    assert cl.font.cget("size") == 16


def test_all_logs_row_first_and_never_filtered(tk_root):
    cl = _make(tk_root)
    assert cl.row_names()[0] == ALL_LOGS
    cl.search.set("zzz-no-match")
    cl.apply_filter()
    assert cl.row_names() == [ALL_LOGS]
    assert cl.visible_names() == []
    cl.select(None)
    assert cl.tree.selection() == ("all",)


def test_clicking_all_logs_selects_none(tk_root):
    selected = []
    cl = _make(tk_root, selected)
    cl.select("10.0.0.1:5000")
    _click(cl, tk_root, "all")
    assert cl.selected() is None
    assert selected == [None]
    assert cl.tree.selection() == ("all",)


def test_right_click_all_logs_does_nothing(tk_root):
    selected = []
    cl = _make(tk_root, selected)
    _right_click(cl, tk_root, "all")
    assert selected == []
    assert cl.menu.index("end") is None  # no menu was built


def test_menu_has_set_password(tk_root):
    set_password = []
    cl = _make(tk_root, set_password=set_password)
    _right_click(cl, tk_root, "10.0.0.3:5000")
    cl.menu.invoke(1)
    assert set_password == ["10.0.0.3:5000"]


def test_menu_has_auto_delete(tk_root):
    auto_delete = []
    cl = _make(tk_root, auto_delete=auto_delete)
    _right_click(cl, tk_root, "10.0.0.2:5000")
    assert cl.menu.entrycget(2, "label") == "Auto-delete…"
    cl.menu.invoke(2)
    assert auto_delete == ["10.0.0.2:5000"]


def test_flash_turns_unencrypted_rows_red(tk_root):
    conns = [Connection("10.0.0.1", 5000, CORAL, "A", password="Good-Password-123"),
             Connection("10.0.0.2", 5000, SKY, "B", password="")]
    cl = _make(tk_root)
    cl.set_connections(conns)
    cl.select("10.0.0.2:5000")
    red = cl.palette.ink(UI_COLORS["server_stopped"])
    cl.set_flash(True)
    assert cl.row_color("10.0.0.1:5000") == CORAL
    assert cl.row_color("10.0.0.2:5000") == red
    assert cl.selected() == "10.0.0.2:5000"
    cl.set_flash(False)
    assert cl.row_color("10.0.0.2:5000") == cl.palette.ink(SKY)
    cl.set_flash(True)
    cl.set_connections(conns)  # a redraw keeps the flash colors
    assert cl.row_color("10.0.0.2:5000") == red


def test_selected_row_keeps_its_own_text_color(tk_root):
    cl = _make(tk_root)
    cl.select("10.0.0.2:5000")
    # A selected-foreground mapping (darkly has one on Treeview) would win over the row's tag color.
    assert ttk.Style().map(TREE_STYLE, "foreground") == []
    assert cl.row_color("10.0.0.2:5000") == SKY
    palette = Palette(bg="#222222", fg="#DDDDDD")
    cl.set_palette(palette)
    assert ttk.Style().map(TREE_STYLE, "background") == [("selected", palette.select_bg)]
    assert ttk.Style().map(TREE_STYLE, "foreground") == []
    assert cl.row_color("10.0.0.2:5000") == palette.ink(SKY)


def test_icons_follow_encryption_and_flash(tk_root):
    cl = _make(tk_root, conns=[A, B])
    assert cl.row_icon(A.key) == "lock"
    assert cl.row_icon(B.key) == "biohazard-dim"
    assert cl.row_icon("all") == ""
    assert cl.tree.item(A.key, "image") and cl.tree.item("all", "image")  # a spacer keeps names aligned
    cl.set_flash(True)
    assert cl.row_icon(B.key) == "biohazard"
    assert cl.row_icon(A.key) == "lock"
    assert cl.row_icon("all") == ""


def test_unreadable_password_shows_biohazard(tk_root):
    unreadable = Connection("10.0.0.5", 5000, SKY, "C", password="x", password_unreadable=True)
    cl = _make(tk_root, conns=[unreadable])
    assert cl.row_icon(unreadable.key) == "biohazard-dim"
    cl.set_flash(True)
    assert cl.row_icon(unreadable.key) == "biohazard"
    assert cl.row_color(unreadable.key) == cl.palette.ink(UI_COLORS["server_stopped"])


def test_flash_keeps_selection_and_items(tk_root):
    selected = []
    cl = _make(tk_root, selected, conns=[A, B])
    cl.select(B.key)
    tk_root.update()
    children = cl.tree.get_children()
    red = cl.palette.ink(UI_COLORS["server_stopped"])
    colors = []
    for on in (True, False, True, False):
        cl.set_flash(on)
        tk_root.update()
        assert cl.tree.get_children() == children
        assert cl.tree.selection() == (B.key,)
        colors.append(cl.row_color(B.key))
    assert colors == [red, cl.palette.ink(SKY)] * 2
    assert selected == []


def test_font_size_scales_icons(tk_root):
    cl = _make(tk_root, conns=[A, B])
    cl.set_font_size(8)
    small = cl.icon_size()
    assert small >= 12
    assert int(_style("rowheight")) >= small + 4
    cl.set_font_size(20)
    large = cl.icon_size()
    assert large > small
    assert large == max(12, cl.font.metrics("linespace") - 4)
    assert int(_style("rowheight")) >= large + 4
    image = cl.tree.item(A.key, "image")[0]
    assert int(cl.tk.call("image", "height", image)) == large


def test_light_theme_redraws_icons_and_colors(tk_root):
    cl = _make(tk_root, conns=[A, B])
    dark_image = cl.tree.item(A.key, "image")[0]
    cl.set_palette(Palette(bg="#FFFFFF", fg="#000000"))
    assert _style("fieldbackground").upper() == "#FFFFFF"
    assert contrast_ratio(cl.row_color(B.key), "#FFFFFF") >= 4.5
    assert len(cl._icons) > 0
    assert cl.tree.item(A.key, "image")[0] != dark_image  # redrawn for the new background


def test_search_hiding_everything_leaves_all_logs(tk_root):
    selected = []
    cl = _make(tk_root, selected, conns=[A, B])
    cl.search.set("zzz")
    cl.apply_filter()
    tk_root.update()
    assert cl.row_names() == [ALL_LOGS]
    _click(cl, tk_root, "all")
    assert selected == [None]
    _right_click(cl, tk_root, "all")
    assert selected == [None]
    assert cl.menu.index("end") is None


def _image_size(cl, item):
    image = cl.tree.item(item, "image")[0]
    return int(cl.tk.call("image", "width", image)), int(cl.tk.call("image", "height", image))


def _layout_elements(layout):
    for name, options in layout:
        yield name
        yield from _layout_elements(options.get("children", []))


def test_no_indicator_strip_left_of_the_icons(tk_root):
    cl = _make(tk_root, conns=[A, B])
    elements = list(_layout_elements(ttk.Style().layout(TREE_STYLE + ".Item")))
    assert "Treeitem.image" in elements and "Treeitem.text" in elements
    assert "Treeitem.indicator" not in elements
    for item in ("all", A.key, B.key):
        assert cl.tree.identify_element(2, _row_point(cl, item)[1]) == "image"  # icon at the left edge


def test_gap_between_icon_and_name_same_on_every_row(tk_root):
    cl = _make(tk_root, conns=[A, B])
    for font_size in (8, 20):
        cl.set_font_size(font_size)
        size = cl.icon_size()
        for item in ("all", A.key, B.key):
            assert _image_size(cl, item) == (size + ICON_GAP, size)


def _labels(widget):
    found = []
    for child in widget.winfo_children():
        if isinstance(child, ttk.Label):
            found.append(child)
        found += _labels(child)
    return found


def _icon_name(cl):
    return str(cl.search_icon.cget("image")[0])


def test_search_row_uses_a_magnifier_icon(tk_root):
    cl = _make(tk_root)
    assert not [w for w in _labels(cl) if str(w.cget("text")) == "Search:"]
    before = _icon_name(cl)
    assert cl.tk.call("image", "height", before) == cl.icon_size()
    cl.set_palette(Palette("#FFFFFF", "#000000"))
    assert _icon_name(cl) != before
    cl.set_font_size(20)
    assert cl.tk.call("image", "height", _icon_name(cl)) == cl.icon_size()
