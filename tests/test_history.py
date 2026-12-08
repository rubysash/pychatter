from chatter.history import MessageHistory


def test_history_navigation():
    h = MessageHistory()
    h.add("a")
    h.add("b")
    assert h.previous() == "b"
    assert h.previous() == "a"
    assert h.previous() == "a"
    assert h.next() == "b"
    assert h.next() == ""


def test_empty_history_previous_is_none():
    assert MessageHistory().previous() is None
