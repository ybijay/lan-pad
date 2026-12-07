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
    text        TEXT
);
CREATE INDEX IF NOT EXISTS cards_pad_created ON cards (pad_id, created_at DESC);
"""

KINDS = ("text", "markdown")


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

    def to_dict(self) -> dict:
        return asdict(self)


class Store:
    def __init__(self, data_dir: Path):
        self.data_dir = Path(data_dir)
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._db = sqlite3.connect(self.data_dir / "lanpad.db", check_same_thread=False)
        self._db.row_factory = sqlite3.Row
        with self._lock:
            self._db.executescript(SCHEMA)
            self._db.commit()

    def close(self) -> None:
        with self._lock:
            self._db.close()

    def add_card(
        self, *, kind: str, text: str, sender_id: str, sender_name: str, pad_id: str = "main"
    ) -> Card:
        if kind not in KINDS:
            raise ValueError(f"unknown kind: {kind}")
        card = Card(
            id=new_id(),
            pad_id=pad_id,
            kind=kind,
            created_at=time.time(),
            sender_id=sender_id,
            sender_name=sender_name,
            text=text,
        )
        with self._lock:
            self._db.execute(
                "INSERT INTO cards (id, pad_id, kind, created_at, sender_id, sender_name, text)"
                " VALUES (:id, :pad_id, :kind, :created_at, :sender_id, :sender_name, :text)",
                card.to_dict(),
            )
            self._db.commit()
        return card

    def list_cards(self, pad_id: str = "main", limit: int = 200) -> list[Card]:
        with self._lock:
            rows = self._db.execute(
                "SELECT * FROM cards WHERE pad_id = ? ORDER BY created_at DESC, id DESC LIMIT ?",
                (pad_id, limit),
            ).fetchall()
        return [Card(**dict(row)) for row in rows]

    def get_card(self, card_id: str) -> Card | None:
        with self._lock:
            row = self._db.execute("SELECT * FROM cards WHERE id = ?", (card_id,)).fetchone()
        return Card(**dict(row)) if row else None

    def delete_card(self, card_id: str) -> bool:
        with self._lock:
            cur = self._db.execute("DELETE FROM cards WHERE id = ?", (card_id,))
            self._db.commit()
        return cur.rowcount > 0
