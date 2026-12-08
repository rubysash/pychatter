import pytest

from chatter.address import ADDRESS_ERROR, format_key, is_ip, normalize_address, parse_key


def test_normalize_ipv4():
    assert normalize_address(" 192.168.1.5 ") == "192.168.1.5"


def test_normalize_ipv6():
    assert normalize_address("2001:DB8:0:0::5") == "2001:db8::5"
    assert normalize_address("[2001:db8::5]") == "2001:db8::5"
    assert normalize_address("::ffff:10.0.0.8") == "10.0.0.8"


def test_normalize_hostname():
    assert normalize_address("Carl.Example.NET.") == "carl.example.net"
    assert normalize_address("localhost") == "localhost"


@pytest.mark.parametrize("bad", [
    "", "-bad.com", "bad-.com", "a..b", "under_score.com", "x" * 64 + ".com",
    "a." * 127 + "com", "fe80::1%eth0", "1.2.3.4:80", "http://x.com",
])
def test_rejects_bad_addresses(bad):
    with pytest.raises(ValueError):
        normalize_address(bad)


@pytest.mark.parametrize("address,port", [
    ("1.2.3.4", 6443), ("carl.example.net", 7000), ("2001:db8::5", 6443), ("::1", 1),
])
def test_keys_round_trip(address, port):
    assert parse_key(format_key(address, port)) == (address, port)


def test_format_key_brackets_ipv6():
    assert format_key("2001:db8::5", 6443) == "[2001:db8::5]:6443"
    assert format_key("1.2.3.4", 6443) == "1.2.3.4:6443"


@pytest.mark.parametrize("bad", ["no-port", "1.2.3.4:", "[::1]6443", "2001:db8::5:6443"])
def test_parse_key_rejects(bad):
    with pytest.raises(ValueError):
        parse_key(bad)


def test_is_ip():
    assert is_ip("1.2.3.4")
    assert is_ip("::1")
    assert not is_ip("carl.example.net")


def test_error_text():
    assert ADDRESS_ERROR == "Enter an IP address (IPv4 or IPv6) or a hostname."


@pytest.mark.parametrize("bad", ["256.1.1.1", "1.2.3", "192.168.1", "123", "0", "a.b.c.999"])
def test_rejects_numeric_last_label(bad):
    with pytest.raises(ValueError):
        normalize_address(bad)


@pytest.mark.parametrize("bad", ["h:0", "h:70000", "[::1]:99999", "h:\u0663", "[::1]:0"])
def test_parse_key_rejects_bad_port(bad):
    with pytest.raises(ValueError):
        parse_key(bad)


def test_parse_key_port_bounds():
    assert parse_key("h:1") == ("h", 1)
    assert parse_key("h:65535") == ("h", 65535)
