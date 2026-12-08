"""The chat window: builds the UI and ties it to storage, network and sound."""
import sqlite3
import sys
import tkinter as tk
from tkinter import messagebox, simpledialog, ttk

import ttkbootstrap as tb

from chatter.config import APP_TITLE, DEFAULT_PORT
from chatter.connect_help import ConnectHelpDialog, local_ips
from chatter.connection_form import ConnectionForm
from chatter.connection_list import ConnectionList
from chatter.connections import Connections
from chatter.dialogs import Dialogs
from chatter.firewall_help import FirewallHelpDialog, parse_port
from chatter.keyring import KeyRing
from chatter.lock_screen import LockScreen
from chatter.lock_settings import LockSettingsDialog
from chatter.log_view import LogView
from chatter.menus import SettingsMenu, command_menu, install_menubar
from chatter.messaging import MessageEvents
from chatter.network import ChatServer
from chatter.server_panel import ServerPanel
from chatter.sound import Sounds
from chatter.storage import ChatStore, Message
from chatter.theme import Preferences, apply_theme, current_palette
from chatter.title_flasher import TitleFlasher
from chatter.widgets import MessageInput

DRAIN_MS = 100
POLL_MS = 1000
SEND_JOIN_SECONDS = 5.0  # network.send_message's own timeout
HEADING_FONT = ("Helvetica", 12, "bold")
LOCK_KEYS = ("<Control-l>", "<Control-L>")  # Caps Lock gives the capital
ROOT_BINDINGS = ("<Return>", "<KP_Enter>", "<FocusIn>", *LOCK_KEYS)


class ChatApp:
    """The main window.

    Threading: the server and send threads only put events on `self.events`
    (see chatter.messaging). `_drain_events` runs every 100 ms on the Tk
    thread and does all the DB writes and widget updates for them."""

    def __init__(self, root: tb.Window, store: ChatStore, sounds: Sounds):
        self.root = root
        self.store = store
        self.sounds = sounds
        self.events = MessageEvents(KeyRing())
        self.server = ChatServer(self.events.received, self.events.server_error)
        self.flasher = TitleFlasher(root, APP_TITLE)
        self.dialogs = Dialogs()
        self.prefs = Preferences(store)
        self.target: str | None = None  # "ip:port" that Send goes to
        self.connections = Connections(
            store, on_added=self._on_connection_added, on_deleted=self._on_connection_deleted,
            on_changed=self._on_connection_changed, is_locked=lambda: self.lock.is_locked)
        self.connections.repair_colors()
        apply_theme(self.prefs.theme)  # before any widget exists
        self._build()
        self.connections.attach(self.connection_list, self.connection_form)
        self.connections.reload()
        self.set_log_font_size(self.prefs.log_font_size)
        self.set_list_font_size(self.prefs.list_font_size)
        self.select_log_filter(None)
        self._drain_job = root.after(DRAIN_MS, self._drain_events)
        self._poll_job = root.after(POLL_MS, self._poll)  # the only poll loop (F5)

    # Building
    def _build(self) -> None:
        root = self.root
        root.title(APP_TITLE)
        root.geometry("1000x800")
        root.minsize(820, 560)

        # Two columns sharing rows, so both sides line up:
        #   row 0: "Connections" heading | "Logs for: ..." + log controls
        #   row 1: connection list       | log + message input
        #   row 2: "Your Server" group   | "Their Connection" group (one row each)
        frame = self.main_frame = ttk.Frame(root)
        frame.grid(row=0, column=0, sticky="nsew")
        root.grid_rowconfigure(0, weight=1)
        root.grid_columnconfigure(0, weight=1)
        frame.grid_rowconfigure(1, weight=1)
        frame.grid_columnconfigure(1, weight=1)
        self._build_connections_panel(frame)
        self._build_log_panel(frame)
        self._build_server_group(frame)
        self._build_connection_group(frame)
        # Unlocked until main() calls lock.start(); locking closes any open dialog.
        self.lock = LockScreen(root, frame, self.store, on_lock=self.dialogs.close_all)
        self.menubar = install_menubar(root, [
            ("Settings", self._make_settings_menu),
            ("Help", lambda bar: command_menu(bar, [("How to Connect…", self.open_connect_help),
                                                    ("Windows Firewall Setup…", self.open_firewall_help)])),
        ])
        self._bind_keys()

    def _build_connections_panel(self, frame: ttk.Frame) -> None:
        ttk.Label(frame, text="Connections", font=HEADING_FONT).grid(
            row=0, column=0, padx=(10, 5), pady=(10, 5), sticky="w")
        self.connection_list = ConnectionList(frame, self.select_log_filter, self.set_connection_color,
                                              on_rename=self.rename_connection,
                                              on_delete=self.delete_connection)
        self.connection_list.grid(row=1, column=0, padx=(10, 5), sticky="nsew")

    def _build_log_panel(self, frame: ttk.Frame) -> None:
        header = ttk.Frame(frame)
        header.grid(row=0, column=1, padx=(5, 10), pady=(10, 5), sticky="ew")
        header.lower(self.connection_list)  # Tab order: Delete Logs, Freeze, Lock, then the list
        self.log_heading = ttk.Label(header, text="Logs for: All Messages", font=HEADING_FONT)
        self.log_heading.pack(side="left", padx=(0, 15))
        ttk.Button(header, text="Delete Logs", command=self.delete_logs).pack(side="left", padx=5)
        self.freeze = tk.BooleanVar(self.root, value=False)
        self._freeze_trace = self.freeze.trace_add("write", self._on_freeze_changed)
        ttk.Checkbutton(header, text="Freeze", variable=self.freeze).pack(side="left", padx=5)
        ttk.Button(header, text="Lock", command=lambda: self.lock.lock()).pack(side="left", padx=5)

        body = ttk.Frame(frame)
        body.grid(row=1, column=1, padx=(5, 10), sticky="nsew")
        body.grid_rowconfigure(0, weight=1)
        body.grid_columnconfigure(0, weight=1)
        self.log_view = LogView(body, self._on_log_ip_click, on_need_more=self.refresh)
        self.log_view.grid(row=0, column=0, sticky="nsew")
        self.message_input = MessageInput(body, self.send)
        self.message_input.grid(row=1, column=0, columnspan=2, pady=(8, 0), sticky="ew")

    def _build_server_group(self, frame: ttk.Frame) -> None:
        self.server_panel = ServerPanel(frame, self.server, self.log_view.append_notice)
        self.server_panel.grid(row=2, column=0, padx=(10, 5), pady=10, sticky="nsew")

    def _build_connection_group(self, frame: ttk.Frame) -> None:
        self.connection_form = ConnectionForm(frame, self.connections.next_free_color(),
                                              self.add_connection)
        self.connection_form.grid(row=2, column=1, padx=(5, 10), pady=10, sticky="nsew")

    def _make_settings_menu(self, menubar: tk.Menu) -> SettingsMenu:
        self.settings_menu = SettingsMenu(
            menubar, theme=self.prefs.theme, log_font_size=self.prefs.log_font_size,
            list_font_size=self.prefs.list_font_size, on_lock_settings=self.open_lock_settings,
            on_theme=self.set_theme, on_log_font_size=self.set_log_font_size,
            on_list_font_size=self.set_list_font_size)
        return self.settings_menu

    def _bind_keys(self) -> None:
        # Enter sends from anywhere in the window (the New IP / Port fields
        # add the connection instead; the message box handles its own Enter).
        self.root.bind("<Return>", self._on_enter)
        self.root.bind("<KP_Enter>", self._on_enter)
        self.root.bind("<FocusIn>", self.flasher.stop)
        for sequence in LOCK_KEYS:  # lock() is a no-op while locked
            self.root.bind(sequence, lambda e: self.lock.lock())

    def _on_enter(self, _event: tk.Event | None = None) -> None:
        if not self.lock.is_locked:  # never send the hidden draft from the lock screen
            self.message_input.submit()

    # Settings (saved as soon as they change)
    def set_theme(self, name: str) -> None:
        self.prefs.theme = name
        apply_theme(name)
        palette = current_palette()
        self.server_panel.restyle()
        for widget in (self.log_view, self.connection_list, self.message_input, self.connection_form):
            widget.set_palette(palette)
        self._update_heading()
        self._update_recipient()
        self.refresh()

    def set_log_font_size(self, size: int) -> None:
        self.prefs.log_font_size = size
        self.log_view.set_font_size(size)

    def set_list_font_size(self, size: int) -> None:
        self.prefs.list_font_size = size
        self.connection_list.set_font_size(size)

    # Dialogs
    def open_lock_settings(self) -> LockSettingsDialog:
        return self.dialogs.open("lock", lambda: LockSettingsDialog(self.root, self.lock))

    def open_connect_help(self) -> ConnectHelpDialog:
        return self.dialogs.open("connect", lambda: ConnectHelpDialog(
            self.root, self._listen_port(), local_ips()))

    def open_firewall_help(self) -> FirewallHelpDialog:
        return self.dialogs.open("firewall", lambda: FirewallHelpDialog(self.root, self._listen_port()))

    def _listen_port(self) -> int:
        panel = self.server_panel
        return panel.port or parse_port(panel.port_entry.get().strip()) or DEFAULT_PORT

    # Sending and receiving
    def send(self, text: str) -> bool:
        """Send `text` to the recipient (shown as "To: ..." under the message box)
        on a worker thread (F9). Returns False, so the input keeps the text, when
        there is no recipient."""
        if self.target is None:
            messagebox.showerror("Error", "Select who to send to in the Connections list first.")
            return False
        ip, port = self.target.split(":")
        self.events.send(ip, int(port), text)
        return True

    def set_target(self, key: str | None) -> None:
        """Make `key` ("ip:port", or None for nobody) the recipient."""
        self.target = key
        self._update_recipient()

    def _update_recipient(self) -> None:
        key = self.target
        if key is None:
            self.message_input.set_recipient(None)
        else:
            self.message_input.set_recipient(self.connections.name_for(key),
                                             self.store.connection_colors().get(key))

    def _drain_events(self) -> None:
        try:
            batch = self.events.take()
            if batch:
                self._apply_events(batch)
        finally:
            self._drain_job = self.root.after(DRAIN_MS, self._drain_events)

    def _apply_events(self, batch: list[tuple]) -> None:
        notices, failures, saved = [], [], False
        for kind, payload, *rest in batch:
            if kind == "server_error":
                notices.append(payload)
                continue
            problem = self._save(payload)  # one bad save doesn't drop the rest of the batch
            saved = saved or problem is None
            if problem:
                notices.append(problem)
            if kind == "received":
                self.sounds.play("received")
                self.flasher.start()
            elif kind == "sent":
                self.sounds.play("sent")
            else:  # "send_failed"
                failures.append(rest[0])
        if saved and not self.freeze.get():
            self.refresh()
        for text in notices:
            self.log_view.append_notice(text)
        for error in failures:
            messagebox.showerror("Error", f"Failed to send message: {error}")

    def _save(self, message: Message) -> str | None:
        """Save one message; returns a problem description instead of raising."""
        try:
            self.store.save_message(message)
        except sqlite3.Error as e:
            return f"Could not save message for {message.ip}:{message.port}: {e}"
        return None

    def _on_freeze_changed(self, *_) -> None:
        if not self.freeze.get():
            self.refresh()  # catch up on what arrived while frozen

    def _poll(self) -> None:
        """Once a second, pick up DB changes unless frozen."""
        if not self.freeze.get():
            self.refresh()
        self._poll_job = self.root.after(POLL_MS, self._poll)

    def toggle_server(self) -> None:
        self.server_panel.toggle()

    # Connections (the flows live in chatter.connections)
    def add_connection(self, ip: str, port_text: str, nickname: str = "", color: str = "") -> None:
        self.connections.add(ip, port_text, nickname, color)

    def delete_connection(self, key: str) -> None:
        self.connections.delete(key)

    def rename_connection(self, key: str) -> None:
        self.connections.rename(key, lambda prompt, current: simpledialog.askstring(
            "Rename Connection", prompt, initialvalue=current, parent=self.root))

    def set_connection_color(self, key: str, color: str) -> None:
        self.connections.recolor(key, color)

    def _on_connection_added(self, key: str) -> None:
        self.set_target(key)

    def _on_connection_deleted(self, key: str) -> None:
        if self.target == key:
            self.set_target(None)
        self.select_log_filter(self.connection_list.selected())

    def _on_connection_changed(self) -> None:
        self._update_heading()
        self._update_recipient()
        self.refresh()

    # Log
    def select_log_filter(self, key: str | None) -> None:
        """Show the logs for `key` ("ip:port"), or all messages for None,
        and make the connection the recipient (None keeps the recipient)."""
        self.connection_list.select(key)
        key = self.connection_list.selected()
        self._update_heading()
        if key:
            self.set_target(key)
        self.log_view.limit = 100  # a new filter starts with the short history
        self.refresh()

    def refresh(self) -> None:
        """Redraw the log for the current filter (LogView skips unchanged redraws)."""
        key = self.connection_list.selected()
        ip = key.split(":")[0] if key else None
        self.log_view.show(self.store.messages(ip, limit=self.log_view.limit),
                           self.store.connection_colors(), self.store.connection_names())

    def delete_logs(self) -> None:
        key = self.connection_list.selected()
        if key is None:
            messagebox.showerror("Error", "Select a connection in the list to delete its logs.")
            return
        ip = key.split(":")[0]
        name = self.connections.name_for(key)
        label = ip if name == key else f"{name} ({ip})"
        question = f"Are you sure you want to delete all logs for {label}?"
        if (not messagebox.askyesno("Confirm Delete", question)
                or self.lock.is_locked):  # the idle lock fired while the dialog was open
            return
        self.store.delete_messages_for_ip(ip)  # every port for this IP
        self.log_view.clear()
        self.log_heading.config(text="Logs for: None")
        messagebox.showinfo("Logs Deleted", f"All logs for {label} have been deleted.")

    def _update_heading(self) -> None:
        """'Logs for: <name>' in the connection's color (theme text color for all messages)."""
        key = self.connection_list.selected()
        if key is None:
            self.log_heading.config(text="Logs for: All Messages", foreground="")
            return
        color = self.store.connection_colors().get(key)
        self.log_heading.config(text=f"Logs for: {self.connections.name_for(key)}",
                                foreground=current_palette().ink(color))

    def _on_log_ip_click(self, ip: str) -> None:
        """Clicking a log line makes that IP's connection the recipient and focuses the message box."""
        key = self.store.key_for_ip(ip) if ip else None
        if key:
            self.set_target(key)
        self.message_input.focus()

    # Shutdown
    def close(self) -> None:
        """Stop the server, finish in-flight sends, save what is still queued
        (sends that missed the deadline as failures), then stop the lock screen,
        cancel the timers and remove the root bindings and the Freeze trace.
        Safe to call twice and after the window has been destroyed."""
        self.server.stop()
        self.events.join_senders(SEND_JOIN_SECONDS)
        for kind, payload, *_ in self.events.take():  # saves only: the window may be gone
            if kind != "server_error" and (problem := self._save(payload)):
                print(problem, file=sys.stderr)
        try:
            self.dialogs.close_all()
            self.lock.stop()
            self.root.config(menu="")
            for job in (self._drain_job, self._poll_job):
                if job is not None:
                    self.root.after_cancel(job)
            for sequence in ROOT_BINDINGS:
                self.root.unbind(sequence)
            if self._freeze_trace is not None:
                self.freeze.trace_remove("write", self._freeze_trace)
            self.flasher.stop()
        except tk.TclError:
            pass  # the window is already destroyed
        self._drain_job = self._poll_job = self._freeze_trace = None
