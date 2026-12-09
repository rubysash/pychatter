"""The Files settings dialog and the "Send this screenshot?" question."""
import tkinter as tk
from collections.abc import Callable
from tkinter import ttk

from PIL import Image, ImageTk

from chatter.auto_delete_dialog import _AutoDeleteBase
from chatter.config import HINT_FONT
from chatter.lock_screen import ERROR_FG
from chatter.storage import MAX_AUTO_MB, MAX_DAILY_AUTO

FILES_ERROR = f"Use whole numbers: 0-{MAX_AUTO_MB} MB and 0-{MAX_DAILY_AUTO} per day."
FILES_HINT = "Bigger files, and files past the daily number, wait for Accept."
PREVIEW_MAX = 320  # px, each side


def _parse_whole(text: str, maximum: int) -> int | None:
    """The whole number in `text` (0..maximum), else None."""
    text = text.strip()
    if not (text.isascii() and text.isdigit()):
        return None
    value = int(text)
    return value if value <= maximum else None


class FilesDialog(_AutoDeleteBase):
    """Settings > Files…: the size and per-day limits for files that download without a click.
    Save checks both first and saves nothing on an error; it calls `on_save(auto_mb, daily)`."""

    def __init__(self, master: tk.Misc, auto_mb: int, daily: int,
                 on_save: Callable[[int, int], None]) -> None:
        super().__init__(master)
        self.title("Files")
        self._on_save = on_save
        body = self.body
        ttk.Label(body, text="Download automatically up to (MB)").grid(
            row=0, column=0, padx=(0, 10), pady=2, sticky="w")
        self.mb_spinbox = ttk.Spinbox(body, from_=0, to=MAX_AUTO_MB, increment=1, width=8)
        self.mb_spinbox.set(str(auto_mb))
        self.mb_spinbox.grid(row=0, column=1, pady=2, sticky="w")
        ttk.Label(body, text="Automatic downloads per contact per day").grid(
            row=1, column=0, padx=(0, 10), pady=2, sticky="w")
        self.daily_spinbox = ttk.Spinbox(body, from_=0, to=MAX_DAILY_AUTO, increment=1, width=8)
        self.daily_spinbox.set(str(daily))
        self.daily_spinbox.grid(row=1, column=1, pady=2, sticky="w")
        ttk.Label(body, text=FILES_HINT, font=HINT_FONT).grid(
            row=2, column=0, columnspan=2, pady=(6, 0), sticky="w")
        self.error_label = ttk.Label(body, text="", foreground=ERROR_FG, font=HINT_FONT)
        self.error_label.grid(row=3, column=0, columnspan=2, pady=(8, 0), sticky="w")
        self.save_button = ttk.Button(body, text="Save", command=self.save)
        self.save_button.grid(row=4, column=0, columnspan=2, pady=(10, 0), sticky="e")
        self.mb_spinbox.focus_set()

    def _fail(self) -> bool:
        self.error_label.configure(text=FILES_ERROR)
        return False

    def save(self) -> bool:
        """Save and close; False (dialog kept) when a value is out of range."""
        auto_mb = _parse_whole(self.mb_spinbox.get(), MAX_AUTO_MB)
        daily = _parse_whole(self.daily_spinbox.get(), MAX_DAILY_AUTO)
        if auto_mb is None or daily is None:
            return self._fail()
        self._on_save(auto_mb, daily)
        self.destroy()
        return True


class ScreenshotDialog(tk.Toplevel):
    """A pasted clipboard image: preview it and ask before sending. Return sends, Escape cancels."""

    def __init__(self, master: tk.Misc, name: str, image: Image.Image,
                 on_send: Callable[[], None]) -> None:
        super().__init__(master)
        self.title("Send screenshot")
        self.resizable(False, False)
        self.transient(master)
        self._on_send = on_send
        body = ttk.Frame(self, padding=15)
        body.pack(fill="both", expand=True)
        self.question_label = ttk.Label(body, text=f"Send this screenshot to {name}?")
        self.question_label.pack(anchor="w", pady=(0, 8))
        thumb = image.copy()
        thumb.thumbnail((PREVIEW_MAX, PREVIEW_MAX))
        self.preview = ImageTk.PhotoImage(thumb, master=self)  # kept: Tk drops an unreferenced image
        ttk.Label(body, image=self.preview).pack(pady=(0, 10))
        buttons = ttk.Frame(body)
        buttons.pack(anchor="e")
        self.send_button = ttk.Button(buttons, text="Send", command=self.send)
        self.send_button.pack(side="left")
        self.cancel_button = ttk.Button(buttons, text="Cancel", command=self.destroy)
        self.cancel_button.pack(side="left", padx=(8, 0))
        for sequence in ("<Return>", "<KP_Enter>"):
            self.bind(sequence, self._on_return)
        self.bind("<Escape>", lambda _e: self.destroy())

    def send(self) -> None:
        self._on_send()
        self.destroy()

    def _on_return(self, _event: tk.Event | None = None) -> str:
        self.send()
        return "break"
