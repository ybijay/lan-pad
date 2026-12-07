"""The LAN Pad web app: page, REST API and live WebSocket."""

from __future__ import annotations

import asyncio
import hmac
import io
import mimetypes
import re
import unicodedata
from contextlib import asynccontextmanager
from importlib import resources
from pathlib import Path

import segno
from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles

from lanpad import __version__
from lanpad.detect import looks_like_markdown
from lanpad.hub import Client, Hub
from lanpad.security import PIN_RULE, FailureLimiter, Tokens, hash_pin, valid_pin, verify_pin
from lanpad.store import FILE_KINDS, KINDS, MAIN_PAD, Card, Pad, Store, new_id

MAX_TEXT_CHARS = 1_000_000
DEFAULT_MAX_FILE_BYTES = 1024**3  # 1 GB
CHUNK = 1024 * 1024
IMAGE_TYPES = {
    "image/png", "image/jpeg", "image/gif", "image/webp", "image/svg+xml", "image/bmp", "image/avif",
}
# Served files must never run as part of the app, even if someone uploads HTML or SVG.
FILE_HEADERS = {"Content-Security-Policy": "sandbox", "X-Content-Type-Options": "nosniff"}
MAX_NAME_CHARS = 40
MAX_PAD_NAME_CHARS = 40
JOIN_COOKIE = "lanpad_join"
OPEN_API_PATHS = {"/api/info", "/api/join"}
MAX_QR_CHARS = 512
REAP_EVERY = 15.0  # seconds between checks for silent devices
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


def clean_pad_name(name: str | None) -> str:
    name = " ".join((name or "").split())[:MAX_PAD_NAME_CHARS]
    if not name:
        raise HTTPException(400, "pad name is empty")
    return name


def check_new_pin(pin: str | None) -> str | None:
    """Empty means no PIN. Anything else must be 4 to 8 digits."""
    if pin is None or pin == "":
        return None
    if not valid_pin(pin):
        raise HTTPException(400, PIN_RULE)
    return pin


def create_app(
    data_dir: Path,
    max_file_bytes: int = DEFAULT_MAX_FILE_BYTES,
    join_pin: str | None = None,
    share_urls: list[str] | None = None,
    name_url: str | None = None,
) -> FastAPI:
    if join_pin is not None and not valid_pin(join_pin):
        raise ValueError(PIN_RULE)
    store = Store(data_dir)
    tokens = Tokens(data_dir)
    limiter = FailureLimiter()
    hub = Hub()

    # ---------- Token scopes ----------
    # A scope includes the PIN hash, so changing a PIN invalidates old tokens.
    def join_scope() -> str:
        return f"join:{join_pin}"

    def pad_scope(pad: Pad) -> str:
        return f"pad:{pad.id}:{pad.pin_hash}"

    def pad_owner_scope(pad: Pad) -> str:
        return f"padowner:{pad.id}"

    def card_scope(card: Card) -> str:
        return f"card:{card.id}:{card.pin_hash}"

    def card_owner_scope(card: Card) -> str:
        return f"cardowner:{card.id}"

    def joined(cookie: str | None) -> bool:
        return join_pin is None or tokens.check(cookie, join_scope())

    def can_open_pad(pad: Pad, token: str | None) -> bool:
        return (
            not pad.locked
            or tokens.check(token, pad_scope(pad))
            or tokens.check(token, pad_owner_scope(pad))
        )

    def can_open_card(card: Card, token: str | None) -> bool:
        return (
            not card.locked
            or tokens.check(token, card_scope(card))
            or tokens.check(token, card_owner_scope(card))
        )

    def pad_token(request: Request) -> str | None:
        return request.headers.get("x-pad-token") or request.query_params.get("pt")

    def card_token(request: Request) -> str | None:
        return request.headers.get("x-card-token") or request.query_params.get("ct")

    def open_pad(pad_id: str, request: Request) -> Pad:
        pad = store.get_pad(pad_id)
        if pad is None:
            raise HTTPException(404, "pad not found")
        if not can_open_pad(pad, pad_token(request)):
            raise HTTPException(403, "this pad is locked")
        return pad

    def open_card(card_id: str, request: Request) -> Card:
        card = store.get_card(card_id)
        if card is None:
            raise HTTPException(404, "card not found")
        open_pad(card.pad_id, request)
        return card

    def owned_pad(pad_id: str, request: Request) -> Pad:
        pad = store.get_pad(pad_id)
        if pad is None or pad.id == MAIN_PAD:
            raise HTTPException(404, "pad not found")
        if not tokens.check(request.headers.get("x-owner-token"), pad_owner_scope(pad)):
            raise HTTPException(403, "only the device that created this pad can change it")
        return pad

    def try_pin(request: Request, what: str, pin: str | None, salt: str | None, digest: str | None) -> None:
        """Raise 429 when blocked, 403 on a wrong PIN; return on success."""
        key = f"{request.client.host if request.client else '?'}:{what}"
        if limiter.blocked(key):
            raise HTTPException(429, "Too many wrong PINs. Try again in a minute.")
        if salt and digest and verify_pin(pin or "", salt, digest):
            limiter.clear(key)
            return
        limiter.fail(key)
        raise HTTPException(403, "Wrong PIN")

    async def reaper() -> None:
        while True:
            await asyncio.sleep(REAP_EVERY)
            await hub.reap()
            if hub.changed:
                await hub.broadcast_presence()

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        task = asyncio.create_task(reaper())
        try:
            yield
        finally:
            task.cancel()
            store.close()

    app = FastAPI(title="LAN Pad", version=__version__, docs_url=None, redoc_url=None, lifespan=lifespan)
    app.state.store = store
    app.state.hub = hub

    @app.middleware("http")
    async def join_gate(request: Request, call_next):
        path = request.url.path
        if (
            join_pin is not None
            and path.startswith("/api/")
            and path not in OPEN_API_PATHS
            and not joined(request.cookies.get(JOIN_COOKIE))
        ):
            return JSONResponse({"detail": "join PIN required"}, status_code=401)
        return await call_next(request)

    app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")

    @app.get("/", include_in_schema=False)
    def index() -> FileResponse:
        return FileResponse(STATIC_DIR / "index.html", headers={"Cache-Control": "no-cache"})

    @app.get("/api/info")
    def info(request: Request) -> dict:
        return {
            "name": "LAN Pad",
            "version": __version__,
            "max_file_bytes": max_file_bytes,
            "join_required": join_pin is not None,
            "joined": joined(request.cookies.get(JOIN_COOKIE)),
            # Addresses other devices can use; the page shows them with a QR code.
            "share_urls": list(share_urls or []),
            "name_url": name_url,
        }

    @app.get("/api/qr.svg")
    def qr_svg(text: str) -> Response:
        if not text or len(text) > MAX_QR_CHARS:
            raise HTTPException(400, "text must be 1 to 512 characters")
        buf = io.BytesIO()
        segno.make(text, error="m").save(buf, kind="svg", scale=8, border=2, dark="#17172b", light="#ffffff")
        return Response(buf.getvalue(), media_type="image/svg+xml", headers={"Cache-Control": "max-age=3600"})

    @app.post("/api/join")
    def join(request: Request, pin: str = Form("")) -> JSONResponse:
        if join_pin is None:
            return JSONResponse({"ok": True})
        key = f"{request.client.host if request.client else '?'}:join"
        if limiter.blocked(key):
            raise HTTPException(429, "Too many wrong PINs. Try again in a minute.")
        if not hmac.compare_digest(pin.encode(), join_pin.encode()):
            limiter.fail(key)
            raise HTTPException(403, "Wrong PIN")
        limiter.clear(key)
        resp = JSONResponse({"ok": True})
        resp.set_cookie(
            JOIN_COOKIE, tokens.issue(join_scope()), max_age=10 * 365 * 86400, httponly=True, samesite="lax"
        )
        return resp

    # ---------- Pads ----------

    @app.get("/api/pads")
    def list_pads() -> dict:
        return {"pads": [p.public() for p in store.list_pads()]}

    @app.post("/api/pads", status_code=201)
    async def create_pad(name: str = Form(...), creator_id: str = Form(...), pin: str = Form("")) -> dict:
        name = clean_pad_name(name)
        pin = check_new_pin(pin)
        salt, digest = hash_pin(pin) if pin else (None, None)
        pad = store.add_pad(name=name, creator_id=clean_device_id(creator_id), pin_salt=salt, pin_hash=digest)
        await hub.broadcast({"type": "pads.changed"})
        return {
            "pad": pad.public(),
            "token": tokens.issue(pad_scope(pad)),
            "owner_token": tokens.issue(pad_owner_scope(pad)),
        }

    @app.post("/api/pads/{pad_id}/join")
    def join_pad(pad_id: str, request: Request, pin: str = Form("")) -> dict:
        pad = store.get_pad(pad_id)
        if pad is None:
            raise HTTPException(404, "pad not found")
        if pad.locked:
            try_pin(request, f"pad:{pad.id}", pin, pad.pin_salt, pad.pin_hash)
        return {"pad": pad.public(), "token": tokens.issue(pad_scope(pad))}

    @app.patch("/api/pads/{pad_id}")
    async def update_pad(
        pad_id: str,
        request: Request,
        name: str | None = Form(None),
        pin: str | None = Form(None),
        remove_pin: bool = Form(False),
    ) -> dict:
        pad = owned_pad(pad_id, request)
        new_pin = None
        if remove_pin:
            new_pin = (None, None)
        elif pin:
            new_pin = hash_pin(check_new_pin(pin))
        pad = store.update_pad(pad.id, name=clean_pad_name(name) if name is not None else None, pin=new_pin)
        if new_pin is not None:
            # Devices that joined with the old PIN lose live updates for this pad.
            for c in list(hub.clients):
                if c.pad_id == pad.id and not can_open_pad(pad, c.pad_token):
                    c.pad_id = None
                    await hub.send(c, {"type": "pad.locked", "pad": pad.id})
        await hub.broadcast({"type": "pads.changed"})
        return {"pad": pad.public(), "token": tokens.issue(pad_scope(pad))}

    @app.delete("/api/pads/{pad_id}", status_code=204)
    async def delete_pad(pad_id: str, request: Request) -> None:
        pad = owned_pad(pad_id, request)
        store.delete_pad(pad.id)
        await hub.broadcast({"type": "pad.deleted", "pad": pad.id})
        await hub.broadcast({"type": "pads.changed"})

    # ---------- Cards ----------

    @app.get("/api/cards")
    def list_cards(request: Request, pad: str = MAIN_PAD, limit: int = 200) -> dict:
        open_pad(pad, request)
        limit = max(1, min(limit, 500))
        return {"cards": [c.public() for c in store.list_cards(pad, limit)]}

    @app.post("/api/cards", status_code=201)
    async def create_card(
        request: Request,
        sender_id: str = Form(...),
        sender_name: str = Form(""),
        text: str | None = Form(None),
        kind: str | None = Form(None),
        pad: str = Form(MAIN_PAD),
        pin: str = Form(""),
        file: UploadFile | None = File(None),
    ) -> dict:
        open_pad(pad, request)
        sender_id = clean_device_id(sender_id)
        sender_name = clean_name(sender_name)
        pin = check_new_pin(pin)
        salt, digest = hash_pin(pin) if pin else (None, None)
        lock = {"pin_salt": salt, "pin_hash": digest}
        if file is not None:
            card = await _save_file_card(file, sender_id, sender_name, pad, request, lock)
        else:
            card = _save_text_card(text, kind, sender_id, sender_name, pad, lock)
        await hub.broadcast({"type": "card.created", "card": card.public()}, pad_id=pad)
        result = card.public(unlocked=True)
        if card.locked:
            result["token"] = tokens.issue(card_scope(card))
            result["owner_token"] = tokens.issue(card_owner_scope(card))
        return result

    def _save_text_card(text, kind, sender_id, sender_name, pad, lock):
        if text is None or not text.strip():
            raise HTTPException(400, "text is empty")
        if len(text) > MAX_TEXT_CHARS:
            raise HTTPException(413, f"text is longer than {MAX_TEXT_CHARS} characters")
        if not kind:
            kind = "markdown" if looks_like_markdown(text) else "text"
        if kind not in KINDS or kind in FILE_KINDS:
            raise HTTPException(400, "kind must be text or markdown")
        return store.add_card(
            kind=kind, text=text, sender_id=sender_id, sender_name=sender_name, pad_id=pad, **lock
        )

    async def _save_file_card(file: UploadFile, sender_id, sender_name, pad, request: Request, lock):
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
                **lock,
            )
        except BaseException:
            dest.unlink(missing_ok=True)
            raise
        finally:
            await file.close()

    @app.post("/api/cards/{card_id}/unlock")
    def unlock_card(card_id: str, request: Request, pin: str = Form(""), owner: str = Form("")) -> dict:
        card = open_card(card_id, request)
        if not card.locked:
            return {"card": card.public(unlocked=True), "token": None}
        if not tokens.check(owner, card_owner_scope(card)):
            try_pin(request, f"card:{card.id}", pin, card.pin_salt, card.pin_hash)
        return {"card": card.public(unlocked=True), "token": tokens.issue(card_scope(card))}

    @app.get("/api/cards/{card_id}/content")
    def card_content(card_id: str, request: Request, download: bool = False) -> FileResponse:
        card = open_card(card_id, request)
        if not can_open_card(card, card_token(request)):
            raise HTTPException(403, "this card is locked")
        path = store.file_path(card)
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
    async def delete_card(card_id: str, request: Request) -> None:
        card = open_card(card_id, request)
        if not can_open_card(card, card_token(request) or request.headers.get("x-owner-token")):
            raise HTTPException(403, "enter this card's PIN to delete it")
        if not store.delete_card(card_id):
            raise HTTPException(404, "card not found")
        await hub.broadcast({"type": "card.deleted", "id": card_id}, pad_id=card.pad_id)

    # ---------- Live updates ----------

    @app.websocket("/ws")
    async def ws_endpoint(ws: WebSocket, device_id: str = "", name: str = "") -> None:
        if not _ID_RE.match(device_id) or not joined(ws.cookies.get(JOIN_COOKIE)):
            await ws.close(code=1008)
            return
        await ws.accept()
        client = Client(
            ws=ws, device_id=device_id, name=clean_name(name), address=ws.client.host if ws.client else ""
        )
        hub.add(client)
        await hub.broadcast_presence()
        try:
            while True:
                msg = await ws.receive_json()
                hub.seen(client)
                if not isinstance(msg, dict):
                    continue
                kind = msg.get("type")
                if kind == "subscribe":
                    pad = store.get_pad(str(msg.get("pad") or ""))
                    token = msg.get("token")
                    if pad is not None and can_open_pad(pad, token if isinstance(token, str) else None):
                        client.pad_id, client.pad_token = pad.id, token
                        await hub.send(client, {"type": "subscribed", "pad": pad.id})
                    else:
                        client.pad_id = None
                        await hub.send(client, {"type": "pad.locked", "pad": msg.get("pad")})
                elif kind == "rename":
                    client.name = clean_name(msg.get("name"))
                    await hub.broadcast_presence()
                elif kind == "ping":
                    await hub.send(client, {"type": "pong"})
        except (WebSocketDisconnect, ValueError, RuntimeError):
            pass
        finally:
            hub.remove(client)
            await hub.broadcast_presence()

    return app
