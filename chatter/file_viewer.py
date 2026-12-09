"""A window showing a received image at a size that fits the screen."""
import tkinter as tk
from collections.abc import Callable
from tkinter import ttk

from PIL import Image, ImageOps, ImageTk

_SCREEN_FRACTION = 0.8
_TK_MODES = ("1", "L", "P", "RGB", "RGBA")  # what ImageTk.PhotoImage takes as is


class ImageViewer(tk.Toplevel):
    """Shows `image` scaled down (never up) to fit 80% of the screen, with a Save as… button that
    calls `on_save`. Escape closes it. The image stays in memory only."""

    def __init__(self, master, title: str, image: Image.Image, on_save: Callable[[], None]):
        super().__init__(master)
        self.title(title)
        self.transient(master)
        image = ImageOps.exif_transpose(image)  # as the thumbnail is, so both show the same way
        if image.mode not in _TK_MODES:
            image = image.convert("RGBA")
        scale = min(1.0, self.winfo_screenwidth() * _SCREEN_FRACTION / image.width,
                    self.winfo_screenheight() * _SCREEN_FRACTION / image.height)
        if scale < 1.0:
            image = image.resize((max(1, int(image.width * scale)), max(1, int(image.height * scale))),
                                 Image.Resampling.LANCZOS)
        self.photo = ImageTk.PhotoImage(image, master=self)  # kept: Tk drops an unreferenced image
        ttk.Label(self, image=self.photo).pack(padx=8, pady=8)
        self.save_button = ttk.Button(self, text="Save as…", command=on_save)
        self.save_button.pack(pady=(0, 8))
        self.bind("<Escape>", lambda _e: self.close())

    def close(self) -> None:
        self.destroy()
