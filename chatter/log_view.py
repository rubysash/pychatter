"""The chat log display: a read-only Text with colored lines and clickable links."""
import re
import tkinter as tk
import webbrowser
from collections.abc import Callable
from tkinter import ttk

from chatter.colors import is_valid_hex
from chatter.config import CONNECTION_COLORS, LOG_BG
from chatter.storage import Message

_URL_RE = re.compile(r"http[s]?://(?:[a-zA-Z]|[0-9]|[$-_@.&+]|[!*\(\),]|(?:%[0-9a-fA-F][0-9a-fA-F]))+")
_IP_RE = re.compile(r"(\d{1,3}(?:\.\d{1,3}){3})")
_NOTICE_COLOR = "#ADB5BD"
_WHITE = "#FFFFFF"
_NEAR_TOP = 0.1
_EXPANDED_LIMIT = 500


class LogView(ttk.Frame):
    def __init__(self, parent, on_ip_click: Callable[[str], None],
                 on_need_more: Callable[[], None] | None = None):
        super().__init__(parent)
        self._on_ip_click = on_ip_click
        self._on_need_more = on_need_more
        self.limit = 100
        self._last_key = None

        self.text = tk.Text(self, wrap="word", state="disabled", bg=LOG_BG, fg=_WHITE,
                            highlightthickness=0, cursor="arrow")
        self.scrollbar = ttk.Scrollbar(self, orient="vertical", command=self.text.yview)
        self.text["yscrollcommand"] = self.scrollbar.set
        self.text.grid(row=0, column=0, sticky="nsew")
        self.scrollbar.grid(row=0, column=1, sticky="ns")
        self.grid_rowconfigure(0, weight=1)
        self.grid_columnconfigure(0, weight=1)

        self.text.tag_configure("own", foreground=_WHITE, font="TkDefaultFont 10 bold")
        self.text.tag_configure("notice", foreground=_NOTICE_COLOR)
        self.text.tag_configure("hyperlink", font="TkDefaultFont 10 bold", underline=1)
        self.text.bind("<Button-1>", self._on_click)
        self.scrollbar.bind("<ButtonRelease-1>", self._on_scrollbar_release)

    def show(self, messages: list[Message], colors: dict[str, str]) -> bool:
        """Redraw if the messages or colors changed. Returns True when it redrew."""
        key = (tuple(m.id for m in messages), tuple(sorted(colors.items())))
        if key == self._last_key:
            return False
        self._last_key = key

        self.text.update_idletasks()  # settle layout so yview() is current
        at_bottom = self.text.yview()[1] == 1.0
        top = self.text.yview()[0]
        ip_colors = {k.split(":")[0]: c for k, c in colors.items()}

        self.text["state"] = "normal"
        self.text.delete("1.0", "end")
        for m in messages:
            color = colors.get(f"{m.ip}:{m.port}") or ip_colors.get(m.ip)
            resolved = color if is_valid_hex(color) else CONNECTION_COLORS.get(color, _WHITE)
            self.text.tag_configure(resolved, foreground=resolved)
            self.text.insert("end", f"{m.timestamp} {m.ip}: ", resolved)
            suffix = " (FAILED)" if m.status == "failure" else ""
            self.text.insert("end", f"{m.text}{suffix}\n", "own" if m.direction == "out" else resolved)
        self._tag_links()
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

    def clear(self) -> None:
        self._last_key = None
        self.text["state"] = "normal"
        self.text.delete("1.0", "end")
        self.text["state"] = "disabled"

    def _tag_links(self) -> None:
        content = self.text.get("1.0", "end")
        for m in _URL_RE.finditer(content):
            self.text.tag_add("hyperlink", f"1.0+{m.start()}c", f"1.0+{m.end()}c")

    def _on_click(self, event) -> None:
        index = self.text.index(f"@{event.x},{event.y}")
        line = self.text.get(f"{index} linestart", f"{index} lineend")
        if "hyperlink" in self.text.tag_names(index):
            for m in _URL_RE.finditer(line):
                webbrowser.open(m.group(0))
                return
        ip = _IP_RE.search(line)
        self._on_ip_click(ip.group(1) if ip else "")

    def _on_scrollbar_release(self, _event) -> None:
        if self.text.yview()[0] < _NEAR_TOP:
            self.limit = _EXPANDED_LIMIT
            if self._on_need_more:
                self._on_need_more()
