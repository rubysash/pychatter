"""Address rules and connection keys (IPv4, IPv6, DNS hostname). Pure: no DB or GUI access."""
import ipaddress
import re

ADDRESS_ERROR = "Enter an IP address (IPv4 or IPv6) or a hostname."

_LABEL_RE = re.compile(r"[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?")
_PORT_RE = re.compile(r"[0-9]+")
_BRACKET_KEY_RE = re.compile(r"\[([^\]]+)\]:([0-9]+)")


def _parse_ip(text: str) -> ipaddress.IPv4Address | ipaddress.IPv6Address | None:
    if "%" in text:  # zone ids (fe80::1%eth0) are not supported
        return None
    try:
        return ipaddress.ip_address(text)
    except ValueError:
        return None


def is_ip(address: str) -> bool:
    """True if `address` is a literal IPv4 or IPv6 address."""
    return _parse_ip(address) is not None


def normalize_address(text: str) -> str:
    """Canonical form of an IPv4/IPv6 address or hostname; raises ValueError if invalid."""
    text = text.strip()
    if text.startswith("[") and text.endswith("]"):
        text = text[1:-1].strip()
    ip = _parse_ip(text)
    if ip is not None:
        if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
            return str(ip.ipv4_mapped)
        return str(ip)
    host = text.lower().removesuffix(".")
    labels = host.split(".")
    # An all-digit last label is never a valid TLD (RFC 3696): it is a mistyped IPv4 address or a number.
    if (host and len(host) <= 253 and not labels[-1].isdigit()
            and all(_LABEL_RE.fullmatch(label) for label in labels)):
        return host
    raise ValueError(ADDRESS_ERROR)


def format_key(address: str, port: int) -> str:
    """'host:port', with an IPv6 address in brackets. `address` must already be normalized."""
    if ":" in address:
        return f"[{address}]:{port}"
    return f"{address}:{port}"


def parse_key(key: str) -> tuple[str, int]:
    """Inverse of format_key; raises ValueError on a malformed key.

    For new keys only. Never call it on a key that came from storage: rows saved by
    2.3.1 and older were not validated ("MyPC", "my host", port 70000), so their keys
    may not parse or may parse to another key. Use the saved address and port instead."""
    m = _BRACKET_KEY_RE.fullmatch(key)
    if m:
        address, port = m.group(1), m.group(2)
    else:
        address, sep, port = key.rpartition(":")
        if not sep or ":" in address or not _PORT_RE.fullmatch(port):
            raise ValueError(f"Malformed connection key: {key!r}")
    if not 1 <= int(port) <= 65535:
        raise ValueError(f"Malformed connection key: {key!r}")
    return normalize_address(address), int(port)
