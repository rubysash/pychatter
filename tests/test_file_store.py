import hashlib
import os

import pytest

from chatter import crypto, file_store
from chatter.file_store import (
    RECORD_OVERHEAD,
    EncryptedFile,
    hash_file,
    piece_count,
    piece_len,
)

KEY = b"k" * 32


@pytest.fixture(autouse=True)
def small_pieces(request, monkeypatch):
    if "real_piece_size" not in request.node.name:
        monkeypatch.setattr(file_store, "PIECE_SIZE", 1024)


def rec_size():
    return file_store.PIECE_SIZE + RECORD_OVERHEAD


def test_piece_count_and_len():
    assert piece_count(0) == 0 and piece_count(1024) == 1 and piece_count(1025) == 2
    assert piece_len(1025, 1) == 1
    assert piece_len(1025, 0) == 1024
    assert RECORD_OVERHEAD == 28


def test_write_all_roundtrip_and_sha(tmp_path):
    data = os.urandom(3584)
    ef = EncryptedFile(tmp_path / "f.bin", KEY, "fid")
    ef.write_all(data)
    for i in range(4):
        assert ef.read_piece(i) == data[i * 1024 : (i + 1) * 1024]
    assert ef.sha256(len(data)) == hashlib.sha256(data).hexdigest()
    assert ef.pieces_on_disk(len(data)) == 4


def test_disk_never_holds_plaintext(tmp_path):
    pattern = bytes(range(256)) * 16
    ef = EncryptedFile(tmp_path / "f.bin", KEY, "fid")
    ef.write_all(pattern)
    raw = (tmp_path / "f.bin").read_bytes()
    assert pattern not in raw
    assert pattern[:64] not in raw


def test_record_bound_to_file_id_and_index(tmp_path):
    p = tmp_path / "f.bin"
    data = os.urandom(2048)
    EncryptedFile(p, KEY, "fid").write_all(data)
    with pytest.raises(crypto.DecryptionError):
        EncryptedFile(p, KEY, "other").read_piece(0)
    raw = p.read_bytes()
    n = rec_size()
    p.write_bytes(raw[n:] + raw[:n])
    ef = EncryptedFile(p, KEY, "fid")
    with pytest.raises(crypto.DecryptionError):
        ef.read_piece(0)
    with pytest.raises(crypto.DecryptionError):
        ef.read_piece(1)


def test_pieces_on_disk_and_truncate_after_partial_write(tmp_path):
    p = tmp_path / "f.bin"
    data = os.urandom(3584)
    ef = EncryptedFile(p, KEY, "fid")
    ef.truncate(0, len(data))
    for i in range(3):
        ef.append(i, data[i * 1024 : (i + 1) * 1024])
    half = crypto.seal(KEY, data[3072:], b"fid|3")[: (512 + RECORD_OVERHEAD) // 2]
    with open(p, "ab") as f:
        f.write(half)
    assert ef.pieces_on_disk(len(data)) == 3
    ef.truncate(3, len(data))
    assert p.stat().st_size == 3 * rec_size()
    ef.append(3, data[3072:])
    assert ef.pieces_on_disk(len(data)) == 4
    assert ef.sha256(len(data)) == hashlib.sha256(data).hexdigest()


def test_truncate_creates_missing_file(tmp_path):
    ef = EncryptedFile(tmp_path / "new.bin", KEY, "fid")
    ef.truncate(0, 100)
    assert (tmp_path / "new.bin").exists()


def test_export_writes_plaintext_and_reports_progress(tmp_path):
    data = os.urandom(2500)
    ef = EncryptedFile(tmp_path / "f.bin", KEY, "fid")
    ef.write_all(data)
    seen = []
    dest = tmp_path / "out.bin"
    ef.export(dest, len(data), progress=seen.append)
    assert dest.read_bytes() == data
    assert seen[-1] == len(data) and seen == sorted(seen) and len(seen) == 3


def test_export_deletes_dest_on_damage(tmp_path):
    data = os.urandom(3000)
    p = tmp_path / "f.bin"
    ef = EncryptedFile(p, KEY, "fid")
    ef.write_all(data)
    raw = bytearray(p.read_bytes())
    raw[rec_size() + 40] ^= 1
    p.write_bytes(bytes(raw))
    dest = tmp_path / "out.bin"
    with pytest.raises(crypto.DecryptionError):
        ef.export(dest, len(data))
    assert not dest.exists()


def test_export_cancel_deletes_dest(tmp_path):
    import threading

    data = os.urandom(3000)
    ef = EncryptedFile(tmp_path / "f.bin", KEY, "fid")
    ef.write_all(data)
    cancel = threading.Event()
    cancel.set()
    dest = tmp_path / "out.bin"
    ef.export(dest, len(data), cancel=cancel)
    assert not dest.exists()


def test_hash_file_matches_hashlib_with_real_piece_size(tmp_path):
    assert file_store.PIECE_SIZE == 1 << 20
    data = os.urandom(3 * (1 << 20) + (1 << 19))
    p = tmp_path / "plain.bin"
    p.write_bytes(data)
    assert hash_file(p) == hashlib.sha256(data).hexdigest()


def test_hash_file_cancel_and_missing(tmp_path):
    import threading

    p = tmp_path / "plain.bin"
    p.write_bytes(b"abc")
    cancel = threading.Event()
    cancel.set()
    assert hash_file(p, cancel) == ""
    with pytest.raises(OSError):
        hash_file(tmp_path / "nope")


def test_zero_byte_file(tmp_path):
    ef = EncryptedFile(tmp_path / "f.bin", KEY, "fid")
    ef.write_all(b"")
    assert ef.pieces_on_disk(0) == 0
    assert ef.sha256(0) == hashlib.sha256(b"").hexdigest()
    dest = tmp_path / "out.bin"
    ef.export(dest, 0)
    assert dest.read_bytes() == b""


def test_delete(tmp_path):
    ef = EncryptedFile(tmp_path / "f.bin", KEY, "fid")
    ef.write_all(b"x")
    ef.delete()
    ef.delete()
    assert not (tmp_path / "f.bin").exists()
