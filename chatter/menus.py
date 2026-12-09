"""The window's menu bar: Settings and Help."""
import tkinter as tk
from collections.abc import Callable

from chatter.theme import FONT_SIZES, THEME_GROUPS


class SettingsMenu(tk.Menu):
    """Add Connection…, Server…, Lock Settings…, Auto-delete…, Files…, Erase everything…, then Theme,
    Log Font Size and Connections Font Size submenus of radio items. Picking an item calls its
    callback (a radio item's with the value)."""

    def __init__(self, master: tk.Menu, *, theme: str, log_font_size: int, list_font_size: int,
                 on_add_connection: Callable[[], object], on_server: Callable[[], object],
                 on_lock_settings: Callable[[], object], on_auto_delete: Callable[[], object],
                 on_files: Callable[[], object], on_erase: Callable[[], object],
                 on_theme: Callable[[str], None], on_log_font_size: Callable[[int], None],
                 on_list_font_size: Callable[[int], None]) -> None:
        super().__init__(master, tearoff=0)
        self.theme = tk.StringVar(self, value=theme)
        self.log_font_size = tk.IntVar(self, value=log_font_size)
        self.list_font_size = tk.IntVar(self, value=list_font_size)
        self.add_command(label="Add Connection…", command=on_add_connection)
        self.add_command(label="Server…", command=on_server)
        self.add_separator()
        self.add_command(label="Lock Settings…", command=on_lock_settings)
        self.add_command(label="Auto-delete…", command=on_auto_delete)
        self.add_command(label="Files…", command=on_files)
        self.add_command(label="Erase everything…", command=on_erase)
        self.add_separator()

        self.theme_menu = tk.Menu(self, tearoff=0)
        for index, (group, entries) in enumerate(THEME_GROUPS):
            if index:
                self.theme_menu.add_separator()
            self.theme_menu.add_command(label=group, state="disabled")
            for name, label in entries:
                self.theme_menu.add_radiobutton(label=label, value=name, variable=self.theme,
                                                command=lambda: on_theme(self.theme.get()))
        self.add_cascade(label="Theme", menu=self.theme_menu)
        self.log_font_menu = self._sizes(self.log_font_size, on_log_font_size)
        self.add_cascade(label="Log Font Size", menu=self.log_font_menu)
        self.list_font_menu = self._sizes(self.list_font_size, on_list_font_size)
        self.add_cascade(label="Connections Font Size", menu=self.list_font_menu)

    def _sizes(self, variable: tk.IntVar, on_pick: Callable[[int], None]) -> tk.Menu:
        menu = tk.Menu(self, tearoff=0)
        for size in FONT_SIZES:
            menu.add_radiobutton(label=str(size), value=size, variable=variable,
                                 command=lambda: on_pick(variable.get()))
        return menu


def command_menu(master: tk.Menu, items: list[tuple[str, Callable[[], object]]]) -> tk.Menu:
    """A menu of `items` (label, command)."""
    menu = tk.Menu(master, tearoff=0)
    for label, command in items:
        menu.add_command(label=label, command=command)
    return menu


def install_menubar(root: tk.Tk, cascades: list[tuple[str, Callable[[tk.Menu], tk.Menu]]]) -> tk.Menu:
    """Give `root` a menu bar with one cascade per (label, make_menu(menubar))."""
    menubar = tk.Menu(root)
    for label, make in cascades:
        menubar.add_cascade(label=label, menu=make(menubar))
    root.config(menu=menubar)
    return menubar
