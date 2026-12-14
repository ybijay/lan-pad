"""Encrypting and decrypting PIN pads and PIN cards, and who holds which key.

Rules:
- A pad with a PIN has a content key. Cards in it are stored encrypted with
  that key (sealed "pad"), except cards with their own PIN.
- A card with its own PIN has its own content key (sealed "card").
- Public pads and their cards are stored as plain text.
- Content keys are stored only wrapped with a key made from the PIN. Devices
  that entered a PIN get a token that carries the content key (see Tokens).

Pads and cards locked with a PIN before encryption existed are encrypted the
first time someone enters their PIN, since the PIN is needed to do it.
"""

from __future__ import annotations

import os
import re
import threading
from dataclasses import replace
from pathlib import Path

from lanpad import crypto
from lanpad.security import Tokens, hash_pin
from lanpad.store import SEALED_BY_CARD, SEALED_BY_PAD, SEALED_FIELDS, Card, Pad, Store, new_id

ENCRYPTED_EXT = ".lpe"


def safe_ext(name: str) -> str:
    ext = Path(name).suffix.lower()
    return ext if re.fullmatch(r"\.[a-z0-9]{1,10}", ext) else ""


def field_aad(card_id: str, field: str) -> bytes:
    return f"lanpad:card:{card_id}:{field}".encode()


def file_aad(card_id: str) -> bytes:
    return f"lanpad:file:{card_id}".encode()


def _pad_wrap_aad(pad_id: str) -> bytes:
    return f"lanpad:pad-key:{pad_id}".encode()


def _card_wrap_aad(card_id: str) -> bytes:
    return f"lanpad:card-key:{card_id}".encode()


class Vault:
    def __init__(self, store: Store, tokens: Tokens):
        self.store = store
        self.tokens = tokens
        # Encrypting or decrypting a whole pad must not run twice at once.
        self._lock = threading.RLock()

    # ---------- Token scopes ----------
    # A scope includes the PIN hash, so changing a PIN invalidates old tokens.

    @staticmethod
    def pad_scope(pad: Pad) -> str:
        return f"pad:{pad.id}:{pad.pin_hash}"

    @staticmethod
    def pad_owner_scope(pad: Pad) -> str:
        return f"padowner:{pad.id}"

    @staticmethod
    def card_scope(card: Card) -> str:
        return f"card:{card.id}:{card.pin_hash}"

    @staticmethod
    def card_owner_scope(card: Card) -> str:
        return f"cardowner:{card.id}"

    # ---------- Keys ----------

    def _new_lock(self, pin: str, wrap_aad: bytes) -> tuple[dict, bytes]:
        """PIN hash and a new wrapped content key; returns (columns, content key)."""
        pin_salt, pin_hash = hash_pin(pin)
        key, key_salt = crypto.new_key(), crypto.new_salt()
        wrapped = crypto.wrap_key(crypto.pin_key(pin, key_salt, self.tokens.pepper), key, wrap_aad)
        cols = {"pin_salt": pin_salt, "pin_hash": pin_hash, "key_salt": key_salt, "wrapped_key": wrapped}
        return cols, key

    def _unwrap(self, pin: str, key_salt: str, wrapped: str, wrap_aad: bytes) -> bytes:
        return crypto.unwrap_key(crypto.pin_key(pin, key_salt, self.tokens.pepper), wrapped, wrap_aad)

    # ---------- Pads ----------

    def pad_access(self, pad: Pad, token: str | None) -> tuple[bool, bytes | None]:
        """(may open, content key). Encrypted pads open only with a key-carrying token."""
        if not pad.locked:
            return True, None
        if pad.encrypted:
            key = self.tokens.key(token, self.pad_scope(pad))
            return key is not None, key
        # Locked before encryption existed: plain tokens, or the creator's token.
        ok = self.tokens.check(token, self.pad_scope(pad)) or self.tokens.check(token, self.pad_owner_scope(pad))
        return ok, None

    def pad_token(self, pad: Pad, key: bytes | None) -> str:
        return self.tokens.issue(self.pad_scope(pad), key)

    def new_pad(self, *, name: str, creator_id: str, pin: str | None) -> tuple[Pad, bytes | None]:
        if not pin:
            return self.store.add_pad(name=name, creator_id=creator_id), None
        pad_id = new_id()
        cols, key = self._new_lock(pin, _pad_wrap_aad(pad_id))
        return self.store.add_pad(name=name, creator_id=creator_id, pad_id=pad_id, **cols), key

    def open_pad_with_pin(self, pad: Pad, pin: str) -> tuple[Pad, bytes]:
        """The PIN was checked already. Returns the pad and its key, encrypting it if needed."""
        with self._lock:
            pad = self.store.get_pad(pad.id) or pad
            if pad.encrypted:
                return pad, self._unwrap(pin, pad.key_salt, pad.wrapped_key, _pad_wrap_aad(pad.id))
            return self.lock_pad(pad, pin)

    def lock_pad(self, pad: Pad, pin: str) -> tuple[Pad, bytes]:
        """Give a pad a new PIN and content key, and encrypt its plain cards."""
        with self._lock:
            cols, key = self._new_lock(pin, _pad_wrap_aad(pad.id))
            # Save the key first: a card is only ever encrypted with a saved key.
            pad = self.store.update_pad(pad.id, **cols)
            for card in self.store.cards_in_pad(pad.id):
                if card.sealed is None:
                    self.reseal(card, None, key, SEALED_BY_PAD)
            return pad, key

    def change_pad_pin(self, pad: Pad, key: bytes, pin: str) -> Pad:
        """New PIN for an encrypted pad; the content key stays the same."""
        with self._lock:
            pin_salt, pin_hash = hash_pin(pin)
            key_salt = crypto.new_salt()
            wrapped = crypto.wrap_key(crypto.pin_key(pin, key_salt, self.tokens.pepper), key, _pad_wrap_aad(pad.id))
            return self.store.update_pad(
                pad.id, pin_salt=pin_salt, pin_hash=pin_hash, key_salt=key_salt, wrapped_key=wrapped
            )

    def unlock_pad(self, pad: Pad, key: bytes | None) -> Pad:
        """Remove a pad's PIN and decrypt its cards. `key` is needed if it is encrypted."""
        with self._lock:
            if pad.encrypted:
                for card in self.store.cards_in_pad(pad.id):
                    if card.sealed == SEALED_BY_PAD:
                        self.reseal(card, key, None, None)
            return self.store.update_pad(pad.id, pin_salt=None, pin_hash=None, key_salt=None, wrapped_key=None)

    # ---------- Cards ----------

    def new_card_lock(self, card_id: str, pin: str) -> tuple[dict, bytes]:
        return self._new_lock(pin, _card_wrap_aad(card_id))

    def card_key(self, card: Card, token: str | None) -> bytes | None:
        if not card.encrypted_alone:
            return None
        return self.tokens.key(token, self.card_scope(card)) or self.tokens.key(token, self.card_owner_scope(card))

    def can_open_card(self, card: Card, token: str | None) -> bool:
        if not card.locked:
            return True
        if card.encrypted_alone:
            return self.card_key(card, token) is not None
        return self.tokens.check(token, self.card_scope(card)) or self.tokens.check(token, self.card_owner_scope(card))

    def open_card_with_pin(self, card: Card, pin: str, pad_key: bytes | None) -> tuple[Card, bytes]:
        """The PIN was checked already. Returns the card and its own key, encrypting it if needed."""
        with self._lock:
            card = self.store.get_card(card.id) or card
            if card.encrypted_alone:
                return card, self._unwrap(pin, card.key_salt, card.wrapped_key, _card_wrap_aad(card.id))
            key, key_salt = crypto.new_key(), crypto.new_salt()
            wrapped = crypto.wrap_key(crypto.pin_key(pin, key_salt, self.tokens.pepper), key, _card_wrap_aad(card.id))
            old_key = pad_key if card.sealed == SEALED_BY_PAD else None
            self.reseal(card, old_key, key, SEALED_BY_CARD, key_salt=key_salt, wrapped_key=wrapped)
            return self.store.get_card(card.id), key

    def view(self, card: Card, pad_key: bytes | None, card_key: bytes | None = None) -> Card:
        """A copy of the card with its fields decrypted, or hidden if there is no key."""
        if card.sealed is None:
            return card
        key = pad_key if card.sealed == SEALED_BY_PAD else card_key
        if key is None:
            return replace(card, **{f: None for f in SEALED_FIELDS})
        return replace(card, **{f: crypto.open_text(key, getattr(card, f), field_aad(card.id, f)) for f in SEALED_FIELDS})

    def seal_fields(self, card_id: str, key: bytes | None, **fields: str | None) -> dict:
        if key is None:
            return fields
        return {f: crypto.seal_text(key, v, field_aad(card_id, f)) for f, v in fields.items()}

    def content(self, card: Card, pad_key: bytes | None, card_key: bytes | None = None):
        """The card's file bytes, decrypted, as an iterator of chunks."""
        path = self.store.file_path(card)
        key = None
        if card.sealed == SEALED_BY_PAD:
            key = pad_key
        elif card.sealed == SEALED_BY_CARD:
            key = card_key
        if card.sealed and key is None:
            raise crypto.DecryptError("no key")
        return crypto.read_plain(path, key, file_aad(card.id))

    def reseal(
        self, card: Card, old_key: bytes | None, new_key: bytes | None, sealed: str | None, **extra: str | None
    ) -> None:
        """Re-store a card's fields and file under `new_key` (None = plain text).

        `extra` columns are saved in the same update, after the file is in place.
        """
        plain = {
            f: crypto.open_text(old_key, getattr(card, f), field_aad(card.id, f)) if old_key else getattr(card, f)
            for f in SEALED_FIELDS
        }
        updates = dict(self.seal_fields(card.id, new_key, **plain), sealed=sealed, **extra)
        old_path = self.store.file_path(card)
        new_path = None
        if old_path is not None and old_path.is_file():
            rel = f"{card.id}{ENCRYPTED_EXT}" if new_key else f"{card.id}{safe_ext(plain['file_name'] or '')}"
            new_path = self.store.files_dir / rel
            tmp = new_path.with_name(new_path.name + ".tmp")
            try:
                with tmp.open("wb") as out:
                    sealer = crypto.FileSealer(out, new_key, file_aad(card.id)) if new_key else None
                    for chunk in crypto.read_plain(old_path, old_key, file_aad(card.id)):
                        (sealer or out).write(chunk)
                    if sealer:
                        sealer.close()
                os.replace(tmp, new_path)
            except BaseException:
                tmp.unlink(missing_ok=True)
                raise
            updates["path"] = rel
        self.store.update_card(card.id, **updates)
        if new_path is not None and new_path != old_path:
            old_path.unlink(missing_ok=True)

