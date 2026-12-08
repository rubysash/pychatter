"""Help > How to Connect…: the steps for chatting with someone, with your
own IP:port ready to send them."""
import socket
import tkinter as tk
from tkinter import ttk

from chatter.theme import current_palette


def local_ips() -> list[str]:
    """This computer's IPv4 addresses (no loopback). Resolves our own host
    name only; nothing is sent over the network."""
    try:
        addresses = socket.gethostbyname_ex(socket.gethostname())[2]
    except OSError:
        return []
    return [ip for ip in addresses if ip.count(".") == 3 and not ip.startswith("127.")]


HELP_COLUMNS = 84  # the dialog's Text is this wide and does not wrap


def connect_steps(port: int, ips: list[str], running: bool) -> str:
    """The How to Connect text for your listen `port` and local `ips`; step 1
    says whether your server is `running`."""
    yours = "\n".join(f"        {ip}:{port}" for ip in ips) or (
        f"        <your IP>:{port}   (find your IP with the ipconfig command)")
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
        f"   forward port {port} on your router to this computer.\n\n"
        "3. Add their connection\n"
        "   A connection is their IP plus the port THEY set on their machine (their\n"
        "   server Port, not yours). Ask them for it. Choose Settings > Add Connection…,\n"
        "   enter their IP and Port, a Nickname if you like, pick a color, and click Add.\n\n"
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
