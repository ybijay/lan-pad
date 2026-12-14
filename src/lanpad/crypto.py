"""Encryption at rest for PIN-protected pads and cards.

Every PIN pad (and every card with its own PIN) has a random 256-bit content
key. Its text, file name, file type and file bytes are encrypted with
AES-256-GCM under that key. The content key is never stored as is: it is
"wrapped" (encrypted) with a key made from the PIN with scrypt and mixed with
the host's secret key, so unwrapping it needs both the PIN and the host.

Each encrypted value is bound to its card and field (the AES-GCM associated
data), so encrypted values can't be swapped between cards or fields unnoticed.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import os
import struct
from collections.abc import Iterator
from pathlib import Path
from typing import BinaryIO

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

KEY_BYTES = 32
NONCE_BYTES = 12
TAG_BYTES = 16
FIELD_PREFIX = "enc1:"

# Encrypted files: magic, 7-byte random nonce prefix, then chunks of up to
# FILE_CHUNK plaintext bytes, each followed by its 16-byte tag. A chunk's nonce
# is prefix + 4-byte counter + 1 byte that is 1 only for the last chunk, so
# reordering, dropping or cutting off chunks is detected.
FILE_MAGIC = b"LPE1"
FILE_CHUNK = 1024 * 1024
_PREFIX_BYTES = 7

# scrypt cost for turning a PIN into a wrapping key (about 32 MB, ~0.1 s).
_SCRYPT_N = 2**15
_SCRYPT_R = 8


class DecryptError(Exception):
    """Wrong key, or the data was changed."""


def b64e(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def b64d(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def new_key() -> bytes:
    return os.urandom(KEY_BYTES)


def new_salt() -> str:
    return os.urandom(16).hex()


def seal(key: bytes, data: bytes, aad: bytes) -> bytes:
    nonce = os.urandom(NONCE_BYTES)
    return nonce + AESGCM(key).encrypt(nonce, data, aad)


def unseal(key: bytes, blob: bytes, aad: bytes) -> bytes:
    if len(blob) < NONCE_BYTES + TAG_BYTES:
        raise DecryptError("too short")
    try:
        return AESGCM(key).decrypt(blob[:NONCE_BYTES], blob[NONCE_BYTES:], aad)
    except InvalidTag as exc:
        raise DecryptError("wrong key or changed data") from exc


# ---------- Keys made from PINs ----------

def pin_key(pin: str, salt_hex: str, pepper: bytes) -> bytes:
    """The key that wraps a content key: scrypt(PIN), mixed with the host's secret."""
    stretched = hashlib.scrypt(
        pin.encode(), salt=bytes.fromhex(salt_hex), n=_SCRYPT_N, r=_SCRYPT_R, p=1,
        maxmem=64 * 1024 * 1024, dklen=KEY_BYTES,
    )
    return hmac.new(pepper, b"lanpad-pin-key\0" + stretched, hashlib.sha256).digest()


def wrap_key(wrapping_key: bytes, content_key: bytes, aad: bytes) -> str:
    return b64e(seal(wrapping_key, content_key, aad))


def unwrap_key(wrapping_key: bytes, wrapped: str, aad: bytes) -> bytes:
    return unseal(wrapping_key, b64d(wrapped), aad)


# ---------- Text fields ----------

def seal_text(key: bytes, text: str | None, aad: bytes) -> str | None:
    if text is None:
        return None
    return FIELD_PREFIX + b64e(seal(key, text.encode(), aad))


def open_text(key: bytes, value: str | None, aad: bytes) -> str | None:
    if value is None:
        return None
    if not value.startswith(FIELD_PREFIX):
        raise DecryptError("not encrypted")
    return unseal(key, b64d(value[len(FIELD_PREFIX):]), aad).decode()


# ---------- Files ----------

def _chunk_nonce(prefix: bytes, index: int, last: bool) -> bytes:
    return prefix + struct.pack(">I", index) + (b"\x01" if last else b"\x00")


class FileSealer:
    """Encrypts a stream into `out` chunk by chunk; call close() at the end."""

    def __init__(self, out: BinaryIO, key: bytes, aad: bytes):
        self._out = out
        self._aes = AESGCM(key)
        self._aad = aad
        self._prefix = os.urandom(_PREFIX_BYTES)
        self._index = 0
        self._buf = bytearray()
        out.write(FILE_MAGIC + self._prefix)

    def _emit(self, data: bytes, last: bool) -> None:
        if self._index >= 2**32 - 1:
            raise ValueError("file too large")
        nonce = _chunk_nonce(self._prefix, self._index, last)
        self._out.write(self._aes.encrypt(nonce, data, self._aad))
        self._index += 1

    def write(self, data: bytes) -> None:
        self._buf += data
        # Keep at least one byte back, so the last chunk is always written by close().
        while len(self._buf) > FILE_CHUNK:
            self._emit(bytes(self._buf[:FILE_CHUNK]), last=False)
            del self._buf[:FILE_CHUNK]

    def close(self) -> None:
        self._emit(bytes(self._buf), last=True)
        self._buf.clear()


def open_file(path: Path, key: bytes, aad: bytes) -> Iterator[bytes]:
    """Yield the decrypted chunks of an encrypted file."""
    aes = AESGCM(key)
    size = FILE_CHUNK + TAG_BYTES
    with open(path, "rb") as f:
        head = f.read(len(FILE_MAGIC) + _PREFIX_BYTES)
        if len(head) != len(FILE_MAGIC) + _PREFIX_BYTES or not head.startswith(FILE_MAGIC):
            raise DecryptError("not an encrypted file")
        prefix = head[len(FILE_MAGIC):]
        index = 0
        chunk = f.read(size)
        while True:
            nxt = f.read(size)
            last = not nxt
            try:
                yield aes.decrypt(_chunk_nonce(prefix, index, last), chunk, aad)
            except InvalidTag as exc:
                raise DecryptError("wrong key or changed file") from exc
            if last:
                return
            chunk, index = nxt, index + 1


def read_plain(path: Path, key: bytes | None, aad: bytes) -> Iterator[bytes]:
    """Yield a file's bytes, decrypting it first when `key` is given."""
    if key is not None:
        yield from open_file(path, key, aad)
        return
    with open(path, "rb") as f:
        while chunk := f.read(FILE_CHUNK):
            yield chunk
