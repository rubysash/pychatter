"""File lines: offers, the automatic-download rules, transfers and their storage states.

FileManager runs on the Tk thread only. It turns sealed control messages (file_offer,
file_accept, file_decline, file_cancel) and the events transfer, prepare and save threads
post into the state of the file's message row, sends this side's own files and screenshots,
and tells the other side about this side's own Accept, Decline, Cancel and Delete file.
Auto-delete, Delete Logs, Erase and a lock reset reach it through prune() and forget(),
which never send anything.
"""

import base64
import datetime
import hashlib
import mimetypes
import os
import re
import secrets
import shutil
import stat
import threading
import time
import unicodedata
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass, replace
from pathlib import Path

from chatter import crypto, file_store
from chatter.address import format_key
from chatter.config import TIME_FORMAT
from chatter.file_store import EncryptedFile, hash_file, piece_count
from chatter.keyring import Decoded, KeyRing
from chatter.messaging import MessageEvents
from chatter.storage import ChatStore, Connection, FileInfo, Message
from chatter.thumbs import THUMB_MAX_BYTES, is_image_mime, make_thumbnail
from chatter.transfer import (
    MAX_UPLOADS,
    RETRY_DELAYS,
    Expected,
    InboundRegistry,
    PlainSource,
    StoredSource,
    UploadJob,
    upload,
)

DISK_MARGIN = 1 << 30  # free space a download must leave on the disk
OFFER_DAYS = 30  # an offer nobody answered expires after this (the replay-protection window)
MAX_FILE_SIZE = 32 << 30
MAX_NAME = 200
MAX_MIME = 100
MAX_REASON = 200
MAX_PREVIEW_BYTES = 64 << 20  # open_bytes() refuses larger files
BROKEN_OFFER = "Ignored a broken file offer from {name}"
OCTET_STREAM = "application/octet-stream"
NO_LONGER = "no longer available"  # the reason sent for an accept that came too late
THEY_STOPPED = "the other side stopped the transfer"

OFFER, ACCEPT, DECLINE, CANCEL = "file_offer", "file_accept", "file_decline", "file_cancel"

_IN_ACTIVE = ("receiving", "interrupted")  # an incoming file whose transfer may still post events
_OUT_OPEN = ("offered", "sending", "interrupted")  # an offer sent and not ended: the receiver may answer
_OUT_ENDED = ("done", "declined", "cancelled", "failed", "not_accepted", "deleted")
_RESERVED = frozenset({"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)),
                       *(f"LPT{i}" for i in range(1, 10))})
_FORBIDDEN = frozenset('<>:"|?*')
_HEX32 = re.compile("[0-9a-f]{32}")
_HEX64 = re.compile("[0-9a-f]{64}")
_THUMB_B64_MAX = 4 * -(-THUMB_MAX_BYTES // 3)  # longest base64 text of an acceptable thumbnail


def safe_name(name: str) -> str:
    """A file name from the other side made safe to show and to suggest in Save as…: no
    directories, control, format or forbidden characters, Windows device names or overlong names."""
    name = re.split(r"[/\\]", name)[-1]
    # Cf: invisible format characters such as U+202E (right-to-left override), which can make
    # "invoice<U+202E>fdp.exe" show as "invoiceexe.pdf".
    name = "".join(ch for ch in name
                   if ch not in _FORBIDDEN and unicodedata.category(ch) not in ("Cc", "Cf"))
    name = name.strip(" .")
    if name.split(".", 1)[0].rstrip(" ").upper() in _RESERVED:  # CON, con.txt, LPT1.tar.gz, ...
        name = "_" + name
    if len(name) > MAX_NAME:
        dot = name.rfind(".")
        ext = name[dot:] if dot > 0 and len(name) - dot < MAX_NAME // 2 else ""
        name = name[:MAX_NAME - len(ext)].rstrip(" .") + ext
    return name or "file"


def _clean_reason(reason: object) -> str:
    """A failure reason from the other side, made safe to show: no control or format characters
    (as in safe_name), at most MAX_REASON characters; "" when it isn't text or nothing is left."""
    if not isinstance(reason, str):
        return ""
    shown = "".join(ch for ch in reason if unicodedata.category(ch) not in ("Cc", "Cf"))
    return shown.strip()[:MAX_REASON]


@dataclass(frozen=True)
class Offer:
    file_id: str
    name: str
    size: int
    sha256: str
    mime: str
    thumb: bytes | None


def _decode_thumb(value: object) -> bytes | None:
    """The thumbnail bytes of an offer; None when missing, not base64 or too big."""
    if not isinstance(value, str) or len(value) > _THUMB_B64_MAX:
        return None
    try:
        raw = base64.b64decode(value, validate=True)
    except ValueError:  # binascii.Error
        return None
    return raw if raw and len(raw) <= THUMB_MAX_BYTES else None


def parse_offer(ctl: dict) -> Offer | None:
    """The offer in a file_offer control (untrusted); None when a required field is bad.
    A bad thumbnail or MIME type alone does not spoil the offer."""
    file_id, name, size, sha256 = (ctl.get(k) for k in ("file_id", "name", "size", "sha256"))
    if not isinstance(file_id, str) or not _HEX32.fullmatch(file_id):
        return None
    if type(size) is not int or not 0 <= size <= MAX_FILE_SIZE:  # type(): a bool is not a size
        return None
    if not isinstance(sha256, str) or not _HEX64.fullmatch(sha256) or not isinstance(name, str):
        return None
    mime = ctl.get("mime")
    if not isinstance(mime, str) or not mime or len(mime) > MAX_MIME:
        mime = OCTET_STREAM
    return Offer(file_id, safe_name(name), size, sha256, mime, _decode_thumb(ctl.get("thumb")))


def auto_accept(contact: Connection, size: int, day: str, auto_mb: int, daily: int, free: int) -> bool:
    """Whether an offer downloads by itself: a password contact, a small enough file, fewer
    than `daily` automatic downloads from this contact on `day`, and room left on the disk.
    `auto_mb` 0 means every file waits, an empty one too."""
    today = contact.auto_files_count if contact.auto_files_day == day else 0
    return (contact.encrypted and auto_mb > 0 and size <= auto_mb * 1024 * 1024 and today < daily
            and free >= size + DISK_MARGIN)


def _now() -> str:
    return datetime.datetime.now().strftime(TIME_FORMAT)


def _disk_free(path: Path) -> int:
    """Free bytes on the disk holding `path` (or its nearest existing parent)."""
    path = Path(path)
    while not path.exists() and path.parent != path:
        path = path.parent
    return shutil.disk_usage(path).free


def _copy_original(source: PlainSource, dest: Path, progress: Callable[[int], None],
                   cancel: threading.Event) -> None:
    """Save as… for a sent file without a stored copy: copy its original to `dest` piece by
    piece, like EncryptedFile.export. A partial `dest` is deleted when cancelled or on an error;
    an original that changed meanwhile raises OSError("the file changed")."""
    dest = Path(dest)
    if dest.exists() and os.path.samefile(dest, source.path):
        return  # already there (writing it would empty the original)
    try:
        with open(source.path, "rb") as src, open(dest, "wb") as out:
            done = 0
            while not cancel.is_set():
                chunk = src.read(file_store.PIECE_SIZE)
                if not chunk:
                    break
                out.write(chunk)
                done += len(chunk)
                progress(done)
        if not cancel.is_set():
            problem = source.problem() or ("" if done == source.size else "the file changed")
            if problem:
                raise OSError(problem)
    except BaseException:
        dest.unlink(missing_ok=True)
        raise
    if cancel.is_set():
        dest.unlink(missing_ok=True)


class FileManager:
    """The file lines' state machine. Tk thread only: threads reach it through events."""

    def __init__(self, store: ChatStore, keyring: KeyRing, events: MessageEvents,
                 name_for: Callable[[str], str], disk_free: Callable[[Path], int] = _disk_free):
        self.store = store
        self.events = events
        self.name_for = name_for  # contact key -> the name the UI shows
        self._disk_free = disk_free
        self._keyring = keyring
        self.registry = InboundRegistry(keyring)
        self.retry_delays: tuple[float, ...] = RETRY_DELAYS  # an upload's reconnect waits; tests shorten them
        self._slots = threading.Semaphore(MAX_UPLOADS)  # shared by every upload
        self._rows: dict[str, int] = {}  # file id -> message row id
        self._live: dict[str, tuple[str, int]] = {}  # file id -> (sending|receiving|saving, percent)
        self._saves: dict[str, threading.Event] = {}  # file id -> cancel of its running Save as…
        self._out: dict[str, threading.Event] = {}  # file id -> cancel of its running prepare or upload
        self._threads: list[threading.Thread] = []  # every thread started, for close()
        self._notices: list[str] = []

    # ---- shared helpers ----

    def _message(self, file_id: str) -> Message | None:
        """The row of an indexed file; None when unknown or the row is gone."""
        row_id = self._rows.get(file_id)
        m = self.store.message(row_id) if row_id is not None else None
        return m if m is not None and m.file is not None and m.file.id == file_id else None

    def _incoming(self, file_id: str, *states: str) -> Message | None:
        m = self._message(file_id)
        return m if m is not None and m.direction == "in" and m.file.state in states else None

    def _update(self, m: Message, **changes) -> Message | None:
        """Seal these FileInfo changes into the row; a state that no longer transfers drops
        the live percent (a running save keeps its own)."""
        updated = self.store.update_file(m.id, replace(m.file, **changes))
        file_id = m.file.id
        state = updated.file.state if updated is not None else ""
        if state not in ("sending", "receiving") and self._live.get(file_id, ("",))[0] != "saving":
            self._live.pop(file_id, None)
        return updated

    @staticmethod
    def _contact_key(m: Message) -> str:
        return format_key(m.peer or m.ip, m.port)

    def _contact(self, conn_key: str) -> Connection | None:
        return next((c for c in self.store.connections() if c.key == conn_key), None)

    def _send(self, m: Message, kind: str, **fields) -> None:
        """A sealed control to the row's contact, at its saved address and port."""
        self.events.send_control(m.peer or m.ip, m.port, {"kind": kind, "file_id": m.file.id, **fields})

    def _notice(self, text: str) -> None:
        self._notices.append(text)

    def _free(self) -> int:
        try:
            return self._disk_free(self.store.files_dir)
        except OSError:
            return 0

    def _drop_stored(self, m: Message) -> dict:
        """Delete the row's stored file; returns the FileInfo changes that stop naming it (a
        file that won't go now is then removed by the next sweep)."""
        if m.file.disk:
            with suppress(OSError):
                self.store.stored_path(m.file.disk).unlink(missing_ok=True)
        return {"key": None, "disk": ""}

    def _set_progress(self, file_id: str, kind: str, size: int, pieces: int) -> None:
        count = piece_count(size)
        self._live[file_id] = (kind, min(100, pieces * 100 // count) if count else 100)

    def _expect(self, m: Message) -> None:
        """Let the sender's file connections for this incoming row in."""
        f = m.file
        with suppress(OSError):  # if files/ can't be made, the transfer itself fails with the reason
            self.store.files_dir.mkdir(parents=True, exist_ok=True)
        self.registry.expect(Expected(f.id, self._contact_key(m), f.size, f.sha256, f.key,
                                      self.store.stored_path(f.disk), post=self.events.poster()))

    def _halt(self, file_id: str) -> None:
        """Stop whatever runs for this file, quietly."""
        self.registry.cancel(file_id)
        self._stop_out(file_id)
        self._stop_save(file_id)

    def _start(self, target: Callable[..., None], args: tuple, name: str) -> None:
        """Run `target` on a daemon thread that close() waits for."""
        self._threads = [t for t in self._threads if t.is_alive()]
        thread = threading.Thread(target=target, args=args, daemon=True, name=name)
        self._threads.append(thread)
        thread.start()

    def _stop_out(self, file_id: str) -> None:
        """Stop this side's preparing or uploading of the file. An event it already posted may
        still arrive: the row's new state makes it ignored."""
        cancel = self._out.pop(file_id, None)
        if cancel is not None:
            cancel.set()

    def _stop_save(self, file_id: str) -> None:
        cancel = self._saves.pop(file_id, None)
        if cancel is not None:
            cancel.set()
            self._live.pop(file_id, None)

    def _stop_in(self, m: Message, **changes) -> Message | None:
        """End an incoming transfer: no more connections, partial file deleted, `changes` saved."""
        self.registry.cancel(m.file.id)
        return self._update(m, **self._drop_stored(m), **changes)

    # ---- loading and housekeeping ----

    def load(self) -> None:
        """Index every file row after unlocking. A transfer that was running when the app
        stopped is interrupted (incoming ones wait for the sender's retry or Resume)."""
        self._rows.clear()
        self._live.clear()
        for m in self.store.file_messages():
            if self._rows.setdefault(m.file.id, m.id) != m.id:
                continue  # a second row claiming the same id is left alone
            state = m.file.state
            if m.direction == "in":
                if state == "receiving":
                    m = self._update(m, state="interrupted")
                if m is not None and m.file.state == "interrupted" and m.file.key is not None and m.file.disk:
                    self._expect(m)
            elif state == "preparing":
                self._update(m, state="failed", reason="not sent")
            elif state == "sending":
                self._update(m, state="interrupted")
        self.expire(datetime.datetime.now())
        self.store.sweep_files()

    def expire(self, now: datetime.datetime) -> None:
        """Offers this side sent that went unanswered for OFFER_DAYS become not accepted;
        the row forgets the original path and any stored copy (a screenshot)."""
        cutoff = now - datetime.timedelta(days=OFFER_DAYS)
        for file_id in list(self._rows):
            m = self._message(file_id)
            if m is None or m.direction != "out" or m.file.state != "offered":
                continue
            try:
                offered = datetime.datetime.strptime(m.file.offered_at, TIME_FORMAT)
            except ValueError:
                continue
            if offered < cutoff:
                self._update(m, state="not_accepted", path="", **self._drop_stored(m))

    def prune(self) -> None:
        """After rows were deleted (auto-delete, Delete Logs): stop and forget their files,
        then sweep files/. Sends nothing."""
        for file_id, row_id in list(self._rows.items()):
            if self.store.message(row_id) is None:
                self._halt(file_id)
                self._live.pop(file_id, None)
                del self._rows[file_id]
        self.store.sweep_files()

    def forget(self) -> None:
        """Erase or lock reset: stop every transfer and save and forget every file and notice.
        Sends nothing."""
        self.stop_all()
        self._rows.clear()
        self._live.clear()
        self._notices.clear()

    def close(self, timeout: float) -> None:
        """Quitting: stop every transfer, preparation and save, and wait up to `timeout` seconds
        in all for their threads. Rows keep their states (load() marks a sending one interrupted)."""
        self.stop_all()
        self._live.clear()
        deadline = time.monotonic() + timeout
        for thread in self._threads:
            thread.join(max(0.0, deadline - time.monotonic()))
        self._threads = [t for t in self._threads if t.is_alive()]

    def stop_all(self) -> None:
        """Stop every transfer, preparation and save, quietly. Call it before stopping the
        server: that waits for its handler threads, and a running download is one of them."""
        self.registry.cancel_all()
        for cancel in (*self._out.values(), *self._saves.values()):
            cancel.set()
        self._out.clear()
        self._saves.clear()

    def live(self) -> dict[str, tuple[str, int]]:
        return dict(self._live)

    def take_notices(self) -> list[str]:
        notices, self._notices = self._notices, []
        return notices

    # ---- control messages ----

    def on_control(self, message: Message, decoded: Decoded) -> bool:
        """Act on a sealed control message; True when it should sound like a received
        message (a new offer)."""
        ctl, conn_key = decoded.control, decoded.conn_key
        if decoded.status != "success" or not isinstance(ctl, dict) or conn_key is None:
            return False
        contact = self._contact(conn_key)
        if contact is None or not contact.encrypted:
            return False
        kind = ctl.get("kind")
        if kind == OFFER:
            return self._on_offer(message, contact, ctl)
        file_id = ctl.get("file_id")
        m = self._message(file_id) if isinstance(file_id, str) else None
        if m is None or self._contact_key(m) != conn_key:  # only the file's own contact
            return False
        if m.direction == "out":
            self._answered(m, kind, ctl.get("reason"))
        elif kind == CANCEL:
            self._cancelled_by_sender(m, ctl.get("reason"))
        return False

    def _answered(self, m: Message, kind: object, reason: object) -> None:
        """The receiver's accept, decline or cancel of a file this side offered."""
        state = m.file.state
        if kind == ACCEPT:
            if state in ("offered", "interrupted") or (state == "sending" and m.file.id not in self._out):
                self._start_upload(m)
            elif state in _OUT_ENDED:
                self._send(m, CANCEL, reason=NO_LONGER)
        elif kind in (DECLINE, CANCEL) and state in _OUT_OPEN:
            self._stop_out(m.file.id)
            reason = _clean_reason(reason)
            if kind == DECLINE:
                changes = {"state": "declined"}
            elif reason:
                changes = {"state": "failed", "reason": reason}
            else:
                changes = {"state": "cancelled"}
            self._update(m, **self._drop_stored(m), **changes)

    def _on_offer(self, message: Message, contact: Connection, ctl: dict) -> bool:
        offer = parse_offer(ctl)
        if offer is None:
            self._notice(BROKEN_OFFER.format(name=self.name_for(contact.key)))
            return False
        if offer.file_id in self._rows:
            return False
        info = FileInfo(offer.file_id, offer.name, offer.size, offer.sha256, offer.mime, offer.thumb,
                        state="offered", offered_at=message.timestamp)
        self._rows[offer.file_id] = self.store.save_message(
            replace(message, text=offer.name, status="success", payload=None, file=info))
        auto_mb, daily = self.store.file_settings()
        day = datetime.date.today().isoformat()
        if auto_accept(contact, offer.size, day, auto_mb, daily, self._free()):
            self.store.note_auto_file(contact.ip, contact.port, day)
            self.accept(offer.file_id)
        return True

    def _cancelled_by_sender(self, m: Message, reason: object) -> None:
        if m.file.state not in ("offered", *_IN_ACTIVE):
            return
        reason = _clean_reason(reason)
        if reason:
            self._stop_in(m, state="failed", reason=reason)
        else:
            self._stop_in(m, state="cancelled")

    # ---- the user's actions ----

    def accept(self, file_id: str) -> None:
        m = self._incoming(file_id, "offered")
        if m is None:
            return
        if self._free() < m.file.size + DISK_MARGIN:
            self._notice(f"Not enough disk space for {m.file.name}")
            return
        # The row names the stored file before anything writes it: sweep_files deletes unnamed files.
        m = self._update(m, state="receiving", key=secrets.token_bytes(32), disk=secrets.token_hex(16))
        if m is None:
            return
        self._expect(m)
        self._live[file_id] = ("receiving", 0)
        self._send(m, ACCEPT, first=0)

    def decline(self, file_id: str) -> None:
        m = self._incoming(file_id, "offered")
        if m is not None:
            self._update(m, state="declined")
            self._send(m, DECLINE)

    def cancel(self, file_id: str) -> None:
        m = self._message(file_id)
        if m is None:
            return
        if m.direction == "in" and m.file.state in _IN_ACTIVE:
            self._stop_in(m, state="cancelled")
            self._send(m, CANCEL)
        elif m.direction == "out" and m.file.state in ("preparing", *_OUT_OPEN):
            self._stop_out(file_id)
            self._update(m, state="cancelled", **self._drop_stored(m))
            if m.file.state != "preparing":  # a file still preparing was never offered: nothing to tell
                self._send(m, CANCEL)

    def resume(self, file_id: str) -> None:
        m = self._message(file_id)
        if m is None or m.file.state != "interrupted":
            return
        if m.direction == "out":
            self._start_upload(m)
            return
        if m.file.key is None or not m.file.disk:
            return
        f = m.file
        first = EncryptedFile(self.store.stored_path(f.disk), f.key, f.id).pieces_on_disk(f.size)
        m = self._update(m, state="receiving")
        if m is None:
            return
        self._expect(m)
        self._set_progress(file_id, "receiving", f.size, first)
        self._send(m, ACCEPT, first=first)

    def delete_file(self, file_id: str) -> None:
        """Delete the file but keep its line. A file still waiting or transferring is first
        declined or cancelled, which tells the other side (unless it was never offered)."""
        m = self._message(file_id)
        if m is None or m.file.state == "deleted":
            return
        if m.direction == "in" and m.file.state == "offered":
            self.decline(file_id)
        else:
            self.cancel(file_id)  # nothing once finished
        self._stop_save(file_id)
        m = self._message(file_id)
        if m is not None:
            self._update(m, state="deleted", path="", thumb=None, **self._drop_stored(m))

    # ---- sending ----

    def _password_contact(self, conn_key: str) -> tuple[Connection | None, str | None]:
        """(the contact, None), or (None, why files can't go to it)."""
        contact = self._contact(conn_key)
        if contact is None or not contact.encrypted:
            return None, f"Set a password for {self.name_for(conn_key)} to send files"
        return contact, None

    def send_file(self, conn_key: str, path: Path) -> str | None:
        """Offer the file at `path` (read where it is, never copied) to a contact; returns why
        it can't be sent, or None. The line shows `preparing` while a thread hashes the file
        (and makes an image's thumbnail); file_prepared then sends the offer."""
        contact, problem = self._password_contact(conn_key)
        if contact is None:
            return problem
        path = Path(path)
        try:
            st = path.stat()
        except OSError:
            return "Pick a file to send"
        if not stat.S_ISREG(st.st_mode):
            return "Pick a file to send"
        if st.st_size > MAX_FILE_SIZE:
            return "Files can be at most 32 GB"
        mime = mimetypes.guess_type(path.name)[0] or OCTET_STREAM
        info = FileInfo(secrets.token_hex(16), safe_name(path.name), st.st_size, "", mime=mime,
                        state="preparing", path=str(path), mtime_ns=st.st_mtime_ns)
        self._rows[info.id] = self.store.save_message(
            Message(_now(), contact.ip, contact.port, info.name, "out", peer=contact.ip, file=info))
        cancel, post = threading.Event(), self.events.poster()
        self._out[info.id] = cancel

        def prepare() -> None:
            sha256, thumb, error = "", None, ""
            try:
                sha256 = hash_file(path, cancel)
                if is_image_mime(mime) and not cancel.is_set():
                    thumb = make_thumbnail(path)
            except OSError as e:
                error = f"can't read the file ({e})"
            except Exception as e:  # a bug or an odd file: the line must never stay "preparing"
                error = f"couldn't prepare the file ({str(e) or type(e).__name__})"
            if not cancel.is_set():
                post("file_prepared", info.id, sha256, thumb, error)

        self._start(prepare, (), f"prepare {info.id[:8]}")
        return None

    def send_screenshot(self, conn_key: str, png: bytes) -> str | None:
        """Offer a pasted screenshot; returns why it can't be sent, or None. It has no file of
        its own, so it is kept encrypted in files/ under its own key, like a received file."""
        contact, problem = self._password_contact(conn_key)
        if contact is None:
            return problem
        name = f"screenshot-{datetime.datetime.now():%Y%m%d-%H%M%S}.png"
        file_id, key, disk = secrets.token_hex(16), secrets.token_bytes(32), secrets.token_hex(16)
        ef = EncryptedFile(self.store.stored_path(disk), key, file_id)
        try:
            self.store.files_dir.mkdir(parents=True, exist_ok=True)
            ef.write_all(png)
        except OSError as e:
            with suppress(OSError):
                ef.delete()
            return f"Couldn't keep the screenshot ({e})"
        info = FileInfo(file_id, name, len(png), hashlib.sha256(png).hexdigest(), "image/png",
                        make_thumbnail(png), state="offered", key=key, disk=disk, offered_at=_now())
        m = Message(_now(), contact.ip, contact.port, name, "out", peer=contact.ip, file=info)
        self._rows[file_id] = self.store.save_message(m)
        self._send_offer(m)
        return None

    def _send_offer(self, m: Message) -> None:
        f = m.file
        self._send(m, OFFER, name=f.name, size=f.size, sha256=f.sha256, mime=f.mime,
                   thumb=base64.b64encode(f.thumb).decode() if f.thumb else None)

    def _on_prepared(self, m: Message, sha256: str, thumb: bytes | None, error: str) -> None:
        if m.direction != "out" or m.file.state != "preparing":
            return
        self._out.pop(m.file.id, None)  # its thread has ended
        f = m.file
        # Changed or gone while hashing? That says more than the read error it caused.
        problem = PlainSource(Path(f.path), f.size, f.mtime_ns).problem() or error
        if problem:
            self._update(m, state="failed", reason=problem)
            return
        m = self._update(m, sha256=sha256, thumb=thumb, offered_at=_now(), state="offered")
        if m is not None:
            self._send_offer(m)

    def _start_upload(self, m: Message) -> None:
        """Stream the file to the receiver on a thread: from the original file, or from the
        stored copy of a screenshot. The receiver's first reply says where to start."""
        f = m.file
        m = self._update(m, state="sending")
        if m is None:
            return
        if f.disk and f.key is not None:
            source = StoredSource(EncryptedFile(self.store.stored_path(f.disk), f.key, f.id))
        else:
            source = PlainSource(Path(f.path), f.size, f.mtime_ns)
        cancel = threading.Event()
        job = UploadJob(f.id, self._contact_key(m), m.peer or m.ip, m.port, f.size, source,
                        self.events.poster(), cancel)
        self._out[f.id] = cancel
        self._live[f.id] = ("sending", 0)
        self._start(upload, (job, self._keyring, self._slots, self.retry_delays), f"upload {f.id[:8]}")

    # ---- events from transfer, prepare and save threads ----

    def on_event(self, kind: str, *args) -> None:
        """A file event or control outcome taken from MessageEvents (generation stripped)."""
        if kind == "control_failed":
            self._control_failed(*args)
            return
        if kind not in ("file_progress", "file_finished", "file_prepared", "file_save_progress",
                        "file_saved"):
            return
        m = self._message(args[0])
        if m is None:
            return
        if kind == "file_progress":
            self._on_progress(m, args[1])
        elif kind == "file_finished":
            self._on_finished(m, args[1], args[2])
        elif kind == "file_prepared":
            self._on_prepared(m, *args[1:4])
        elif kind == "file_save_progress":
            self._on_save_progress(m, args[1])
        else:
            self._on_saved(m, args[2])

    def _on_progress(self, m: Message, pieces: int) -> None:
        # A user Cancel does not change the event generation: events from before it still
        # arrive, and are ignored once the row stopped transferring.
        if m.direction == "out":
            if m.file.state == "sending":  # the first one is the receiver's resume point
                self._set_progress(m.file.id, "sending", m.file.size, pieces)
            return
        if m.file.state not in _IN_ACTIVE:
            return
        if m.file.state == "interrupted":  # the sender's retry reconnected
            m = self._update(m, state="receiving")
            if m is None:
                return
        self._set_progress(m.file.id, "receiving", m.file.size, pieces)

    def _on_finished(self, m: Message, outcome: str, reason: str) -> None:
        if m.direction == "out":
            self._upload_finished(m, outcome, reason)
            return
        if m.file.state not in _IN_ACTIVE:
            return
        if outcome == "done":
            self._update(m, state="done")
        elif outcome == "failed":
            self._update(m, state="failed", reason=reason, **self._drop_stored(m))
        elif outcome == "interrupted":  # the registry keeps expecting it, for the sender's retries
            self._update(m, state="interrupted")

    def _upload_finished(self, m: Message, outcome: str, reason: str) -> None:
        if m.file.state != "sending":
            return
        self._out.pop(m.file.id, None)  # its thread has ended
        if outcome == "done":
            self._update(m, state="done")
        elif outcome == "interrupted":
            self._update(m, state="interrupted")
        elif outcome == "refused":
            self._update(m, state="failed", reason=THEY_STOPPED)
        elif outcome in ("failed", "source_failed"):
            self._update(m, state="failed", reason=reason)
            if outcome == "source_failed":  # the receiver waits for pieces that won't come
                self._send(m, CANCEL, reason=reason)

    def _control_failed(self, ctl: object, error: object) -> None:
        if not isinstance(ctl, dict):
            return
        file_id, kind = ctl.get("file_id"), ctl.get("kind")
        m = self._message(file_id) if isinstance(file_id, str) else None
        if m is None:
            return
        if kind == ACCEPT and m.direction == "in" and m.file.state == "receiving":
            self._update(m, state="interrupted")  # Resume sends the accept again
        elif kind == OFFER and m.direction == "out" and m.file.state == "offered":
            self._update(m, state="failed", reason=f"couldn't reach {self.name_for(self._contact_key(m))}")
        elif kind in (DECLINE, CANCEL):
            self._notice(f"Couldn't tell {self.name_for(self._contact_key(m))} about {m.file.name}: {error}")

    # ---- Save as… and the viewer ----

    def _stored_copy(self, m: Message) -> EncryptedFile | None:
        """The encrypted stored copy: a received file once done, or a sent screenshot."""
        f = m.file
        if f.key is None or not f.disk or (m.direction == "in" and f.state != "done"):
            return None
        return EncryptedFile(self.store.stored_path(f.disk), f.key, f.id)

    def save_as(self, file_id: str, dest: Path) -> None:
        """Decrypt the stored copy to `dest` on a thread, or copy a sent file's original while it
        is unchanged; progress and the outcome come back as file_save_progress / file_saved events.
        A sent file whose original changed or went says so in a notice."""
        m = self._message(file_id)
        if m is None or file_id in self._saves:
            return
        f = m.file
        if m.direction == "out" and f.state in ("preparing", "sending"):
            # The upload and the save would share one live entry and overwrite each other's progress.
            self._notice(f"Wait until {f.name} has finished sending, then save it.")
            return
        ef = self._stored_copy(m)
        original = None
        if ef is None:
            if m.direction != "out":
                return  # nothing to save yet (the line offers no Save as…)
            original = PlainSource(Path(f.path), f.size, f.mtime_ns)
            problem = original.problem() if f.path else "the file is gone"
            if problem:
                self._notice(f"Couldn't save {f.name}: {problem}")
                return
        size, cancel, post = f.size, threading.Event(), self.events.poster()
        self._saves[file_id] = cancel
        self._live[file_id] = ("saving", 0)

        def report(*event) -> None:
            if not cancel.is_set():
                post(*event)

        def run() -> None:
            error = ""

            def progress(done: int) -> None:
                report("file_save_progress", file_id, done)

            try:
                if ef is not None:
                    ef.export(dest, size, progress, cancel)
                else:
                    _copy_original(original, dest, progress, cancel)
            except crypto.DecryptionError:
                error = "the stored copy is damaged"
            except Exception as e:  # the line must never stay "saving"
                error = str(e) or type(e).__name__
            report("file_saved", file_id, str(dest), error)

        self._start(run, (), f"save {file_id[:8]}")

    def _on_save_progress(self, m: Message, done: int) -> None:
        if m.file.id in self._saves:
            self._live[m.file.id] = ("saving", min(100, done * 100 // m.file.size) if m.file.size else 100)

    def _on_saved(self, m: Message, error: str) -> None:
        if self._saves.pop(m.file.id, None) is None:
            return
        self._live.pop(m.file.id, None)
        self._notice(f"Couldn't save {m.file.name}: {error}" if error else f"Saved {m.file.name}")

    def open_bytes(self, file_id: str) -> bytes | None:
        """The whole decrypted file, for the viewer: the stored copy, or a sent file's
        original while it is unchanged. None above MAX_PREVIEW_BYTES or on any error."""
        m = self._message(file_id)
        if m is None or m.file.size > MAX_PREVIEW_BYTES:
            return None
        f = m.file
        ef = self._stored_copy(m)
        original = PlainSource(Path(f.path), f.size, f.mtime_ns) if m.direction == "out" and f.path else None
        try:
            if ef is not None:
                data = b"".join(ef.read_piece(i) for i in range(piece_count(f.size)))
            elif original is not None and original.problem() is None:
                data = original.path.read_bytes()
            else:
                return None
        except (OSError, crypto.DecryptionError):
            return None
        return data if len(data) == f.size else None
