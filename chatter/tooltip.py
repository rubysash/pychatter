"""A small borderless popup that shows text next to the mouse pointer."""
import tkinter as tk

OFFSET = 14  # px right of and below the pointer


class Tooltip:
    def __init__(self, master: tk.Misc) -> None:
        self._master = master
        self._window: tk.Toplevel | None = None
        self._label: tk.Label | None = None
        self.text: str | None = None  # what is shown now; None when hidden

    def show(self, text: str, x_root: int, y_root: int) -> None:
        if self._window is None or not self._window.winfo_exists():
            self._window = tk.Toplevel(self._master)
            self._window.withdraw()
            self._window.overrideredirect(True)
            self._window.attributes("-topmost", True)
            self._label = tk.Label(self._window, justify="left", padx=6, pady=3,
                                   relief="solid", borderwidth=1)  # ttkbootstrap themes the colors
            self._label.pack()
        self._label.configure(text=text)
        self._window.geometry(f"+{x_root + OFFSET}+{y_root + OFFSET}")
        self._window.deiconify()
        self._window.lift()
        self.text = text

    def hide(self) -> None:
        if self._window is not None and self._window.winfo_exists():
            self._window.withdraw()
        self.text = None
