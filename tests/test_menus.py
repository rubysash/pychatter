from chatter.menus import SettingsMenu, command_menu, install_menubar
from chatter.theme import FONT_SIZES, THEMES


def test_menubar_help_items_in_order(tk_root):
    opened = []
    menubar = install_menubar(tk_root, [
        ("Help", lambda bar: command_menu(bar, [("How to Connect…", lambda: opened.append("connect")),
                                                ("Windows Firewall Setup…", lambda: opened.append("fw"))])),
    ])
    try:
        assert tk_root.cget("menu") == str(menubar)
        assert menubar.entrycget(0, "label") == "Help"
        help_menu = tk_root.nametowidget(menubar.entrycget(0, "menu"))
        assert [help_menu.entrycget(i, "label") for i in range(2)] == [
            "How to Connect…", "Windows Firewall Setup…"]
        help_menu.invoke(0)
        help_menu.invoke(1)
        assert opened == ["connect", "fw"]
    finally:
        tk_root.config(menu="")
        menubar.destroy()


def _radio_values(menu):
    return [menu.entrycget(i, "value") for i in range(menu.index("end") + 1)
            if menu.type(i) == "radiobutton"]


def _invoke_label(menu, label):
    """Invoke by label: Tk reads a numeric string such as "14" as an index."""
    menu.invoke(next(i for i in range(menu.index("end") + 1)
                     if menu.type(i) != "separator" and menu.entrycget(i, "label") == label))


def test_settings_menu_items_call_back(tk_root):
    calls = []
    menu = SettingsMenu(tk_root, theme="darkly", log_font_size=10, list_font_size=12,
                        on_add_connection=lambda: calls.append("add"),
                        on_server=lambda: calls.append("server"),
                        on_lock_settings=lambda: calls.append("lock"),
                        on_auto_delete=lambda: calls.append("auto-delete"),
                        on_files=lambda: calls.append("files"),
                        on_erase=lambda: calls.append("erase"),
                        on_theme=lambda name: calls.append(("theme", name)),
                        on_log_font_size=lambda size: calls.append(("log", size)),
                        on_list_font_size=lambda size: calls.append(("list", size)))
    try:
        labels = [None if menu.type(i) == "separator" else menu.entrycget(i, "label")
                  for i in range(menu.index("end") + 1)]
        assert labels == ["Add Connection…", "Server…", None, "Lock Settings…", "Auto-delete…",
                          "Files…", "Erase everything…", None, "Theme", "Log Font Size",
                          "Connections Font Size"]
        assert _radio_values(menu.theme_menu) == list(THEMES)
        assert [int(v) for v in _radio_values(menu.log_font_menu)] == list(FONT_SIZES)
        assert (menu.theme.get(), menu.log_font_size.get(), menu.list_font_size.get()) == ("darkly", 10, 12)
        for index in (0, 1, 3, 4, 5, 6):
            menu.invoke(index)
        _invoke_label(menu.theme_menu, "Flatly")
        _invoke_label(menu.log_font_menu, "14")
        _invoke_label(menu.list_font_menu, "16")
        assert calls == ["add", "server", "lock", "auto-delete", "files", "erase",
                         ("theme", "flatly"), ("log", 14), ("list", 16)]
    finally:
        menu.destroy()


def test_settings_menu_has_files_after_auto_delete(tk_root):
    calls = []
    menu = SettingsMenu(tk_root, theme="darkly", log_font_size=10, list_font_size=12,
                        on_add_connection=lambda: None, on_server=lambda: None,
                        on_lock_settings=lambda: None, on_auto_delete=lambda: None,
                        on_files=lambda: calls.append("files"), on_erase=lambda: None,
                        on_theme=lambda name: None, on_log_font_size=lambda size: None,
                        on_list_font_size=lambda size: None)
    try:
        labels = [None if menu.type(i) == "separator" else menu.entrycget(i, "label")
                  for i in range(menu.index("end") + 1)]
        assert labels[labels.index("Auto-delete…") + 1] == "Files…"
        _invoke_label(menu, "Files…")
        assert calls == ["files"]
    finally:
        menu.destroy()
