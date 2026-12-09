from chatter.file_line import describe, format_size, show_thumbnail
from chatter.storage import FileInfo, Message


def file_msg(direction: str, state: str, name: str = "trip.mp4", size: int = 0, reason: str = "",
             thumb: bytes | None = None) -> Message:
    info = FileInfo("ab" * 16, name, size, "cd" * 32, thumb=thumb, state=state, reason=reason)
    return Message("2026-12-09 10:00:00", "10.0.0.2", 5000, name, direction, file=info)  # type: ignore[arg-type]


def texts(segments):
    return [text for text, _ in segments]


def actions(segments):
    return [action for _, action in segments]


def test_format_size():
    assert format_size(0) == "0 B"
    assert format_size(999) == "999 B"
    assert format_size(380 * 1024) == "380 KB"
    assert format_size(int(2.4 * 1024 * 1024)) == "2.4 MB"
    assert format_size(int(1.8 * 1024 ** 3)) == "1.8 GB"
    assert format_size(1023 * 1024 + 900) == "1.0 MB"  # never "1000 KB"


def test_describe_incoming_offer():
    segments = describe(file_msg("in", "offered", size=int(1.8 * 1024 ** 3)), "1977Mustang", None)
    assert texts(segments) == ["📎 trip.mp4 · 1.8 GB", " · ", "Accept", " · ", "Decline"]
    assert actions(segments) == [None, None, "accept", None, "decline"]


def test_describe_waiting_and_receiving_percent():
    waiting = describe(file_msg("out", "offered"), "1977Mustang", None)
    assert texts(waiting)[2:] == ["waiting for 1977Mustang to accept", " · ", "Cancel"]
    assert actions(waiting)[-1] == "cancel"
    receiving = describe(file_msg("in", "receiving"), "1977Mustang", ("receiving", 63))
    assert texts(receiving)[2:] == ["receiving 63%", " · ", "Cancel"]
    assert texts(describe(file_msg("out", "sending"), "x", None))[2] == "sending 0%"
    interrupted = describe(file_msg("in", "interrupted"), "x", None)
    assert texts(interrupted)[2:] == ["interrupted", " · ", "Resume"]
    assert actions(interrupted)[-1] == "resume"


def test_describe_failed_and_saving():
    failed = describe(file_msg("in", "failed", reason="checksum mismatch"), "x", None)
    assert texts(failed)[2:] == ["failed: checksum mismatch"]
    done = describe(file_msg("in", "done"), "x", None)
    assert texts(done)[2:] == ["Save as…"] and actions(done)[2:] == ["save"]
    assert texts(describe(file_msg("in", "done"), "x", ("saving", 20)))[2:] == ["saving 20%"]
    assert texts(describe(file_msg("out", "done"), "x", None))[2:] == ["sent"]
    assert texts(describe(file_msg("out", "not_accepted"), "x", None))[2:] == ["not accepted"]
    for state in ("declined", "cancelled", "deleted"):
        assert texts(describe(file_msg("in", state), "x", None))[2:] == [state]


def test_show_thumbnail_hidden_when_deleted():
    assert show_thumbnail(file_msg("in", "done", thumb=b"jpeg"))
    assert not show_thumbnail(file_msg("in", "done"))
    assert not show_thumbnail(file_msg("in", "deleted", thumb=b"jpeg"))
