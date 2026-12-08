import re
import webbrowser
import tkinter as tk
from tkinter import ttk
from tkinter import messagebox
import sqlite3
import threading
import queue
import socket
import datetime
import time

import ttkbootstrap as tb
import pygame


# Import the config file
from config import (
    APP_TITLE, CONNECTION_COLORS, DEFAULT_PORT, LOG_BG, UI_COLORS, WCAG_AA, WCAG_AAA,
)


# Global variables for message history
message_history = []
history_index = -1  # Tracks the position in the history

# Global variable to hold the server socket
server_socket_instance = None
server_thread_stop_event = threading.Event()  # Event to signal the server thread to stop

# for sound
last_sound_time = 0  # Tracks the last time a sound was played
sound_effects = {}

# Log Polling
server_active = False
latest_log_timestamp = None

# Colors
def fetch_connection_colors():
    """
    Fetch the connection colors from the database.
    Returns a dictionary mapping 'ip:port' to the assigned color.
    """
    conn = sqlite3.connect("chat_app.db")
    cursor = conn.cursor()
    cursor.execute("SELECT ip, port, color FROM connections")
    connection_colors = {f"{ip}:{port}": color for ip, port, color in cursor.fetchall()}
    conn.close()
    return connection_colors

def relative_luminance(hex_color):
    """WCAG 2.x relative luminance of a #RRGGBB color."""
    h = hex_color.lstrip("#")
    channels = [int(h[i:i + 2], 16) / 255 for i in (0, 2, 4)]
    linear = [c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in channels]
    return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2]

def contrast_ratio(fg, bg=LOG_BG):
    """WCAG 2.x contrast ratio between two #RRGGBB colors (1.0 - 21.0)."""
    lighter, darker = sorted((relative_luminance(fg), relative_luminance(bg)), reverse=True)
    return (lighter + 0.05) / (darker + 0.05)

def is_valid_hex(color):
    return bool(color) and re.fullmatch(r"#[0-9a-fA-F]{6}", color) is not None

def color_option_label(name, hex_color):
    """Menu label for a palette color, showing its WCAG contrast rating."""
    ratio = contrast_ratio(hex_color)
    level = "AAA" if ratio >= WCAG_AAA else "AA"
    return f"{name}  ({ratio:.1f}:1 {level})"

def color_name_for(hex_color):
    for name, value in CONNECTION_COLORS.items():
        if value.lower() == (hex_color or "").lower():
            return name
    return hex_color

def next_unused_color():
    """Return the hex of the first palette color no saved connection uses yet."""
    used = {(color or "").lower() for _, _, color in get_connections()}
    for value in CONNECTION_COLORS.values():
        if value.lower() not in used:
            return value
    # Everything is taken: cycle through the palette
    palette = list(CONNECTION_COLORS.values())
    return palette[len(used) % len(palette)]

def ensure_connection_colors():
    """
    Make sure every saved connection has a readable color. Connections with no
    color, a legacy color name, or a color below WCAG AA contrast on the log
    background are given the next unused palette color.
    """
    for ip, port, color in get_connections():
        if is_valid_hex(color) and contrast_ratio(color) >= WCAG_AA:
            continue
        save_connection(ip, port, next_unused_color())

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


# SQLite Database Setup
def init_db():
    conn = sqlite3.connect("chat_app.db")
    cursor = conn.cursor()

    # Check if the connections table exists
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS connections (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        ip TEXT,
        port INTEGER,
        color TEXT,
        UNIQUE(ip, port)
    )
    """)

    # Ensure the messages table exists with its current schema
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS messages (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        timestamp TEXT,
        ip TEXT,
        port INTEGER,
        message TEXT,
        delivery_status TEXT DEFAULT 'success'
    )
    """)

    conn.commit()
    conn.close()

# only used if we need to update, kept for knowledge
def update_db_schema():
    conn = sqlite3.connect("chat_app.db")
    cursor = conn.cursor()

    # Check if the delivery_status column exists, and add it if not
    cursor.execute("PRAGMA table_info(messages)")
    columns = cursor.fetchall()
    if not any(column[1] == "delivery_status" for column in columns):
        cursor.execute("ALTER TABLE messages ADD COLUMN delivery_status TEXT DEFAULT 'success'")
        print("Added delivery_status column to messages table.")

    conn.commit()
    conn.close()



# Client/Server Related
def send_message(ip, port, message, log_callback):
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as client_socket:
            client_socket.connect((ip, port))
            client_socket.sendall(message.encode("utf-8"))
            timestamp = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            log_callback(f"[{timestamp}] {ip}:{port}: {message}")
            save_message(timestamp, ip, port, message, delivery_status="success")
    except Exception as e:
        timestamp = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        log_callback(f"[{timestamp}] Failed to send message to {ip}:{port}. Error: {e}")
        save_message(timestamp, ip, port, message, delivery_status="failure")
        messagebox.showerror("Error", f"Failed to send message: {e}")

def start_server_with_default(server_port_entry, message_queue, log_callback):
    """
    Start the server and enable the polling mechanism.
    """
    global server_active
    port = server_port_entry.get()
    try:
        port = int(port) if port else DEFAULT_PORT
        if server_active:
            log_callback("Server is already running.")
            return  # Prevent starting a new server instance
        start_server(port, message_queue, log_callback)
        server_active = True  # Set the flag to indicate the server is running
        log_callback("Server started successfully.")
    except ValueError:
        messagebox.showerror("Error", "Port must be a valid number")
    except Exception as e:
        log_callback(f"Error starting server: {e}")

def start_server(listen_port, message_queue, log_callback):
    """
    Starts a server to listen on a given port for incoming connections.
    Ensures no duplicate server starts and handles client connections in separate threads.
    
    :param listen_port: Port number for the server to listen on.
    :param message_queue: Queue for passing received messages.
    :param log_callback: Function to log messages or errors.
    """
    global server_socket_instance, server_thread_stop_event

    def server_thread():
        """
        The main server loop that listens for incoming connections
        and starts a new thread to handle each client.
        """
        try:
            # Create and configure the server socket
            server_socket_instance = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            server_socket_instance.bind(("0.0.0.0", listen_port))
            server_socket_instance.listen(10)  # Allow up to 10 pending connections
            log_callback(f"Server listening on port {listen_port}...")

            while not server_thread_stop_event.is_set():
                try:
                    server_socket_instance.settimeout(1.0)  # Timeout for accept()
                    conn, addr = server_socket_instance.accept()  # Wait for a connection
                    log_callback(f"New connection from {addr[0]}:{addr[1]}")
                    # Start a new thread to handle the client
                    threading.Thread(target=handle_client, args=(conn, addr), daemon=True).start()
                except socket.timeout:
                    continue  # Allow the loop to check for `server_thread_stop_event`
                except Exception as e:
                    log_callback(f"Error accepting client: {e}")
        except Exception as e:
            log_callback(f"Fatal server error: {e}")
        finally:
            # Ensure the server socket is properly closed
            if server_socket_instance:
                server_socket_instance.close()
                server_socket_instance = None
            log_callback("Server thread exiting.")

    def handle_client(conn, addr):
        """
        Handles communication with a single client.
        Receives data, logs the message, and saves it to the database.
        """
        try:
            # Read until the sender closes the socket (senders close right after
            # sendall), so long multiline messages are not cut off at 1024 bytes.
            conn.settimeout(10.0)
            chunks = []
            while True:
                chunk = conn.recv(4096)
                if not chunk:
                    break
                chunks.append(chunk)
            data = b"".join(chunks).decode("utf-8", errors="replace")
            if data:
                timestamp = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                log_callback(f"[{timestamp}] {addr[0]}:{addr[1]}: {data}")
                # Save first, and never block on the queue: nothing consumes it yet,
                # so a blocking put() hung every handler after the 10th message.
                save_message(timestamp, addr[0], addr[1], data)
                try:
                    message_queue.put_nowait((timestamp, addr[0], addr[1], data))
                except queue.Full:
                    pass
        except Exception as e:
            log_callback(f"Error handling client {addr}: {e}")
        finally:
            conn.close()

    # Ensure no duplicate server starts
    if server_active:
        log_callback("Server is already active.")
        return

    # Clear the stop event and start the server thread
    server_thread_stop_event.clear()
    threading.Thread(target=server_thread, daemon=True).start()
    log_callback("Server thread started.")

def stop_server(log_callback):
    global server_thread_stop_event, server_socket_instance
    server_thread_stop_event.set()
    if server_socket_instance:
        try:
            server_socket_instance.close()
        except Exception as e:
            log_callback(f"Error closing server socket: {e}")
        finally:
            server_socket_instance = None
    log_callback("Server stopping...")

def toggle_server_status(start_button, server_port_entry, message_queue, log_callback, connections_listbox, log_text, current_log_label, freeze_logs):
    global server_active

    if server_active:  # Stop the server
        stop_server(log_callback)
        start_button.config(text="Start Server", style="ServerStopped.TButton")
        server_active = False
    else:  # Start the server
        start_server_with_default(server_port_entry, message_queue, log_callback)
        if server_active:  # Server started successfully
            start_button.config(text="Server Running", style="ServerRunning.TButton")
            poll_logs(connections_listbox, log_text, current_log_label, freeze_logs)



# Database Save Functions
def save_message(timestamp, ip, port, message, delivery_status="success"):
    conn = sqlite3.connect("chat_app.db")
    cursor = conn.cursor()
    cursor.execute(
        "INSERT INTO messages (timestamp, ip, port, message, delivery_status) VALUES (?, ?, ?, ?, ?)",
        (timestamp, ip, port, message, delivery_status)
    )
    conn.commit()
    conn.close()

def get_connections():
    conn = sqlite3.connect("chat_app.db")
    cursor = conn.cursor()
    cursor.execute("SELECT ip, port, color FROM connections")
    connections = cursor.fetchall()
    conn.close()
    return connections

def save_connection(ip, port, color=None):
    """
    Save or update a connection's details in the database.
    Ensures each combination of ip:port is unique, and updates the color if necessary.
    """
    if not is_valid_hex(color):
        # Accept a palette name; otherwise pick the next unused palette color
        color = CONNECTION_COLORS.get(color) or next_unused_color()
    conn = sqlite3.connect("chat_app.db")
    cursor = conn.cursor()
    try:
        cursor.execute("INSERT OR IGNORE INTO connections (ip, port, color) VALUES (?, ?, ?)", (ip, port, color))
        cursor.execute("UPDATE connections SET color = ? WHERE ip = ? AND port = ?", (color, ip, port))
        conn.commit()
    except sqlite3.Error as e:
        messagebox.showerror("Database Error", f"Failed to save connection: {e}")
    finally:
        conn.close()

def delete_connection(ip, port):
    """Remove a saved connection. Its message history is left in place."""
    conn = sqlite3.connect("chat_app.db")
    try:
        conn.execute("DELETE FROM connections WHERE ip = ? AND port = ?", (ip, port))
        conn.commit()
    finally:
        conn.close()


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
    """
    Log callback with distinct sounds for sent and received messages.
    No sounds for server messages or errors.
    """
    log_text["state"] = "normal"
    log_text.insert("end", message + "\n")
    log_text["state"] = "disabled"
    log_text.see("end")
    
    # Skip sounds for server messages and errors
    if message.startswith("Server") or "Failed to send message" in message:
        pass
    # Check if this is an actual message with timestamp
    elif "[" in message and "]" in message:
        # Check if it's a sent message (they end with the actual message text)
        # or a received message (they end with the IP:port)
        is_sent = not bool(re.search(r'\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3}:\d+$', message))
        play_notification('sent' if is_sent else 'received')
    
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
        conn = sqlite3.connect("chat_app.db")
        cursor = conn.cursor()
        cursor.execute("DELETE FROM messages WHERE ip = ?", (ip,))
        conn.commit()
        conn.close()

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
    global latest_log_timestamp, server_active

    # Skip polling if the server is not active or logs are frozen
    if not server_active or freeze_logs.get():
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
    # Tag configuration remains the same...

    conn = sqlite3.connect("chat_app.db")
    cursor = conn.cursor()

    if selected_ip_port == "All Messages":
        # First, get total count
        cursor.execute("SELECT COUNT(*) FROM messages")
        total_messages = cursor.fetchone()[0]
        
        # Then get the messages with a larger limit
        query = """
            SELECT timestamp, ip, port, message, delivery_status
            FROM messages
            ORDER BY timestamp DESC
            LIMIT ?
        """
        cursor.execute(query, (limit,))
        logs = cursor.fetchall()
        logs = sorted(logs, key=lambda x: x[0])  # Sort chronologically
    else:
        ip, port = selected_ip_port.split(":")
        port = int(port)

        # Get messages for specific connection with a larger limit
        outgoing_query = """
            SELECT timestamp, ip, port, message, delivery_status
            FROM messages
            WHERE ip = ? AND port = ?
            ORDER BY timestamp DESC
            LIMIT ?
        """
        cursor.execute(outgoing_query, (ip, port, limit))
        outgoing_logs = cursor.fetchall()

        incoming_query = """
            SELECT timestamp, ip, port, message, delivery_status
            FROM messages
            WHERE ip = ? AND port != ?
            ORDER BY timestamp DESC
            LIMIT ?
        """
        cursor.execute(incoming_query, (ip, port, limit))
        incoming_logs = cursor.fetchall()

        # Combine and sort chronologically
        logs = sorted(outgoing_logs + incoming_logs, key=lambda x: x[0])

    conn.close()

    log_text["state"] = "normal"
    log_text.delete("1.0", "end")

    server_ports = {int(key.split(":")[1]) for key in connection_colors}
    base_ip_colors = {key.split(":")[0]: color for key, color in connection_colors.items()}

    for timestamp, msg_ip, msg_port, message, delivery_status in logs:
        msg_port = int(msg_port)
        connection_key = f"{msg_ip}:{msg_port}"
        color = connection_colors.get(connection_key) or base_ip_colors.get(msg_ip)
        resolved_color = color if is_valid_hex(color) else CONNECTION_COLORS.get(color, "#FFFFFF")

        if resolved_color not in log_text.tag_names():
            log_text.tag_configure(resolved_color, foreground=resolved_color)

        timestamp_line = f"{timestamp} {msg_ip}: "
        log_text.insert("end", timestamp_line, resolved_color)

        status_display = f" (FAILED)" if delivery_status == "failure" else ""
        is_outgoing = msg_port in server_ports

        if is_outgoing:
            log_text.insert("end", f"{message}{status_display}\n", "white bold")
        else:
            log_text.insert("end", f"{message}{status_display}\n", resolved_color)

    make_links_clickable(log_text)

    log_text["state"] = "disabled"
    log_text.see("end")


# Sound System
def play_background_music(music_file, volume=0.5, loop=True):
    """
    Play background music (separate from sound effects).
    
    :param music_file: Path to music file
    :param volume: Volume level (0.0 to 1.0)
    :param loop: Whether to loop the music
    """
    try:
        if pygame.mixer.get_init():
            pygame.mixer.music.load(music_file)
            pygame.mixer.music.set_volume(volume)
            pygame.mixer.music.play(-1 if loop else 0)
    except Exception as e:
        print(f"Error playing background music: {e}")

def stop_background_music():
    """Stop any playing background music."""
    if pygame.mixer.get_init() and pygame.mixer.music.get_busy():
        pygame.mixer.music.stop()

def set_volume(volume, channel=None):
    """
    Set volume for specific channel or all channels.
    
    :param volume: Volume level (0.0 to 1.0)
    :param channel: Channel number or None for all channels
    """
    if pygame.mixer.get_init():
        if channel is None:
            # Set volume for all channels
            for i in range(pygame.mixer.get_num_channels()):
                pygame.mixer.Channel(i).set_volume(volume)
        else:
            # Set volume for specific channel
            pygame.mixer.Channel(channel).set_volume(volume)

def init_sound():
    """
    Initialize the pygame mixer with optimal settings and load sent/received sounds.
    Returns True if initialization successful, False otherwise.
    """
    global sound_effects  # Explicitly use the global dictionary
    try:
        pygame.mixer.init(
            frequency=44100,    # Standard CD quality
            size=-16,          # 16-bit sound
            channels=2,        # Stereo
            buffer=512        # Smaller buffer for better responsiveness
        )
        
        # Set up multiple channels for different sound types
        pygame.mixer.set_num_channels(8)  # Allow up to 8 simultaneous sounds
        
        # Pre-load both notification sounds
        try:
            sound_effects['sent'] = pygame.mixer.Sound("sent.wav")
            sound_effects['received'] = pygame.mixer.Sound("received.wav")
            
            # Set their volumes (can be adjusted as needed)
            sound_effects['sent'].set_volume(0.3)
            sound_effects['received'].set_volume(0.3)
            
            print("Notification sounds loaded successfully")
        except Exception as e:
            print(f"Error loading notification sounds: {e}")
            return False
            
        return True
    except Exception as e:
        print(f"Error initializing sound system: {e}")
        return False

def play_notification(sound_type='received', cooldown=0.1):
    """
    Play either sent or received notification sound.
    
    :param sound_type: Type of sound to play ('sent' or 'received')
    :param cooldown: Minimum time between sounds
    """
    global last_sound_time, sound_effects
    now = time.time()
    
    if now - last_sound_time < cooldown:
        return
    
    try:
        if pygame.mixer.get_init() and sound_type in sound_effects:
            sound_effects[sound_type].play()
            last_sound_time = now
    except Exception as e:
        print(f"Error playing {sound_type} sound: {e}")

def cleanup_sound():
    """Clean up sound system resources."""
    global sound_effects
    try:
        # Clear the sound effects dictionary
        sound_effects.clear()
        pygame.mixer.quit()
        print("Sound system cleaned up successfully")
    except Exception as e:
        print(f"Error cleaning up sound system: {e}")

# Message History
def get_message_text(message_entry):
    return message_entry.get("1.0", "end-1c")

def set_message_text(message_entry, text):
    message_entry.delete("1.0", "end")
    message_entry.insert("1.0", text)

def send_and_clear(ip_dropdown, message_entry, log_text):
    global history_index
    message = get_message_text(message_entry).rstrip("\n")
    if not message.strip():  # Skip sending empty messages
        return

    # Validate and parse dropdown value
    dropdown_value = ip_dropdown.get()
    try:
        ip, port = dropdown_value.split(":")
        port = int(port)
    except ValueError:
        messagebox.showerror("Error", "Choose who to send to under \"Their Connection\" first.")
        return

    # Send the message
    send_message(
        ip, port, message,
        lambda msg: log_callback(log_text, msg)
    )
    # Add to history and reset history index
    message_history.append(message)
    history_index = len(message_history)  # Reset to allow new input

    # Clear the entry and reset focus
    message_entry.delete("1.0", "end")
    message_entry.focus()

def navigate_history(event, message_entry):
    """
    Up on the first line / Down on the last line recalls message history.
    Anywhere else the arrow keys move the cursor as normal.
    """
    global history_index
    if not message_history:
        return None

    cursor_line = int(message_entry.index("insert").split(".")[0])
    last_line = int(message_entry.index("end-1c").split(".")[0])
    if event.keysym == "Up" and cursor_line != 1:
        return None
    if event.keysym == "Down" and cursor_line != last_line:
        return None

    if event.keysym == "Up":
        history_index = max(0, history_index - 1)
    elif event.keysym == "Down":
        history_index = min(len(message_history), history_index + 1)

    if 0 <= history_index < len(message_history):
        set_message_text(message_entry, message_history[history_index])
    elif history_index == len(message_history):  # Reset for new input
        message_entry.delete("1.0", "end")
    return "break"



# Connection Management
def add_connection(ip_entry, port_entry, color_var, connections_listbox, ip_dropdown, selected_connection):
    ip, port = ip_entry.get().strip(), port_entry.get().strip()
    if not (ip and port):
        messagebox.showerror("Error", "Enter both an IP and a port.")
        return
    try:
        port = int(port)
    except ValueError:
        messagebox.showerror("Error", "Port must be a number")
        return
    try:
        save_connection(ip, port, color_var.get())
    except sqlite3.IntegrityError as e:
        messagebox.showerror("Error", f"Failed to add connection: {e}")
        return

    refresh_connections(connections_listbox, ip_dropdown, selected_connection)
    selected_connection.set(f"{ip}:{port}")  # Ready to send to the new connection
    ip_entry.delete(0, "end")
    port_entry.delete(0, "end")
    color_var.set(next_unused_color())  # Suggest a fresh color for the next one
    messagebox.showinfo("Success", f"Connection {ip}:{port} added successfully.")

def create_color_picker(parent, color_var):
    """
    A menubutton listing the WCAG palette. color_var holds the chosen hex value;
    the button shows the color's name drawn in that color.
    """
    picker = tk.Menubutton(parent, relief="raised", width=12, anchor="w")
    # Configure after creation: ttkbootstrap restyles tk widgets in the constructor,
    # which would replace this background with the theme's blue and hurt contrast.
    picker.configure(bg=LOG_BG, activebackground=LOG_BG, highlightthickness=0)
    menu = tk.Menu(picker, tearoff=0, bg=LOG_BG)
    picker["menu"] = menu
    for name, hex_color in CONNECTION_COLORS.items():
        menu.add_command(
            label=color_option_label(name, hex_color),
            foreground=hex_color,
            activeforeground=hex_color,
            command=lambda c=hex_color: color_var.set(c),
        )

    def update_picker(*_):
        hex_color = color_var.get()
        picker.config(text=f"■ {color_name_for(hex_color)}", fg=hex_color, activeforeground=hex_color)

    color_var.trace_add("write", update_picker)
    update_picker()
    return picker

def create_custom_dropdown(parent, connections):
    """
    Create a dropdown of saved connections, each drawn in its own color.
    The dropdown's text takes on the color of the selected connection.
    """
    selected_connection = tk.StringVar(parent)
    default_text = "Select Connection"
    selected_connection.set(default_text)

    dropdown_menu = tk.OptionMenu(parent, selected_connection, default_text)
    dropdown_menu.config(bg=LOG_BG, activebackground=LOG_BG, highlightthickness=0, anchor="w")
    dropdown_menu["menu"].config(bg=LOG_BG)
    dropdown_menu["menu"].delete(0, "end")

    for conn, color in connections:
        dropdown_menu["menu"].add_command(
            label=conn,
            command=lambda c=conn: selected_connection.set(c),
            foreground=color if is_valid_hex(color) else "#FFFFFF",
        )

    def update_dropdown_color(*_):
        color = fetch_connection_colors().get(selected_connection.get(), "#FFFFFF")
        dropdown_menu.config(fg=color, activeforeground=color)

    selected_connection.trace_add("write", update_dropdown_color)
    update_dropdown_color()

    return dropdown_menu, selected_connection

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

def remove_selected_connection(selected_connection, connections_listbox, custom_dropdown):
    """Delete the connection shown in Send To, after confirming."""
    target = selected_connection.get()
    try:
        ip, port = target.split(":")
        port = int(port)
    except ValueError:
        messagebox.showerror("Error", "Choose a connection under \"Send To\" to delete.")
        return
    if not messagebox.askyesno(
        "Delete Connection",
        f"Delete {target} from your connections?\n\n"
        "Its message history is kept; use Delete Logs to remove that too.",
    ):
        return

    delete_connection(ip, port)
    selected_connection.set("Select Connection")
    refresh_connections(connections_listbox, custom_dropdown, selected_connection)
    connections_listbox.event_generate("<<ListboxSelect>>")  # Re-sync heading and log

def refresh_connections(connections_listbox, custom_dropdown=None, selected_connection=None):
    """
    Refresh the connections listbox and update the custom dropdown with saved connections and colors.
    """
    previous = current_log_filter(connections_listbox)
    connections = [(f"{ip}:{port}", color) for ip, port, color in get_connections()]
    connections_listbox.delete(0, "end")

    # Populate the listbox with connections in their assigned colors
    for idx, (conn, color) in enumerate(connections):
        connections_listbox.insert("end", conn)
        if is_valid_hex(color):
            connections_listbox.itemconfig(idx, {"fg": color, "selectforeground": color})
        if conn == previous:
            connections_listbox.selection_set(idx)  # Keep the selection across refreshes

    # Update the custom dropdown if provided
    if custom_dropdown:
        # Use the passed StringVar, or fall back to the OptionMenu's own bound
        # variable so callers that don't pass it still get working menu items.
        var_name = str(selected_connection) if selected_connection is not None \
            else str(custom_dropdown.cget("textvariable"))
        set_selection = lambda value: custom_dropdown.setvar(var_name, value)

        menu = custom_dropdown["menu"]
        menu.delete(0, "end")  # Clear previous menu items
        for conn, color in connections:
            menu.add_command(
                label=conn,
                command=lambda c=conn: set_selection(c),  # Update the bound variable
                foreground=color if is_valid_hex(color) else "#FFFFFF"
            )

        # Re-write the current value so the dropdown re-colors itself
        set_selection(custom_dropdown.getvar(var_name))

def bind_log_click(log_text, selected_connection, message_entry):
    """
    Bind click events on the log text area to populate the server:port in the dropdown
    and focus the message entry field.
    
    :param log_text: The text widget containing logs
    :param selected_connection: StringVar linked to the dropdown
    :param message_entry: The entry widget for new messages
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
                
                # Query database for the IP
                conn = sqlite3.connect("chat_app.db")
                cursor = conn.cursor()
                cursor.execute("SELECT ip, port FROM connections WHERE ip = ? LIMIT 1", (clicked_ip,))
                result = cursor.fetchone()
                conn.close()
                
                if result:
                    ip, port = result
                    selected_connection.set(f"{ip}:{port}")
                else:
                    print(f"No connection found for IP: {clicked_ip}")

            # Focus the message entry regardless of whether we found an IP
            message_entry.focus_set()
            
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
    input_frame = ttk.Frame(right_frame)
    input_frame.grid(row=1, column=0, columnspan=2, pady=(8, 0), sticky="ew")
    input_frame.grid_columnconfigure(0, weight=1)

    message_entry = tk.Text(input_frame, height=4, wrap="word", undo=True,
                            bg=LOG_BG, fg="#FFFFFF", insertbackground="#FFFFFF",
                            highlightthickness=0)
    message_scroll = ttk.Scrollbar(input_frame, orient="vertical", command=message_entry.yview)
    message_entry["yscrollcommand"] = message_scroll.set
    message_entry.grid(row=0, column=0, sticky="ew")
    message_scroll.grid(row=0, column=1, sticky="ns")

    send_button = ttk.Button(input_frame, text="Send",
                             command=lambda: send_and_clear(selected_connection, message_entry, log_text))
    send_button.grid(row=0, column=2, padx=(8, 0), sticky="ns")
    ttk.Label(input_frame, text="Enter to send  \u00b7  Shift+Enter for a new line",
              font=("Helvetica", 8)).grid(row=1, column=0, columnspan=3, pady=(2, 0), sticky="w")

    def on_enter(event):
        send_and_clear(selected_connection, message_entry, log_text)
        return "break"  # Don't also insert a newline

    def on_shift_enter(event):
        message_entry.insert("insert", "\n")
        message_entry.see("insert")
        return "break"

    message_entry.bind("<Return>", on_enter)  # returns "break", so the window-level Enter won't double-send
    message_entry.bind("<KP_Enter>", on_enter)
    message_entry.bind("<Shift-Return>", on_shift_enter)
    message_entry.bind("<Up>", lambda event: navigate_history(event, message_entry))
    message_entry.bind("<Down>", lambda event: navigate_history(event, message_entry))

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
    connections = [(f"{ip}:{port}", color) for ip, port, color in get_connections()]
    custom_dropdown, selected_connection = create_custom_dropdown(conn_group, connections)
    custom_dropdown.grid(row=0, column=1, columnspan=5, pady=5, sticky="ew")

    delete_conn_button = ttk.Button(conn_group, text="Delete Connection", bootstyle="danger-outline",
                                    command=lambda: remove_selected_connection(
                                        selected_connection, connections_listbox, custom_dropdown))
    delete_conn_button.grid(row=0, column=6, padx=(10, 0), pady=5, sticky="ew")

    ttk.Label(conn_group, text="New IP:").grid(row=1, column=0, padx=(0, 5), pady=5, sticky="w")
    ip_entry = ttk.Entry(conn_group, width=18)
    ip_entry.grid(row=1, column=1, pady=5, sticky="ew")

    ttk.Label(conn_group, text="Port:").grid(row=1, column=2, padx=(10, 5), pady=5, sticky="w")
    port_entry = ttk.Entry(conn_group, width=8)
    port_entry.grid(row=1, column=3, pady=5, sticky="w")

    ttk.Label(conn_group, text="Color:").grid(row=1, column=4, padx=(10, 5), pady=5, sticky="w")
    new_color_var = tk.StringVar(app, value=next_unused_color())
    color_picker = create_color_picker(conn_group, new_color_var)
    color_picker.grid(row=1, column=5, pady=5, sticky="w")

    add_button = ttk.Button(conn_group, text="Add Connection",
                            command=lambda: add_connection(ip_entry, port_entry, new_color_var,
                                                           connections_listbox, custom_dropdown,
                                                           selected_connection))
    add_button.grid(row=1, column=6, padx=(10, 0), pady=5, sticky="ew")
    conn_group.grid_columnconfigure(1, weight=1)

    # Enter sends from anywhere in the window. In the New IP / Port fields it
    # adds the connection instead; the message box handles its own Enter.
    def on_add_enter(event):
        add_button.invoke()
        return "break"

    ip_entry.bind("<Return>", on_add_enter)
    port_entry.bind("<Return>", on_add_enter)
    app.bind("<Return>", lambda event: send_button.invoke())
    app.bind("<KP_Enter>", lambda event: send_button.invoke())

    # Bind connection selection
    connections_listbox.bind("<<ListboxSelect>>",
                            lambda event: on_connection_select(event, connections_listbox, log_text, current_log_label, selected_connection))
    connections_listbox.bind("<Button-1>", lambda event: toggle_connection_selection(event, connections_listbox))

    # Bind log click handler for text area
    bind_log_click(log_text, selected_connection, message_entry)

    # Re-enable the text widget for click events but keep it read-only
    log_text.config(state="normal", cursor="arrow")

    # Call setup_color_menu to bind the right-click action
    setup_color_menu(connections_listbox, log_text, current_log_label, custom_dropdown)

    # Refresh connections and show all messages to start
    refresh_connections(connections_listbox, custom_dropdown, selected_connection)
    on_connection_select(None, connections_listbox, log_text, current_log_label, selected_connection)

    # Modify polling to respect freeze_logs
    def modified_poll_logs():
        poll_logs(connections_listbox, log_text, current_log_label, freeze_logs)

    log_text.after(1000, modified_poll_logs)


    # Bind the focus-in event to stop flashing
    app.bind("<FocusIn>", stop_flashing_on_focus)

    return app


# go boldly forth
if __name__ == "__main__":
    #update_db_schema()
    try:
        init_db()
        ensure_connection_colors()
        if init_sound():
            # Optional: Start background music
            # play_background_music("background.mp3", volume=0.3)
            
            message_queue = queue.Queue(maxsize=10)
            app = create_gui()
            app.mainloop()
    except Exception as e:
        print(f"Unhandled exception: {e}")
    finally:
        cleanup_sound()