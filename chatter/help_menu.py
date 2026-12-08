"""The window's Help menu."""
import tkinter as tk
from collections.abc import Callable


def install_help_menu(root: tk.Tk, items: list[tuple[str, Callable[[], object]]]) -> tk.Menu:
    """Give `root` a menu bar with a Help menu holding `items` (label, command)."""
    menubar = tk.Menu(root)
    help_menu = tk.Menu(menubar, tearoff=0)
    for label, command in items:
        help_menu.add_command(label=label, command=command)
    menubar.add_cascade(label="Help", menu=help_menu)
    root.config(menu=menubar)
    return menubar
