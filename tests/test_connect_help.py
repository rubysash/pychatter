import pytest

from chatter.connect_help import ConnectHelpDialog, connect_steps, local_ips
from chatter.help_menu import install_help_menu


def test_steps_explain_ip_port_and_whose_port():
    text = connect_steps(7000, ["192.168.1.20", "10.0.0.4"])
    assert "192.168.1.20:7000" in text
    assert "10.0.0.4:7000" in text
    assert "Start Server" in text
    assert "the port THEY set on their machine" in text
    assert "Add Connection" in text
    assert "Help > Windows Firewall Setup" in text


def test_steps_without_detected_ip_say_how_to_find_it():
    text = connect_steps(6443, [])
    assert "ipconfig" in text
    assert ":6443" in text


def test_local_ips_are_ipv4_and_not_loopback():
    for ip in local_ips():
        assert ip.count(".") == 3
        assert not ip.startswith("127.")


@pytest.fixture
def make_dialog(tk_root):
    made = []

    def make(port, ips):
        d = ConnectHelpDialog(tk_root, port, ips)
        d.withdraw()
        made.append(d)
        return d

    yield make
    for d in made:
        d.destroy()


def test_dialog_shows_steps_read_only(make_dialog):
    d = make_dialog(7000, ["192.168.1.20"])
    assert connect_steps(7000, ["192.168.1.20"]) in d.text.get("1.0", "end")
    assert str(d.text.cget("state")) == "disabled"


def test_copy_my_address(make_dialog, tk_root):
    d = make_dialog(7000, ["192.168.1.20", "10.0.0.4"])
    d.copy_button.invoke()
    assert tk_root.clipboard_get() == "192.168.1.20:7000"


def test_copy_disabled_without_ip(make_dialog):
    d = make_dialog(7000, [])
    assert str(d.copy_button.cget("state")) == "disabled"


def test_help_menu_items_in_order(tk_root):
    opened = []
    menubar = install_help_menu(tk_root, [("How to Connect…", lambda: opened.append("connect")),
                                          ("Windows Firewall Setup…", lambda: opened.append("fw"))])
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
