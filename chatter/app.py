"""The chat window: builds the UI and ties it to storage, network and sound."""
import datetime
import queue
import sqlite3
import threading
import tkinter as tk
from tkinter import messagebox, ttk

import ttkbootstrap as tb

from chatter.colors import is_readable, is_valid_hex, next_unused_color
from chatter.config import APP_TITLE, CONNECTION_COLORS, DEFAULT_PORT, UI_COLORS
from chatter.connection_list import ConnectionList
from chatter.log_view import LogView
from chatter.network import ChatServer, send_message
from chatter.sound import Sounds
from chatter.storage import ChatStore, Message
from chatter.widgets import ColorPicker, ConnectionDropdown, MessageInput

DRAIN_MS = 100
POLL_MS = 1000
FLASH_MS = 500
WHITE = "#FFFFFF"
HEADING_FONT = ("Helvetica", 12, "bold")
ROOT_BINDINGS = ("<Return>", "<KP_Enter>", "<FocusIn>")


def _now() -> str:
    return datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")


class ChatApp:
    """The main window.

    Threading: the server and send threads only put events on `self.events`.
    `_drain_events` runs every 100 ms on the Tk thread and does all the DB
    writes and widget updates for them."""

    def __init__(self, root: tb.Window, store: ChatStore, sounds: Sounds):
        self.root = root
        self.store = store
        self.sounds = sounds
        self.events: queue.Queue = queue.Queue()
        self.server = ChatServer(self._on_server_message, self._on_server_error)
        self.listen_port: int | None = None  # bound port while the server runs
        self._flash_job = None
        self._repair_colors()
        self._build()
        self._reload_connections()
        self.select_log_filter(None)
        self._drain_job = root.after(DRAIN_MS, self._drain_events)
        self._poll_job = root.after(POLL_MS, self._poll)  # the only poll loop (F5)

    # Building
    def _build(self) -> None:
        root = self.root
        root.title(APP_TITLE)
        root.geometry("1000x800")
        root.minsize(820, 560)
        style = ttk.Style()
        style.configure("ServerStopped.TButton", background=UI_COLORS["server_stopped"], foreground=WHITE)
        style.configure("ServerRunning.TButton", background=UI_COLORS["server_running"], foreground=WHITE)

        # Two columns sharing rows, so both sides line up:
        #   row 0: "Connections" heading | "Logs for: ..." + log controls
        #   row 1: connection list       | log + message input
        #   row 2: "Your Server" group   | "Their Connection" group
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
        self._bind_keys()

    def _build_connections_panel(self, frame: ttk.Frame) -> None:
        ttk.Label(frame, text="Connections", font=HEADING_FONT).grid(
            row=0, column=0, padx=(10, 5), pady=(10, 5), sticky="w")
        self.connection_list = ConnectionList(frame, self.select_log_filter, self.set_connection_color)
        self.connection_list.grid(row=1, column=0, padx=(10, 5), sticky="nsew")

    def _build_log_panel(self, frame: ttk.Frame) -> None:
        header = ttk.Frame(frame)
        header.grid(row=0, column=1, padx=(5, 10), pady=(10, 5), sticky="ew")
        self.log_heading = ttk.Label(header, text="Logs for: All Messages", font=HEADING_FONT)
        self.log_heading.pack(side="left", padx=(0, 15))
        ttk.Button(header, text="Delete Logs", command=self.delete_logs).pack(side="left", padx=5)
        self.freeze = tk.BooleanVar(self.root, value=False)
        ttk.Checkbutton(header, text="Freeze", variable=self.freeze).pack(side="left", padx=5)

        body = ttk.Frame(frame)
        body.grid(row=1, column=1, padx=(5, 10), sticky="nsew")
        body.grid_rowconfigure(0, weight=1)
        body.grid_columnconfigure(0, weight=1)
        self.log_view = LogView(body, self._on_log_ip_click, on_need_more=self.refresh)
        self.log_view.grid(row=0, column=0, sticky="nsew")
        self.message_input = MessageInput(body, self.send)
        self.message_input.grid(row=1, column=0, columnspan=2, pady=(8, 0), sticky="ew")

    def _build_server_group(self, frame: ttk.Frame) -> None:
        group = ttk.Labelframe(frame, text=" Your Server ", padding=10)
        group.grid(row=2, column=0, padx=(10, 5), pady=10, sticky="nsew")
        ttk.Label(group, text="Listen Port:").grid(row=0, column=0, padx=(0, 5), pady=5, sticky="w")
        self.listen_port_entry = ttk.Entry(group, width=10)
        self.listen_port_entry.insert(0, DEFAULT_PORT)
        self.listen_port_entry.grid(row=0, column=1, pady=5, sticky="ew")
        self.server_button = ttk.Button(group, text="Start Server", style="ServerStopped.TButton",
                                        command=self.toggle_server)
        self.server_button.grid(row=1, column=0, columnspan=2, pady=5, sticky="ew")
        group.grid_columnconfigure(1, weight=1)

    def _build_connection_group(self, frame: ttk.Frame) -> None:
        group = ttk.Labelframe(frame, text=" Their Connection ", padding=10)
        group.grid(row=2, column=1, padx=(5, 10), pady=10, sticky="nsew")
        ttk.Label(group, text="Send To:").grid(row=0, column=0, padx=(0, 5), pady=5, sticky="w")
        self.dropdown = ConnectionDropdown(group)
        self.dropdown.grid(row=0, column=1, columnspan=5, pady=5, sticky="ew")
        ttk.Button(group, text="Delete Connection", bootstyle="danger-outline",
                   command=self.delete_selected_connection).grid(
            row=0, column=6, padx=(10, 0), pady=5, sticky="ew")

        ttk.Label(group, text="New IP:").grid(row=1, column=0, padx=(0, 5), pady=5, sticky="w")
        self.new_ip_entry = ttk.Entry(group, width=18)
        self.new_ip_entry.grid(row=1, column=1, pady=5, sticky="ew")
        ttk.Label(group, text="Port:").grid(row=1, column=2, padx=(10, 5), pady=5, sticky="w")
        self.new_port_entry = ttk.Entry(group, width=8)
        self.new_port_entry.grid(row=1, column=3, pady=5, sticky="w")
        ttk.Label(group, text="Color:").grid(row=1, column=4, padx=(10, 5), pady=5, sticky="w")
        self.new_color = tk.StringVar(self.root, value=self._next_free_color())
        ColorPicker(group, self.new_color).grid(row=1, column=5, pady=5, sticky="w")

        self.add_button = ttk.Button(group, text="Add Connection", command=lambda: self.add_connection(
            self.new_ip_entry.get(), self.new_port_entry.get(), self.new_color.get()))
        self.add_button.grid(row=1, column=6, padx=(10, 0), pady=5, sticky="ew")
        group.grid_columnconfigure(1, weight=1)

    def _bind_keys(self) -> None:
        # Enter sends from anywhere in the window. In the New IP / Port fields it
        # adds the connection instead; the message box handles its own Enter.
        for entry in (self.new_ip_entry, self.new_port_entry):
            entry.bind("<Return>", self._on_add_enter)
        self.root.bind("<Return>", lambda e: self.message_input.submit())
        self.root.bind("<KP_Enter>", lambda e: self.message_input.submit())
        self.root.bind("<FocusIn>", self._stop_flashing)

    def _on_add_enter(self, _event) -> str:
        self.add_button.invoke()
        return "break"

    # Sending and receiving
    def send(self, text: str) -> bool:
        """Send `text` to the Send To connection on a worker thread (F9).
        Returns False, so the input keeps the text, when no recipient is chosen."""
        target = self.dropdown.selected()
        if target is None:
            messagebox.showerror("Error", "Choose who to send to under \"Their Connection\" first.")
            return False
        ip, port = target
        threading.Thread(target=self._send_worker, args=(ip, port, text, _now()), daemon=True).start()
        return True

    def _send_worker(self, ip: str, port: int, text: str, timestamp: str) -> None:
        """Worker thread: no Tk or DB calls, only events."""
        try:
            send_message(ip, port, text)
        except (OSError, UnicodeError) as e:
            self.events.put(("send_failed", Message(timestamp, ip, port, text, "out", "failure"), e))
        else:
            self.events.put(("sent", Message(timestamp, ip, port, text, "out")))

    def _on_server_message(self, ip: str, port: int, text: str) -> None:
        """Server handler thread: no Tk or DB calls, only events."""
        self.events.put(("received", Message(_now(), ip, port, text, "in")))

    def _on_server_error(self, text: str) -> None:
        """Server thread: no Tk or DB calls, only events."""
        self.events.put(("server_error", text))

    def _drain_events(self) -> None:
        try:
            batch = []
            while True:
                try:
                    batch.append(self.events.get_nowait())
                except queue.Empty:
                    break
            if batch:
                self._apply_events(batch)
        finally:
            self._drain_job = self.root.after(DRAIN_MS, self._drain_events)

    def _apply_events(self, batch: list[tuple]) -> None:
        notices, failures = [], []
        for event in batch:
            match event:
                case ("received", message):
                    self.store.save_message(message)
                    self.sounds.play("received")
                    self._start_flashing()
                case ("sent", message):
                    self.store.save_message(message)
                    self.sounds.play("sent")
                case ("send_failed", message, error):
                    self.store.save_message(message)
                    failures.append(error)
                case ("server_error", text):
                    notices.append(text)
        if len(notices) < len(batch) and not self.freeze.get():
            self.refresh()
        for text in notices:
            self.log_view.append_notice(text)
        for error in failures:
            messagebox.showerror("Error", f"Failed to send message: {error}")

    def _poll(self) -> None:
        """Once a second, pick up DB changes while the server runs, unless frozen."""
        if self.server.is_running and not self.freeze.get():
            self.refresh()
        self._poll_job = self.root.after(POLL_MS, self._poll)

    def toggle_server(self) -> None:
        if self.server.is_running:
            self.log_view.append_notice("Server stopping...")
            self.server.stop()
            self.listen_port = None
            self.server_button.config(text="Start Server", style="ServerStopped.TButton")
            return
        raw_port = self.listen_port_entry.get()
        try:
            port = int(raw_port) if raw_port else DEFAULT_PORT
        except ValueError:
            messagebox.showerror("Error", "Port must be a valid number")
            return
        try:
            self.listen_port = self.server.start(port)
        except (OSError, OverflowError) as e:
            messagebox.showerror("Error", f"Could not start server on port {port}: {e}")
            return
        self.log_view.append_notice(f"Server listening on port {self.listen_port}...")
        self.server_button.config(text="Server Running", style="ServerRunning.TButton")

    # Connections
    def add_connection(self, ip: str, port_text: str, color: str) -> None:
        ip, port_text = ip.strip(), port_text.strip()
        if not (ip and port_text):
            messagebox.showerror("Error", "Enter both an IP and a port.")
            return
        try:
            port = int(port_text)
        except ValueError:
            messagebox.showerror("Error", "Port must be a number")
            return
        if not self._save_connection(ip, port, color):
            return
        self._reload_connections()
        self.dropdown.variable.set(f"{ip}:{port}")  # ready to send to the new connection
        self.new_ip_entry.delete(0, "end")
        self.new_port_entry.delete(0, "end")
        self.new_color.set(self._next_free_color())  # suggest a fresh color for the next one
        messagebox.showinfo("Success", f"Connection {ip}:{port} added successfully.")

    def delete_selected_connection(self) -> None:
        """Delete the connection shown in Send To, after confirming. Its messages are kept."""
        selected = self.dropdown.selected()
        if selected is None:
            messagebox.showerror("Error", "Choose a connection under \"Send To\" to delete.")
            return
        ip, port = selected
        if not messagebox.askyesno(
            "Delete Connection",
            f"Delete {ip}:{port} from your connections?\n\n"
            "Its message history is kept; use Delete Logs to remove that too.",
        ):
            return
        self.store.delete_connection(ip, port)
        self._reload_connections()  # Send To resets, as the connection is gone
        self.select_log_filter(self.connection_list.selected())

    def set_connection_color(self, key: str, color: str) -> None:
        """Recolor a connection in the list, heading, Send To and chat at once."""
        ip, port = key.split(":")
        if not self._save_connection(ip, int(port), color):
            return
        self._reload_connections()
        self._update_heading()
        self.refresh()

    def _save_connection(self, ip: str, port: int, color: str | None) -> bool:
        """Save a connection; an invalid color becomes a palette color. False on DB error."""
        if not is_valid_hex(color):
            color = CONNECTION_COLORS.get(color) or self._next_free_color()
        try:
            self.store.save_connection(ip, port, color)
        except sqlite3.Error as e:
            messagebox.showerror("Database Error", f"Failed to save connection: {e}")
            return False
        return True

    def _repair_colors(self) -> None:
        """Give connections with no, legacy or unreadable colors the next unused palette color."""
        for conn in self.store.connections():
            if not is_readable(conn.color):
                self._save_connection(conn.ip, conn.port, self._next_free_color())

    def _next_free_color(self) -> str:
        return next_unused_color(c.color for c in self.store.connections())

    def _reload_connections(self) -> None:
        connections = self.store.connections()
        self.connection_list.set_connections(connections)
        self.dropdown.set_connections(connections)

    # Log
    def select_log_filter(self, key: str | None) -> None:
        """Show the logs for `key` ("ip:port"), or all messages for None,
        and point Send To at the connection."""
        self.connection_list.select(key)
        key = self.connection_list.selected()
        self._update_heading()
        if key:
            self.dropdown.variable.set(key)
        self.log_view.limit = 100  # a new filter starts with the short history
        self.refresh()

    def refresh(self) -> None:
        """Redraw the log for the current filter (LogView skips unchanged redraws)."""
        key = self.connection_list.selected()
        ip = key.split(":")[0] if key else None
        self.log_view.show(self.store.messages(ip, limit=self.log_view.limit),
                           self.store.connection_colors())

    def delete_logs(self) -> None:
        key = self.connection_list.selected()
        if key is None:
            messagebox.showerror("Error", "Select a connection in the list to delete its logs.")
            return
        ip = key.split(":")[0]
        if not messagebox.askyesno("Confirm Delete", f"Are you sure you want to delete all logs for {ip}?"):
            return
        self.store.delete_messages_for_ip(ip)  # every port for this IP
        self.log_view.clear()
        self.log_heading.config(text="Logs for: None")
        messagebox.showinfo("Logs Deleted", f"All logs for {ip} have been deleted.")

    def _update_heading(self) -> None:
        """'Logs for: ...' in the connection's color (white for all messages)."""
        key = self.connection_list.selected()
        color = self.store.connection_colors().get(key, WHITE) if key else WHITE
        self.log_heading.config(text=f"Logs for: {key or 'All Messages'}", foreground=color)

    def _on_log_ip_click(self, ip: str) -> None:
        """Clicking a log line points Send To at that IP and focuses the message box."""
        key = self.store.key_for_ip(ip) if ip else None
        if key:
            self.dropdown.variable.set(key)
        self.message_input.focus()

    # Title flashing
    def _has_focus(self) -> bool:
        # Ask Tk directly: root.focus_get() can raise KeyError for windows
        # tkinter did not create (e.g. menu clones).
        return bool(self.root.tk.call("focus"))

    def _start_flashing(self) -> None:
        if self._flash_job is None and not self._has_focus():
            self._flash_title(True)

    def _flash_title(self, on: bool) -> None:
        if self._has_focus():
            self._stop_flashing()
            return
        self.root.title("New Message!" if on else APP_TITLE)
        self._flash_job = self.root.after(FLASH_MS, self._flash_title, not on)

    def _stop_flashing(self, _event=None) -> None:
        if self._flash_job is not None:
            self.root.after_cancel(self._flash_job)
            self._flash_job = None
        self.root.title(APP_TITLE)

    # Shutdown
    def close(self) -> None:
        """Stop the server, cancel the timers and remove the root bindings.
        Safe to call twice and after the window has been destroyed."""
        self.server.stop()
        try:
            for job in (self._drain_job, self._poll_job, self._flash_job):
                if job is not None:
                    self.root.after_cancel(job)
            for sequence in ROOT_BINDINGS:
                self.root.unbind(sequence)
        except tk.TclError:
            pass  # the window is already destroyed
        self._drain_job = self._poll_job = self._flash_job = None
