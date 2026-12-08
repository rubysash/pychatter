"""Blink a window's title to announce new messages while it is unfocused."""
import tkinter as tk

ALERT = "New Message!"
FLASH_MS = 500


class TitleFlasher:
    """`start()` alternates the title between ALERT and `title` every 500 ms
    until the window gets focus; `stop()` (bind it to <FocusIn>) ends it."""

    def __init__(self, root: tk.Tk, title: str):
        self._root = root
        self._title = title
        self._job = None

    @property
    def flashing(self) -> bool:
        return self._job is not None

    def has_focus(self) -> bool:
        # Ask Tk directly: root.focus_get() can raise KeyError for windows
        # tkinter did not create (e.g. menu clones).
        return bool(self._root.tk.call("focus"))

    def start(self) -> None:
        if not self.flashing and not self.has_focus():
            self._tick(True)

    def stop(self, _event=None) -> None:
        if self._job is not None:
            self._root.after_cancel(self._job)
            self._job = None
        self._root.title(self._title)

    def _tick(self, alert: bool) -> None:
        if self.has_focus():
            self.stop()
            return
        self._root.title(ALERT if alert else self._title)
        self._job = self._root.after(FLASH_MS, self._tick, not alert)
