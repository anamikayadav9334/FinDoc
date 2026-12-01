"""Encryption at rest for personal data (pii_vault values, raw page text).

AES-256-GCM. The key comes from a key file in the data folder readable only by its
owner (M10 adds a key derived from the user's PIN). `EncryptedText` columns encrypt on
write and decrypt on read, so personal data is never stored in clear in findoc.db.
"""

from __future__ import annotations

import base64
import os
import secrets
import threading
from pathlib import Path
from typing import Any

from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from sqlalchemy import Dialect, Text
from sqlalchemy.types import TypeDecorator

PREFIX = "enc1:"
KEY_BYTES = 32
NONCE_BYTES = 12


class KeyUnavailable(RuntimeError):
    pass


def load_or_create_key(path: Path) -> bytes:
    """Read the key file, creating it (owner read/write only) on first run."""
    if path.exists():
        key = path.read_bytes()
        if len(key) != KEY_BYTES:
            raise KeyUnavailable(f"key file {path.name} is damaged")
        return key
    path.parent.mkdir(parents=True, exist_ok=True)
    key = secrets.token_bytes(KEY_BYTES)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "wb") as f:
        f.write(key)
    return key


class Cipher:
    def __init__(self, key: bytes) -> None:
        if len(key) != KEY_BYTES:
            raise ValueError("key must be 32 bytes")
        self._aead = AESGCM(key)

    def encrypt(self, plaintext: str) -> str:
        nonce = secrets.token_bytes(NONCE_BYTES)
        ct = self._aead.encrypt(nonce, plaintext.encode("utf-8"), PREFIX.encode())
        return PREFIX + base64.b64encode(nonce + ct).decode("ascii")

    def decrypt(self, token: str) -> str:
        if not token.startswith(PREFIX):
            raise ValueError("not an encrypted value")
        raw = base64.b64decode(token[len(PREFIX) :])
        return self._aead.decrypt(raw[:NONCE_BYTES], raw[NONCE_BYTES:], PREFIX.encode()).decode(
            "utf-8"
        )


_cipher: Cipher | None = None
_lock = threading.Lock()


def configure(key: bytes) -> None:
    global _cipher
    with _lock:
        _cipher = Cipher(key)


def clear() -> None:
    """Forget the key (app locked): encrypted values can't be read or written."""
    global _cipher
    with _lock:
        _cipher = None


def ready() -> bool:
    return _cipher is not None


def current() -> Cipher:
    if _cipher is None:
        raise KeyUnavailable("encryption key not loaded")
    return _cipher


class EncryptedText(TypeDecorator[str]):
    """Text column stored encrypted. Fails closed: no key, no read or write."""

    impl = Text
    cache_ok = True

    def process_bind_param(self, value: str | None, dialect: Dialect) -> Any:
        return None if value is None else current().encrypt(value)

    def process_result_value(self, value: Any, dialect: Dialect) -> str | None:
        return None if value is None else current().decrypt(value)
