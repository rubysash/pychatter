import pytest

from chatter.connect_help import HELP_COLUMNS, ConnectHelpDialog, connect_steps, local_ips, usable_addresses


def test_steps_explain_ip_port_and_whose_port():
    text = connect_steps(7000, ["192.168.1.20", "10.0.0.4"], True)
    assert "192.168.1.20:7000" in text
    assert "10.0.0.4:7000" in text
    flat = " ".join(text.split())  # the copy wraps mid-phrase
    assert "Settings > Server…" in flat
    assert "Settings > Add Connection…" in flat
    assert '"Server on :7000"' in text
    assert "Your Server" not in text and "Their Connection" not in text
    assert "Send To" not in text
    assert "the port THEY set on their machine" in text
    assert "Add Connection" in text
    assert "Help > Windows Firewall Setup" in text
    assert "Set Password" in text
    assert "4. Agree on a password" in text
    assert "5. Send" in text


def test_step_one_says_whether_the_server_runs():
    running = connect_steps(7000, ["192.168.1.20"], running=True)
    assert running.startswith("1. Your server is running\n")
    assert '"Server on :7000"' in running
    off = connect_steps(7000, ["192.168.1.20"], running=False)
    assert off.startswith("1. Your server is off\n")
    assert "is running" not in off
    flat = " ".join(off.split())
    assert '"Server off" at the top shows it' in flat
    assert "Settings > Server… starts it" in flat
    assert '"Server on :7000"' in flat  # what the top shows once started on that port


def test_every_line_fits_the_dialog():
    for running in (True, False):
        for ips in ([], ["192.168.100.200"]):
            text = connect_steps(65535, ips, running)
            assert max(len(line) for line in text.splitlines()) <= HELP_COLUMNS


def test_steps_without_detected_ip_say_how_to_find_it():
    text = connect_steps(6443, [], True)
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
        d = ConnectHelpDialog(tk_root, port, ips, True)
        d.withdraw()
        made.append(d)
        return d

    yield make
    for d in made:
        d.destroy()


def test_dialog_shows_steps_read_only(make_dialog):
    d = make_dialog(7000, ["192.168.1.20"])
    assert connect_steps(7000, ["192.168.1.20"], True) in d.text.get("1.0", "end")
    assert str(d.text.cget("state")) == "disabled"


def test_copy_my_address(make_dialog, tk_root):
    d = make_dialog(7000, ["192.168.1.20", "10.0.0.4"])
    d.copy_button.invoke()
    assert tk_root.clipboard_get() == "192.168.1.20:7000"


def test_copy_disabled_without_ip(make_dialog):
    d = make_dialog(7000, [])
    assert str(d.copy_button.cget("state")) == "disabled"



def test_usable_addresses_keep_ipv4_and_global_ipv6_only():
    found = ["192.168.1.20", "127.0.0.1", "fe80::1", "fd00::1", "::1", "2600::1", "10.0.0.4", "2600::1"]
    assert usable_addresses(found) == ["192.168.1.20", "2600::1", "10.0.0.4"]
    assert usable_addresses(["fe80::1%12", "junk", "2600:1f18::5"]) == ["2600:1f18::5"]


def test_usable_addresses_skip_tunnel_and_documentation_ipv6():
    found = ["2001:0:53aa:64c:1::1", "2002:c000:204::1", "2001:db8::5", "2600::1"]
    assert usable_addresses(found) == ["2600::1"]  # not Teredo, 6to4 or documentation


def test_local_ips_are_ipv4_or_global_ipv6():
    for address in local_ips():
        assert address.count(".") == 3 or address.startswith(("2", "3"))


def test_steps_say_ip_or_hostname_and_show_ipv6_bracketed():
    text = connect_steps(7000, ["192.168.1.20", "2600::1"], True)
    assert "[2600::1]:7000" in text
    assert "192.168.1.20:7000" in text
    flat = " ".join(text.split())
    assert "their IP or hostname plus the port THEY set" in flat
    assert "enter their address and Port" in flat
    assert "IPv6 addresses can change" in flat
    assert "IPv6" not in connect_steps(7000, ["192.168.1.20"], True)


def test_every_line_fits_with_ipv6():
    text = connect_steps(65535, ["2600:1234:5678:9abc:def0:1234:5678:9abc"], False)
    assert max(len(line) for line in text.splitlines()) <= HELP_COLUMNS
