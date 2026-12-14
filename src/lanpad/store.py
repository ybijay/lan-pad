"""Card storage: one SQLite file in the data folder.

Uses only the standard library and pathlib, so it behaves the same on
Windows, macOS and Linux.
"""

from __future__ import annotations

import os
import sqlite3
import threading
import time
from dataclasses import asdict, dataclass
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS cards (
    id          TEXT PRIMARY KEY,
    pad_id      TEXT NOT NULL DEFAULT 'main',
    kind        TEXT NOT NULL,
    created_at  REAL NOT NULL,
    sender_id   TEXT NOT NULL,
    sender_name TEXT NOT NULL,
    text        TEXT,
    file_name   TEXT,
    mime        TEXT,
    size        INTEGER,
    path        TEXT,
    pin_salt    TEXT,
    pin_hash    TEXT,
    key_salt    TEXT,
    wrapped_key TEXT,
    sealed      TEXT
);
CREATE INDEX IF NOT EXISTS cards_pad_created ON cards (pad_id, created_at DESC);
CREATE TABLE IF NOT EXISTS pads (
    id          TEXT PRIMARY KEY,
    name        TEXT NOT NULL,
    created_at  REAL NOT NULL,
    creator_id  TEXT NOT NULL,
    pin_salt    TEXT,
    pin_hash    TEXT,
    key_salt    TEXT,
    wrapped_key TEXT
);
"""

MAIN_PAD = "main"

KINDS = ("text", "markdown", "image", "file")
FILE_KINDS = ("image", "file")

# Columns added after the first release; added to older databases on open.
_LATER_COLUMNS = {
    "cards": {
        "file_name": "TEXT", "mime": "TEXT", "size": "INTEGER", "path": "TEXT",
        "pin_salt": "TEXT", "pin_hash": "TEXT",
        "key_salt": "TEXT", "wrapped_key": "TEXT", "sealed": "TEXT",
    },
    "pads": {"key_salt": "TEXT", "wrapped_key": "TEXT"},
}
# Card fields kept encrypted on disk for PIN pads and PIN cards.
SEALED_FIELDS = ("text", "file_name", "mime")
SEALED_BY_PAD = "pad"
SEALED_BY_CARD = "card"
# What a locked card hides until it is unlocked.
_LOCKED_FIELDS = ("text", "file_name", "mime", "size")


def new_id() -> str:
    """Time-sortable id: 12 hex chars of milliseconds + 8 random hex chars."""
    return f"{int(time.time() * 1000):012x}{os.urandom(4).hex()}"


@dataclass
class Card:
    id: str
    pad_id: str
    kind: str
    created_at: float
    sender_id: str
    sender_name: str
    text: str | None
    file_name: str | None = None
    mime: str | None = None
    size: int | None = None
    path: str | None = None  # relative to the files folder; never sent to browsers
    pin_salt: str | None = None
    pin_hash: str | None = None
    key_salt: str | None = None
    wrapped_key: str | None = None
    # None: stored as plain text. "pad": encrypted with its pad's key.
    # "card": encrypted with the card's own key (the card has its own PIN).
    sealed: str | None = None

    @property
    def locked(self) -> bool:
        return bool(self.pin_hash)

    @property
    def encrypted_alone(self) -> bool:
        """Encrypted with the card's own key (it has its own PIN)."""
        return self.sealed == SEALED_BY_CARD

    def to_dict(self) -> dict:
        return asdict(self)

    def public(self, unlocked: bool = False) -> dict:
        """What browsers see. Locked cards hide their content unless unlocked."""
        d = asdict(self)
        for key in ("path", "pin_salt", "pin_hash", "key_salt", "wrapped_key", "sealed"):
            d.pop(key)
        d["locked"] = self.locked
        if self.locked and not unlocked:
            for key in _LOCKED_FIELDS:
                d[key] = None
        return d


@dataclass
class Pad:
    id: str
    name: str
    created_at: float
    creator_id: str
    pin_salt: str | None = None
    pin_hash: str | None = None
    key_salt: str | None = None
    wrapped_key: str | None = None

    @property
    def locked(self) -> bool:
        return bool(self.pin_hash)

    @property
    def encrypted(self) -> bool:
        return bool(self.wrapped_key)

    def public(self) -> dict:
        return {"id": self.id, "name": self.name, "locked": self.locked, "created_at": self.created_at}


MAIN = Pad(id=MAIN_PAD, name="Main", created_at=0.0, creator_id="")


class Store:
    def __init__(self, data_dir: Path):
        self.data_dir = Path(data_dir)
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.files_dir = self.data_dir / "files"
        self.files_dir.mkdir(exist_ok=True)
        self._lock = threading.Lock()
        self._db = sqlite3.connect(self.data_dir / "lanpad.db", check_same_thread=False)
        self._db.row_factory = sqlite3.Row
        with self._lock:
            # Overwrite deleted data, so text replaced by its encrypted form (or a
            # deleted card) doesn't linger in free pages of the database file.
            self._db.execute("PRAGMA secure_delete = ON")
            self._db.executescript(SCHEMA)
            for table, columns in _LATER_COLUMNS.items():
                have = {row["name"] for row in self._db.execute(f"PRAGMA table_info({table})")}
                for col, typ in columns.items():
                    if col not in have:
                        self._db.execute(f"ALTER TABLE {table} ADD COLUMN {col} {typ}")
            self._db.commit()

    def close(self) -> None:
        with self._lock:
            self._db.close()

    def add_card(
        self,
        *,
        kind: str,
        sender_id: str,
        sender_name: str,
        text: str | None = None,
        pad_id: str = "main",
        card_id: str | None = None,
        file_name: str | None = None,
        mime: str | None = None,
        size: int | None = None,
        path: str | None = None,
        pin_salt: str | None = None,
        pin_hash: str | None = None,
        key_salt: str | None = None,
        wrapped_key: str | None = None,
        sealed: str | None = None,
    ) -> Card:
        if kind not in KINDS:
            raise ValueError(f"unknown kind: {kind}")
        card = Card(
            id=card_id or new_id(),
            pad_id=pad_id,
            kind=kind,
            created_at=time.time(),
            sender_id=sender_id,
            sender_name=sender_name,
            text=text,
            file_name=file_name,
            mime=mime,
            size=size,
            path=path,
            pin_salt=pin_salt,
            pin_hash=pin_hash,
            key_salt=key_salt,
            wrapped_key=wrapped_key,
            sealed=sealed,
        )
        fields = card.to_dict()
        with self._lock:
            self._db.execute(
                f"INSERT INTO cards ({', '.join(fields)}) VALUES ({', '.join(':' + k for k in fields)})",
                fields,
            )
            self._db.commit()
        return card

    def file_path(self, card: Card) -> Path | None:
        return self.files_dir / card.path if card.path else None

    def list_cards(self, pad_id: str = "main", limit: int = 200) -> list[Card]:
        with self._lock:
            rows = self._db.execute(
                "SELECT * FROM cards WHERE pad_id = ? ORDER BY created_at DESC, id DESC LIMIT ?",
                (pad_id, limit),
            ).fetchall()
        return [Card(**dict(row)) for row in rows]

    def cards_in_pad(self, pad_id: str) -> list[Card]:
        with self._lock:
            rows = self._db.execute("SELECT * FROM cards WHERE pad_id = ?", (pad_id,)).fetchall()
        return [Card(**dict(row)) for row in rows]

    def update_card(self, card_id: str, **fields) -> None:
        """Set columns of one card (used when a card is encrypted or decrypted)."""
        bad = set(fields) - set(Card.__dataclass_fields__) - {"id"}
        if bad or "id" in fields:
            raise ValueError(f"can't update {sorted(bad) or 'id'}")
        sets = ", ".join(f"{k} = :{k}" for k in fields)
        with self._lock:
            self._db.execute(f"UPDATE cards SET {sets} WHERE id = :id", {**fields, "id": card_id})
            self._db.commit()

    def get_card(self, card_id: str) -> Card | None:
        with self._lock:
            row = self._db.execute("SELECT * FROM cards WHERE id = ?", (card_id,)).fetchone()
        return Card(**dict(row)) if row else None

    def delete_card(self, card_id: str) -> bool:
        card = self.get_card(card_id)
        with self._lock:
            cur = self._db.execute("DELETE FROM cards WHERE id = ?", (card_id,))
            self._db.commit()
        if card is not None:
            path = self.file_path(card)
            if path is not None:
                path.unlink(missing_ok=True)
        return cur.rowcount > 0

    # ---------- Pads ----------

    def add_pad(
        self,
        *,
        name: str,
        creator_id: str,
        pin_salt: str | None = None,
        pin_hash: str | None = None,
        key_salt: str | None = None,
        wrapped_key: str | None = None,
        pad_id: str | None = None,
    ) -> Pad:
        pad = Pad(
            id=pad_id or new_id(), name=name, created_at=time.time(), creator_id=creator_id,
            pin_salt=pin_salt, pin_hash=pin_hash, key_salt=key_salt, wrapped_key=wrapped_key,
        )
        fields = asdict(pad)
        with self._lock:
            self._db.execute(
                f"INSERT INTO pads ({', '.join(fields)}) VALUES ({', '.join(':' + k for k in fields)})",
                fields,
            )
            self._db.commit()
        return pad

    def get_pad(self, pad_id: str) -> Pad | None:
        if pad_id == MAIN_PAD:
            return MAIN
        with self._lock:
            row = self._db.execute("SELECT * FROM pads WHERE id = ?", (pad_id,)).fetchone()
        return Pad(**dict(row)) if row else None

    def list_pads(self) -> list[Pad]:
        with self._lock:
            rows = self._db.execute("SELECT * FROM pads ORDER BY lower(name), created_at").fetchall()
        return [MAIN] + [Pad(**dict(row)) for row in rows]

    def update_pad(self, pad_id: str, **fields) -> Pad | None:
        """Set columns of one pad: name, pin_salt, pin_hash, key_salt, wrapped_key."""
        allowed = {"name", "pin_salt", "pin_hash", "key_salt", "wrapped_key"}
        if set(fields) - allowed:
            raise ValueError(f"can't update {sorted(set(fields) - allowed)}")
        if fields:
            sets = ", ".join(f"{k} = :{k}" for k in fields)
            with self._lock:
                self._db.execute(f"UPDATE pads SET {sets} WHERE id = :id", {**fields, "id": pad_id})
                self._db.commit()
        return self.get_pad(pad_id)

    def delete_pad(self, pad_id: str) -> bool:
        """Delete a pad with all its cards and files."""
        if pad_id == MAIN_PAD:
            return False
        with self._lock:
            rows = self._db.execute("SELECT path FROM cards WHERE pad_id = ? AND path IS NOT NULL", (pad_id,)).fetchall()
            self._db.execute("DELETE FROM cards WHERE pad_id = ?", (pad_id,))
            cur = self._db.execute("DELETE FROM pads WHERE id = ?", (pad_id,))
            self._db.commit()
        for row in rows:
            (self.files_dir / row["path"]).unlink(missing_ok=True)
        return cur.rowcount > 0
