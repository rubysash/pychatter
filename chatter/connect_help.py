"""Help > How to Connect…: the steps for chatting with someone, with your
own IP:port ready to send them."""
import ipaddress
import socket
import tkinter as tk
from tkinter import ttk

from chatter.theme import current_palette

_GLOBAL_V6 = ipaddress.ip_network("2000::/3")  # global unicast: not loopback, fe80::/10 or fc00::/7
# Inside 2000::/3 but no use to give someone (listed here too, in case an older Python's
# is_global doesn't know them): Teredo and 6to4 tunnels, and the documentation range.
_NOT_YOURS_V6 = tuple(ipaddress.ip_network(n) for n in ("2001::/32", "2002::/16", "2001:db8::/32"))


def _is_global_v6(address: ipaddress.IPv6Address) -> bool:
    return (address.is_global and address in _GLOBAL_V6
            and not any(address in net for net in _NOT_YOURS_V6))


def usable_addresses(found: list[str]) -> list[str]:
    """The addresses worth giving someone: IPv4 (no loopback) and global IPv6, once each."""
    keep: list[str] = []
    for text in found:
        try:
            address = ipaddress.ip_address(text.split("%")[0])
        except ValueError:
            continue
        ok = not address.is_loopback if address.version == 4 else _is_global_v6(address)
        shown = str(address)
        if ok and shown not in keep:
            keep.append(shown)
    return keep


def local_ips() -> list[str]:
    """This computer's IPv4 and global IPv6 addresses. Resolves our own host
    name only; nothing is sent over the network."""
    try:
        found = [info[4][0] for info in socket.getaddrinfo(socket.gethostname(), None)]
    except OSError:
        return []
    return usable_addresses(found)


def _with_port(address: str, port: int) -> str:
    return f"[{address}]:{port}" if ":" in address else f"{address}:{port}"


HELP_COLUMNS = 84  # the dialog's Text is this wide and does not wrap


def connect_steps(port: int, ips: list[str], running: bool) -> str:
    """The How to Connect text for your listen `port` and local `ips`; step 1
    says whether your server is `running`."""
    yours = "\n".join(f"        {_with_port(ip, port)}" for ip in ips) or (
        f"        <your IP>:{port}   (find your IP with the ipconfig command)")
    v6note = ("   IPv6 addresses can change; a hostname that follows you is more reliable.\n"
              if any(":" in ip for ip in ips) else "")
    if running:
        server = (
            "1. Your server is running\n"
            f"   It starts when you unlock. \"Server on :{port}\" at the top shows it; Settings >\n"
            "   Server… changes the port or stops it.\n\n")
    else:
        server = (
            "1. Your server is off\n"
            "   \"Server off\" at the top shows it. Settings > Server… starts it; started on\n"
            f"   port {port}, the top shows \"Server on :{port}\".\n\n")
    return (
        server +
        "2. Tell the other person how to reach you\n"
        "   Send them your IP address and your listen port:\n"
        f"{yours}\n"
        "   If they aren't on your local network, give them your public IP instead and\n"
        f"   forward port {port} on your router to this computer.\n"
        f"{v6note}\n"
        "3. Add their connection\n"
        "   A connection is their IP or hostname plus the port THEY set on their machine\n"
        "   (their server Port, not yours). Ask them for it. Choose\n"
        "   Settings > Add Connection…, enter their address and Port, a Nickname if you\n"
        "   like, pick a color, and click Add.\n\n"
        "4. Agree on a password\n"
        "   Pick a password together (in person or by phone, not over this chat), then\n"
        "   right-click them and choose Set Password…. Until you both have it, their row\n"
        "   flashes red.\n\n"
        "5. Send\n"
        "   Click them in the Connections list (or click one of their messages), type,\n"
        "   and press Enter. \"To:\" under the message box shows who it goes to.\n\n"
        "Messages not arriving? Each of you must allow your own listen port through\n"
        "Windows Firewall: Help > Windows Firewall Setup…"
    )


class ConnectHelpDialog(tk.Toplevel):
    """The steps, read-only, plus a button that copies your IP:port."""

    def __init__(self, master: tk.Misc, port: int, ips: list[str], running: bool) -> None:
        super().__init__(master)
        self.title("How to Connect")
        self.transient(master)
        self.geometry(f"+{master.winfo_rootx() + 80}+{master.winfo_rooty() + 80}")
        body = ttk.Frame(self, padding=15)
        body.pack(fill="both", expand=True)
        steps = connect_steps(port, ips, running)
        palette = current_palette()
        self.text = tk.Text(body, width=HELP_COLUMNS, height=steps.count("\n") + 2, wrap="none",
                            bg=palette.bg, fg=palette.fg, highlightthickness=0)
        self.text.insert("1.0", steps)
        self.text.config(state="disabled")
        self.text.pack(fill="both", expand=True)
        buttons = ttk.Frame(body)
        buttons.pack(anchor="e", pady=(10, 0))
        address = f"{ips[0]}:{port}" if ips else ""
        self.copy_button = ttk.Button(buttons, text="Copy My IP:Port",
                                      command=lambda: self._copy(address),
                                      state="normal" if address else "disabled")
        self.copy_button.pack(side="left", padx=5)
        ttk.Button(buttons, text="Close", command=self.destroy).pack(side="left", padx=5)
        self.bind("<Escape>", lambda e: self.destroy())

    def _copy(self, text: str) -> None:
        self.clipboard_clear()
        self.clipboard_append(text)
