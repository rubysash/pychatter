import io
from dataclasses import replace

import pytest
from PIL import Image

from chatter.colors import contrast_ratio
from chatter.log_view import LogView
from chatter.storage import FileInfo, Message
from chatter.theme import Palette

RED = "#FF7B72"  # Coral: readable on the dark theme, so drawn as is
ADDRS = {"10.0.0.1:5000": "10.0.0.1"}  # each connection key's saved address


def msg(i, text="hi", direction="in", ip="10.0.0.1", port=5000, status="success"):
    return Message(f"2026-01-01 00:00:{i % 60:02d}", ip, port, text, direction, status, i)


@pytest.fixture
def view(tk_root):
    tk_root.geometry("400x300")
    tk_root.deiconify()
    v = LogView(tk_root, lambda ip: None)
    v.pack(fill="both", expand=True)
    tk_root.update()
    return v


def tags_at(view, needle):
    idx = view.text.search(needle, "1.0")
    assert idx
    return view.text.tag_names(idx)


def test_skips_redraw_when_unchanged(view):
    msgs = [msg(1)]
    assert view.show(msgs, {}) is True
    assert view.show(list(msgs), {}) is False


def test_redraws_when_color_changes(view):
    msgs = [msg(1)]
    view.show(msgs, {"10.0.0.1:5000": RED})
    assert view.show(msgs, {"10.0.0.1:5000": "#56D364"}) is True


def test_redraws_when_nickname_changes(view):
    msgs = [msg(1)]
    view.show(msgs, {}, {"10.0.0.1:5000": "Old"})
    assert view.show(msgs, {}, {"10.0.0.1:5000": "New"}) is True


def test_outgoing_white_bold_incoming_colored(view):
    view.show([msg(1, "outtext", "out"), msg(2, "intext", "in")], {"10.0.0.1:5000": RED})
    assert "own" in tags_at(view, "outtext")
    assert RED in tags_at(view, "intext")


def test_ip_color_fallback_and_white(view):
    view.show([msg(1, "fallback", port=6000), msg(2, "plain", ip="9.9.9.9")],
              {"10.0.0.1:5000": RED}, addresses=ADDRS)
    assert RED in tags_at(view, "fallback")
    assert view.palette.fg in tags_at(view, "plain")


def kept(i, text="hi"):
    return replace(msg(i, text), keep=True)


def test_kept_line_has_star_in_text_colour_and_unkept_has_none(view):
    view.show([kept(1, "kept one"), msg(2, "plain one")], {"10.0.0.1:5000": RED})
    first, second = view.text.get("1.0", "end").splitlines()[:2]
    assert first.startswith("★ ") and not second.startswith("★")
    assert "keep" in view.text.tag_names("1.0")
    assert view.text.tag_cget("keep", "foreground") == view.palette.fg
    assert "keep" not in view.text.tag_names("2.0")


def test_toggling_keep_redraws(view):
    view.show([msg(1)], {})
    assert view.show([msg(1)], {}) is False
    assert view.show([kept(1)], {}) is True
    assert view.show([msg(1)], {}) is True


def test_message_menu_checkbutton_reflects_keep_and_calls_back(tk_root):
    calls = []
    v = LogView(tk_root, lambda ip: None, on_keep=lambda m, keep: calls.append((m, keep)))
    plain, on = msg(1), kept(2)
    menu = v.message_menu(plain)
    assert menu.type(0) == "checkbutton" and menu.entrycget(0, "label") == "Keep (never auto-delete)"
    assert menu.index("end") == 1
    menu.invoke(0)
    assert calls == [(plain, True)]
    menu = v.message_menu(on)
    menu.invoke(0)  # starts checked, so it unchecks
    assert calls[-1] == (on, False)


def test_failed_suffix(view):
    view.show([msg(1, "boom", "out", status="failure")], {})
    assert "boom (FAILED)" in view.text.get("1.0", "end")


def test_stays_read_only(view):
    view.show([msg(1)], {})
    assert view.text.cget("state") == "disabled"
    view.append_notice("server up")
    assert view.text.cget("state") == "disabled"
    assert "server up" in view.text.get("1.0", "end")


def test_links_tagged(view):
    view.show([msg(1, "see https://example.com")], {})
    ranges = view.text.tag_ranges("hyperlink")
    assert view.text.get(ranges[0], ranges[1]) == "https://example.com"


def test_keeps_scroll_when_scrolled_up(view):
    msgs = [msg(i) for i in range(1, 201)]
    view.show(msgs, {})
    view.update_idletasks()
    view.text.yview_moveto(0.5)
    before = view.text.yview()[0]
    view.show(msgs + [msg(201)], {})
    view.update_idletasks()
    assert abs(view.text.yview()[0] - before) < 0.02


def test_follows_bottom_when_at_bottom(view):
    msgs = [msg(i) for i in range(1, 201)]
    view.show(msgs, {})
    view.update_idletasks()
    assert view.text.yview()[1] == 1.0
    view.show(msgs + [msg(201)], {})
    view.update_idletasks()
    assert view.text.yview()[1] == 1.0


def test_click_calls_on_peer_click(tk_root):
    got = []
    v = LogView(tk_root, got.append)
    v.pack()
    v.show([msg(1, "hello")], {})
    tk_root.update()
    v.text.event_generate("<Button-1>", x=20, y=5)
    assert got == ["10.0.0.1"]


def test_scrollbar_release_near_top_raises_limit(tk_root):
    calls = []
    v = LogView(tk_root, lambda ip: None, on_need_more=lambda: calls.append(1))
    v.pack()
    tk_root.update()
    assert v.limit == 100
    v.scrollbar.event_generate("<ButtonRelease-1>")
    assert v.limit == 500 and calls == [1]


def line(view, n=1):
    return view.text.get(f"{n}.0", f"{n}.end")


def test_nickname_replaces_ip_and_no_timestamp(view):
    view.show([msg(1, "hello"), msg(2, "yo", "out"), msg(3, "other", ip="9.9.9.9")], {},
              {"10.0.0.1:5000": "77something"})
    assert line(view, 1) == "77something: hello"
    assert line(view, 2) == "→ 77something: yo"
    assert line(view, 3) == "9.9.9.9: other"  # no connection: the IP


def test_nickname_ip_fallback_for_other_ports(view):
    view.show([msg(1, "from ephemeral port", port=51000)], {}, {"10.0.0.1:5000": "Bob"}, ADDRS)
    assert line(view) == "Bob: from ephemeral port"


def test_hover_name_shows_timestamp_and_ip(view):
    view.show([msg(7, "hello")], {}, {"10.0.0.1:5000": "Bob"})
    x, y, _w, h = view.text.bbox("1.1")
    view.text.event_generate("<Motion>", x=x + 1, y=y + h // 2)
    assert view.tooltip.text == "2026-01-01 00:00:07  ·  10.0.0.1"
    x, y, _w, h = view.text.bbox("1.7")  # in the message text, past "Bob: "
    view.text.event_generate("<Motion>", x=x + 1, y=y + h // 2)
    assert view.tooltip.text is None
    view.tooltip.hide()


def test_multiline_message_click_still_finds_sender(tk_root):
    got = []
    v = LogView(tk_root, got.append)
    v.pack()
    v.show([msg(1, "first\nsecond", ip="10.0.0.9")], {})
    tk_root.update()
    x, y, _w, h = v.text.bbox("2.2")
    v.text.event_generate("<Button-1>", x=x + 1, y=y + h // 2)
    assert got == ["10.0.0.9"]


def _xy(view, index):
    x, y, _w, h = view.text.bbox(index)
    return x + 1, y + h // 2


def test_undecrypted_known_and_unknown_ip(view):
    view.show([msg(1, "", status="undecrypted"), msg(2, "", ip="9.9.9.9", status="undecrypted")],
              {"10.0.0.1:5000": RED}, {"10.0.0.1:5000": "Bob"})
    assert line(view, 1) == "Bob: [invalid decryption, right-click the user]"
    assert line(view, 2) == ("9.9.9.9: [invalid decryption, add this IP as a connection or set the right "
                             "password for this contact]")
    assert RED in tags_at(view, "invalid")
    assert view.message_at(*_xy(view, "1.8"))[0].ip == "10.0.0.1"


def test_undecrypted_known_ip_via_port_fallback(view):
    view.show([msg(1, "", port=6000, status="undecrypted")], {"10.0.0.1:5000": RED}, addresses=ADDRS)
    assert line(view) == "10.0.0.1: [invalid decryption, right-click the user]"


def test_unencrypted_suffix(view):
    view.show([msg(1, "hello", status="unencrypted")], {"10.0.0.1:5000": RED}, {"10.0.0.1:5000": "Bob"})
    assert line(view) == "Bob: hello  (not encrypted)"


def test_hostname_contact_named_and_colored_by_peer(view):
    got = []
    view._on_peer_click = got.append
    carl = Message("2026-01-01 00:00:01", "127.0.0.1", 7000, "hi", "in", "success", 1, peer="carl.test")
    view.show([carl], {"carl.test:7000": RED, "127.0.0.1:7000": "#56D364"},
              {"carl.test:7000": "Carl", "127.0.0.1:7000": "Loopy"})
    assert line(view) == "Carl: hi"  # the contact, not whoever else has the sender IP
    assert RED in tags_at(view, "hi")
    x, y = _xy(view, "1.1")
    view.text.event_generate("<Motion>", x=x, y=y)
    assert view.tooltip.text == "2026-01-01 00:00:01  ·  127.0.0.1"  # where it came from
    view.tooltip.hide()
    view.text.event_generate("<Button-1>", x=x, y=y)
    assert got == ["carl.test"]


def test_ipv6_peer_falls_back_to_first_contact_with_the_address(view):
    v6 = Message("2026-01-01 00:00:01", "2001:db8::5", 51000, "", "in", "undecrypted", 1, peer="2001:db8::5")
    view.show([v6], {"[2001:db8::5]:6443": RED}, {"[2001:db8::5]:6443": "Vee"},
              {"[2001:db8::5]:6443": "2001:db8::5"})
    assert line(view) == "Vee: [invalid decryption, right-click the user]"
    assert RED in tags_at(view, "invalid")


def test_legacy_rows_fall_back_by_their_saved_address(view):
    """Rows saved by 2.3.1 and older ("MyPC", "my host", port 70000): the saved address, never a
    parsed key, names and colors messages from other ports."""
    keys = {"MyPC:6443": "MyPC", "my host:6443": "my host", "10.0.0.5:70000": "10.0.0.5"}
    msgs = [Message("2026-01-01 00:00:01", "1.2.3.4", 51000, "pc", "in", "success", 1, peer="MyPC"),
            Message("2026-01-01 00:00:02", "my host", 6443, "spc", "out", "success", 2, peer="my host"),
            Message("2026-01-01 00:00:03", "10.0.0.5", 51000, "", "in", "undecrypted", 3, peer="10.0.0.5")]
    view.show(msgs, {k: RED for k in keys}, {"MyPC:6443": "Pc", "my host:6443": "Spacey",
                                              "10.0.0.5:70000": "Big"}, keys)
    assert [line(view, n) for n in (1, 2, 3)] == [
        "Pc: pc", "→ Spacey: spc", "Big: [invalid decryption, right-click the user]"]
    assert RED in tags_at(view, "pc")


def match_texts(view):
    ranges = view.text.tag_ranges("match")
    return [view.text.get(start, end) for start, end in zip(ranges[::2], ranges[1::2], strict=True)]


def test_matches_highlighted(view):
    msgs = [msg(1, "Potato and pOTATO"), msg(2, "nothing here"), msg(3, "potato", "out", status="failure")]
    names = {"10.0.0.1:5000": "Potato"}
    view.show(msgs, {"10.0.0.1:5000": RED}, names, highlight="potato")
    assert match_texts(view) == ["Potato", "pOTATO", "potato"]  # message text only, never the name
    index = view.text.tag_ranges("match")[0]
    assert view.text.tag_names(index)[-1] == "match"  # drawn over the sender's color
    assert view.show(msgs, {"10.0.0.1:5000": RED}, names, highlight="failed") is True
    assert match_texts(view) == []  # nor the " (FAILED)" suffix
    assert view.show(msgs, {"10.0.0.1:5000": RED}, names) is True
    assert match_texts(view) == []


def test_font_size_and_light_palette(view):
    view.set_font_size(16)
    assert view.font.cget("size") == 16
    view.set_palette(Palette(bg="#FFFFFF", fg="#000000"))
    view.show([msg(1, "lemon")], {"10.0.0.1:5000": "#FFF27A"})
    ink = next(t for t in tags_at(view, "lemon") if t.startswith("#"))
    assert ink != "#FFF27A" and contrast_ratio(ink, "#FFFFFF") >= 4.5


# --- file lines ---

def jpeg_bytes(size=(40, 30)):
    buf = io.BytesIO()
    Image.new("RGB", size, "red").save(buf, "JPEG")
    return buf.getvalue()


def fmsg(i, state="offered", direction="in", name="trip.mp4", size=int(1.8 * 1024 ** 3), thumb=None,
         reason="", file_id=None):
    info = FileInfo(file_id or f"f{i}", name, size, "0" * 64, state=state, reason=reason, thumb=thumb)
    return replace(msg(i, name, direction), file=info)


def click_tag(view, tag):
    """Click the middle of the first range tagged `tag`."""
    view.text.update_idletasks()
    start = view.text.tag_ranges(tag)[0]
    x, y, w, h = view.text.bbox(start)
    view.text.event_generate("<Button-1>", x=x + 2, y=y + h // 2)


def test_file_offer_line_text(view):
    view.show([fmsg(1)], {}, {"10.0.0.1:5000": "Bob"})
    assert line(view) == "Bob: 📎 trip.mp4 · 1.8 GB · Accept · Decline"


def test_click_accept_calls_file_action(tk_root):
    peers, actions = [], []
    v = LogView(tk_root, peers.append, on_file_action=lambda m, a: actions.append((m.id, a)))
    v.pack()
    v.show([fmsg(1)], {})
    tk_root.update()
    click_tag(v, "fa:accept")
    assert actions == [(1, "accept")] and peers == []
    click_tag(v, "fa:decline")
    assert actions[-1] == (1, "decline") and peers == []


def test_live_progress_redraws(view):
    m = fmsg(1, "receiving")
    view.show([m], {}, live={"f1": ("receiving", 10)})
    assert "receiving 10%" in line(view)
    assert view.show([m], {}, live={"f1": ("receiving", 63)})
    assert "receiving 63%" in line(view)


def test_state_change_redraws_same_ids(view):
    view.show([fmsg(1, "offered")], {})
    assert "Accept" in line(view)
    assert view.show([fmsg(1, "done")], {})
    assert "Save as…" in line(view) and "Accept" not in line(view)


def test_thumbnail_embedded_and_clickable(tk_root):
    actions = []
    v = LogView(tk_root, lambda p: None, on_file_action=lambda m, a: actions.append(a))
    v.pack()
    v.show([fmsg(1, "done", thumb=jpeg_bytes())], {})
    tk_root.update()
    names = v.text.image_names()
    assert len(names) == 1
    assert "fa:view" in v.text.tag_names(v.text.index(names[0]))
    click_tag(v, "fa:view")
    assert actions == ["view"]


def test_bad_thumbnail_skipped(view):
    view.show([fmsg(1, "done", thumb=b"junk")], {})
    assert not view.text.image_names()
    assert "trip.mp4" in line(view)


def test_menu_has_delete_file(tk_root):
    deleted = []
    v = LogView(tk_root, lambda p: None, on_delete_file=deleted.append)
    m = fmsg(1, "done")
    menu = v.message_menu(m)
    assert [menu.entrycget(i, "label") for i in range(menu.index("end") + 1)] == [
        "Keep (never auto-delete)", "Delete file", "Delete message…"]
    assert menu.entrycget(1, "state") == "normal"
    menu.invoke(1)
    assert deleted == [m]
    gone = v.message_menu(fmsg(2, "deleted"))
    assert gone.entrycget(1, "state") == "disabled"


def test_text_message_menu_is_keep_and_delete(tk_root):
    v = LogView(tk_root, lambda p: None)
    menu = v.message_menu(msg(1))
    assert [menu.entrycget(i, "label") for i in range(menu.index("end") + 1)] == [
        "Keep (never auto-delete)", "Delete message…"]


def test_covered_is_the_clicked_line_without_a_highlight(view):
    a, b = msg(1, "a"), msg(2, "b")
    view.show([a, b], {})
    assert view.covered_messages("2.0") == [b]


def test_covered_is_every_line_the_highlight_touches(view):
    msgs = [msg(i, f"t{i}") for i in range(1, 5)]
    view.show(msgs, {})
    view.text.tag_add("sel", "2.3", "3.1")  # partly covers the first and last line
    assert view.covered_messages("2.5") == [msgs[1], msgs[2]]


def test_right_click_outside_the_highlight_covers_only_that_line(view):
    msgs = [msg(i, f"t{i}") for i in range(1, 5)]
    view.show(msgs, {})
    view.text.tag_add("sel", "1.0", "3.0")  # lines 1 and 2
    assert view.covered_messages("4.0") == [msgs[3]]


def test_notice_lines_are_not_covered(view):
    msgs = [msg(1, "a"), msg(2, "b")]
    view.show(msgs, {})
    view.append_notice("server up")
    view.text.tag_add("sel", "1.0", "end")
    assert view.covered_messages("1.0") == msgs
    view.text.tag_remove("sel", "1.0", "end")
    assert view.covered_messages("3.0") == []


def test_delete_item_labels_and_callback(tk_root):
    calls = []
    v = LogView(tk_root, lambda p: None, on_delete_messages=calls.append)
    one = [msg(1)]
    menu = v.message_menu(one[0], one)
    assert menu.entrycget(menu.index("end"), "label") == "Delete message…"
    assert menu.entrycget(menu.index("end"), "state") == "normal"
    covered = [msg(1), msg(2), kept(3)]
    menu = v.message_menu(covered[0], covered)
    assert menu.entrycget(menu.index("end"), "label") == "Delete 2 messages…"
    menu.invoke(menu.index("end"))
    assert calls == [covered]


def test_delete_item_disabled_when_all_kept(tk_root):
    v = LogView(tk_root, lambda p: None)
    covered = [kept(1), kept(2)]
    menu = v.message_menu(covered[0], covered)
    assert menu.entrycget(menu.index("end"), "label") == "Delete message…"
    assert menu.entrycget(menu.index("end"), "state") == "disabled"


def test_search_highlights_file_name(view):
    view.show([fmsg(1, name="holiday.png", size=500)], {}, highlight="HOLI")
    start = view.text.tag_ranges("match")[0]
    assert view.text.get(start, view.text.tag_ranges("match")[1]) == "holi"


def test_search_highlights_the_end_of_a_file_name(view):
    """Tk may count the 📎 before the name as two characters: the name's range comes from Tk."""
    view.show([fmsg(1, name="holiday.png", size=500)], {}, highlight="png")
    assert match_texts(view) == ["png"]
    view.show([fmsg(1, name="holiday.png", size=500)], {}, highlight="y.png · 500")
    assert match_texts(view) == []  # only the name is searched, never the size
