"""ChatApp with files wired in (v2.7.0): offers, Attach…, screenshots, the file line actions and
what Delete Logs, Erase, a lock reset, auto-delete and quitting do to files."""
import os
import secrets
import sqlite3
import time

import pytest
import test_app
from conftest import TEST_PW
from file_nodes import RETRY_DELAYS, Node
from PIL import Image
from test_app import (
    CORAL,
    days_ago,
    errors,
    idle_auto_delete,
    log_text,
    menu_labels,
    pump,
    set_password_via_dialog,
)
from test_files_send import Gate

from chatter import app as app_module
from chatter import file_store, transfer, wire
from chatter.address import format_key
from chatter.config import APP_TITLE
from chatter.file_store import EncryptedFile
from chatter.keyring import Decoded
from chatter.network import send_message
from chatter.storage import FileInfo, Message
from chatter.thumbs import png_bytes

PW = "Correct-Horse-9!"
HOST = "127.0.0.1"
FREE = 10 << 40  # the disk space the app sees, whatever this machine has
ANN = ("10.0.0.5", 7000)
ANN_KEY = format_key(*ANN)

# test_app's fixtures, used here by name (assigned rather than imported: an argument named like an
# imported name reads as shadowing it).
app = test_app.app
hosts = test_app.hosts
default_port = test_app.default_port


@pytest.fixture
def peer(app, tmp_path, monkeypatch):
    """A second PyChatter without Tk (file_nodes.Node) on 127.0.0.1; each is the other's
    password contact. Pieces are 1 KB and retries quick."""
    monkeypatch.setattr(file_store, "PIECE_SIZE", 1024)
    monkeypatch.setattr(transfer, "CONNECT_SECONDS", 0.5)
    monkeypatch.setattr(app.files, "_disk_free", lambda path: FREE)
    app.files.retry_delays = RETRY_DELAYS
    node = Node(tmp_path, "peer")
    app.add_connection(HOST, str(node.port), "Peer", CORAL)
    set_password_via_dialog(app, format_key(HOST, node.port), PW)
    node.store.save_connection(HOST, app.server_control.port, "#ffffff", "app")
    node.store.set_password(HOST, app.server_control.port, PW)
    node.keyring.update(node.store.connections())
    yield node
    node.stop()


def app_key(app) -> str:
    """The app's key in the peer's contacts."""
    return format_key(HOST, app.server_control.port)


def pump_all(app, peer, cond, timeout=5.0) -> bool:
    """Run the app's Tk loop and hand the peer its events until `cond()` holds."""
    deadline = time.monotonic() + timeout
    while not cond():
        if time.monotonic() > deadline:
            return False
        app.root.update()
        for event in peer.events.take():
            peer.dispatch(event)
        time.sleep(0.01)
    return True


def offer_ctl(size: int, name: str = "big.iso") -> dict:
    return {"kind": "file_offer", "file_id": secrets.token_hex(16), "name": name, "size": size,
            "sha256": "ab" * 32, "mime": "application/octet-stream", "thumb": None}


def send_from_peer(app, peer, tmp_path, data: bytes, name: str = "doc.bin") -> str:
    path = tmp_path / name
    path.write_bytes(data)
    assert peer.files.send_file(app_key(app), path) is None
    return [m for m in peer.store.file_messages() if m.direction == "out"][-1].file.id


def app_state(app, file_id: str) -> str:
    m = next((m for m in app.store.file_messages() if m.file.id == file_id), None)
    return m.file.state if m is not None else ""


def add_ann(app, password: str = "") -> None:
    app.add_connection(ANN[0], str(ANN[1]), "Ann", CORAL)
    if password:
        set_password_via_dialog(app, ANN_KEY, password)


def stored_row(app, state: str, data: bytes = b"0123456789", name: str = "old.bin",
               timestamp: str | None = None) -> tuple[int, FileInfo]:
    """An incoming file row from Ann with its stored (encrypted) copy in files/."""
    info = FileInfo(secrets.token_hex(16), name, len(data), "ab" * 32, state=state,
                    key=secrets.token_bytes(32), disk=secrets.token_hex(16))
    app.store.files_dir.mkdir(parents=True, exist_ok=True)
    EncryptedFile(app.store.stored_path(info.disk), info.key, info.id).write_all(data)
    row_id = app.store.save_message(Message(timestamp or days_ago(0), *ANN, name, "in", peer=ANN[0],
                                            file=info))
    return row_id, info


def attach_state(app) -> str:
    return str(app.message_input.attach_button.cget("state"))


# Receiving
def test_incoming_offer_shows_accept_line(app, peer):
    peer.events.send_control(HOST, app.server_control.port, offer_ctl(300 << 20))
    assert pump_all(app, peer, lambda: "Accept · Decline" in log_text(app))
    assert "big.iso · 300.0 MB · Accept · Decline" in log_text(app)
    assert "received" in app.sounds.played
    [m] = app.store.messages()  # only the file row: the control itself is never saved as text
    assert m.file is not None and m.file.state == "offered"


def test_accept_click_receives_file(app, peer, tmp_path):
    app.store.set_file_settings(0, 10)  # nothing downloads by itself
    data = os.urandom(5000)
    file_id = send_from_peer(app, peer, tmp_path, data)
    assert pump_all(app, peer, lambda: "Accept · Decline" in log_text(app))
    [m] = app.store.file_messages()
    app.on_file_action(m, "accept")
    assert pump_all(app, peer, lambda: "Save as…" in log_text(app) and peer.state(file_id) == "done")
    assert app.files.open_bytes(file_id) == data


def test_repeated_offer_dropped(app, peer):
    data, _ = peer.keyring.encode_control(app_key(app), offer_ctl(300 << 20))
    for _ in range(2):
        send_message(HOST, app.server_control.port, data)
    assert pump_all(app, peer, lambda: "Ignored a repeated message from Peer" in log_text(app))
    assert len(app.store.messages()) == 1


def test_file_events_never_saved_or_shown_as_failures(app, tk_root, dialogs):
    post = app.events.poster()
    msg_id = secrets.token_hex(16)
    post("control_sent", {"kind": "file_accept", "file_id": "ab" * 16}, msg_id)
    post("control_failed", {"kind": "file_cancel", "file_id": "ab" * 16}, OSError("no route"))
    for kind, args in (("file_progress", (1,)), ("file_finished", ("done", "")),
                       ("file_prepared", ("", None, "")), ("file_save_progress", (10,)),
                       ("file_saved", ("C:/x", ""))):
        post(kind, "cd" * 16, *args)
    assert pump(tk_root, lambda: app.events.queue.empty())
    pump(tk_root, lambda: False, 0.3)
    assert app.store.messages() == [] and errors(dialogs) == []
    assert app.store.is_seen(msg_id)  # its id: a copy bounced back is a repeat


def test_undecrypted_control_deleted_once_password_set(app, tk_root):
    """A control that arrived before the password was set is deleted when it opens."""
    app.add_connection(HOST, "7001", "Ann", CORAL)
    frame = wire.seal_control(offer_ctl(10), PW, os.urandom(16), wire.KeyCache(), secrets.token_hex(16),
                              int(time.time()))
    send_message(HOST, app.server_control.port, frame)
    assert pump(tk_root, lambda: len(app.store.messages()) == 1)
    assert app.store.messages()[0].status == "undecrypted"
    set_password_via_dialog(app, format_key(HOST, 7001), PW)
    assert app.store.messages() == []


# Sending
def test_attach_disabled_without_password(app):
    assert attach_state(app) == "disabled"  # nobody to send to yet
    assert app.message_input._attach_tip_text == "Select a connection first"
    add_ann(app)
    assert app.target == ANN_KEY and attach_state(app) == "disabled"
    assert app.message_input._attach_tip_text == "Set a password for Ann to send files"
    set_password_via_dialog(app, ANN_KEY, PW)
    assert attach_state(app) == "normal"
    assert app.connections.set_password(ANN_KEY, "")  # removed again
    assert attach_state(app) == "disabled"


def test_attach_sends(app, dialogs, monkeypatch, tmp_path):
    path = tmp_path / "doc.bin"
    path.write_bytes(b"data")
    sent, picks, answer = [], [], [None]
    monkeypatch.setattr(app.files, "send_file", lambda key, p: sent.append((key, p)) or answer[0])
    monkeypatch.setattr(app_module.filedialog, "askopenfilename", lambda **kw: picks.append(kw) or str(path))
    app.attach()
    assert errors(dialogs) == [("showerror", "Error", "Select who to send to in the Connections list first.")]
    assert picks == []
    add_ann(app, PW)
    app.attach()
    assert sent == [(ANN_KEY, path)] and picks[0]["parent"] is app.root
    answer[0] = "Pick a file to send"
    app.attach()
    assert errors(dialogs)[-1] == ("showerror", "Error", "Pick a file to send")
    monkeypatch.setattr(app_module.filedialog, "askopenfilename", lambda **kw: "")  # cancelled
    app.attach()
    assert len(sent) == 2


def test_paste_screenshot_opens_dialog(app, dialogs, monkeypatch):
    image = Image.new("RGB", (64, 48), (200, 30, 30))
    monkeypatch.setattr(app_module.ImageGrab, "grabclipboard", lambda: image)
    assert app.paste_image() is True
    assert errors(dialogs) == [("showerror", "Error", "Select who to send to in the Connections list first.")]
    add_ann(app)
    assert app.paste_image() is True
    assert errors(dialogs)[-1] == ("showerror", "Error", "Set a password for Ann to send files")
    assert app.dialogs.get("screenshot") is None
    set_password_via_dialog(app, ANN_KEY, PW)
    assert app.paste_image() is True
    dialog = app.dialogs.get("screenshot")
    dialog.withdraw()
    assert dialog.winfo_exists() and dialog.question_label.cget("text") == "Send this screenshot to Ann?"
    sent = []
    monkeypatch.setattr(app.files, "send_screenshot", lambda key, png: sent.append((key, png)))
    dialog.send()
    assert sent == [(ANN_KEY, png_bytes(image))]


def test_paste_text_falls_through(app, monkeypatch):
    monkeypatch.setattr(app_module.ImageGrab, "grabclipboard", lambda: None)
    assert app.paste_image() is False
    monkeypatch.setattr(app_module.ImageGrab, "grabclipboard", lambda: ["C:/copied/file.txt"])
    assert app.paste_image() is False
    assert app.dialogs.get("screenshot") is None


# The file line's actions
def test_view_opens_viewer_and_saves(app, tk_root, dialogs, monkeypatch, tmp_path):
    add_ann(app, PW)
    png = png_bytes(Image.new("RGB", (64, 48), (30, 200, 30)))
    row_id, info = stored_row(app, "done", png, "photo.png")
    app.files.load()
    app.on_file_action(app.store.message(row_id), "view")
    viewer = app.dialogs.get("viewer")
    viewer.withdraw()
    assert viewer.winfo_exists() and viewer.title() == "photo.png"
    dest = tmp_path / "out.png"
    monkeypatch.setattr(app_module.filedialog, "asksaveasfilename", lambda **kw: str(dest))
    viewer.save_button.invoke()
    assert pump(tk_root, lambda: "Saved photo.png" in log_text(app))
    assert dest.read_bytes() == png


def test_view_of_a_non_image_opens_nothing(app):
    add_ann(app, PW)
    row_id, _ = stored_row(app, "done", b"not an image")
    app.files.load()
    app.on_file_action(app.store.message(row_id), "view")
    assert app.dialogs.get("viewer") is None


def test_delete_kept_file_asks(app, dialogs, monkeypatch):
    add_ann(app, PW)
    row_id, info = stored_row(app, "done")
    app.store.set_keep(row_id, True)
    app.files.load()
    answer = [False]
    monkeypatch.setattr(app_module.messagebox, "askyesno",
                        lambda *a: dialogs.append(("askyesno", *a)) or answer[0])
    app.on_delete_file(app.store.message(row_id))
    assert dialogs[-1] == ("askyesno", "Delete file", "Delete the kept file old.bin? The line stays.")
    assert app.store.message(row_id).file.state == "done"  # No keeps it
    answer[0] = True
    app.on_delete_file(app.store.message(row_id))
    assert app.store.message(row_id).file.state == "deleted"
    assert not app.store.stored_path(info.disk).exists()
    assert "old.bin · 10 B · deleted" in log_text(app)
    other, _ = stored_row(app, "done", name="other.bin")  # not kept: no question
    app.files.load()
    asked = len(dialogs)
    app.on_delete_file(app.store.message(other))
    assert len(dialogs) == asked and app.store.message(other).file.state == "deleted"


def test_files_settings_dialog_saves(app):
    assert "Files…" in menu_labels(app.settings_menu)
    app.settings_menu.invoke("Files…")
    dialog = app.dialogs.get("files")
    dialog.withdraw()
    assert (dialog.mb_spinbox.get(), dialog.daily_spinbox.get()) == ("200", "10")
    dialog.mb_spinbox.set("50")
    dialog.daily_spinbox.set("3")
    assert dialog.save()
    assert app.store.file_settings() == (50, 3)
    app.lock.lock()
    assert app.open_files_settings() is None


def test_file_actions_do_nothing_while_locked(app, dialogs):
    add_ann(app, PW)
    row_id, _ = stored_row(app, "done")
    app.files.load()
    m = app.store.message(row_id)
    app.lock.lock()
    app.on_delete_file(m)
    app.on_file_action(m, "view")
    assert app.store.message(row_id).file.state == "done" and app.dialogs.get("viewer") is None


# Delete Logs, Erase, reset, auto-delete and quitting
def test_delete_logs_removes_received_file(app, peer, tmp_path, monkeypatch):
    file_id = send_from_peer(app, peer, tmp_path, os.urandom(3000))  # small: downloads by itself
    assert pump_all(app, peer, lambda: app_state(app, file_id) == "done" and peer.state(file_id) == "done")
    stored = app.store.stored_path(app.store.file_messages()[0].file.disk)
    assert stored.exists()
    controls = []
    monkeypatch.setattr(app.events, "send_control", lambda *a: controls.append(a))
    app.select_log_filter(format_key(HOST, peer.port))
    app.delete_logs()
    assert app.store.file_messages() == [] and not stored.exists()
    assert file_id not in app.files._rows and controls == []  # nothing sent to the peer


def test_delete_messages_removes_received_file_and_stops_transfer(app, peer, tmp_path, monkeypatch):
    file_id = send_from_peer(app, peer, tmp_path, os.urandom(3000))
    assert pump_all(app, peer, lambda: app_state(app, file_id) == "done" and peer.state(file_id) == "done")
    stored = app.store.stored_path(app.store.file_messages()[0].file.disk)
    assert stored.exists()
    controls = []
    monkeypatch.setattr(app.events, "send_control", lambda *a: controls.append(a))
    app.delete_messages(app.store.file_messages())
    assert app.store.file_messages() == [] and not stored.exists()
    assert file_id not in app.files._rows and controls == []  # nothing sent to the peer


def test_erase_cancels_transfer_and_removes_files(app, peer, tmp_path, monkeypatch, default_port):
    gate = Gate(monkeypatch, at=3)
    try:
        file_id = send_from_peer(app, peer, tmp_path, os.urandom(10 * 1024))
        assert pump_all(app, peer, lambda: gate.reached.is_set() and app_state(app, file_id) == "receiving")
        assert any(app.store.files_dir.iterdir())  # the partial file
        assert app.erase_everything(TEST_PW) is None
    finally:
        gate.opened.set()
    pump_all(app, peer, lambda: False, 0.5)  # what the transfer still posts changes nothing
    files_dir = app.store.files_dir
    assert not files_dir.exists() or list(files_dir.iterdir()) == []
    assert app.store.file_messages() == [] and app.files.live() == {}


def test_reset_forgets_files(app, peer):
    peer.events.send_control(HOST, app.server_control.port, offer_ctl(300 << 20))
    assert pump_all(app, peer, lambda: "Accept · Decline" in log_text(app))
    [m] = app.store.file_messages()
    app.on_file_action(m, "accept")
    assert app.files.live() == {m.file.id: ("receiving", 0)} and m.file.id in app.files.registry._expected
    app.lock.lock()
    app.lock._ask_reset = lambda: True
    assert app.lock.reset()
    assert app.files.live() == {} and not app.files.registry._expected


def test_auto_delete_prunes_file_rows(app, tk_root):
    add_ann(app, PW)
    idle_auto_delete(app, tk_root)
    _, info = stored_row(app, "interrupted", timestamp=days_ago(10))  # waits for the sender's retry
    app.files.load()
    assert info.id in app.files.registry._expected
    app.store.set_auto_delete(*ANN, 1)
    app.auto_delete.run()
    assert pump(tk_root, lambda: "Auto-delete removed 1 old message" in log_text(app))
    assert app.store.file_messages() == [] and not app.store.stored_path(info.disk).exists()
    assert info.id not in app.files.registry._expected


def test_close_skips_controls_and_file_events(app):
    post = app.events.poster()
    msg_id = secrets.token_hex(16)
    post("control_sent", {"kind": "file_accept", "file_id": "ab" * 16}, msg_id)
    post("file_progress", "ab" * 16, 1)
    post("control_failed", {"kind": "file_cancel", "file_id": "ab" * 16}, OSError("no route"))
    message = Message(days_ago(0), HOST, 7001, "", "in", peer=HOST)
    decoded = Decoded("success", "", format_key(HOST, 7001), secrets.token_hex(16), HOST, port=7001,
                      control=offer_ctl(10))
    app.events.queue.put(("received", message, decoded))
    app.close()
    assert app.store.messages() == []
    assert app.store.is_seen(msg_id)
    assert app.store.is_seen(decoded.msg_id)  # a replay of the control after a restart is caught


# --- final review fixes ---

def test_reset_stops_a_transfer_before_wiping(app, peer, tmp_path, monkeypatch):
    """Forgot password? stops the transfer before the data goes: nothing is sent to the peer and
    the receiving handler posts nothing more."""
    gate = Gate(monkeypatch, at=3)
    seen = []
    try:
        file_id = send_from_peer(app, peer, tmp_path, os.urandom(10 * 1024))
        assert pump_all(app, peer, lambda: gate.reached.is_set() and app_state(app, file_id) == "receiving")
        controls = []
        monkeypatch.setattr(app.events, "send_control", lambda *a: controls.append(a))
        real = app.store.reset_encrypted_data

        def wipe():
            seen.append((dict(app.files.registry._expected), app.files.live()))
            while not app.events.queue.empty():  # what the transfer posted before it was stopped
                app.events.queue.get_nowait()
            real()

        monkeypatch.setattr(app.store, "reset_encrypted_data", wipe)
        app.lock.lock()
        app.lock._ask_reset = lambda: True
        assert app.lock.reset()
    finally:
        gate.opened.set()
    assert seen == [({}, {})]
    time.sleep(0.5)  # the peer's upload carries on into a closed connection
    later = []
    while not app.events.queue.empty():
        later.append(app.events.queue.get_nowait())
    assert [e for e in later if e[0].startswith("file_")] == [] and controls == []


def test_failed_reset_wipe_reloads_files_at_next_unlock(app, monkeypatch):
    add_ann(app, PW)
    row_id, info = stored_row(app, "interrupted")  # waits for the sender's retry
    app.files.load()
    assert info.id in app.files.registry._expected

    def broken():
        raise sqlite3.OperationalError("disk I/O error")

    monkeypatch.setattr(app.store, "reset_encrypted_data", broken)
    app.lock.lock()
    app.lock._ask_reset = lambda: True
    assert not app.lock.reset()
    assert not app.files.registry._expected
    app._on_unlock()
    assert info.id in app.files.registry._expected
    app.files.on_event("file_finished", info.id, "failed", "boom")
    assert app.store.message(row_id).file.state == "failed"


@pytest.mark.parametrize("action", ["close", "erase", "reset"])
def test_incoming_transfers_stop_before_the_server(app, monkeypatch, action):
    """Stopping the server waits for its handler threads: file connections are shut first, so
    a running download can't hold the Tk thread."""
    add_ann(app, PW)
    _, info = stored_row(app, "interrupted")  # waits for the sender's retry
    app.files.load()
    assert info.id in app.files.registry._expected
    expected_at_stop = []
    real_stop = app.server.stop

    def stop():
        expected_at_stop.append(set(app.files.registry._expected))
        real_stop()

    monkeypatch.setattr(app.server, "stop", stop)
    if action == "close":
        app.close()
    elif action == "erase":
        assert app.erase_everything(TEST_PW) is None
    else:
        app.lock.lock()
        app.lock._ask_reset = lambda: True
        assert app.lock.reset()
    assert expected_at_stop and expected_at_stop[0] == set()


def test_delete_file_survives_a_database_error(app, monkeypatch):
    add_ann(app, PW)
    row_id, _ = stored_row(app, "done")
    app.files.load()
    m = app.store.message(row_id)

    def broken(row_id):
        raise sqlite3.OperationalError("disk I/O error")

    monkeypatch.setattr(app.store, "message", broken)
    app.on_delete_file(m)  # no exception escapes the Tk callback
    assert "File action failed: disk I/O error" in log_text(app)


def test_title_shows_version():
    assert APP_TITLE.endswith("v2.8.1")
