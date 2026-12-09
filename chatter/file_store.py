"""Encrypted on-disk store for received files: fixed-size sealed records, never plaintext."""

import hashlib
import threading
from collections.abc import Callable
from pathlib import Path

from chatter import crypto

PIECE_SIZE = 1 << 20
RECORD_OVERHEAD = crypto.NONCE_LEN + 16


def piece_count(size: int) -> int:
    return -(-size // PIECE_SIZE) if size > 0 else 0


def piece_len(size: int, index: int) -> int:
    return max(0, min(PIECE_SIZE, size - index * PIECE_SIZE))


def hash_file(path: Path, cancel: threading.Event | None = None) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            if cancel is not None and cancel.is_set():
                return ""
            chunk = f.read(PIECE_SIZE)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


class EncryptedFile:
    def __init__(self, path: Path, key: bytes, file_id: str):
        self.path = Path(path)
        self._key = key
        self._file_id = file_id

    def _aad(self, index: int) -> bytes:
        return f"{self._file_id}|{index}".encode()

    def _offset(self, index: int) -> int:
        return index * (PIECE_SIZE + RECORD_OVERHEAD)

    def pieces_on_disk(self, size: int) -> int:
        try:
            have = self.path.stat().st_size
        except OSError:
            return 0
        total = piece_count(size)
        done = min(have // (PIECE_SIZE + RECORD_OVERHEAD), total)
        # Only the last piece can be shorter than a full record.
        if done < total and have >= self._offset(done) + piece_len(size, done) + RECORD_OVERHEAD:
            done += 1
        return done

    def truncate(self, pieces: int, size: int) -> None:
        end = self._offset(pieces)
        total = piece_count(size)
        if total and pieces >= total:
            end = self._offset(total - 1) + piece_len(size, total - 1) + RECORD_OVERHEAD
        if not self.path.exists():
            self.path.touch()
        with open(self.path, "r+b") as f:
            f.seek(0, 2)
            f.truncate(min(end, f.tell()))

    def append(self, index: int, data: bytes) -> None:
        if not self.path.exists():
            self.path.touch()
        with open(self.path, "r+b") as f:
            f.seek(self._offset(index))
            f.write(crypto.seal(self._key, data, self._aad(index)))

    def read_piece(self, index: int) -> bytes:
        with open(self.path, "rb") as f:
            f.seek(self._offset(index))
            blob = f.read(PIECE_SIZE + RECORD_OVERHEAD)
        return crypto.open_(self._key, blob, self._aad(index))

    def sha256(self, size: int) -> str:
        h = hashlib.sha256()
        for i in range(piece_count(size)):
            h.update(self.read_piece(i))
        return h.hexdigest()

    def export(
        self,
        dest: Path,
        size: int,
        progress: Callable[[int], None] | None = None,
        cancel: threading.Event | None = None,
    ) -> None:
        dest = Path(dest)
        try:
            with open(dest, "wb") as out:
                done = 0
                for i in range(piece_count(size)):
                    if cancel is not None and cancel.is_set():
                        break
                    piece = self.read_piece(i)
                    out.write(piece)
                    done += len(piece)
                    if progress is not None:
                        progress(done)
                else:
                    return
        except BaseException:
            dest.unlink(missing_ok=True)
            raise
        dest.unlink(missing_ok=True)

    def write_all(self, data: bytes) -> None:
        with open(self.path, "wb") as f:
            for i in range(piece_count(len(data))):
                piece = data[i * PIECE_SIZE : (i + 1) * PIECE_SIZE]
                f.write(crypto.seal(self._key, piece, self._aad(i)))

    def delete(self) -> None:
        self.path.unlink(missing_ok=True)
