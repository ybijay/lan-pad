"""Tracks open browser connections and pushes events to them."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field

from fastapi import WebSocket


@dataclass(eq=False)
class Client:
    ws: WebSocket
    device_id: str
    name: str
    pad_id: str | None = "main"
    pad_token: str | None = None
    send_lock: asyncio.Lock = field(default_factory=asyncio.Lock)


class Hub:
    def __init__(self) -> None:
        self.clients: set[Client] = set()

    def add(self, client: Client) -> None:
        self.clients.add(client)

    def remove(self, client: Client) -> None:
        self.clients.discard(client)

    def devices(self) -> list[dict]:
        """One entry per device, even if it has several tabs open."""
        seen: dict[str, str] = {}
        for c in self.clients:
            seen[c.device_id] = c.name
        return [{"id": k, "name": v} for k, v in sorted(seen.items(), key=lambda kv: kv[1].lower())]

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
        await self.broadcast({"type": "presence", "devices": self.devices()})
