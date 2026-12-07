"""The LAN Pad web app: page, REST API and live WebSocket."""

from __future__ import annotations

import mimetypes
import re
import unicodedata
from contextlib import asynccontextmanager
from importlib import resources
from pathlib import Path

from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from lanpad import __version__
from lanpad.detect import looks_like_markdown
from lanpad.hub import Client, Hub
from lanpad.store import FILE_KINDS, KINDS, Store, new_id

MAX_TEXT_CHARS = 1_000_000
DEFAULT_MAX_FILE_BYTES = 1024**3  # 1 GB
CHUNK = 1024 * 1024
IMAGE_TYPES = {
    "image/png", "image/jpeg", "image/gif", "image/webp", "image/svg+xml", "image/bmp", "image/avif",
}
# Served files must never run as part of the app, even if someone uploads HTML or SVG.
FILE_HEADERS = {"Content-Security-Policy": "sandbox", "X-Content-Type-Options": "nosniff"}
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


def clean_file_name(name: str | None) -> str:
    name = (name or "").replace("\\", "/").rsplit("/", 1)[-1]
    name = "".join(ch for ch in name if unicodedata.category(ch)[0] != "C").strip(" .")
    return name[:200] or "file"


def safe_ext(name: str) -> str:
    ext = Path(name).suffix.lower()
    return ext if re.fullmatch(r"\.[a-z0-9]{1,10}", ext) else ""


def create_app(data_dir: Path, max_file_bytes: int = DEFAULT_MAX_FILE_BYTES) -> FastAPI:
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
        return {"name": "LAN Pad", "version": __version__, "max_file_bytes": max_file_bytes}

    @app.get("/api/cards")
    def list_cards(pad: str = "main", limit: int = 200) -> dict:
        limit = max(1, min(limit, 500))
        return {"cards": [c.public() for c in store.list_cards(pad, limit)]}

    @app.post("/api/cards", status_code=201)
    async def create_card(
        request: Request,
        sender_id: str = Form(...),
        sender_name: str = Form(""),
        text: str | None = Form(None),
        kind: str | None = Form(None),
        pad: str = Form("main"),
        file: UploadFile | None = File(None),
    ) -> dict:
        sender_id = clean_device_id(sender_id)
        sender_name = clean_name(sender_name)
        if file is not None:
            card = await _save_file_card(file, sender_id, sender_name, pad, request)
        else:
            card = _save_text_card(text, kind, sender_id, sender_name, pad)
        await hub.broadcast({"type": "card.created", "card": card.public()}, pad_id=pad)
        return card.public()

    def _save_text_card(text, kind, sender_id, sender_name, pad):
        if text is None or not text.strip():
            raise HTTPException(400, "text is empty")
        if len(text) > MAX_TEXT_CHARS:
            raise HTTPException(413, f"text is longer than {MAX_TEXT_CHARS} characters")
        if not kind:
            kind = "markdown" if looks_like_markdown(text) else "text"
        if kind not in KINDS or kind in FILE_KINDS:
            raise HTTPException(400, "kind must be text or markdown")
        return store.add_card(kind=kind, text=text, sender_id=sender_id, sender_name=sender_name, pad_id=pad)

    async def _save_file_card(file: UploadFile, sender_id, sender_name, pad, request: Request):
        declared = int(request.headers.get("content-length") or 0)
        if declared > max_file_bytes + CHUNK:
            raise HTTPException(413, f"files are limited to {max_file_bytes // (1024 * 1024)} MB")
        name = clean_file_name(file.filename)
        mime = (file.content_type or "").split(";")[0].strip().lower()
        if not mime or mime == "application/octet-stream":
            mime = mimetypes.guess_type(name)[0] or "application/octet-stream"
        card_id = new_id()
        rel = f"{card_id}{safe_ext(name)}"
        dest = store.files_dir / rel
        size = 0
        try:
            with dest.open("wb") as out:
                while chunk := await file.read(CHUNK):
                    size += len(chunk)
                    if size > max_file_bytes:
                        raise HTTPException(413, f"files are limited to {max_file_bytes // (1024 * 1024)} MB")
                    out.write(chunk)
            if size == 0:
                raise HTTPException(400, "file is empty")
            return store.add_card(
                card_id=card_id,
                kind="image" if mime in IMAGE_TYPES else "file",
                sender_id=sender_id,
                sender_name=sender_name,
                pad_id=pad,
                file_name=name,
                mime=mime,
                size=size,
                path=rel,
            )
        except BaseException:
            dest.unlink(missing_ok=True)
            raise
        finally:
            await file.close()

    @app.get("/api/cards/{card_id}/content")
    def card_content(card_id: str, download: bool = False) -> FileResponse:
        card = store.get_card(card_id)
        path = store.file_path(card) if card else None
        if path is None or not path.is_file():
            raise HTTPException(404, "file not found")
        inline = card.kind == "image" and not download
        return FileResponse(
            path,
            media_type=card.mime or "application/octet-stream",
            filename=card.file_name,
            content_disposition_type="inline" if inline else "attachment",
            headers=FILE_HEADERS,
        )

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
