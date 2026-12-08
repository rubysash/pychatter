import pytest

from chatter.firewall_help import (
    DEFAULT_REMOTE,
    FirewallHelpDialog,
    netsh_commands,
    parse_port,
    valid_remote,
)


def test_netsh_commands_exact():
    allow, delete = netsh_commands(6443, "192.168.1.100")
    assert allow == (
        'netsh advfirewall firewall add rule name="PyChatter 6443 from 192.168.1.100" '
        "dir=in action=allow protocol=TCP localport=6443 remoteip=192.168.1.100"
    )
    assert delete == 'netsh advfirewall firewall delete rule name="PyChatter 6443 from 192.168.1.100"'


@pytest.mark.parametrize("text", ["192.168.1.100", "192.168.1.0/24", "10.0.0.5,10.0.0.6",
                                  "LocalSubnet", "fe80::1"])
def test_valid_remote_accepts(text):
    assert valid_remote(text)


@pytest.mark.parametrize("text", ["", "  ", "1.2.3.4 & del x", 'a"b', "1.2.3.4;x", "1.2.3.4 5.6.7.8"])
def test_valid_remote_rejects(text):
    assert not valid_remote(text)


@pytest.mark.parametrize(("text", "expected"), [("6443", 6443), ("1", 1), ("65535", 65535),
                                                ("0", None), ("65536", None), ("abc", None), ("", None)])
def test_parse_port(text, expected):
    assert parse_port(text) == expected


@pytest.fixture
def dialog(tk_root):
    d = FirewallHelpDialog(tk_root, port=7000)
    d.withdraw()
    yield d
    d.destroy()


def test_dialog_prefills_port_and_example_ip(dialog):
    assert dialog.port_entry.get() == "7000"
    assert dialog.remote_entry.get() == DEFAULT_REMOTE
    assert dialog.allow_command == netsh_commands(7000, DEFAULT_REMOTE)[0]


def test_dialog_updates_as_you_type(dialog, tk_root):
    dialog.remote_entry.delete(0, "end")
    dialog.remote_entry.insert(0, "10.1.2.3")
    tk_root.update()
    allow, delete = netsh_commands(7000, "10.1.2.3")
    assert dialog.allow_command == allow
    assert allow in dialog.output.get("1.0", "end")
    assert delete in dialog.output.get("1.0", "end")


def test_invalid_input_disables_copy_and_explains(dialog, tk_root):
    dialog.remote_entry.delete(0, "end")
    dialog.remote_entry.insert(0, "1.2.3.4 & del x")
    tk_root.update()
    assert dialog.allow_command is None
    assert str(dialog.copy_allow_button.cget("state")) == "disabled"
    assert dialog.error_label.cget("text")


def test_copy_puts_command_on_clipboard(dialog, tk_root):
    dialog.copy_allow_button.invoke()
    assert tk_root.clipboard_get() == netsh_commands(7000, DEFAULT_REMOTE)[0]
    dialog.copy_delete_button.invoke()
    assert tk_root.clipboard_get() == netsh_commands(7000, DEFAULT_REMOTE)[1]



def test_dialog_notes_firewall_rules_need_an_ip(dialog):
    from chatter.firewall_help import HOSTNAME_NOTE
    assert HOSTNAME_NOTE == ("Firewall rules need an IP; for a hostname contact use their current IP "
                             "(it may change).")
    texts = []

    def walk(widget):
        for child in widget.winfo_children():
            if child.winfo_class() in ("TLabel", "Label"):
                texts.append(str(child.cget("text")))
            walk(child)

    walk(dialog)
    assert HOSTNAME_NOTE in texts
