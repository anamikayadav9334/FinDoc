"""Where the vault key lives.

No PIN: the data key is in `vault.key`, readable only by its owner.
With a PIN: the data key is wrapped (AES-GCM) with a key derived from the PIN by
Argon2id, stored in `vault.key.pin`, and the plain `vault.key` is removed. A stolen laptop
then can't decrypt personal values or page text without the PIN. A wrong PIN fails to
unwrap; the PIN itself is never stored.
"""

from __future__ import annotations

import base64
import json
import os
import secrets
from pathlib import Path

from argon2.low_level import Type, hash_secret_raw
from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from backend.adapters.crypto import KEY_BYTES, load_or_create_key

AAD = b"findoc-data-key-v1"
# OWASP-recommended Argon2id parameters (64 MiB, 3 passes).
TIME_COST, MEMORY_KIB, PARALLELISM = 3, 64 * 1024, 2
MIN_PIN_LEN, MAX_PIN_LEN = 4, 64


class WrongPin(Exception):
    pass


class PinRules(ValueError):
    pass


def check_pin_rules(pin: str) -> None:
    if not (MIN_PIN_LEN <= len(pin) <= MAX_PIN_LEN):
        raise PinRules(f"Use {MIN_PIN_LEN} to {MAX_PIN_LEN} characters.")
    if pin.isdigit() and len(set(pin)) == 1:
        raise PinRules("Avoid a PIN made of one repeated digit.")


def _derive(pin: str, salt: bytes, t: int, m: int, p: int) -> bytes:
    return hash_secret_raw(pin.encode("utf-8"), salt, time_cost=t, memory_cost=m,
                           parallelism=p, hash_len=KEY_BYTES, type=Type.ID)  # fmt: skip


def _write_private(path: Path, data: bytes) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "wb") as f:
        f.write(data)
    os.replace(tmp, path)


class KeyStore:
    def __init__(self, data_dir: Path) -> None:
        self.plain = data_dir / "vault.key"
        self.wrapped = data_dir / "vault.key.pin"

    def has_pin(self) -> bool:
        return self.wrapped.exists()

    def load_plain(self) -> bytes:
        """The data key when no PIN is set (created on first run)."""
        if self.has_pin():
            raise WrongPin("a PIN is set; unlock first")
        return load_or_create_key(self.plain)

    def unlock(self, pin: str) -> bytes:
        meta = json.loads(self.wrapped.read_text())
        kek = _derive(pin, base64.b64decode(meta["salt"]), meta["t"], meta["m"], meta["p"])
        try:
            return AESGCM(kek).decrypt(
                base64.b64decode(meta["nonce"]), base64.b64decode(meta["wrapped"]), AAD
            )
        except InvalidTag as exc:
            raise WrongPin("wrong PIN") from exc

    def set_pin(self, pin: str, data_key: bytes) -> None:
        """Wrap the data key with a new PIN and remove the plain key file."""
        check_pin_rules(pin)
        salt, nonce = secrets.token_bytes(16), secrets.token_bytes(12)
        kek = _derive(pin, salt, TIME_COST, MEMORY_KIB, PARALLELISM)
        meta = {
            "v": 1, "kdf": "argon2id", "t": TIME_COST, "m": MEMORY_KIB, "p": PARALLELISM,
            "salt": base64.b64encode(salt).decode(), "nonce": base64.b64encode(nonce).decode(),
            "wrapped": base64.b64encode(AESGCM(kek).encrypt(nonce, data_key, AAD)).decode(),
        }  # fmt: skip
        _write_private(self.wrapped, json.dumps(meta).encode())
        self.plain.unlink(missing_ok=True)

    def remove_pin(self, data_key: bytes) -> None:
        """Back to a plain owner-only key file (caller has already checked the PIN)."""
        _write_private(self.plain, data_key)
        self.wrapped.unlink(missing_ok=True)

    def rotate(self, pin: str | None) -> bytes:
        """A brand-new data key (after Delete everything). Old data can't be decrypted."""
        new_key = secrets.token_bytes(KEY_BYTES)
        if pin is not None and self.has_pin():
            self.set_pin(pin, new_key)
        else:
            _write_private(self.plain, new_key)
        return new_key
