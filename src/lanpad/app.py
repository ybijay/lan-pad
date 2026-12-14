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
from urllib.parse import quote

import segno
from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile, WebSocket, WebSocketDisconnect
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles

from lanpad import __version__
from lanpad.detect import looks_like_markdown
from lanpad.hub import Client, Hub
from lanpad import crypto
from lanpad.security import PIN_RULE, FailureLimiter, Tokens, valid_pin, verify_pin
from lanpad.store import FILE_KINDS, KINDS, MAIN_PAD, SEALED_BY_CARD, SEALED_BY_PAD, Card, Pad, Store, new_id
from lanpad.vault import ENCRYPTED_EXT, Vault, safe_ext
from lanpad.vault import file_aad as vault_file_aad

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


def clean_pad_name(name: str | None) -> str:
    name = " ".join((name or "").split())[:MAX_PAD_NAME_CHARS]
    if not name:
        raise HTTPException(400, "pad name is empty")
    return name


def content_disposition(kind: str, filename: str) -> str:
    """Same format as Starlette's FileResponse."""
    quoted = quote(filename)
    if quoted != filename:
        return f"{kind}; filename*=utf-8''{quoted}"
    return f'{kind}; filename="{filename}"'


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
    ca_cert: Path | None = None,
) -> FastAPI:
    if join_pin is not None and not valid_pin(join_pin):
        raise ValueError(PIN_RULE)
    store = Store(data_dir)
    tokens = Tokens(data_dir)
    vault = Vault(store, tokens)
    limiter = FailureLimiter()
    hub = Hub()

    def join_scope() -> str:
        return f"join:{join_pin}"

    def joined(cookie: str | None) -> bool:
        return join_pin is None or tokens.check(cookie, join_scope())

    def can_open_pad(pad: Pad, token: str | None) -> bool:
        return vault.pad_access(pad, token)[0]

    def pad_token(request: Request) -> str | None:
        return request.headers.get("x-pad-token") or request.query_params.get("pt")

    def card_token(request: Request) -> str | None:
        return request.headers.get("x-card-token") or request.query_params.get("ct")

    def open_pad(pad_id: str, request: Request) -> tuple[Pad, bytes | None]:
        """The pad and its content key (None for public pads), or 403/404."""
        pad = store.get_pad(pad_id)
        if pad is None:
            raise HTTPException(404, "pad not found")
        ok, key = vault.pad_access(pad, pad_token(request))
        if not ok:
            raise HTTPException(403, "this pad is locked")
        return pad, key

    def open_card(card_id: str, request: Request) -> tuple[Card, bytes | None]:
        """The card (as stored) and its pad's content key."""
        card = store.get_card(card_id)
        if card is None:
            raise HTTPException(404, "card not found")
        _, key = open_pad(card.pad_id, request)
        return card, key

    def owned_pad(pad_id: str, request: Request) -> Pad:
        pad = store.get_pad(pad_id)
        if pad is None or pad.id == MAIN_PAD:
            raise HTTPException(404, "pad not found")
        if not tokens.check(request.headers.get("x-owner-token"), vault.pad_owner_scope(pad)):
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

    @app.get("/lanpad-ca.crt", include_in_schema=False)
    def ca_certificate() -> Response:
        # Public by design: devices download it to trust this host's HTTPS.
        if ca_cert is None or not Path(ca_cert).is_file():
            raise HTTPException(404, "this host doesn't use LAN Pad's own certificate")
        return Response(
            Path(ca_cert).read_bytes(),
            media_type="application/x-x509-ca-cert",
            headers={"Content-Disposition": 'attachment; filename="lanpad-ca.crt"'},
        )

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
            "ca_url": "/lanpad-ca.crt" if ca_cert else None,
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
        creator_id = clean_device_id(creator_id)
        pad, key = await run_in_threadpool(vault.new_pad, name=name, creator_id=creator_id, pin=pin)
        await hub.broadcast({"type": "pads.changed"})
        return {
            "pad": pad.public(),
            "token": vault.pad_token(pad, key),
            # Only lets this device rename, re-PIN or delete the pad; reading it needs `token`.
            "owner_token": tokens.issue(vault.pad_owner_scope(pad)),
        }

    async def drop_stale_subscribers(pad: Pad) -> None:
        """Devices whose token no longer opens `pad` lose its live updates."""
        for c in list(hub.clients):
            if c.pad_id == pad.id and not can_open_pad(pad, c.pad_token):
                c.pad_id = None
                await hub.send(c, {"type": "pad.locked", "pad": pad.id})

    @app.post("/api/pads/{pad_id}/join")
    async def join_pad(pad_id: str, request: Request, pin: str = Form("")) -> dict:
        pad = store.get_pad(pad_id)
        if pad is None:
            raise HTTPException(404, "pad not found")
        if not pad.locked:
            return {"pad": pad.public(), "token": vault.pad_token(pad, None)}
        await run_in_threadpool(try_pin, request, f"pad:{pad.id}", pin, pad.pin_salt, pad.pin_hash)
        was_encrypted = pad.encrypted
        pad, key = await run_in_threadpool(vault.open_pad_with_pin, pad, pin)
        if not was_encrypted:
            # The first PIN entry since encryption was added encrypts the pad. Other
            # devices then need a token with its key, so they enter the PIN once more.
            await drop_stale_subscribers(pad)
        return {"pad": pad.public(), "token": vault.pad_token(pad, key)}

    @app.patch("/api/pads/{pad_id}")
    async def update_pad(
        pad_id: str,
        request: Request,
        name: str | None = Form(None),
        pin: str | None = Form(None),
        remove_pin: bool = Form(False),
    ) -> dict:
        pad = owned_pad(pad_id, request)
        new_pin = check_new_pin(pin) if pin and not remove_pin else None
        _, key = vault.pad_access(pad, pad_token(request))
        if (remove_pin or new_pin) and pad.encrypted and key is None:
            # The pad's key is needed to re-lock or decrypt it; only a device that
            # entered the PIN (or created the pad) holds it.
            raise HTTPException(403, "open this pad with its PIN first")
        if name is not None:
            pad = store.update_pad(pad.id, name=clean_pad_name(name))
        if remove_pin and pad.locked:
            pad = await run_in_threadpool(vault.unlock_pad, pad, key)
        elif new_pin and pad.encrypted:
            pad = await run_in_threadpool(vault.change_pad_pin, pad, key, new_pin)
        elif new_pin:
            pad, key = await run_in_threadpool(vault.lock_pad, pad, new_pin)
        if remove_pin or new_pin:
            await drop_stale_subscribers(pad)
        if not pad.locked:
            key = None
        await hub.broadcast({"type": "pads.changed"})
        return {"pad": pad.public(), "token": vault.pad_token(pad, key)}

    @app.delete("/api/pads/{pad_id}", status_code=204)
    async def delete_pad(pad_id: str, request: Request) -> None:
        pad = owned_pad(pad_id, request)
        store.delete_pad(pad.id)
        await hub.broadcast({"type": "pad.deleted", "pad": pad.id})
        await hub.broadcast({"type": "pads.changed"})

    # ---------- Cards ----------

    @app.get("/api/cards")
    def list_cards(request: Request, pad: str = MAIN_PAD, limit: int = 200) -> dict:
        _, key = open_pad(pad, request)
        limit = max(1, min(limit, 500))
        return {"cards": [vault.view(c, key).public() for c in store.list_cards(pad, limit)]}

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
        _, pad_key = open_pad(pad, request)
        sender_id = clean_device_id(sender_id)
        sender_name = clean_name(sender_name)
        pin = check_new_pin(pin)
        card_id = new_id()
        # A card with its own PIN is encrypted with its own key; any other card in
        # a PIN pad with the pad's key; cards in public pads are stored as they are.
        if pin:
            lock, key = await run_in_threadpool(vault.new_card_lock, card_id, pin)
            lock["sealed"] = SEALED_BY_CARD
        else:
            key = pad_key
            lock = {"sealed": SEALED_BY_PAD if pad_key else None}
        if file is not None:
            card = await _save_file_card(file, card_id, sender_id, sender_name, pad, request, lock, key)
        else:
            card = _save_text_card(text, kind, card_id, sender_id, sender_name, pad, lock, key)
        card = vault.view(card, pad_key, key)
        await hub.broadcast({"type": "card.created", "card": card.public()}, pad_id=pad)
        result = card.public(unlocked=True)
        if card.locked:
            result["token"] = tokens.issue(vault.card_scope(card), key)
            result["owner_token"] = tokens.issue(vault.card_owner_scope(card), key)
        return result

    def _save_text_card(text, kind, card_id, sender_id, sender_name, pad, lock, key):
        if text is None or not text.strip():
            raise HTTPException(400, "text is empty")
        if len(text) > MAX_TEXT_CHARS:
            raise HTTPException(413, f"text is longer than {MAX_TEXT_CHARS} characters")
        if not kind:
            kind = "markdown" if looks_like_markdown(text) else "text"
        if kind not in KINDS or kind in FILE_KINDS:
            raise HTTPException(400, "kind must be text or markdown")
        return store.add_card(
            card_id=card_id, kind=kind, sender_id=sender_id, sender_name=sender_name, pad_id=pad,
            **vault.seal_fields(card_id, key, text=text), **lock,
        )

    async def _save_file_card(file: UploadFile, card_id, sender_id, sender_name, pad, request: Request, lock, key):
        declared = int(request.headers.get("content-length") or 0)
        if declared > max_file_bytes + CHUNK:
            raise HTTPException(413, f"files are limited to {max_file_bytes // (1024 * 1024)} MB")
        name = clean_file_name(file.filename)
        mime = (file.content_type or "").split(";")[0].strip().lower()
        if not mime or mime == "application/octet-stream":
            mime = mimetypes.guess_type(name)[0] or "application/octet-stream"
        rel = f"{card_id}{ENCRYPTED_EXT if key else safe_ext(name)}"
        dest = store.files_dir / rel
        size = 0
        try:
            with dest.open("wb") as out:
                sealer = crypto.FileSealer(out, key, vault_file_aad(card_id)) if key else None
                while chunk := await file.read(CHUNK):
                    size += len(chunk)
                    if size > max_file_bytes:
                        raise HTTPException(413, f"files are limited to {max_file_bytes // (1024 * 1024)} MB")
                    (sealer or out).write(chunk)
                if sealer:
                    sealer.close()
            if size == 0:
                raise HTTPException(400, "file is empty")
            return store.add_card(
                card_id=card_id,
                kind="image" if mime in IMAGE_TYPES else "file",
                sender_id=sender_id,
                sender_name=sender_name,
                pad_id=pad,
                size=size,
                path=rel,
                **vault.seal_fields(card_id, key, file_name=name, mime=mime),
                **lock,
            )
        except BaseException:
            dest.unlink(missing_ok=True)
            raise
        finally:
            await file.close()

    @app.post("/api/cards/{card_id}/unlock")
    def unlock_card(card_id: str, request: Request, pin: str = Form(""), owner: str = Form("")) -> dict:
        card, pad_key = open_card(card_id, request)
        if not card.locked:
            return {"card": vault.view(card, pad_key).public(unlocked=True), "token": None}
        result: dict = {}
        owner_ok = vault.can_open_card(card, owner) and tokens.check(owner, vault.card_owner_scope(card))
        # With a PIN, a card from before encryption is encrypted now, even for its creator.
        if owner_ok and (card.encrypted_alone or not pin):
            key = vault.card_key(card, owner)
        else:
            try_pin(request, f"card:{card.id}", pin, card.pin_salt, card.pin_hash)
            had_owner = tokens.check(owner, vault.card_owner_scope(card))
            card, key = vault.open_card_with_pin(card, pin, pad_key)
            if had_owner:
                # The creator's token from before encryption: give it the key too.
                result["owner_token"] = tokens.issue(vault.card_owner_scope(card), key)
        result["card"] = vault.view(card, pad_key, key).public(unlocked=True)
        result["token"] = tokens.issue(vault.card_scope(card), key)
        return result

    @app.get("/api/cards/{card_id}/content")
    def card_content(card_id: str, request: Request, download: bool = False) -> Response:
        card, pad_key = open_card(card_id, request)
        ct = card_token(request)
        if not vault.can_open_card(card, ct):
            raise HTTPException(403, "this card is locked")
        path = store.file_path(card)
        if path is None or not path.is_file():
            raise HTTPException(404, "file not found")
        card_key = vault.card_key(card, ct)
        view = vault.view(card, pad_key, card_key)
        inline = card.kind == "image" and not download
        if not card.sealed:
            return FileResponse(
                path,
                media_type=card.mime or "application/octet-stream",
                filename=card.file_name,
                content_disposition_type="inline" if inline else "attachment",
                headers=FILE_HEADERS,
            )
        headers = {
            **FILE_HEADERS,
            "Content-Disposition": content_disposition("inline" if inline else "attachment", view.file_name or "file"),
            "Cache-Control": "no-store",
        }
        if view.size is not None:
            headers["Content-Length"] = str(view.size)
        return StreamingResponse(
            vault.content(card, pad_key, card_key),
            media_type=view.mime or "application/octet-stream",
            headers=headers,
        )

    @app.delete("/api/cards/{card_id}", status_code=204)
    async def delete_card(card_id: str, request: Request) -> None:
        card, _ = open_card(card_id, request)
        if not vault.can_open_card(card, card_token(request) or request.headers.get("x-owner-token")):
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
