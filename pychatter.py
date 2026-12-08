import re
import webbrowser
import tkinter as tk
from tkinter import ttk
from tkinter import messagebox
import sqlite3
import queue
import datetime

import ttkbootstrap as tb


# Import the config file
from chatter.config import (
    APP_TITLE, CONNECTION_COLORS, DB_PATH, DEFAULT_PORT, LOG_BG, SOUND_DIR, UI_COLORS,
)
from chatter.colors import (
    color_option_label, is_readable, is_valid_hex, next_unused_color,
)
from chatter import network
from chatter.sound import Sounds
from chatter.storage import ChatStore, Message
from chatter.widgets import ColorPicker, ConnectionDropdown, MessageInput


# Storage (Task 7 removes this module-level instance)
store = ChatStore(DB_PATH)
# Sounds (Task 7 removes this module-level instance)
sounds = Sounds(SOUND_DIR)

# Log Polling
latest_log_timestamp = None

# Colors
def next_free_color():
    """Next palette color no saved connection uses yet."""
    return next_unused_color(c.color for c in store.connections())

def fetch_connection_colors():
    """Map 'ip:port' to its assigned color."""
    return store.connection_colors()

def ensure_connection_colors():
    """
    Make sure every saved connection has a readable color. Connections with no
    color, a legacy color name, or a color below WCAG AA contrast on the log
    background are given the next unused palette color.
    """
    for c in store.connections():
        if is_readable(c.color):
            continue
        save_connection(c.ip, c.port, next_free_color())

def setup_color_menu(connections_listbox, log_text, current_log_label, custom_dropdown):
    """
    Set up a right-click context menu on the connections listbox for choosing
    a connection's color from the WCAG palette.
    """
    color_menu = tk.Menu(connections_listbox, tearoff=0)
    for name, hex_color in CONNECTION_COLORS.items():
        color_menu.add_command(
            label=color_option_label(name, hex_color),
            foreground=hex_color,
            background=LOG_BG,
            command=lambda c=hex_color: assign_color_to_selected(c, connections_listbox, log_text, current_log_label, custom_dropdown)
        )

    connections_listbox.bind("<Button-3>", lambda e: show_color_menu(e, connections_listbox, color_menu))

def show_color_menu(event, connections_listbox, menu):
    """
    Select the connection under the cursor and show the color menu for it.
    """
    index = listbox_index_at(connections_listbox, event.y)
    if index is None:
        return
    connections_listbox.selection_clear(0, "end")
    connections_listbox.selection_set(index)
    connections_listbox.event_generate("<<ListboxSelect>>")
    try:
        menu.tk_popup(event.x_root, event.y_root)
    finally:
        menu.grab_release()

def assign_color_to_selected(color, connections_listbox, log_text, current_log_label, custom_dropdown=None):
    """
    Assign the selected color to the selected connection and refresh views immediately.
    """
    log_filter = current_log_filter(connections_listbox)
    if log_filter == ALL_MESSAGES:
        return
    ip, port = log_filter.split(":")
    save_connection(ip, int(port), color)

    # Update everything that shows this connection's color at once:
    # the list (selection kept), the Send To dropdown, the "Logs for" heading and the chat.
    refresh_connections(connections_listbox, custom_dropdown)
    update_log_label(current_log_label, log_filter)
    initialize_color_tags(log_text)
    fetch_and_display_logs(log_text, fetch_connection_colors(), log_filter)

def initialize_color_tags(log_text):
    """
    Predefine a text tag for every palette color.
    """
    for color_hex in CONNECTION_COLORS.values():
        log_text.tag_configure(color_hex, foreground=color_hex)

    # Ensure "white bold" tag for outgoing messages
    if "white bold" not in log_text.tag_names():
        log_text.tag_configure("white bold", foreground="#FFFFFF", font="TkDefaultFont 10 bold")


# Client/Server Related
# Temporary module-level server (Task 7 moves it into ChatApp).
server = None

def server_is_running():
    return server is not None and server.is_running

def send_message(ip, port, message, log_callback):
    try:
        network.send_message(ip, port, message)
        timestamp = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        log_callback(f"[{timestamp}] {ip}:{port}: {message}")
        save_message(timestamp, ip, port, message, "out", "success")
        sounds.play("sent")
    except OSError as e:
        timestamp = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        log_callback(f"[{timestamp}] Failed to send message to {ip}:{port}. Error: {e}")
        save_message(timestamp, ip, port, message, "out", "failure")
        messagebox.showerror("Error", f"Failed to send message: {e}")

def make_server(message_queue, log_callback):
    def on_message(ip, port, text):
        timestamp = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        log_callback(f"[{timestamp}] {ip}:{port}: {text}")
        save_message(timestamp, ip, port, text, "in")
        sounds.play("received")
        # Never block on the queue: a blocking put() hung handlers after the 10th message.
        try:
            message_queue.put_nowait((timestamp, ip, port, text))
        except queue.Full:
            pass
    return network.ChatServer(on_message, log_callback)

def toggle_server_status(start_button, server_port_entry, message_queue, log_callback, connections_listbox, log_text, current_log_label, freeze_logs):
    global server

    if server_is_running():  # Stop the server
        log_callback("Server stopping...")
        server.stop()
        start_button.config(text="Start Server", style="ServerStopped.TButton")
        return
    raw_port = server_port_entry.get()
    try:
        port = int(raw_port) if raw_port else DEFAULT_PORT
    except ValueError:
        messagebox.showerror("Error", "Port must be a valid number")
        return
    server = make_server(message_queue, log_callback)
    try:
        server.start(port)
    except OSError as e:
        messagebox.showerror("Error", f"Could not start server on port {port}: {e}")
        return
    log_callback(f"Server listening on port {port}...")
    start_button.config(text="Server Running", style="ServerRunning.TButton")
    poll_logs(connections_listbox, log_text, current_log_label, freeze_logs)


# Database Save Functions
def save_message(timestamp, ip, port, message, direction, delivery_status="success"):
    store.save_message(Message(timestamp, ip, port, message, direction, delivery_status))

def save_connection(ip, port, color=None):
    """
    Save or update a connection's details in the database.
    An invalid color falls back to a palette name or the next unused palette color.
    """
    if not is_valid_hex(color):
        color = CONNECTION_COLORS.get(color) or next_free_color()
    try:
        store.save_connection(ip, port, color)
    except sqlite3.Error as e:
        messagebox.showerror("Database Error", f"Failed to save connection: {e}")

def delete_connection(ip, port):
    """Remove a saved connection. Its message history is left in place."""
    store.delete_connection(ip, port)


# Log Helpers/Modifiers

# Simplified Flashing Functions will not hook into windows orange icon on taskbar
def flash_title(app, state=True):
    """
    Blink the application title bar text to alert the user.
    """
    if app.focus_get():  # Stop flashing if the app regains focus
        app.title(APP_TITLE)
        return
    app.title("New Message!" if state else APP_TITLE)
    app.after(500, lambda: flash_title(app, not state))

def flash_taskbar(hwnd, count=5):
    """
    Flash the taskbar icon for the application window.
    
    :param hwnd: The window handle of the application.
    :param count: Number of times to flash (0 for infinite until the user interacts).
    """
    if hwnd:
        FLASHW_ALL = 0x00000003  # Flash both the window caption and taskbar button
        FLASHW_TIMERNOFG = 0x0000000C  # Flash until the window comes to the foreground
        flags = FLASHW_ALL | FLASHW_TIMERNOFG

        flash_info = FLASHWINFO(
            cbSize=ctypes.sizeof(FLASHWINFO),
            hwnd=hwnd,
            dwFlags=flags,
            uCount=count,
            dwTimeout=0,
        )
        ctypes.windll.user32.FlashWindowEx(ctypes.byref(flash_info))
    else:
        print("Invalid HWND provided for taskbar flashing.")

def stop_flashing_taskbar(app_name):
    """
    Stop flashing the taskbar icon for the application window.
    
    :param app_name: The title of the application window.
    """
    hwnd = win32gui.FindWindow(None, app_name)
    if hwnd:
        FLASHW_STOP = 0x00000000  # Stop flashing
        flash_info = FLASHWINFO(
            cbSize=ctypes.sizeof(FLASHWINFO),
            hwnd=hwnd,
            dwFlags=FLASHW_STOP,
            uCount=0,
            dwTimeout=0,
        )
        ctypes.windll.user32.FlashWindowEx(ctypes.byref(flash_info))

def start_flashing_title():
    """
    Start flashing the window title to alert the user of new messages.
    """
    if not app.focus_get():
        flash_title(app)

def stop_flashing_on_focus(event=None):
    """
    Stop flashing and reset the title when the app regains focus.
    """
    app.title(APP_TITLE)  # Reset title to default

def make_links_clickable(log_text):
    """
    Identify URLs in the log_text widget and make them clickable.
    """
    url_pattern = r"http[s]?://(?:[a-zA-Z]|[0-9]|[$-_@.&+]|[!*\\(\\),]|(?:%[0-9a-fA-F][0-9a-fA-F]))+"
    
    def open_url(event):
        """
        Open the clicked URL in the default web browser.
        """
        start_index = log_text.index("@%s,%s linestart" % (event.x, event.y))
        end_index = log_text.index("@%s,%s lineend" % (event.x, event.y))
        line_text = log_text.get(start_index, end_index)
        match = re.search(url_pattern, line_text)
        if match:
            webbrowser.open(match.group(0))

    # Configure hyperlink tag
    if "hyperlink" not in log_text.tag_names():
        log_text.tag_configure("hyperlink", font="TkDefaultFont 10 bold", underline=1)
    
    # Remove all existing bindings and reapply
    log_text.tag_unbind("hyperlink", "<Button-1>")
    log_text.tag_bind("hyperlink", "<Button-1>", open_url)

    # Search for URLs in the log_text
    log_text.tag_remove("hyperlink", "1.0", "end")
    start = "1.0"
    while True:
        match = re.search(url_pattern, log_text.get(start, "end"))
        if not match:
            break
        start_index = f"{start}+{match.start()}c"
        end_index = f"{start}+{match.end()}c"
        log_text.tag_add("hyperlink", start_index, end_index)
        start = end_index

def log_callback(log_text, message):
    """Append a line to the log text widget and flash the title."""
    log_text["state"] = "normal"
    log_text.insert("end", message + "\n")
    log_text["state"] = "disabled"
    log_text.see("end")
    start_flashing_title()



def clear_logs(connections_listbox, log_text, current_log_label):
    ip_port = current_log_filter(connections_listbox)
    if ip_port == ALL_MESSAGES:
        messagebox.showerror("Error", "Select a connection in the list to delete its logs.")
        return

    ip, _ = ip_port.split(":")  # Extract only the IP
    response = messagebox.askyesno("Confirm Delete", f"Are you sure you want to delete all logs for {ip}?")
    if response:
        # Delete all logs for the selected IP, regardless of the port
        store.delete_messages_for_ip(ip)

        # Clear the log display area
        log_text["state"] = "normal"
        log_text.delete("1.0", "end")
        log_text["state"] = "disabled"

        # Update the current log label
        current_log_label.config(text="Logs for: None")
        messagebox.showinfo("Logs Deleted", f"All logs for {ip} have been deleted.")

def poll_logs(connections_listbox, log_text, current_log_label, freeze_logs):
    """
    Periodically check for new logs and update the log_text widget based on the selected filter.
    Only displays the latest 25 logs.
    Respects the freeze_logs toggle to pause polling if needed.
    """
    global latest_log_timestamp

    # Skip polling if the server is not active or logs are frozen
    if not server_is_running() or freeze_logs.get():
        log_text.after(1000, lambda: poll_logs(connections_listbox, log_text, current_log_label, freeze_logs))
        return

    connection_colors = fetch_connection_colors()  # Fetch connection colors
    initialize_color_tags(log_text)  # Initialize color tags

    fetch_and_display_logs(log_text, connection_colors, current_log_filter(connections_listbox))

    log_text.after(1000, lambda: poll_logs(connections_listbox, log_text, current_log_label, freeze_logs))

def fetch_and_display_logs(
    log_text,
    connection_colors,
    selected_ip_port="All Messages",
    limit=100  # Increased default limit
):
    """
    Fetch logs from the database and display them in the log_text widget.
    Displays both outgoing and incoming messages for the selected connection.
    Messages are shown oldest to newest, with abbreviated IPs.
    """
    if selected_ip_port == "All Messages":
        logs = store.messages(limit=limit)
    else:
        logs = store.messages(selected_ip_port.split(":")[0], limit=limit)

    log_text["state"] = "normal"
    log_text.delete("1.0", "end")

    base_ip_colors = {key.split(":")[0]: color for key, color in connection_colors.items()}

    for m in logs:
        timestamp, msg_ip, msg_port, message = m.timestamp, m.ip, m.port, m.text
        connection_key = f"{msg_ip}:{msg_port}"
        color = connection_colors.get(connection_key) or base_ip_colors.get(msg_ip)
        resolved_color = color if is_valid_hex(color) else CONNECTION_COLORS.get(color, "#FFFFFF")

        if resolved_color not in log_text.tag_names():
            log_text.tag_configure(resolved_color, foreground=resolved_color)

        timestamp_line = f"{timestamp} {msg_ip}: "
        log_text.insert("end", timestamp_line, resolved_color)

        status_display = f" (FAILED)" if m.status == "failure" else ""
        is_outgoing = m.direction == "out"

        if is_outgoing:
            log_text.insert("end", f"{message}{status_display}\n", "white bold")
        else:
            log_text.insert("end", f"{message}{status_display}\n", resolved_color)

    make_links_clickable(log_text)

    log_text["state"] = "disabled"
    log_text.see("end")


# Sending
def send_to_selected(dropdown, message, log_text):
    """Send `message` to the connection chosen in the dropdown.
    Returns False (keeping the text in the box) when nothing valid is chosen."""
    target = dropdown.selected()
    if target is None:
        messagebox.showerror("Error", "Choose who to send to under \"Their Connection\" first.")
        return False
    ip, port = target
    send_message(ip, port, message, lambda msg: log_callback(log_text, msg))
    return True



# Connection Management
def add_connection(ip_entry, port_entry, color_var, connections_listbox, dropdown):
    ip, port = ip_entry.get().strip(), port_entry.get().strip()
    if not (ip and port):
        messagebox.showerror("Error", "Enter both an IP and a port.")
        return
    try:
        port = int(port)
    except ValueError:
        messagebox.showerror("Error", "Port must be a number")
        return
    save_connection(ip, port, color_var.get())

    refresh_connections(connections_listbox, dropdown)
    dropdown.variable.set(f"{ip}:{port}")  # Ready to send to the new connection
    ip_entry.delete(0, "end")
    port_entry.delete(0, "end")
    color_var.set(next_free_color())  # Suggest a fresh color for the next one
    messagebox.showinfo("Success", f"Connection {ip}:{port} added successfully.")

ALL_MESSAGES = "All Messages"

def current_log_filter(connections_listbox):
    """The selected connection ("ip:port"), or ALL_MESSAGES when nothing is selected."""
    selection = connections_listbox.curselection()
    return connections_listbox.get(selection[0]) if selection else ALL_MESSAGES

def listbox_index_at(listbox, y):
    """Index of the listbox row under y, or None if y is below the last row."""
    index = listbox.nearest(y)
    bbox = listbox.bbox(index) if index >= 0 else None
    if not bbox or not (bbox[1] <= y < bbox[1] + bbox[3]):
        return None
    return index

def update_log_label(current_log_label, log_filter):
    """Show 'Logs for: ...' in the connection's color (white for all messages)."""
    color = "#FFFFFF" if log_filter == ALL_MESSAGES else fetch_connection_colors().get(log_filter, "#FFFFFF")
    current_log_label.config(text=f"Logs for: {log_filter}", foreground=color)

def toggle_connection_selection(event, connections_listbox):
    """
    Clicking the selected connection again, or the empty space below the list,
    clears the selection so the log shows all messages.
    """
    index = listbox_index_at(connections_listbox, event.y)
    if index is None or connections_listbox.selection_includes(index):
        connections_listbox.selection_clear(0, "end")
        connections_listbox.event_generate("<<ListboxSelect>>")
        return "break"
    return None

def on_connection_select(event, connections_listbox, log_text, current_log_label, custom_dropdown_var=None):
    """
    Show logs for the selected connection (or all messages when none is selected)
    and point the Send To dropdown at it.
    """
    initialize_color_tags(log_text)
    log_filter = current_log_filter(connections_listbox)
    update_log_label(current_log_label, log_filter)

    if custom_dropdown_var and log_filter != ALL_MESSAGES:
        custom_dropdown_var.set(log_filter)

    fetch_and_display_logs(log_text, fetch_connection_colors(), log_filter)

def remove_selected_connection(dropdown, connections_listbox):
    """Delete the connection shown in Send To, after confirming."""
    selected = dropdown.selected()
    if selected is None:
        messagebox.showerror("Error", "Choose a connection under \"Send To\" to delete.")
        return
    ip, port = selected
    target = f"{ip}:{port}"
    if not messagebox.askyesno(
        "Delete Connection",
        f"Delete {target} from your connections?\n\n"
        "Its message history is kept; use Delete Logs to remove that too.",
    ):
        return

    delete_connection(ip, port)
    refresh_connections(connections_listbox, dropdown)  # resets the dropdown, as it is gone
    connections_listbox.event_generate("<<ListboxSelect>>")  # Re-sync heading and log

def refresh_connections(connections_listbox, dropdown=None):
    """
    Refresh the connections listbox and the Send To dropdown with saved connections and colors.
    """
    previous = current_log_filter(connections_listbox)
    connections = store.connections()
    connections_listbox.delete(0, "end")

    # Populate the listbox with connections in their assigned colors
    for idx, conn in enumerate(connections):
        connections_listbox.insert("end", conn.key)
        if is_valid_hex(conn.color):
            connections_listbox.itemconfig(idx, {"fg": conn.color, "selectforeground": conn.color})
        if conn.key == previous:
            connections_listbox.selection_set(idx)  # Keep the selection across refreshes

    if dropdown:
        dropdown.set_connections(connections)

def bind_log_click(log_text, dropdown, message_input):
    """
    Bind click events on the log text area to populate the server:port in the dropdown
    and focus the message entry field.
    
    :param log_text: The text widget containing logs
    :param dropdown: The ConnectionDropdown to point at the clicked connection
    :param message_input: The MessageInput to focus
    """
    def on_log_click(event):
        try:
            # Get clicked position and line content
            index = log_text.index(f"@{event.x},{event.y}")
            line_start = log_text.index(f"{index} linestart")
            line_end = log_text.index(f"{index} lineend")
            line_text = log_text.get(line_start, line_end).strip()
            
            # Look for IP address in the line
            ip_match = re.search(r"(\d{1,3}(?:\.\d{1,3}){3})", line_text)
            if ip_match:
                clicked_ip = ip_match.group(1)
                
                key = store.key_for_ip(clicked_ip)

                if key:
                    dropdown.variable.set(key)
                else:
                    print(f"No connection found for IP: {clicked_ip}")

            # Focus the message entry regardless of whether we found an IP
            message_input.focus()
            
        except Exception as e:
            print(f"Error in log click handler: {e}")

    # Unbind any existing handler first
    log_text.unbind("<Button-1>")
    # Bind the new handler
    log_text.bind("<Button-1>", on_log_click)



# gui
def create_gui():
    app = tb.Window(themename="darkly")
    app.title(APP_TITLE)
    app.geometry("1000x800")
    app.minsize(820, 560)

    # Define styles for the server button
    style = ttk.Style()
    style.configure("ServerStopped.TButton", background=UI_COLORS["server_stopped"], foreground="#FFFFFF")
    style.configure("ServerRunning.TButton", background=UI_COLORS["server_running"], foreground="#FFFFFF")

    # Layout: two columns sharing rows, so both sides line up.
    #   row 0: "Connections" heading      | "Logs for: ..." + log controls
    #   row 1: connection list            | log + message input
    #   row 2: "Your Server" group        | "Their Connection" group
    left_header = ttk.Label(app, text="Connections", font=("Helvetica", 12, "bold"))
    left_header.grid(row=0, column=0, padx=(10, 5), pady=(10, 5), sticky="w")
    header_frame = ttk.Frame(app)
    header_frame.grid(row=0, column=1, padx=(5, 10), pady=(10, 5), sticky="ew")
    left_frame = ttk.Frame(app)
    left_frame.grid(row=1, column=0, padx=(10, 5), sticky="nsew")
    right_frame = ttk.Frame(app)
    right_frame.grid(row=1, column=1, padx=(5, 10), sticky="nsew")
    server_group = ttk.Labelframe(app, text=" Your Server ", padding=10)
    server_group.grid(row=2, column=0, padx=(10, 5), pady=10, sticky="nsew")
    conn_group = ttk.Labelframe(app, text=" Their Connection ", padding=10)
    conn_group.grid(row=2, column=1, padx=(5, 10), pady=10, sticky="nsew")

    app.grid_rowconfigure(1, weight=1)
    app.grid_columnconfigure(1, weight=1)

    # Left Panel: Connections List (no selection = all messages)
    connections_listbox = tk.Listbox(left_frame, width=30, exportselection=False,
                                     bg=LOG_BG, fg="#FFFFFF", selectbackground="#555555",
                                     activestyle="none", highlightthickness=0)
    connections_listbox.grid(row=0, column=0, sticky="nsew")
    ttk.Label(left_frame, text="Click again to show all  ·  Right-click for color",
              font=("Helvetica", 8)).grid(row=1, column=0, pady=(4, 0), sticky="w")
    left_frame.grid_rowconfigure(0, weight=1)
    left_frame.grid_columnconfigure(0, weight=1)

    # Right Panel: header row holds "Logs for: ..." with the log controls beside it
    right_frame.grid_rowconfigure(0, weight=1)
    right_frame.grid_columnconfigure(0, weight=1)

    current_log_label = ttk.Label(header_frame, text="Logs for: All Messages", font=("Helvetica", 12, "bold"))
    current_log_label.pack(side="left", padx=(0, 15))

    log_text = tk.Text(right_frame, wrap="word", state="disabled", bg=LOG_BG, fg="#FFFFFF",
                       highlightthickness=0)
    log_scroll = ttk.Scrollbar(right_frame, orient="vertical", command=log_text.yview)
    log_text["yscrollcommand"] = log_scroll.set
    log_text.grid(row=0, column=0, sticky="nsew")
    log_scroll.grid(row=0, column=1, sticky="ns")

    delete_logs_button = ttk.Button(header_frame, text="Delete Logs",
                                    command=lambda: clear_logs(connections_listbox, log_text, current_log_label))
    delete_logs_button.pack(side="left", padx=5)

    freeze_logs = tk.BooleanVar(value=False)
    freeze_logs_button = ttk.Checkbutton(header_frame, text="Freeze", variable=freeze_logs)
    freeze_logs_button.pack(side="left", padx=5)

    # Add scroll handler for historical logs
    def on_scrollbar_release(event):
        first_visible = log_text.yview()[0]
        if first_visible < 0.1:  # If we're near the top
            fetch_and_display_logs(log_text, fetch_connection_colors(),
                                   current_log_filter(connections_listbox), limit=500)

    log_scroll.bind("<ButtonRelease-1>", on_scrollbar_release)

    # Message input: multiline so text can be formatted before sending
    message_input = MessageInput(
        right_frame, lambda text: send_to_selected(dropdown, text, log_text))
    message_input.grid(row=1, column=0, columnspan=2, pady=(8, 0), sticky="ew")

    # "Your Server" group (bottom left)
    ttk.Label(server_group, text="Listen Port:").grid(row=0, column=0, padx=(0, 5), pady=5, sticky="w")
    server_port_entry = ttk.Entry(server_group, width=10)
    server_port_entry.insert(0, DEFAULT_PORT)
    server_port_entry.grid(row=0, column=1, pady=5, sticky="ew")

    start_button = ttk.Button(
        server_group,
        text="Start Server",
        command=lambda: toggle_server_status(
            start_button, server_port_entry, message_queue,
            lambda msg: log_callback(log_text, msg),
            connections_listbox, log_text, current_log_label, freeze_logs
        ),
        style="ServerStopped.TButton",
    )
    start_button.grid(row=1, column=0, columnspan=2, pady=5, sticky="ew")
    server_group.grid_columnconfigure(1, weight=1)

    # "Their Connection" group (bottom right)
    ttk.Label(conn_group, text="Send To:").grid(row=0, column=0, padx=(0, 5), pady=5, sticky="w")
    dropdown = ConnectionDropdown(conn_group)
    dropdown.set_connections(store.connections())
    dropdown.grid(row=0, column=1, columnspan=5, pady=5, sticky="ew")

    delete_conn_button = ttk.Button(conn_group, text="Delete Connection", bootstyle="danger-outline",
                                    command=lambda: remove_selected_connection(
                                        dropdown, connections_listbox))
    delete_conn_button.grid(row=0, column=6, padx=(10, 0), pady=5, sticky="ew")

    ttk.Label(conn_group, text="New IP:").grid(row=1, column=0, padx=(0, 5), pady=5, sticky="w")
    ip_entry = ttk.Entry(conn_group, width=18)
    ip_entry.grid(row=1, column=1, pady=5, sticky="ew")

    ttk.Label(conn_group, text="Port:").grid(row=1, column=2, padx=(10, 5), pady=5, sticky="w")
    port_entry = ttk.Entry(conn_group, width=8)
    port_entry.grid(row=1, column=3, pady=5, sticky="w")

    ttk.Label(conn_group, text="Color:").grid(row=1, column=4, padx=(10, 5), pady=5, sticky="w")
    new_color_var = tk.StringVar(app, value=next_free_color())
    color_picker = ColorPicker(conn_group, new_color_var)
    color_picker.grid(row=1, column=5, pady=5, sticky="w")

    add_button = ttk.Button(conn_group, text="Add Connection",
                            command=lambda: add_connection(ip_entry, port_entry, new_color_var,
                                                           connections_listbox, dropdown))
    add_button.grid(row=1, column=6, padx=(10, 0), pady=5, sticky="ew")
    conn_group.grid_columnconfigure(1, weight=1)

    # Enter sends from anywhere in the window. In the New IP / Port fields it
    # adds the connection instead; the message box handles its own Enter.
    def on_add_enter(event):
        add_button.invoke()
        return "break"

    ip_entry.bind("<Return>", on_add_enter)
    port_entry.bind("<Return>", on_add_enter)
    app.bind("<Return>", lambda event: message_input.submit())
    app.bind("<KP_Enter>", lambda event: message_input.submit())

    # Bind connection selection
    connections_listbox.bind("<<ListboxSelect>>",
                            lambda event: on_connection_select(event, connections_listbox, log_text, current_log_label, dropdown.variable))
    connections_listbox.bind("<Button-1>", lambda event: toggle_connection_selection(event, connections_listbox))

    # Bind log click handler for text area
    bind_log_click(log_text, dropdown, message_input)

    # Re-enable the text widget for click events but keep it read-only
    log_text.config(state="normal", cursor="arrow")

    # Call setup_color_menu to bind the right-click action
    setup_color_menu(connections_listbox, log_text, current_log_label, dropdown)

    # Refresh connections and show all messages to start
    refresh_connections(connections_listbox, dropdown)
    on_connection_select(None, connections_listbox, log_text, current_log_label, dropdown.variable)

    # Modify polling to respect freeze_logs
    def modified_poll_logs():
        poll_logs(connections_listbox, log_text, current_log_label, freeze_logs)

    log_text.after(1000, modified_poll_logs)


    # Bind the focus-in event to stop flashing
    app.bind("<FocusIn>", stop_flashing_on_focus)

    return app


# go boldly forth
if __name__ == "__main__":
    try:
        store.init_schema()
        ensure_connection_colors()
        sounds.load()  # the app runs without sound if this fails
        message_queue = queue.Queue(maxsize=10)
        app = create_gui()
        app.mainloop()
    except Exception as e:
        print(f"Unhandled exception: {e}")
    finally:
        sounds.close()