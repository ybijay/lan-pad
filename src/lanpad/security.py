"""PINs, access tokens and wrong-PIN limits.

PINs are never stored: pads and cards keep a salted scrypt hash. The server
keeps no session table. Plain access tokens are HMACs of a scope string under
a per-install secret key. Tokens for encrypted pads and cards instead carry
the content key, encrypted with the host's secret key and bound to the scope,
so a device that entered the PIN once can keep reading without the host ever
storing the key. A token's scope includes the PIN hash it was issued for, so
changing a PIN invalidates every token issued for the old one.
"""

from __future__ import annotations

import hashlib
import hmac
import os
import re
import secrets
import time
from pathlib import Path

from lanpad.crypto import KEY_BYTES, DecryptError, b64d, b64e, seal, unseal

PIN_RE = re.compile(r"^\d{4,8}$")
PIN_RULE = "PIN must be 4 to 8 digits"

MAX_FAILURES = 5
WINDOW_SECONDS = 60.0


def valid_pin(pin: str | None) -> bool:
    return bool(pin) and bool(PIN_RE.match(pin))


def hash_pin(pin: str, salt: bytes | None = None) -> tuple[str, str]:
    """Return (salt_hex, hash_hex)."""
    salt = salt or os.urandom(16)
    digest = hashlib.scrypt(pin.encode(), salt=salt, n=2**14, r=8, p=1, dklen=32)
    return salt.hex(), digest.hex()


def verify_pin(pin: str, salt_hex: str, hash_hex: str) -> bool:
    if not valid_pin(pin):
        return False
    _, digest = hash_pin(pin, bytes.fromhex(salt_hex))
    return hmac.compare_digest(digest, hash_hex)


class Tokens:
    """Signs and checks access tokens with a secret kept in the data folder."""

    def __init__(self, data_dir: Path):
        key_file = Path(data_dir) / "secret.key"
        if key_file.exists():
            self._key = bytes.fromhex(key_file.read_text().strip())
        else:
            self._key = secrets.token_bytes(32)
            key_file.write_text(self._key.hex())
            try:
                os.chmod(key_file, 0o600)
            except OSError:  # pragma: no cover - e.g. some Windows file systems
                pass

    def _derive(self, label: str) -> bytes:
        return hmac.new(self._key, f"lanpad:{label}".encode(), hashlib.sha256).digest()

    @property
    def pepper(self) -> bytes:
        """Mixed into keys made from PINs, so the database alone can't be attacked."""
        return self._derive("pin-pepper")

    def issue(self, scope: str, key: bytes | None = None) -> str:
        """A token for `scope`. With `key`, the token also carries that content key."""
        if key is not None:
            return "k" + b64e(seal(self._derive("token-seal"), key, scope.encode()))
        return hmac.new(self._key, scope.encode(), hashlib.sha256).hexdigest()[:40]

    def key(self, token: str | None, scope: str) -> bytes | None:
        """The content key a token for `scope` carries, or None."""
        if not token or not token.startswith("k") or len(token) > 200:
            return None
        try:
            key = unseal(self._derive("token-seal"), b64d(token[1:]), scope.encode())
        except (DecryptError, ValueError):
            return None
        return key if len(key) == KEY_BYTES else None

    def check(self, token: str | None, scope: str) -> bool:
        if not token:
            return False
        if token.startswith("k"):
            return self.key(token, scope) is not None
        return hmac.compare_digest(token, self.issue(scope))


class FailureLimiter:
    """Blocks a client from a PIN after too many wrong tries in a short time."""

    def __init__(self, max_failures: int = MAX_FAILURES, window: float = WINDOW_SECONDS):
        self.max_failures = max_failures
        self.window = window
        self._fails: dict[str, list[float]] = {}

    def _recent(self, key: str) -> list[float]:
        now = time.monotonic()
        recent = [t for t in self._fails.get(key, []) if now - t < self.window]
        if recent:
            self._fails[key] = recent
        else:
            self._fails.pop(key, None)
        return recent

    def blocked(self, key: str) -> bool:
        return len(self._recent(key)) >= self.max_failures

    def fail(self, key: str) -> None:
        self._recent(key)
        self._fails.setdefault(key, []).append(time.monotonic())

    def clear(self, key: str) -> None:
        self._fails.pop(key, None)
