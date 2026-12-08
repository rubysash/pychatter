import pytest

from chatter.log_view import LogView
from chatter.storage import Message

RED = "#FF0000"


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
    assert view.show(msgs, {"10.0.0.1:5000": "#00FF00"}) is True


def test_outgoing_white_bold_incoming_colored(view):
    view.show([msg(1, "outtext", "out"), msg(2, "intext", "in")], {"10.0.0.1:5000": RED})
    assert "own" in tags_at(view, "outtext")
    assert RED in tags_at(view, "intext")


def test_ip_color_fallback_and_white(view):
    view.show([msg(1, "fallback", port=6000), msg(2, "plain", ip="9.9.9.9")],
              {"10.0.0.1:5000": RED})
    assert RED in tags_at(view, "fallback")
    assert "#FFFFFF" in tags_at(view, "plain")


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


def test_click_calls_on_ip_click(tk_root):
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
