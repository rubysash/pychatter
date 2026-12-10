"""The chat log display: a read-only Text with colored lines and clickable links."""
import re
import tkinter as tk
import webbrowser
from collections.abc import Callable
from tkinter import font as tkfont
from tkinter import ttk

from PIL import ImageTk

from chatter.address import format_key
from chatter.colors import is_valid_hex
from chatter.config import CONNECTION_COLORS
from chatter.file_line import describe, show_thumbnail
from chatter.storage import Message
from chatter.theme import DEFAULT_FONT_SIZE, Palette, current_palette
from chatter.thumbs import load_thumbnail
from chatter.tooltip import Tooltip

_URL_RE = re.compile(r"http[s]?://(?:[a-zA-Z]|[0-9]|[$-_@.&+]|[!*\(\),]|(?:%[0-9a-fA-F][0-9a-fA-F]))+")
_MSG_TAG = re.compile(r"msg(\d+)")
_NEAR_TOP = 0.1
_EXPANDED_LIMIT = 500
_SUFFIXES = {"failure": " (FAILED)", "unencrypted": "  (not encrypted)"}
MATCH_TAG = "match"
KEEP_TAG = "keep"
KEEP_MARK = "★ "
KEEP_LABEL = "Keep (never auto-delete)"
DELETE_FILE_LABEL = "Delete file"
DELETE_MESSAGE_LABEL = "Delete message…"
FILE_ACTION_TAG = "fileaction"
VIEW_ACTION = "view"
_ACTION_PREFIX = "fa:"
_CLIP = "📎 "  # how a file line's description starts (file_line.describe)
_THUMB_INDENT = "    "
# Search matches: dark text on amber, readable on every theme (contrast about 13:1).
_MATCH_BG = "#F2CC60"
_MATCH_FG = "#000000"
_UNDECRYPTED_KNOWN = "[invalid decryption, right-click the user]"
# Also shown when the sender is a hostname contact whose lookup failed, or several contacts share the IP.
_UNDECRYPTED_UNKNOWN = ("[invalid decryption, add this IP as a connection or set the right password for "
                        "this contact]")


class LogView(ttk.Frame):
    """Each line reads "name: text" (outgoing: "→ name: text"), where name is the
    contact's nickname, else the message's peer (the contact's address, or the
    sender IP). Hovering a name shows the message's timestamp and IP (where it
    came from). Clicking a message calls `on_peer_click(peer)`."""

    def __init__(self, parent, on_peer_click: Callable[[str], None],
                 on_need_more: Callable[[], None] | None = None,
                 on_keep: Callable[[Message, bool], None] | None = None,
                 on_file_action: Callable[[Message, str], None] | None = None,
                 on_delete_file: Callable[[Message], None] | None = None,
                 on_delete_messages: Callable[[list[Message]], None] | None = None):
        super().__init__(parent)
        self._on_delete_messages = on_delete_messages
        self._on_peer_click = on_peer_click
        self._on_need_more = on_need_more
        self._on_keep = on_keep
        self._on_file_action = on_file_action
        self._on_delete_file = on_delete_file
        self._thumbs: dict[str, ImageTk.PhotoImage] = {}  # by file id; Tk drops unreferenced images
        self._menu: tk.Menu | None = None
        self.limit = 100
        self._last_key = None
        self._messages: list[Message] = []
        self.palette = current_palette()
        self.font = tkfont.Font(self, **tkfont.nametofont("TkDefaultFont").actual())
        self.font.configure(size=DEFAULT_FONT_SIZE)
        self._bold = tkfont.Font(self, **self.font.actual())
        self._bold.configure(weight="bold")
        self.tooltip = Tooltip(self)
        self._match_length = tk.IntVar(self)  # Text.search reports each match's length here

        self.text = tk.Text(self, wrap="word", state="disabled", font=self.font,
                            highlightthickness=0, cursor="arrow")
        self.scrollbar = ttk.Scrollbar(self, orient="vertical", command=self.text.yview)
        self.text["yscrollcommand"] = self.scrollbar.set
        self.text.grid(row=0, column=0, sticky="nsew")
        self.scrollbar.grid(row=0, column=1, sticky="ns")
        self.grid_rowconfigure(0, weight=1)
        self.grid_columnconfigure(0, weight=1)

        self.text.tag_configure("own", font=self._bold)
        self.text.tag_configure("hyperlink", font=self._bold, underline=1)
        self.text.tag_configure(MATCH_TAG, background=_MATCH_BG, foreground=_MATCH_FG)
        self.text.tag_configure(FILE_ACTION_TAG, font=self._bold, underline=1)
        self.set_palette(self.palette)
        self.text.bind("<Button-1>", self._on_click)
        self.text.bind("<Button-3>", self._on_right_click)
        self.text.bind("<Motion>", self._on_motion)
        self.text.bind("<Leave>", lambda e: self.tooltip.hide())
        self.scrollbar.bind("<ButtonRelease-1>", self._on_scrollbar_release)

    def set_palette(self, palette: Palette) -> None:
        """Recolor for a new theme; the next show() redraws."""
        self.palette = palette
        self.text.configure(bg=palette.bg, fg=palette.fg, selectbackground=palette.select_bg)
        self.text.tag_configure("own", foreground=palette.fg)
        self.text.tag_configure("notice", foreground=palette.muted)
        self.text.tag_configure(KEEP_TAG, foreground=palette.fg)
        self._last_key = None

    def set_font_size(self, size: int) -> None:
        self.font.configure(size=size)
        self._bold.configure(size=size)

    def show(self, messages: list[Message], colors: dict[str, str],
             names: dict[str, str] | None = None, addresses: dict[str, str] | None = None,
             highlight: str = "", live: dict[str, tuple[str, int]] | None = None) -> bool:
        """Redraw if the messages, colors, nicknames, addresses or highlight changed. Returns
        True when it redrew. `colors`, `names` and `addresses` (each connection's saved address,
        in id order) are keyed by connection key; a message is drawn as the contact whose key
        is its peer and port, else the first contact with its peer address, else as the
        bare address. Keys are never parsed: without `addresses` there is no address fallback.
        Every occurrence of `highlight` (case ignored) in a message's text gets the match tag.
        `live` is FileManager.live(): file id -> (phase, percent) for the transfers in progress."""
        names, addresses, live = names or {}, addresses or {}, live or {}
        key = (tuple(m.id for m in messages), tuple(sorted(colors.items())), tuple(sorted(names.items())),
               tuple(addresses.items()), highlight, tuple(m.keep for m in messages),
               tuple((m.file.state, m.file.reason) if m.file else None for m in messages),
               tuple(sorted(live.items())))
        if key == self._last_key:
            return False
        self._last_key = key
        self.tooltip.hide()

        self.text.update_idletasks()  # settle layout so yview() is current
        at_bottom = self.text.yview()[1] == 1.0
        top = self.text.yview()[0]
        address_colors = _by_address(colors, addresses)
        address_names = _by_address(names, addresses)

        self.text["state"] = "normal"
        self.text.delete("1.0", "end")
        for tag in self.text.tag_names():
            if _MSG_TAG.fullmatch(tag):
                self.text.tag_delete(tag)
        self._messages = list(messages)
        for i, m in enumerate(messages):
            peer = m.peer or m.ip
            conn = format_key(peer, m.port)
            color = colors.get(conn) or address_colors.get(peer)
            ink = self.palette.ink(color if is_valid_hex(color) else CONNECTION_COLORS.get(color))
            self.text.tag_configure(ink, foreground=ink)
            name = names.get(conn) or address_names.get(peer) or peer
            arrow = "→ " if m.direction == "out" else ""
            msg_tag = f"msg{i}"
            if m.keep:
                self.text.insert("end", KEEP_MARK, (KEEP_TAG, msg_tag))
            self.text.insert("end", f"{arrow}{name}", (ink, "name", msg_tag), ": ", (ink, msg_tag))
            if m.file is not None:
                self._insert_file_line(m, name, ink, msg_tag, highlight, live.get(m.file.id))
                continue
            text, suffix = m.text, _SUFFIXES.get(m.status, "")
            if m.status == "undecrypted":
                known = conn in colors or peer in address_colors
                text = _UNDECRYPTED_KNOWN if known else _UNDECRYPTED_UNKNOWN
            body = "own" if m.direction == "out" else ink
            start = self.text.index("end-1c")
            self.text.insert("end", text, (body, msg_tag))
            if highlight and m.status != "undecrypted":  # the message's own text, not a placeholder
                self._tag_matches(highlight, start, self.text.index("end-1c"))
            self.text.insert("end", suffix, (body, msg_tag), "\n", ())
        self._tag_links()
        self.text.tag_raise(MATCH_TAG)  # over the sender colors created above
        self.text["state"] = "disabled"

        self.text.update_idletasks()
        if at_bottom:
            self.text.yview_moveto(1.0)
        else:
            self.text.yview_moveto(top)
        return True

    def append_notice(self, text: str) -> None:
        """Append a grey status line (lasts until the next redraw)."""
        self.text["state"] = "normal"
        self.text.insert("end", text + "\n", "notice")
        self.text["state"] = "disabled"
        self.text.see("end")

    def _insert_file_line(self, m: Message, contact: str, ink: str, msg_tag: str, highlight: str,
                          live: tuple[str, int] | None) -> None:
        """The rest of a file message's line, after "name: ": its description with clickable
        actions, then the thumbnail on a line of its own."""
        assert m.file is not None
        clip_and_name = _CLIP + m.file.name
        for i, (text, action) in enumerate(describe(m, contact, live)):
            tags = (ink, msg_tag) if action is None else (ink, msg_tag, FILE_ACTION_TAG, f"fa:{action}")
            if i == 0 and text.startswith(clip_and_name):  # "📎 name · size": only the name is searched
                # Inserted in parts so Tk gives the name's indices: Tk 8.6 may count the astral 📎
                # as two characters where Python counts one.
                self.text.insert("end", _CLIP, tags)
                name_start = self.text.index("end-1c")
                self.text.insert("end", m.file.name, tags)
                name_end = self.text.index("end-1c")
                self.text.insert("end", text[len(clip_and_name):], tags)
                if highlight:
                    self._tag_matches(highlight, name_start, name_end)
            else:
                self.text.insert("end", text, tags)
        photo = self._thumbnail(m) if show_thumbnail(m) else None
        if photo is not None:
            self.text.insert("end", "\n" + _THUMB_INDENT, (msg_tag,))
            start = self.text.index("end-1c")
            self.text.image_create("end-1c", image=photo, padx=2, pady=2)
            self.text.tag_add(f"fa:{VIEW_ACTION}", start, "end-1c")
            self.text.tag_add(msg_tag, start, "end-1c")
        self.text.insert("end", "\n", ())

    def _thumbnail(self, m: Message) -> ImageTk.PhotoImage | None:
        """The offer's thumbnail as a Tk image (cached by file id), None if it can't be decoded."""
        assert m.file is not None and m.file.thumb is not None
        photo = self._thumbs.get(m.file.id)
        if photo is None:
            image = load_thumbnail(m.file.thumb)
            if image is None:
                return None
            photo = self._thumbs[m.file.id] = ImageTk.PhotoImage(image, master=self.text)
        return photo

    def clear(self) -> None:
        self._thumbs.clear()
        self._last_key = None
        self.text["state"] = "normal"
        self.text.delete("1.0", "end")
        self.text["state"] = "disabled"

    def _tag_matches(self, needle: str, start: str, end: str) -> None:
        """Tag every occurrence of `needle` (case ignored) between the indices `start` and `end`.
        Tk does the searching, so its index arithmetic matches the text (emoji included)."""
        index = self.text.search(needle, start, stopindex=end, nocase=True, count=self._match_length)
        while index:
            after = f"{index}+{self._match_length.get()}c"
            if self.text.compare(after, ">", end):  # Tk lets a match run past stopindex; later ones would too
                break
            self.text.tag_add(MATCH_TAG, index, after)
            index = self.text.search(needle, after, stopindex=end, nocase=True, count=self._match_length)

    def _tag_links(self) -> None:
        content = self.text.get("1.0", "end")
        for m in _URL_RE.finditer(content):
            self.text.tag_add("hyperlink", f"1.0+{m.start()}c", f"1.0+{m.end()}c")

    def message_at(self, x: int, y: int) -> tuple[Message | None, tuple[str, ...]]:
        """The message drawn at widget point (x, y), and the tags there."""
        tags = self.text.tag_names(self.text.index(f"@{x},{y}"))
        for tag in tags:
            if (match := _MSG_TAG.fullmatch(tag)) and int(match.group(1)) < len(self._messages):
                return self._messages[int(match.group(1))], tags
        return None, tags

    def _on_click(self, event) -> None:
        index = self.text.index(f"@{event.x},{event.y}")
        if "hyperlink" in self.text.tag_names(index):
            line = self.text.get(f"{index} linestart", f"{index} lineend")
            for m in _URL_RE.finditer(line):
                webbrowser.open(m.group(0))
                return
        message, tags = self.message_at(event.x, event.y)
        for tag in tags:
            if message is not None and tag.startswith(_ACTION_PREFIX):
                if self._on_file_action:
                    self._on_file_action(message, tag[len(_ACTION_PREFIX):])
                return
        self._on_peer_click((message.peer or message.ip) if message else "")

    def covered_messages(self, index: str) -> list[Message]:
        """The messages a right-click at `index` acts on: when the highlight touches a message and
        `index` lies inside it, every message any part of it touches, in log order; otherwise the
        message at `index`. Notice lines and messages without an id are left out."""
        ranges = self.text.tag_ranges("sel")
        if ranges:
            first, last = str(ranges[0]), str(ranges[1])
            touched = [m for i, m in enumerate(self._messages) if self._touches(f"msg{i}", first, last)]
            if touched and self.text.compare(first, "<=", index) and self.text.compare(index, "<", last):
                return [m for m in touched if m.id is not None]
        tags = self.text.tag_names(index)
        for tag in tags:
            if (match := _MSG_TAG.fullmatch(tag)) and int(match.group(1)) < len(self._messages):
                message = self._messages[int(match.group(1))]
                return [message] if message.id is not None else []
        return []

    def _touches(self, tag: str, first: str, last: str) -> bool:
        """Whether `tag` is on any character between the indices `first` and `last`."""
        return tag in self.text.tag_names(first) or bool(self.text.tag_nextrange(tag, first, last))

    def message_menu(self, message: Message, covered: list[Message] | None = None) -> tk.Menu:
        """The right-click menu of a message: the Keep (never auto-delete) checkbutton, for a file
        message Delete file (not once it is deleted), and Delete message(s) for the `covered`
        messages (default: just this one), counting those not marked Keep."""
        covered = [message] if covered is None else covered
        if self._menu is not None:
            self._menu.destroy()
        menu = self._menu = tk.Menu(self.text, tearoff=0)
        keep = tk.BooleanVar(menu, value=message.keep)
        menu.add_checkbutton(label=KEEP_LABEL, variable=keep,
                             command=lambda: self._on_keep and self._on_keep(message, keep.get()))
        if message.file is not None:
            deleted = message.file.state == "deleted"
            menu.add_command(label=DELETE_FILE_LABEL, state="disabled" if deleted else "normal",
                             command=lambda: self._on_delete_file and self._on_delete_file(message))
        deletable = sum(not m.keep for m in covered)
        menu.add_command(label=delete_messages_label(deletable), state="normal" if deletable else "disabled",
                         command=lambda: self._on_delete_messages and self._on_delete_messages(covered))
        return menu

    def _on_right_click(self, event) -> None:
        message, _tags = self.message_at(event.x, event.y)
        covered = self.covered_messages(self.text.index(f"@{event.x},{event.y}"))
        if message is None or message.id is None or not covered:
            return
        menu = self.message_menu(message, covered)
        try:
            menu.tk_popup(event.x_root, event.y_root)
        finally:
            menu.grab_release()

    def _on_motion(self, event) -> None:
        message, tags = self.message_at(event.x, event.y)
        if message is None or "name" not in tags:
            self.tooltip.hide()
            return
        text = f"{message.timestamp}  ·  {message.ip}"
        if self.tooltip.text != text:
            self.tooltip.show(text, event.x_root, event.y_root)

    def _on_scrollbar_release(self, _event) -> None:
        if self.text.yview()[0] < _NEAR_TOP:
            self.limit = _EXPANDED_LIMIT
            if self._on_need_more:
                self._on_need_more()


def delete_messages_label(count: int) -> str:
    """The menu item for deleting `count` (not kept) messages."""
    return DELETE_MESSAGE_LABEL if count < 2 else f"Delete {count} messages…"


def _by_address(by_key: dict[str, str], addresses: dict[str, str]) -> dict[str, str]:
    """The first value (in `addresses` order) for each saved address of a dict keyed by
    connection key."""
    result: dict[str, str] = {}
    for key, address in addresses.items():
        if key in by_key:
            result.setdefault(address, by_key[key])
    return result
