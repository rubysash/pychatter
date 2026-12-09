"""The text of a file line in the log: pure functions, no Tk.

A line is "name: " followed by the segments describe() returns; a segment with an action
is a link the log binds to that action ("accept", "decline", "cancel", "resume", "save").
"""

from chatter.storage import Message

_SEP = (" · ", None)


def format_size(n: int) -> str:
    """Bytes below 1000, then 1024-based: whole KB, MB and GB with one decimal."""
    if n < 1000:
        return f"{n} B"
    kb = round(n / 1024)
    if kb < 1000:
        return f"{kb} KB"
    mb = f"{n / 1024 ** 2:.1f}"
    if float(mb) < 1000:  # never "1000.0 MB": that reads as 1.0 GB
        return f"{mb} MB"
    return f"{n / 1024 ** 3:.1f} GB"


def _percent(live: tuple[str, int] | None) -> int:
    return live[1] if live is not None else 0


def describe(m: Message, contact: str, live: tuple[str, int] | None) -> list[tuple[str, str | None]]:
    """The (text, action) segments of the file line after "name: ". `live` is the file's
    entry in FileManager.live(), if any."""
    f = m.file
    assert f is not None
    head = [(f"📎 {f.name} · {format_size(f.size)}", None), _SEP]
    state, out = f.state, m.direction == "out"
    tail: list[tuple[str, str | None]]
    if state == "preparing":
        tail = [("preparing…", None), _SEP, ("Cancel", "cancel")]
    elif state == "offered" and out:
        tail = [(f"waiting for {contact} to accept", None), _SEP, ("Cancel", "cancel")]
    elif state == "offered":
        tail = [("Accept", "accept"), _SEP, ("Decline", "decline")]
    elif state in ("sending", "receiving"):
        tail = [(f"{state} {_percent(live)}%", None), _SEP, ("Cancel", "cancel")]
    elif state == "interrupted":
        tail = [("interrupted", None), _SEP, ("Resume", "resume")]
    elif state == "not_accepted":
        tail = [("not accepted", None)]
    elif state == "failed":
        tail = [(f"failed: {f.reason}", None)]
    elif state == "done" and out:
        tail = [("sent", None)]
    elif state == "done":
        saving = live is not None and live[0] == "saving"
        tail = [(f"saving {_percent(live)}%", None)] if saving else [("Save as…", "save")]
    else:  # declined, cancelled, deleted
        tail = [(state, None)]
    return head + tail


def show_thumbnail(m: Message) -> bool:
    return m.file is not None and m.file.thumb is not None and m.file.state != "deleted"
