"""The LAN Pad web app: page, REST API and live WebSocket."""

from __future__ import annotations

import re
from contextlib import asynccontextmanager
from importlib import resources
from pathlib import Path

from fastapi import FastAPI, Form, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from lanpad import __version__
from lanpad.detect import looks_like_markdown
from lanpad.hub import Client, Hub
from lanpad.store import KINDS, Store

MAX_TEXT_CHARS = 1_000_000
MAX_NAME_CHARS = 40
_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")

STATIC_DIR = Path(str(resources.files("lanpad") / "static"))


def clean_name(name: str | None) -> str:
    name = " ".join((name or "").split())[:MAX_NAME_CHARS]
    return name or "Unnamed device"


def clean_device_id(device_id: str | None) -> str:
    if not device_id or not _ID_RE.match(device_id):
        raise HTTPException(400, "invalid sender id")
    return device_id


def create_app(data_dir: Path) -> FastAPI:
    store = Store(data_dir)
    hub = Hub()

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        yield
        store.close()

    app = FastAPI(title="LAN Pad", version=__version__, docs_url=None, redoc_url=None, lifespan=lifespan)
    app.state.store = store
    app.state.hub = hub

    app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")

    @app.get("/", include_in_schema=False)
    def index() -> FileResponse:
        return FileResponse(STATIC_DIR / "index.html", headers={"Cache-Control": "no-cache"})

    @app.get("/api/info")
    def info() -> dict:
        return {"name": "LAN Pad", "version": __version__}

    @app.get("/api/cards")
    def list_cards(pad: str = "main", limit: int = 200) -> dict:
        limit = max(1, min(limit, 500))
        return {"cards": [c.to_dict() for c in store.list_cards(pad, limit)]}

    @app.post("/api/cards", status_code=201)
    async def create_card(
        text: str = Form(...),
        sender_id: str = Form(...),
        sender_name: str = Form(""),
        kind: str | None = Form(None),
        pad: str = Form("main"),
    ) -> dict:
        if not text.strip():
            raise HTTPException(400, "text is empty")
        if len(text) > MAX_TEXT_CHARS:
            raise HTTPException(413, f"text is longer than {MAX_TEXT_CHARS} characters")
        if kind is None or kind == "":
            kind = "markdown" if looks_like_markdown(text) else "text"
        if kind not in KINDS:
            raise HTTPException(400, f"kind must be one of {', '.join(KINDS)}")
        card = store.add_card(
            kind=kind,
            text=text,
            sender_id=clean_device_id(sender_id),
            sender_name=clean_name(sender_name),
            pad_id=pad,
        )
        await hub.broadcast({"type": "card.created", "card": card.to_dict()}, pad_id=pad)
        return card.to_dict()

    @app.delete("/api/cards/{card_id}", status_code=204)
    async def delete_card(card_id: str) -> None:
        card = store.get_card(card_id)
        if card is None or not store.delete_card(card_id):
            raise HTTPException(404, "card not found")
        await hub.broadcast({"type": "card.deleted", "id": card_id}, pad_id=card.pad_id)

    @app.websocket("/ws")
    async def ws_endpoint(ws: WebSocket, device_id: str = "", name: str = "") -> None:
        if not _ID_RE.match(device_id):
            await ws.close(code=1008)
            return
        await ws.accept()
        client = Client(ws=ws, device_id=device_id, name=clean_name(name))
        hub.add(client)
        await hub.broadcast_presence()
        try:
            while True:
                msg = await ws.receive_json()
                if isinstance(msg, dict) and msg.get("type") == "rename":
                    client.name = clean_name(msg.get("name"))
                    await hub.broadcast_presence()
                elif isinstance(msg, dict) and msg.get("type") == "ping":
                    await ws.send_json({"type": "pong"})
        except (WebSocketDisconnect, ValueError, RuntimeError):
            pass
        finally:
            hub.remove(client)
            await hub.broadcast_presence()

    return app
