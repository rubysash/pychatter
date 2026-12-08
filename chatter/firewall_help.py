"""Help menu: ready-to-paste Windows Firewall (netsh) commands that let a
peer reach your server. Nothing here runs the commands; it only builds and
copies them."""
import re
import tkinter as tk
from tkinter import ttk

from chatter.config import HINT_FONT, LOG_BG, WHITE
from chatter.lock_screen import ERROR_FG

DEFAULT_REMOTE = "192.168.1.100"
# IPv4/IPv6 addresses, CIDR ranges, comma lists and netsh keywords such as
# LocalSubnet. No spaces or shell characters, so the pasted command is safe.
_REMOTE_RE = re.compile(r"[0-9A-Za-z.:/,\-]+")
REMOTE_ERROR = "Enter an IP, a range like 192.168.1.0/24, or a comma-separated list."
PORT_ERROR = "Port must be a number from 1 to 65535."


def netsh_commands(port: int, remote: str) -> tuple[str, str]:
    """The (allow, delete) commands for an inbound TCP rule from `remote` to `port`."""
    name = f"PyChatter {port} from {remote}"
    allow = (f'netsh advfirewall firewall add rule name="{name}" dir=in action=allow '
             f"protocol=TCP localport={port} remoteip={remote}")
    delete = f'netsh advfirewall firewall delete rule name="{name}"'
    return allow, delete


def valid_remote(text: str) -> bool:
    return _REMOTE_RE.fullmatch(text) is not None


def parse_port(text: str) -> int | None:
    return int(text) if text.isdigit() and 1 <= int(text) <= 65535 else None


def install_help_menu(root: tk.Tk, open_firewall_help) -> tk.Menu:
    """Give `root` a menu bar with Help > Windows Firewall Setup…"""
    menubar = tk.Menu(root)
    help_menu = tk.Menu(menubar, tearoff=0)
    help_menu.add_command(label="Windows Firewall Setup…", command=open_firewall_help)
    menubar.add_cascade(label="Help", menu=help_menu)
    root.config(menu=menubar)
    return menubar


class FirewallHelpDialog(tk.Toplevel):
    """Remote IP + port fields, the generated commands, and Copy buttons."""

    def __init__(self, master: tk.Misc, port: int) -> None:
        super().__init__(master)
        self.title("Windows Firewall Setup")
        self.transient(master)
        self.geometry(f"+{master.winfo_rootx() + 80}+{master.winfo_rooty() + 80}")
        self.allow_command: str | None = None
        self.delete_command: str | None = None
        body = ttk.Frame(self, padding=15)
        body.pack(fill="both", expand=True)
        ttk.Label(body, text="Let another computer reach your server: run the Allow command in an\n"
                             "elevated (Run as administrator) Command Prompt or PowerShell.").grid(
            row=0, column=0, columnspan=4, sticky="w")
        self.remote_entry = self._field(body, 1, 0, "Their IP:", DEFAULT_REMOTE, 22)
        self.port_entry = self._field(body, 1, 2, "Your listen port:", str(port), 8)
        self.output = tk.Text(body, height=5, width=90, wrap="word", bg=LOG_BG, fg=WHITE,
                              highlightthickness=0)
        self.output.grid(row=2, column=0, columnspan=4, pady=(10, 4), sticky="ew")
        self.error_label = tk.Label(body, text="", fg=ERROR_FG, bg=LOG_BG, font=HINT_FONT)
        self.error_label.grid(row=3, column=0, columnspan=4, sticky="w")
        buttons = ttk.Frame(body)
        buttons.grid(row=4, column=0, columnspan=4, pady=(8, 0), sticky="e")
        self.copy_allow_button = ttk.Button(buttons, text="Copy Allow Command",
                                            command=lambda: self._copy(self.allow_command))
        self.copy_allow_button.pack(side="left", padx=5)
        self.copy_delete_button = ttk.Button(buttons, text="Copy Remove Command",
                                             command=lambda: self._copy(self.delete_command))
        self.copy_delete_button.pack(side="left", padx=5)
        ttk.Button(buttons, text="Close", command=self.destroy).pack(side="left", padx=5)
        self.bind("<Escape>", lambda e: self.destroy())
        self._refresh()

    def _field(self, body: ttk.Frame, row: int, col: int, label: str, value: str,
               width: int) -> ttk.Entry:
        ttk.Label(body, text=label).grid(row=row, column=col, padx=(0, 6), pady=(10, 0), sticky="w")
        variable = tk.StringVar(self, value=value)
        variable.trace_add("write", lambda *_: self._refresh())  # typing, paste, anything
        entry = ttk.Entry(body, width=width, textvariable=variable)
        entry.variable = variable  # keep the variable alive with its entry
        entry.grid(row=row, column=col + 1, padx=(0, 15), pady=(10, 0), sticky="w")
        return entry

    def _refresh(self) -> None:
        remote, port = self.remote_entry.get().strip(), parse_port(self.port_entry.get().strip())
        error = REMOTE_ERROR if not valid_remote(remote) else PORT_ERROR if port is None else ""
        if error:
            self.allow_command = self.delete_command = None
            text = ""
        else:
            self.allow_command, self.delete_command = netsh_commands(port, remote)
            text = f"Allow:\n{self.allow_command}\n\nRemove later:\n{self.delete_command}"
        self.error_label.config(text=error)
        state = "disabled" if error else "normal"
        self.copy_allow_button.config(state=state)
        self.copy_delete_button.config(state=state)
        self.output.config(state="normal")
        self.output.delete("1.0", "end")
        self.output.insert("1.0", text)
        self.output.config(state="disabled")

    def _copy(self, command: str | None) -> None:
        if command:
            self.clipboard_clear()
            self.clipboard_append(command)
