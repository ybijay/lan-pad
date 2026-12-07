"""Tracks open browser connections and pushes events to them."""

from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass, field
from typing import Callable

from fastapi import WebSocket


@dataclass(eq=False)
class Client:
    ws: WebSocket
    device_id: str
    name: str
    pad_id: str | None = "main"
    pad_token: str | None = None
    address: str = ""
    last_seen: float = 0.0
    send_lock: asyncio.Lock = field(default_factory=asyncio.Lock)


LOOPBACK = {"127.0.0.1", "::1", "localhost"}
# Browsers ping every 25 seconds; a device silent for longer than this is gone
# (closed laptop, dropped Wi-Fi) even if its connection was never closed.
IDLE_TIMEOUT = 65.0


class Hub:
    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self.clients: set[Client] = set()
        self.clock = clock
        self.changed = False  # presence needs re-sending

    def add(self, client: Client) -> None:
        client.last_seen = self.clock()
        self.clients.add(client)

    def remove(self, client: Client) -> None:
        if client in self.clients:
            self.clients.discard(client)
            self.changed = True

    def seen(self, client: Client) -> None:
        client.last_seen = self.clock()

    def devices(self) -> list[dict]:
        """One entry per device, even if it has several tabs open."""
        seen: dict[str, dict] = {}
        for c in sorted(self.clients, key=lambda c: c.last_seen):
            where = "this computer" if c.address in LOOPBACK else c.address
            seen[c.device_id] = {"id": c.device_id, "name": c.name, "address": where}
        return sorted(seen.values(), key=lambda d: (d["name"].lower(), d["address"]))

    async def reap(self, timeout: float = IDLE_TIMEOUT) -> int:
        """Drop connections that have gone quiet. Returns how many were dropped."""
        now = self.clock()
        stale = [c for c in list(self.clients) if now - c.last_seen > timeout]
        for c in stale:
            self.remove(c)
            try:
                await c.ws.close(code=1001)
            except Exception:
                pass
        return len(stale)

    async def send(self, client: Client, message: dict) -> None:
        try:
            async with client.send_lock:
                await client.ws.send_json(message)
        except Exception:
            # The socket is gone; its own handler will clean up.
            self.remove(client)

    async def broadcast(self, message: dict, pad_id: str | None = None) -> None:
        targets = [c for c in list(self.clients) if pad_id is None or c.pad_id == pad_id]
        if targets:
            await asyncio.gather(*(self.send(c, message) for c in targets))

    async def broadcast_presence(self) -> None:
        self.changed = False
        await self.broadcast({"type": "presence", "devices": self.devices()})
