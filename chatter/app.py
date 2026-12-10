"""The chat window: builds the UI and ties it to storage, network and sound."""
import datetime
import gc
import sqlite3
import sys
import time
import tkinter as tk
from collections.abc import Callable
from pathlib import Path
from tkinter import filedialog, messagebox, simpledialog, ttk

import ttkbootstrap as tb
from PIL import Image, ImageGrab

from chatter import crypto
from chatter.add_connection_dialog import AddConnectionDialog
from chatter.address import format_key
from chatter.auto_delete import AutoDelete, removed_notice
from chatter.auto_delete_dialog import AutoDeleteDialog, ContactAutoDeleteDialog
from chatter.colors import readable_on
from chatter.config import APP_TITLE, DEFAULT_PORT, TIME_FORMAT
from chatter.connect_help import ConnectHelpDialog, local_ips
from chatter.connection_list import ICON_GAP, SEARCH_DELAY_MS, SEARCH_GAP, ConnectionList
from chatter.connections import Connections
from chatter.dialogs import Dialogs
from chatter.encryption_badge import EncryptionBadge
from chatter.erase_dialog import EraseDialog
from chatter.file_dialogs import FilesDialog, ScreenshotDialog
from chatter.file_viewer import ImageViewer
from chatter.files import FileManager
from chatter.firewall_help import FirewallHelpDialog
from chatter.icons import IconCache
from chatter.keyring import Decoded, KeyRing, UnreadablePasswordError
from chatter.lock_screen import INCORRECT, SCRUB_FAILED, LockScreen
from chatter.lock_settings import LockSettingsDialog
from chatter.log_view import LogView
from chatter.menus import SettingsMenu, command_menu, install_menubar
from chatter.messaging import FILE_EVENT_KINDS, MessageEvents
from chatter.network import ChatServer
from chatter.password_dialog import PasswordDialog
from chatter.resolver import Resolver
from chatter.server_control import ServerControl
from chatter.server_dialog import ServerDialog, ServerStatusLabel
from chatter.sound import Sounds
from chatter.storage import ChatStore, Connection, Message, ResetScrubError, delete_v1_backups, v1_backups
from chatter.theme import (
    DEFAULT_LIST_PANE_WIDTH,
    MAX_LIST_PANE_WIDTH,
    MIN_LIST_PANE_WIDTH,
    Preferences,
    apply_theme,
    current_palette,
    frame_bg,
)
from chatter.thumbs import load_image, png_bytes
from chatter.title_flasher import TitleFlasher
from chatter.tooltip import Tooltip
from chatter.vault import DB_KEY_SETTING, Vault
from chatter.widgets import MessageInput

DRAIN_MS = 100
POLL_MS = 1000
FLASH_MS = 2000  # unencrypted rows and the badge: 2 s on, 2 s off
SEEN_DAYS = 30  # message ids are remembered this long (older messages are dropped anyway)
MAX_SEEN_AT = "9999-12-31 23:59:59"  # a sender ts too far ahead to format: never pruned
SEND_JOIN_SECONDS = 5.0  # network.send_message's own timeout
HEADING_FONT = ("Helvetica", 12, "bold")
HEADING_PREFIX = "Logs for:"  # never cut, however far the divider is dragged right
HEADER_PADY = (10, 5)  # above and below the heading rows
SASH_WIDTH = 6  # the divider: wide enough to grab
SASH_RELIEF = "raised"  # drawn in the theme's frame color, so only the relief shows it
PANE_GAP = 2  # between each pane's content and the divider (2 + 6 + 2 = the old 10 px gap)
LOCK_KEYS = ("<Control-l>", "<Control-L>")  # Caps Lock gives the capital
ROOT_BINDINGS = ("<Return>", "<KP_Enter>", "<FocusIn>", *LOCK_KEYS)


class ChatApp:
    """The main window.

    Threading: the server, send and lookup threads only put events on `self.events`
    (see chatter.messaging). `_drain_events` runs every 100 ms on the Tk
    thread and does all the DB writes and widget updates for them. The Tk
    thread never waits on DNS: it only reads the resolver's cached answers."""

    def __init__(self, root: tb.Window, store: ChatStore, sounds: Sounds, resolver: Resolver | None = None):
        self.root = root
        self.store = store
        self.sounds = sounds
        self.resolver = resolver or Resolver()  # hostname contacts' IPs, looked up only when needed
        self.keyring = KeyRing(self.resolver)  # connection passwords for the network threads
        self.events = MessageEvents(self.keyring)
        # File lines and transfers; its registry takes the server's file connections.
        self.files = FileManager(store, self.keyring, self.events, lambda key: self.connections.name_for(key))
        self._file_problems: list[str] = []  # FileManager calls that failed, for the log (see _file_call)
        self.server = ChatServer(self.events.received, self.events.server_error,
                                 on_file=self.files.registry.handle_connection)
        self.flasher = TitleFlasher(root, APP_TITLE)
        self.dialogs = Dialogs()
        self.prefs = Preferences(store)
        # Started at the first unlock (see _on_unlock); notices go to the log.
        self.server_control = ServerControl(self.server, self.prefs,
                                            lambda text: self.log_view.append_notice(text))
        # Started at the first unlock too, and keeps running behind the lock screen.
        self.auto_delete = AutoDelete(root, store, self._on_auto_deleted)
        self.target: str | None = None  # the connection key that Send goes to
        self._loaded = False  # connections and messages are read after the first unlock
        self._flash_on = False
        self._flash_job: str | None = None
        self._poll_job: str | None = None
        # Log search: the text in effect (set after the typing pause), its pending job, the last
        # search's ((view, text, view_version), messages, total), and the total the heading shows.
        self._log_needle = ""
        self._log_search_job: str | None = None
        self._search_cache: tuple | None = None
        self._match_total: int | None = None
        self.connections = Connections(
            store, on_added=self._on_connection_added, on_deleted=self._on_connection_deleted,
            on_changed=self._on_connection_changed, is_locked=lambda: self.lock.is_locked,
            keyring=self.keyring, on_reload=self._on_connections_reloaded)
        apply_theme(self.prefs.theme)  # before any widget exists
        self._build()
        self._update_recipient()  # nobody yet: Attach… starts disabled
        self.connections.attach(self.connection_list)
        self.set_log_font_size(self.prefs.log_font_size)
        self.set_list_font_size(self.prefs.list_font_size)
        # Nothing saved: wide enough for the list at its font (the tree's requested width is
        # known now; the list frame's only after the first layout).
        if self.prefs.saved_list_pane_width is None:
            self.panes.paneconfigure(self._list_pane, width=max(
                DEFAULT_LIST_PANE_WIDTH, self.connection_list.tree.winfo_reqwidth() + 10 + PANE_GAP))
        if store.vault is not None:  # already open (tests); main() opens it at the first unlock
            self._on_unlock()
        self._drain_job = root.after(DRAIN_MS, self._drain_events)
        self._poll_job = root.after(POLL_MS, self._poll)  # the only poll loop (F5)
        self._flash_job = root.after(FLASH_MS, self._toggle_flash)  # rows and badge share it

    # Building
    def _build(self) -> None:
        root = self.root
        root.title(APP_TITLE)
        root.geometry("1000x800")
        root.minsize(940, 480)  # wide enough for the whole log header with "All Messages"

        # Two panes with a draggable divider between them (its position is saved):
        #   Connections pane: "Connections" heading, search box, connection list
        #   chat pane:        "Logs for: ..." + log controls, badge, server status;
        #                     log search box, log + message input
        # The heading and search rows are as tall in both panes, so the search boxes line up,
        # and so do the list and the log.
        # Adding a connection and the server live in the Settings menu.
        frame = self.main_frame = ttk.Frame(root)
        frame.grid(row=0, column=0, sticky="nsew")
        root.grid_rowconfigure(0, weight=1)
        root.grid_columnconfigure(0, weight=1)
        frame.grid_rowconfigure(0, weight=1)
        frame.grid_columnconfigure(0, weight=1)
        # tk.PanedWindow enforces each pane's minimum while dragging and when the
        # window shrinks (the Connections pane gives way). Colored from the theme.
        self.panes = tk.PanedWindow(frame, orient="horizontal", sashwidth=SASH_WIDTH,
                                    sashrelief=SASH_RELIEF, borderwidth=0, opaqueresize=True,
                                    bg=frame_bg())
        self.panes.grid(row=0, column=0, sticky="nsew")
        self._list_pane = ttk.Frame(self.panes)
        self._chat_pane = ttk.Frame(self.panes)
        self.panes.add(self._list_pane, width=self.prefs.list_pane_width, minsize=MIN_LIST_PANE_WIDTH,
                       stretch="never")
        self.panes.add(self._chat_pane, stretch="always")  # minsize: _update_chat_pane_min
        self._width_at_press: int | None = None
        self.panes.bind("<ButtonPress-1>", self._on_divider_pressed)
        self.panes.bind("<ButtonRelease-1>", self._on_divider_released)
        self._build_connections_panel(frame, self._list_pane)
        self._build_log_panel(frame, self._chat_pane)
        self.list_search_tip = self._add_tooltip(
            "Search connections", self.connection_list.search_icon, self.connection_list.search_entry)
        self.log_search_tip = self._add_tooltip(
            "Search the log", self.log_search_icon, self.log_search_entry)
        # Unlocked until main() calls lock.start(); locking closes any open dialog.
        # A reset stops transfers before the data (and files/) goes: nothing more is written or posted.
        self.lock = LockScreen(root, frame, self.store, on_lock=self.dialogs.close_all,
                               on_unlock=self._on_unlock, on_reset=self._on_reset,
                               before_reset=self._before_reset)
        self.menubar = install_menubar(root, [
            ("Settings", self._make_settings_menu),
            ("Help", lambda bar: command_menu(bar, [("How to Connect…", self.open_connect_help),
                                                    ("Windows Firewall Setup…", self.open_firewall_help)])),
        ])
        self._bind_keys()

    # The widgets of both panes are children of main_frame, gridded into the panes
    # (in_=pane), so the Tab order can cross the divider: Delete Logs, Freeze, Lock,
    # the Connections search, the list, the log search, then the message box (focus
    # order follows the widget tree, not the layout).
    def _build_connections_panel(self, frame: ttk.Frame, pane: ttk.Frame) -> None:
        ttk.Label(frame, text="Connections", font=HEADING_FONT).grid(
            in_=pane, row=0, column=0, padx=(10, 0), pady=HEADER_PADY, sticky="w")
        self.connection_list = ConnectionList(frame, self.select_log_filter, self.set_connection_color,
                                              on_rename=self.rename_connection,
                                              on_delete=self.delete_connection,
                                              on_set_password=self.set_connection_password,
                                              on_auto_delete=self.open_contact_auto_delete)
        self.connection_list.grid(in_=pane, row=1, column=0, padx=(10, PANE_GAP), sticky="nsew")
        pane.grid_rowconfigure(1, weight=1)
        pane.grid_columnconfigure(0, weight=1)

    def _build_log_panel(self, frame: ttk.Frame, pane: ttk.Frame) -> None:
        header = ttk.Frame(frame)
        header.grid(in_=pane, row=0, column=0, padx=(PANE_GAP, 10), pady=HEADER_PADY, sticky="ew")
        header.lower(self.connection_list)  # Tab order: Delete Logs, Freeze, Lock, then the Connections
        # The heading rows of both panes are as tall (the buttons set the height).
        header.bind("<Configure>", lambda e: self._list_pane.grid_rowconfigure(
            0, minsize=e.height + sum(HEADER_PADY)))
        # One row: the heading, then the controls, badge and server status, then a
        # spacer. When the window is too narrow only the heading column shrinks (the
        # heading text is cut); spare width goes to the spacer, so nothing moves right.
        self.log_heading = ttk.Label(header, text="Logs for: All Messages", font=HEADING_FONT)
        self.log_heading.grid(row=0, column=0, padx=(0, 15), sticky="w")
        ttk.Button(header, text="Delete Logs", command=self.delete_logs).grid(row=0, column=1, padx=5)
        self.freeze = tk.BooleanVar(self.root, value=False)
        self._freeze_trace = self.freeze.trace_add("write", self._on_freeze_changed)
        ttk.Checkbutton(header, text="Freeze", variable=self.freeze).grid(row=0, column=2, padx=5)
        ttk.Button(header, text="Lock", command=lambda: self.lock.lock()).grid(row=0, column=3, padx=5)
        self.badge = EncryptionBadge(header)
        self.badge.grid(row=0, column=4, padx=(10, 0))
        self.server_status = ServerStatusLabel(header, self.server_control, self.open_server_dialog)
        self.server_status.grid(row=0, column=5, padx=(10, 0))
        header.grid_columnconfigure(0, weight=1)
        header.grid_columnconfigure(6, weight=1000)
        # The badge and the server status change width with their text.
        for widget in (self.badge, self.server_status):
            widget.bind("<Configure>", self._update_chat_pane_min, add="+")

        body = ttk.Frame(frame)
        body.grid(in_=pane, row=1, column=0, padx=(PANE_GAP, 10), sticky="nsew")
        pane.grid_rowconfigure(1, weight=1)
        pane.grid_columnconfigure(0, weight=1)
        body.grid_rowconfigure(1, weight=1)
        body.grid_columnconfigure(0, weight=1)
        search_row = ttk.Frame(body)
        search_row.grid(row=0, column=0, pady=(0, SEARCH_GAP), sticky="ew")
        self.log_search_icon = ttk.Label(search_row)
        self.log_search_icon.pack(side="left")
        self.log_search = tk.StringVar(self.root)
        self.log_search_entry = ttk.Entry(search_row, textvariable=self.log_search)
        self.log_search_entry.pack(side="left", fill="x", expand=True)
        self.log_search.trace_add("write", self._schedule_log_search)
        self.log_search_entry.bind("<Escape>", lambda e: self.clear_log_search())
        self._search_icons = IconCache(search_row)
        # The two search rows are as tall (each the taller of the two), so their entries line
        # up and the list and the log start on the same line below them.
        list_row = self.connection_list.search_row
        list_row.bind("<Configure>", lambda e: body.grid_rowconfigure(0, minsize=e.height + SEARCH_GAP))
        search_row.bind("<Configure>", lambda e: self.connection_list.grid_rowconfigure(
            0, minsize=e.height + SEARCH_GAP))
        self.log_view = LogView(body, self._on_log_peer_click, on_need_more=self.refresh,
                                on_keep=self.set_keep, on_file_action=self.on_file_action,
                                on_delete_file=self.on_delete_file,
                                on_delete_messages=self.delete_messages)
        self.log_view.grid(row=1, column=0, sticky="nsew")
        self.message_input = MessageInput(body, self.send, on_attach=self.attach, on_paste=self.paste_image)
        self.message_input.grid(row=2, column=0, columnspan=2, pady=(8, 0), sticky="ew")

    def _add_tooltip(self, text: str, icon: ttk.Label, entry: ttk.Entry) -> Tooltip:
        """Show `text` beside the pointer while it is over a search box's icon or entry, until
        the pointer leaves or clicks, or a key is typed in the entry (so it never covers what
        you type)."""
        tip = Tooltip(self.main_frame)
        for widget in (icon, entry):
            widget.bind("<Enter>", lambda e: tip.show(text, e.x_root, e.y_root), add="+")
            for sequence in ("<Leave>", "<ButtonPress>"):
                widget.bind(sequence, lambda e: tip.hide(), add="+")
        # The entry only: a key binding would put the icon label in the Tab order.
        entry.bind("<KeyPress>", lambda e: tip.hide(), add="+")
        return tip

    def _update_log_search_icon(self) -> None:
        """The magnifier before the log search, sized to the log font, in the theme's text color."""
        palette = current_palette()
        size = max(12, self.log_view.font.metrics("linespace") - 4)  # as ConnectionList.icon_size
        self._search_icons.clear()
        self.log_search_icon.configure(
            image=self._search_icons.get("magnifier", readable_on(palette.fg, palette.bg), size, ICON_GAP))

    # The divider
    def list_pane_width(self) -> int:
        """The width of the Connections pane, left of the divider, in pixels."""
        return self.panes.sash_coord(0)[0]

    def set_list_pane_width(self, px: int) -> None:
        """Move the divider so the Connections pane is `px` wide, as far as both panes'
        minimums allow, and save the width."""
        if self.panes.winfo_width() <= 1:  # never shown yet: Tk clamps it when it lays the panes out
            width = max(MIN_LIST_PANE_WIDTH, min(px, MAX_LIST_PANE_WIDTH))
            self.panes.paneconfigure(self._list_pane, width=width)
        else:
            widest = self.panes.winfo_width() - SASH_WIDTH - self._chat_pane_min()
            width = max(MIN_LIST_PANE_WIDTH, min(px, widest, MAX_LIST_PANE_WIDTH))
            self.panes.sash_place(0, width, 0)
        self.prefs.list_pane_width = width

    def _on_divider_pressed(self, _event: tk.Event) -> None:
        self._width_at_press = self.list_pane_width()

    def _on_divider_released(self, _event: tk.Event) -> None:
        """The user let go of the divider (Tk already kept it within the minimums).
        Saved only when it moved: a click on a divider that a narrow window has
        pushed left must not replace the saved width with the squeezed one."""
        pressed, self._width_at_press = self._width_at_press, None
        width = self.list_pane_width()
        if pressed is not None and width != pressed:
            self.prefs.list_pane_width = max(MIN_LIST_PANE_WIDTH, min(width, MAX_LIST_PANE_WIDTH))

    def _chat_pane_min(self) -> int:
        """The width the log header needs for Delete Logs, Freeze, Lock, the badge
        and the server status, plus padding. The "Logs for: ..." heading may be cut,
        but "Logs for:" always shows."""
        header = self.log_heading.master
        controls = header.winfo_reqwidth() - self.log_heading.winfo_reqwidth()
        heading = int(self.root.tk.call("font", "measure", HEADING_FONT, HEADING_PREFIX))
        return controls + heading + PANE_GAP + 10

    def _update_chat_pane_min(self, _event: tk.Event | None = None) -> None:
        """Keep the chat pane at least as wide as its header needs; Tk moves the
        divider left when the pane is narrower."""
        self.panes.paneconfigure(self._chat_pane, minsize=self._chat_pane_min())

    def _make_settings_menu(self, menubar: tk.Menu) -> SettingsMenu:
        self.settings_menu = SettingsMenu(
            menubar, theme=self.prefs.theme, log_font_size=self.prefs.log_font_size,
            list_font_size=self.prefs.list_font_size, on_add_connection=self.open_add_connection,
            on_server=self.open_server_dialog, on_lock_settings=self.open_lock_settings,
            on_auto_delete=self.open_auto_delete, on_files=self.open_files_settings,
            on_erase=self.open_erase, on_theme=self.set_theme,
            on_log_font_size=self.set_log_font_size, on_list_font_size=self.set_list_font_size)
        return self.settings_menu

    def _bind_keys(self) -> None:
        # Enter sends from anywhere in the window (dialogs are other windows;
        # the message box handles its own Enter).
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
        self.panes.configure(bg=frame_bg())  # the divider
        palette = current_palette()
        for widget in (self.log_view, self.connection_list, self.message_input, self.badge,
                       self.server_status):
            widget.set_palette(palette)
        add = self.dialogs.get("add_connection")
        if add is not None and add.winfo_exists():
            add.color_picker.set_palette(palette)
        self._update_log_search_icon()
        self._update_heading()
        self._update_recipient()
        self.refresh()

    def set_log_font_size(self, size: int) -> None:
        self.prefs.log_font_size = size
        self.log_view.set_font_size(size)
        self._update_log_search_icon()

    def set_list_font_size(self, size: int) -> None:
        self.prefs.list_font_size = size
        self.connection_list.set_font_size(size)

    # Dialogs
    # Server…, Add Connection…, Lock Settings… and the Help dialogs do nothing while locked
    # (the menu bar stays live): the server and the connections are the owner's.
    def open_server_dialog(self) -> ServerDialog | None:
        if self.lock.is_locked:
            return None
        return self.dialogs.open("server", lambda: ServerDialog(self.root, self.server_control))

    def open_add_connection(self) -> AddConnectionDialog | None:
        if self.lock.is_locked:
            return None
        return self.dialogs.open("add_connection", lambda: AddConnectionDialog(
            self.root, self.connections.next_free_color(), self.add_connection))

    def open_lock_settings(self) -> LockSettingsDialog | None:
        if self.lock.is_locked:
            return None
        return self.dialogs.open("lock", lambda: LockSettingsDialog(self.root, self.lock))

    def open_connect_help(self) -> ConnectHelpDialog | None:
        if self.lock.is_locked:
            return None
        return self.dialogs.open("connect", lambda: ConnectHelpDialog(
            self.root, self._listen_port(), local_ips(), self.server_control.is_running))

    def open_firewall_help(self) -> FirewallHelpDialog | None:
        if self.lock.is_locked:
            return None
        return self.dialogs.open("firewall", lambda: FirewallHelpDialog(self.root, self._listen_port()))

    def set_connection_password(self, key: str) -> PasswordDialog:
        """Open Set Password for `key` (one at a time; locking closes it)."""
        current = self.dialogs.get("password")
        if current is not None and current.winfo_exists() and current.conn_key != key:
            current.destroy()  # Set Password for another connection replaces it

        def make() -> PasswordDialog:
            dialog = PasswordDialog(self.root, self.connections.name_for(key),
                                    lambda password: self._save_password(key, password))
            dialog.conn_key = key
            return dialog

        return self.dialogs.open("password", make)

    def _save_password(self, key: str, password: str) -> None:
        if self.lock.is_locked or not self.connections.set_password(key, password):
            return
        if password:
            self.retry_undecrypted(key)

    # Auto-delete: the dialogs do nothing while locked; saving runs auto-delete at once.
    def open_contact_auto_delete(self, key: str) -> ContactAutoDeleteDialog | None:
        """Open Auto-delete for the contact `key` (one at a time; locking closes it)."""
        if self.lock.is_locked:
            return None
        contact = next((c for c in self.store.connections() if c.key == key), None)
        if contact is None:  # deleted meanwhile
            return None
        current = self.dialogs.get("contact_auto_delete")
        if current is not None and current.winfo_exists() and current.conn_key != key:
            current.destroy()  # Auto-delete for another contact replaces it

        def make() -> ContactAutoDeleteDialog:
            dialog = ContactAutoDeleteDialog(self.root, contact.name, contact.auto_delete_days,
                                             lambda days: self._save_auto_delete({key: days}))
            dialog.conn_key = key
            return dialog

        return self.dialogs.open("contact_auto_delete", make)

    def open_auto_delete(self) -> AutoDeleteDialog | None:
        """Open Settings → Auto-delete: every contact's rule and Unknown senders."""
        if self.lock.is_locked:
            return None
        return self.dialogs.open("auto_delete", lambda: AutoDeleteDialog(
            self.root, [(c.key, c.name, c.auto_delete_days) for c in self.store.connections()],
            self.store.unknown_auto_delete_days(), self._save_auto_delete))

    def _save_auto_delete(self, days_by_key: dict[str, int], unknown: int | None = None) -> None:
        """Save the changed rules (and the Unknown senders one unless None), then run auto-delete."""
        if self.lock.is_locked:
            return
        try:
            for contact in self.store.connections():
                days = days_by_key.get(contact.key)
                if days is not None and days != contact.auto_delete_days:
                    self.store.set_auto_delete(contact.ip, contact.port, days)
            if unknown is not None:
                self.store.set_unknown_auto_delete_days(unknown)
        except sqlite3.Error as e:
            messagebox.showerror("Database Error", f"Failed to save auto-delete: {e}")
            return
        self.auto_delete.run()

    def _on_auto_deleted(self, removed: int) -> None:
        """A run finished (every hour, so unanswered offers expire here too): stop and forget
        the files of deleted rows, then show what it deleted, with one notice."""
        if self.store.vault is None:  # a reset meanwhile: FileManager has forgotten everything
            return
        self._file_call(self.files.prune)
        self._file_call(self.files.expire, datetime.datetime.now())
        notices = self._take_file_notices()
        if removed:
            if not self.freeze.get():
                self.refresh()
            notices.insert(0, removed_notice(removed))
        for text in notices:  # after the redraw, which would wipe them
            self.log_view.append_notice(text)

    # Erase everything: only while unlocked, and only after the lock password.
    def open_erase(self) -> EraseDialog | None:
        """Open Settings → Erase everything (nothing while locked)."""
        if self.lock.is_locked:
            return None
        return self.dialogs.open("erase", lambda: EraseDialog(
            self.root, self.erase_everything, bool(v1_backups(self.store.db_path))))

    def erase_everything(self, password: str, new_password: str = "", confirm: str = "") -> str | None:
        """Check the lock password (and the new one, if given); then wipe contacts, history, seen
        ids, settings (all but the idle-lock minutes) and the v1 backup, under a fresh data key
        wrapped by the new password or the same one; drop everything in memory; and start the
        server (on the default port: the saved one is gone) and auto-delete again. Theme, fonts
        and divider keep their look until the next start. Returns None when done, else what the
        dialog shows; while locked "" and nothing is done."""
        if self.lock.is_locked:
            return ""
        if Vault.unlock(password, self.store.get_setting(DB_KEY_SETTING)) is None:
            return INCORRECT
        if new_password or confirm:
            error = crypto.validate_password(new_password, confirm)
            if error:
                return error
        vault, wrapped = Vault.create(new_password or password)
        was_running = self.server_control.is_running
        self.auto_delete.stop()
        # Transfers and saves stop before files/ goes, and before the server, which waits for its
        # handler threads (a running download is one); nothing is sent to anyone.
        self.files.forget()
        self.server_control.stop()
        problems = []
        try:
            self.store.erase_everything(vault, wrapped)
        except ResetScrubError as e:  # erased; only the file scrub failed
            problems.append(f"{SCRUB_FAILED} ({e})")
        except Exception as e:  # nothing was erased: carry on as before
            self._file_call(self.files.load)  # the stopped transfers show interrupted (Resume)
            self._restart_after_erase(was_running)
            for text in self._take_file_notices():
                self.log_view.append_notice(text)
            return f"Erase failed: {e}"
        # As at a reset: queued events are never saved, queued sends never sent, and the
        # outcome of a send or lookup still in flight is discarded when it arrives. Only
        # now that the data is gone (the Tk thread drains nothing in between).
        self.events.forget_sends()
        problems += delete_v1_backups(self.store.db_path)
        self.dialogs.close_all()  # they may show contacts that are gone
        self._search_cache = None
        self.keyring.forget()  # the old passwords and the keys derived from them
        self.connections.reload()  # the empty list
        self.resolver.forget()
        self.message_input.forget()  # the draft, Up history and undo stack
        self.connection_list.clear_search()
        self.set_target(None)
        self.log_view.clear()
        self.clear_log_search()
        self.select_log_filter(None)
        self._restart_after_erase()  # after the redraw, which would wipe its notice
        for text in ("Everything was erased.", *problems):
            self.log_view.append_notice(text)
        return None

    def _restart_after_erase(self, start_server: bool = True) -> None:
        if start_server:
            error = self.server_control.start()
            if error:
                self.log_view.append_notice(error)
        self.auto_delete.start()

    def _listen_port(self) -> int:
        return self.server_control.port or self.prefs.server_port or DEFAULT_PORT

    # Sending and receiving
    def send(self, text: str) -> bool:
        """Send `text` to the recipient (shown as "To: ..." under the message box)
        on a worker thread (F9). Returns False, so the input keeps the text, when
        there is no recipient or its saved password can't be read (never sent as plain text)."""
        if self.target is None:
            messagebox.showerror("Error", "Select who to send to in the Connections list first.")
            return False
        if self.keyring.has_unreadable(self.target):
            messagebox.showerror("Error", self._unreadable_text(self.target))
            return False
        endpoint = self.connections.endpoint(self.target)  # as saved: the key is never parsed
        if endpoint is None:  # deleted meanwhile
            messagebox.showerror("Error", "Select who to send to in the Connections list first.")
            return False
        self.events.send(*endpoint, text)
        return True

    def set_target(self, key: str | None) -> None:
        """Make `key` (a connection key, or None for nobody) the recipient."""
        self.target = key
        self._update_recipient()

    def _update_recipient(self) -> None:
        """The "To: name" line under the message box, and Attach… enabled only for a password contact."""
        key = self.target
        if key is None:
            self.message_input.set_recipient(None)
            self.message_input.set_attach_state(False, "Select a connection first")
            return
        name = self.connections.name_for(key)
        self.message_input.set_recipient(name, self.store.connection_colors().get(key))
        contact = next((c for c in self.store.connections() if c.key == key), None)
        encrypted = contact is not None and contact.encrypted
        self.message_input.set_attach_state(
            encrypted, "" if encrypted else f"Set a password for {name} to send files")

    # Files: Attach…, pasted screenshots and the file line's actions
    def attach(self) -> None:
        """Attach…: pick a file and offer it to the recipient."""
        if self.lock.is_locked:
            return
        if self.target is None:
            messagebox.showerror("Error", "Select who to send to in the Connections list first.")
            return
        target = self.target
        path = filedialog.askopenfilename(parent=self.root)
        if not path or self.lock.is_locked:  # cancelled, or the idle lock fired meanwhile
            return
        error = self._file_call(self.files.send_file, target, Path(path))
        if error:
            messagebox.showerror("Error", error)
        self._redraw_files()

    def paste_image(self) -> bool:
        """Ctrl+V in the message box: an image on the clipboard asks "Send this screenshot to
        <name>?". False (paste the text as usual) when the clipboard holds no image."""
        try:
            image = ImageGrab.grabclipboard()
        except OSError:  # the clipboard can't be read
            return False
        if not isinstance(image, Image.Image) or self.lock.is_locked:
            return False
        target = self.target
        if target is None:
            messagebox.showerror("Error", "Select who to send to in the Connections list first.")
            return True
        name = self.connections.name_for(target)
        contact = next((c for c in self.store.connections() if c.key == target), None)
        if contact is None or not contact.encrypted:
            messagebox.showerror("Error", f"Set a password for {name} to send files")
            return True
        dialog = self._open_fresh("screenshot", lambda: ScreenshotDialog(
            self.root, name, image, on_send=lambda: self._send_screenshot(target, image)))
        dialog.send_button.focus_set()  # Return sends the screenshot, not the draft in the message box
        return True

    def _send_screenshot(self, target: str, image: Image.Image) -> None:
        if self.lock.is_locked:
            return
        error = self._file_call(self.files.send_screenshot, target, png_bytes(image))
        if error:
            messagebox.showerror("Error", error)
        self._redraw_files()

    def _open_fresh(self, key: str, make: Callable[[], tk.Toplevel]) -> tk.Toplevel:
        """Open the `key` dialog, replacing one already open (it shows another image)."""
        current = self.dialogs.get(key)
        if current is not None and current.winfo_exists():
            current.destroy()
        return self.dialogs.open(key, make)

    def on_file_action(self, message: Message, action: str) -> None:
        """A click on a file line's Accept, Decline, Cancel, Resume, Save as… or thumbnail."""
        if self.lock.is_locked or message.file is None:
            return
        file_id = message.file.id
        if action == "view":
            self._view_file(message)
            return  # nothing changed: no redraw (which would also show the viewer at once)
        if action in ("accept", "decline", "cancel", "resume"):
            self._file_call(getattr(self.files, action), file_id)
        elif action == "save":
            dest = filedialog.asksaveasfilename(parent=self.root, initialfile=message.file.name)
            if dest and not self.lock.is_locked:
                self._file_call(self.files.save_as, file_id, Path(dest))
        self._redraw_files()

    def _view_file(self, message: Message) -> None:
        """Open the image in the viewer, decrypted in memory only; nothing for a non-image."""
        data = self._file_call(self.files.open_bytes, message.file.id)
        image = load_image(data) if data is not None else None
        if image is None:
            return
        viewer = self._open_fresh("viewer", lambda: ImageViewer(
            self.root, message.file.name, image, on_save=lambda: self.on_file_action(message, "save")))
        viewer.save_button.focus_set()  # Return and Escape go to the viewer, not the message box

    def on_delete_file(self, message: Message) -> None:
        """Right-click > Delete file: the stored file goes, the line stays (a kept file asks first)."""
        if self.lock.is_locked or message.file is None or message.id is None:
            return
        current = self._file_call(self.store.message, message.id)
        if current is None or current.file is None:
            for text in self._take_file_notices():  # a database problem says so in the log
                self.log_view.append_notice(text)
            return
        question = f"Delete the kept file {current.file.name}? The line stays."
        if current.keep and (not messagebox.askyesno("Delete file", question) or self.lock.is_locked):
            return
        self._file_call(self.files.delete_file, current.file.id)
        self._redraw_files()

    def open_files_settings(self) -> FilesDialog | None:
        """Settings > Files…: the automatic-download limits (nothing while locked)."""
        if self.lock.is_locked:
            return None
        return self.dialogs.open("files", lambda: FilesDialog(
            self.root, *self.store.file_settings(), self._save_file_settings))

    def _save_file_settings(self, auto_mb: int, daily: int) -> None:
        if self.lock.is_locked:
            return
        try:
            self.store.set_file_settings(auto_mb, daily)
        except (sqlite3.Error, RuntimeError, ValueError) as e:
            messagebox.showerror("Database Error", f"Failed to save file settings: {e}")

    def _file_call(self, action: Callable, *args):
        """Run a FileManager call from a Tk callback; a database, vault or disk problem becomes a
        log notice (see _take_file_notices) instead of an exception escaping the callback."""
        try:
            return action(*args)
        except (sqlite3.Error, RuntimeError, OSError) as e:  # RuntimeError: the vault is closed
            self._file_problems.append(f"File action failed: {e}")
            return None

    def _take_file_notices(self) -> list[str]:
        """What FileManager has to say, and the file calls that failed, since the last call."""
        problems, self._file_problems = self._file_problems, []
        return problems + self.files.take_notices()

    def _redraw_files(self) -> None:
        """After a file action: redraw, then show its notices (the redraw would wipe them)."""
        self.refresh()
        for text in self._take_file_notices():
            self.log_view.append_notice(text)

    def _unreadable_text(self, key: str) -> str:
        return (f"Can't read the saved password for {self.connections.name_for(key)}: "
                "right-click the user and set it again")

    def _sender_name(self, peer: str, conn_key: str | None) -> str:
        """For notices: the connection's nickname, else its key; the bare address
        when no connection has that address."""
        key = conn_key or self.store.key_for_peer(peer)
        return self.connections.name_for(key) if key else peer

    def _drain_events(self) -> None:
        try:
            if self.store.vault is not None:  # nothing can be saved while the vault is closed
                batch = self.events.take()
                if batch:
                    self._apply_events(batch)
        finally:
            self._drain_job = self.root.after(DRAIN_MS, self._drain_events)

    def _apply_events(self, batch: list[tuple]) -> None:
        notices, failures, retries, saved, reload = [], [], [], False, False
        for kind, payload, *rest in batch:
            if kind == "server_error":
                notices.append(payload)
                continue
            if kind == "resolved":  # a hostname was looked up for a retry
                retries.append(payload)
                continue
            # File controls and events are never saved as messages nor shown as send failures.
            if kind == "control_sent":  # a sealed control's id: a copy bounced back is a repeat
                self._remember_id(rest[0], datetime.datetime.now().strftime(TIME_FORMAT))
                saved = True
                continue
            if kind in FILE_EVENT_KINDS:  # transfer, prepare and save events, and control_failed
                self._file_call(self.files.on_event, kind, payload, *rest)
                saved = True  # the line's state or progress may have changed
                continue
            if kind == "received":
                drop, forget_old = self._check_received(payload, rest[0])
                if drop:
                    notices.append(drop)
                    continue
                reload = forget_old or reload
                if rest[0].control is not None:  # a file offer, accept, decline or cancel
                    if self._file_call(self.files.on_control, payload, rest[0]):  # a new offer
                        self.sounds.play("received")
                        self.flasher.start()
                    saved = True
                    continue
            problem = self._save(payload)  # one bad save doesn't drop the rest of the batch
            saved = saved or problem is None
            if problem:
                notices.append(problem)
            if kind == "received":
                self.sounds.play("received")
                self.flasher.start()
            elif kind == "sent":
                if rest[0]:  # the id of a sealed message: a copy bounced back is a repeat
                    self._remember_id(rest[0], payload.timestamp)
                self.sounds.play("sent")
            else:  # "send_failed"
                failures.append((payload, rest[0]))
        if reload:
            self.connections.reload()
        if saved and not self.freeze.get():
            self.refresh()
        notices += self._take_file_notices()  # after the redraw too
        for text in notices:
            self.log_view.append_notice(text)
        for message, error in failures:
            if isinstance(error, UnreadablePasswordError):
                messagebox.showerror("Error", self._unreadable_text(
                    format_key(message.peer or message.ip, message.port)))
            else:
                messagebox.showerror("Error", f"Failed to send message: {error}")
        # Last, so a retry that goes wrong can't lose the batch's notices and dialogs.
        for key in retries:
            if self._retry_undecrypted(key):  # it redrew the log, which wiped the notices
                for text in notices:
                    self.log_view.append_notice(text)

    def _check_received(self, message: Message, decoded: Decoded) -> tuple[str | None, bool]:
        """(notice, forget_old): a notice means drop the message (too old or a repeat);
        forget_old means the sender's previous password was just forgotten."""
        sender = (decoded.peer, decoded.conn_key)
        if decoded.status == "too_old":
            return f"Ignored an old (replayed?) message from {self._sender_name(*sender)}", False
        if decoded.msg_id:
            if self._is_seen(decoded.msg_id):
                return f"Ignored a repeated message from {self._sender_name(*sender)}", False
            self._remember_id(decoded.msg_id, _seen_at(message.timestamp, decoded.ts))
        if decoded.status != "success" or decoded.used_old or not decoded.conn_key:
            return None, False
        # The peer has switched to the current password: forget the previous one.
        conn = next((c for c in self.store.connections() if c.key == decoded.conn_key), None)
        if conn is None or not conn.old_password:
            return None, False
        try:
            self.store.forget_old_password(conn.ip, conn.port)
        except sqlite3.Error:
            return None, False
        return None, True

    def _is_seen(self, msg_id: str) -> bool:
        try:
            return self.store.is_seen(msg_id)
        except sqlite3.Error as e:  # can't tell: keep the message rather than lose it
            print(f"Could not check message id: {e}", file=sys.stderr)
            return False

    def _remember_id(self, msg_id: str, at: str) -> None:
        try:
            self.store.add_seen(msg_id, at)
        except sqlite3.Error as e:
            print(f"Could not remember message id: {e}", file=sys.stderr)

    def _save(self, message: Message) -> str | None:
        """Save one message; returns a problem description instead of raising."""
        try:
            self.store.save_message(message)
        except (sqlite3.Error, RuntimeError) as e:  # RuntimeError: the vault is closed
            return f"Could not save message for {format_key(message.peer or message.ip, message.port)}: {e}"
        return None

    def retry_undecrypted(self, key: str) -> None:
        """Try the current passwords on every undecrypted message filed under the
        connection's address or, for a hostname, one of the IPs it resolves to; the
        ones that open become normal messages filed under the contact. One whose id
        was already seen (a replay, here or earlier) is deleted instead, with a notice.

        A hostname whose cached IPs are stale is looked up on a background thread
        first; the retry then runs from _apply_events, so the Tk thread never waits."""
        if not self.events.refresh_addresses(key):
            self._retry_undecrypted(key)

    def _retry_undecrypted(self, key: str) -> bool:
        """The retry itself (cached answers only). True when it redrew the log."""
        changed, notices = False, []
        for message in self.store.undecrypted_messages(self.keyring.addresses_for(key)):
            if message.payload is None:  # the saved frame itself can't be read
                continue
            # Matched by the address the row is filed under, from cached answers only.
            decoded = self.keyring.decode(message.peer, message.payload, _epoch(message.timestamp),
                                          refresh=False)
            if decoded.status != "success" or not decoded.conn_key:
                continue
            port = decoded.port  # the contact's saved port
            try:
                if decoded.control is not None:  # a file control too late to act on: not a message
                    self.store.delete_message(message.id)
                elif decoded.msg_id and self._is_seen(decoded.msg_id):
                    self.store.delete_message(message.id)
                    name = self._sender_name(decoded.peer, decoded.conn_key)
                    notice = f"Ignored a repeated message from {name}"
                    if notice not in notices:  # once per name per retry
                        notices.append(notice)
                else:
                    self.store.resolve_message(message.id, decoded.text, port, decoded.peer)
                    if decoded.msg_id:  # seen now, so a copy later in this pass is a repeat
                        now = datetime.datetime.now().strftime(TIME_FORMAT)
                        self._remember_id(decoded.msg_id, _seen_at(now, decoded.ts))
            except sqlite3.Error as e:
                notices.append(f"Could not save message for {decoded.conn_key}: {e}")
                continue
            changed = True
        if changed:
            self.log_view.clear()  # same ids, new text: LogView would skip the redraw
            self.refresh()
        for text in notices:  # after the redraw, which would wipe them
            self.log_view.append_notice(text)
        return changed

    def _on_freeze_changed(self, *_) -> None:
        if not self.freeze.get():
            self.refresh()  # catch up on what arrived while frozen

    def _poll(self) -> None:
        """Once a second, pick up DB changes unless frozen."""
        if self._poll_job is not None:
            self.root.after_cancel(self._poll_job)  # one timer, even if called directly
        if not self.freeze.get():
            self.refresh()
        self._poll_job = self.root.after(POLL_MS, self._poll)

    # Unlocking, reset and the encryption state
    def _on_unlock(self) -> None:
        """Read connections and messages and start the server, the first time the
        vault is open only (later unlocks find them loaded; the server kept saving
        while locked). A server that can't start says so in the log, no pop-up; so does
        the conversion of a 2.5 database at that unlock."""
        notice = self.lock.take_notice()  # only the first open converts
        self._search_cache = None  # what can be decrypted may have changed with no row changing
        if self._loaded:
            return
        self._loaded = True
        self.connections.repair_colors()
        self.connections.reload()
        self._file_call(self.files.load)  # file lines; transfers cut off by the last quit are interrupted
        cutoff = datetime.datetime.now() - datetime.timedelta(days=SEEN_DAYS)
        try:
            self.store.prune_seen(cutoff.strftime(TIME_FORMAT))
        except sqlite3.Error as e:
            print(f"Could not prune message ids: {e}", file=sys.stderr)
        self.select_log_filter(None)
        for text in ([notice] if notice else []) + self._take_file_notices():  # after the redraw
            self.log_view.append_notice(text)
        if not self.server_control.is_running:  # after the redraw, which would wipe its notice
            error = self.server_control.start()
            if error:
                self.log_view.append_notice(error)
        self.auto_delete.start()  # now (in steps, after this) and every hour, also while locked

    def _before_reset(self) -> None:
        """Runs before the wipe. If the wipe then fails, _on_reset never runs: the files are already
        forgotten, so the next unlock must reload them."""
        self.files.forget()
        self._loaded = False

    def _on_reset(self) -> None:
        """Forgotten lock password: the data is wiped, so drop everything decrypted
        that is still on screen or in memory; the next unlock loads afresh and
        starts the server and auto-delete again."""
        # Already done before the wipe (before_reset); again, harmlessly, for any other caller.
        # Before the server, which waits for its handler threads (a running download is one).
        self.files.forget()
        self.server_control.stop()
        self.auto_delete.stop()
        # Queued events have no vault to be saved in; sends from before the reset are
        # dropped, and the outcome of one still in flight is discarded when it arrives.
        self.events.forget_sends()
        self._loaded = False
        self._search_cache = None
        self.keyring.forget()  # the old passwords and the keys derived from them
        self.resolver.forget()  # and the addresses looked up for them
        self.log_view.clear()
        self.connection_list.set_connections([])
        self._on_connections_reloaded([])
        self.set_target(None)
        self._update_heading()
        # Typed text belongs to the owner too: the draft, Up history and undo stack
        # and both search boxes (locking closed the Add Connection dialog).
        self.message_input.forget()
        self.connection_list.clear_search()
        self.clear_log_search()

    def _on_connections_reloaded(self, conns: list[Connection]) -> None:
        self.badge.set_state(all(c.encrypted for c in conns))
        self._update_recipient()  # the recipient's password may have been set or removed

    def _toggle_flash(self) -> None:
        """Unencrypted rows and the badge alternate every FLASH_MS, in step."""
        if self._flash_job is not None:
            self.root.after_cancel(self._flash_job)  # one timer, even if called directly
        self._flash_on = not self._flash_on
        self.connection_list.set_flash(self._flash_on)
        self.badge.set_flash(self._flash_on)
        self._flash_job = self.root.after(FLASH_MS, self._toggle_flash)

    # Connections (the flows live in chatter.connections)
    def add_connection(self, ip: str, port_text: str, nickname: str = "", color: str = "") -> bool:
        return self.connections.add(ip, port_text, nickname, color)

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
        """Show the logs for `key` (a connection key), or all messages for None,
        and make the connection the recipient (None keeps the recipient)."""
        self.connection_list.select(key)
        key = self.connection_list.selected()
        self._update_heading()
        if key:
            self.set_target(key)
        self.log_view.limit = 100  # a new filter starts with the short history
        self.refresh()

    def refresh(self) -> None:
        """Redraw the log for the current filter and log search (LogView skips unchanged
        redraws). Nothing is read while the vault is closed."""
        if self.store.vault is None:
            return
        conns = self.store.connections()
        key = self.connection_list.selected()
        # Every port for the connection's saved address (the key is never parsed); None: all.
        address = None if key is None else next((c.ip for c in conns if c.key == key), None)
        gone = key is not None and address is None  # deleted meanwhile
        total = None
        if self._log_needle:
            messages, total = ([], 0) if gone else self._search_log(address)
        else:
            messages = [] if gone else self.store.messages(peer=address, limit=self.log_view.limit)
        self.log_view.show(messages, {c.key: c.color for c in conns},
                           {c.key: c.nickname for c in conns if c.nickname}, {c.key: c.ip for c in conns},
                           highlight=self._log_needle, live=self.files.live())
        if total != self._match_total:
            self._match_total = total
            self._update_heading()

    def set_keep(self, message: Message, keep: bool) -> None:
        """Mark a log message to keep (or not) and redraw."""
        if message.id is None or self.store.vault is None:
            return
        self.store.set_keep(message.id, keep)
        self.refresh()

    def delete_messages(self, messages: list[Message]) -> None:
        """Delete the log messages the user picked, after asking; messages marked Keep (as
        stored, not as the menu saw them) are skipped. Only this copy goes."""
        if self.lock.is_locked or self.store.vault is None:
            return
        current = [m for m in (self.store.message(m.id) for m in messages if m.id is not None) if m]
        ids = [m.id for m in current if not m.keep]
        if not ids:
            return
        skipped = len(current) - len(ids)
        question = ("Delete this message?" if len(ids) == 1 else f"Delete {len(ids)} messages?")
        question += " Only your copy is deleted."
        if skipped:
            question += f" {skipped} kept message{' is' if skipped == 1 else 's are'} skipped."
        if (not messagebox.askyesno("Delete messages", question)
                or self.lock.is_locked):  # the idle lock fired while the dialog was open
            return
        self.store.delete_messages(ids)
        self._file_call(self.files.prune)  # their transfers stop, telling no one
        self.refresh()

    def _search_log(self, address: str | None) -> tuple[list[Message], int]:
        """The view's newest matches and their total. Searching decrypts the view's whole
        history, so it runs again only when the view, the search text or the view's rows change."""
        view = (address, self._log_needle, self.store.view_version(address))
        if self._search_cache is None or self._search_cache[0] != view:
            self._search_cache = (view, *self.store.search_messages(self._log_needle, address))
        return self._search_cache[1], self._search_cache[2]

    def _schedule_log_search(self, *_) -> None:
        if self._log_search_job is not None:
            self.root.after_cancel(self._log_search_job)
        self._log_search_job = self.root.after(SEARCH_DELAY_MS, self.apply_log_search)

    def apply_log_search(self) -> None:
        """Search the log for the text in the box now, without waiting for the typing pause."""
        if self._log_search_job is not None:
            self.root.after_cancel(self._log_search_job)
            self._log_search_job = None
        self._log_needle = self.log_search.get().strip()
        if not self._log_needle:
            self._search_cache = None  # don't keep decrypted matches around
            if self._match_total is not None:
                self._match_total = None
                self._update_heading()
        self.refresh()

    def clear_log_search(self) -> None:
        """Empty the log search box and show the normal log at once."""
        self.log_search.set("")
        self.apply_log_search()

    def delete_logs(self) -> None:
        key = self.connection_list.selected()
        if key is None:
            messagebox.showerror("Error", "Select a connection in the list to delete its logs.")
            return
        endpoint = self.connections.endpoint(key)
        if endpoint is None:  # deleted meanwhile
            return
        address = endpoint[0]
        name = self.connections.name_for(key)
        label = address if name == key else f"{name} ({address})"
        question = f"Are you sure you want to delete all logs for {label}?"
        if kept := self.store.count_kept(address):
            question = (f"Are you sure you want to delete all logs for {label}, "
                        f"including {kept} kept message{'' if kept == 1 else 's'}?")
        if (not messagebox.askyesno("Confirm Delete", question)
                or self.lock.is_locked):  # the idle lock fired while the dialog was open
            return
        self.store.delete_messages_for_peer(address)  # every port for this address
        self._file_call(self.files.prune)  # their transfers stop, telling no one
        self.log_view.clear()
        self.log_heading.config(text="Logs for: None")
        messagebox.showinfo("Logs Deleted", f"All logs for {label} have been deleted.")

    def _update_heading(self) -> None:
        """'Logs for: <name>' in the connection's color (theme text color for all messages),
        followed by ' · N matches' while the log is searched."""
        key = self.connection_list.selected()
        total = self._match_total
        suffix = "" if total is None else f" · {total} match{'' if total == 1 else 'es'}"
        if key is None:
            self.log_heading.config(text=f"Logs for: All Messages{suffix}", foreground="")
            return
        color = self.store.connection_colors().get(key)
        self.log_heading.config(text=f"Logs for: {self.connections.name_for(key)}{suffix}",
                                foreground=current_palette().ink(color))

    def _on_log_peer_click(self, peer: str) -> None:
        """Clicking a log line makes the first connection with that line's address the
        recipient and focuses the message box."""
        key = self.store.key_for_peer(peer) if peer else None
        if key:
            self.set_target(key)
        self.message_input.focus()

    # Shutdown
    def close(self) -> None:
        """Stop the server, finish in-flight sends, stop file transfers and saves, save what is
        still queued (sends that missed the deadline as failures), then stop the lock screen,
        cancel the timers and remove the root bindings and the Freeze trace.
        Safe to call twice and after the window has been destroyed."""
        # Transfers first: stopping the server waits for its handler threads, a download among them.
        self.files.stop_all()
        self.server.stop()
        self.events.join_senders(SEND_JOIN_SECONDS)
        self.files.close(SEND_JOIN_SECONDS)  # waits for the upload, prepare and save threads
        for kind, payload, *rest in self.events.take():  # saves only: the window may be gone
            if kind == "control_sent":
                self._remember_id(rest[0], datetime.datetime.now().strftime(TIME_FORMAT))
                continue
            if kind in ("server_error", "resolved", *FILE_EVENT_KINDS):
                continue
            # Repeats and old messages are dropped here too; a file control isn't saved, but its id
            # is remembered (by _check_received) so a replay after a restart is still caught.
            if kind == "received" and (self._check_received(payload, rest[0])[0]
                                       or rest[0].control is not None):
                continue
            if kind == "sent" and rest[0]:
                self._remember_id(rest[0], payload.timestamp)
            if problem := self._save(payload):
                print(problem, file=sys.stderr)
        try:
            self.auto_delete.stop()
            self.dialogs.close_all()
            self.lock.stop()
            self.root.config(menu="")
            for job in (self._drain_job, self._poll_job, self._flash_job, self._log_search_job):
                if job is not None:
                    self.root.after_cancel(job)
            for sequence in ROOT_BINDINGS:
                self.root.unbind(sequence)
            if self._freeze_trace is not None:
                self.freeze.trace_remove("write", self._freeze_trace)
            self.flasher.stop()
        except tk.TclError:
            pass  # the window is already destroyed
        self._drain_job = self._poll_job = self._flash_job = self._log_search_job = None
        self._freeze_trace = None
        # Finalize Tk objects left in reference cycles here, on the Tk thread: a later
        # automatic collection could run their Tcl calls on a network thread.
        gc.collect()


def _seen_at(received: str, sender_ts: int | None) -> str:
    """When a received id counts as seen: the later of the receive time and the
    sender's ts, so a peer whose clock runs ahead can't get a replay past the
    pruning (ids are pruned SEEN_DAYS after this; the age check uses the sender's ts)."""
    if sender_ts is None:
        return received
    try:
        sent = datetime.datetime.fromtimestamp(sender_ts).strftime(TIME_FORMAT)
    except (OverflowError, OSError, ValueError):  # beyond what datetime can show
        sent = MAX_SEEN_AT if sender_ts > 0 else received
    return max(received, sent)


def _epoch(timestamp: str) -> float:
    """A saved local timestamp as Unix seconds (now if it can't be parsed)."""
    try:
        return datetime.datetime.strptime(timestamp, TIME_FORMAT).timestamp()
    except ValueError:
        return time.time()
