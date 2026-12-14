import os
import sqlite3

import pytest
from fastapi.testclient import TestClient

from lanpad import crypto
from lanpad.app import create_app
from lanpad.security import Tokens, hash_pin
from lanpad.store import Store

DEV = {"sender_id": "dev1", "sender_name": "Laptop"}
SECRET = "launch codes 7781"


@pytest.fixture
def data(tmp_path):
    return tmp_path / "data"


@pytest.fixture
def client(data):
    with TestClient(create_app(data)) as c:
        yield c


def disk_bytes(data) -> bytes:
    """Everything LAN Pad wrote to disk: database (with journal) and files."""
    out = b""
    for p in sorted(data.rglob("*")):
        if p.is_file():
            out += p.read_bytes()
    return out


def new_pad(client, pin="1234"):
    r = client.post("/api/pads", data={"name": "Vault", "pin": pin, "creator_id": "dev1"})
    assert r.status_code == 201, r.text
    return r.json()


# ---------- Crypto building blocks ----------

def test_text_roundtrip_and_tamper():
    key = crypto.new_key()
    sealed = crypto.seal_text(key, "hello", b"a")
    assert "hello" not in sealed
    assert crypto.open_text(key, sealed, b"a") == "hello"
    with pytest.raises(crypto.DecryptError):
        crypto.open_text(key, sealed, b"b")  # bound to its card and field
    with pytest.raises(crypto.DecryptError):
        crypto.open_text(crypto.new_key(), sealed, b"a")


@pytest.mark.parametrize("size", [1, crypto.FILE_CHUNK - 1, crypto.FILE_CHUNK, 2 * crypto.FILE_CHUNK + 5])
def test_file_roundtrip(tmp_path, size):
    key, data = crypto.new_key(), os.urandom(size)
    path = tmp_path / "f.lpe"
    with path.open("wb") as out:
        s = crypto.FileSealer(out, key, b"aad")
        for i in range(0, size, 300_000):
            s.write(data[i:i + 300_000])
        s.close()
    assert b"".join(crypto.open_file(path, key, b"aad")) == data


def test_cut_off_file_is_detected(tmp_path):
    key = crypto.new_key()
    path = tmp_path / "f.lpe"
    with path.open("wb") as out:
        s = crypto.FileSealer(out, key, b"")
        s.write(os.urandom(crypto.FILE_CHUNK * 2 + 10))
        s.close()
    whole = path.read_bytes()
    path.write_bytes(whole[: 11 + crypto.FILE_CHUNK + crypto.TAG_BYTES])  # keep only the first chunk
    with pytest.raises(crypto.DecryptError):
        b"".join(crypto.open_file(path, key, b""))


def test_key_tokens_are_bound_to_scope(tmp_path):
    tokens = Tokens(tmp_path)
    key = crypto.new_key()
    t = tokens.issue("pad:a:h", key)
    assert tokens.key(t, "pad:a:h") == key and tokens.check(t, "pad:a:h")
    assert tokens.key(t, "pad:b:h") is None and not tokens.check(t, "pad:b:h")
    assert tokens.key(t[:-2] + "AA", "pad:a:h") is None
    assert Tokens(tmp_path).key(t, "pad:a:h") == key  # survives a restart
    (tmp_path / "other").mkdir()
    assert Tokens(tmp_path / "other").key(t, "pad:a:h") is None  # another host can't read it


# ---------- PIN pads ----------

def test_pin_pad_is_encrypted_on_disk(client, data):
    created = new_pad(client)
    pad, h = created["pad"], {"X-Pad-Token": created["token"]}
    client.post("/api/cards", data={"text": SECRET, "pad": pad["id"], **DEV}, headers=h)
    client.post(
        "/api/cards", data={"pad": pad["id"], **DEV}, headers=h,
        files={"file": ("passport-scan.png", b"PNGDATA " + SECRET.encode(), "image/png")},
    )
    raw = disk_bytes(data)
    for leak in (SECRET.encode(), b"passport-scan", b"image/png", b"PNGDATA", b"1234"):
        assert leak not in raw
    cards = client.get(f"/api/cards?pad={pad['id']}", headers=h).json()["cards"]
    assert [c["text"] for c in cards] == [None, SECRET]
    img = cards[0]
    assert img["file_name"] == "passport-scan.png" and img["mime"] == "image/png"
    r = client.get(f"/api/cards/{img['id']}/content?pt={created['token']}")
    assert r.content == b"PNGDATA " + SECRET.encode()
    assert r.headers["content-type"] == "image/png"
    assert r.headers["content-disposition"] == 'inline; filename="passport-scan.png"'
    assert [p.suffix for p in (data / "files").iterdir()] == [".lpe"]


def test_big_file_in_pin_pad(client):
    created = new_pad(client)
    blob = os.urandom(3 * crypto.FILE_CHUNK + 123)
    card = client.post(
        "/api/cards", data={"pad": created["pad"]["id"], **DEV}, headers={"X-Pad-Token": created["token"]},
        files={"file": ("big.bin", blob, "application/octet-stream")},
    ).json()
    assert card["size"] == len(blob)
    r = client.get(f"/api/cards/{card['id']}/content?download=1&pt={created['token']}")
    assert r.content == blob and r.headers["content-length"] == str(len(blob))
    assert r.headers["content-disposition"].startswith("attachment")


def test_public_pads_stay_plain(client, data):
    client.post("/api/cards", data={"text": SECRET, **DEV})
    assert SECRET.encode() in disk_bytes(data)


def test_add_and_remove_pad_pin_encrypts_and_decrypts(client, data):
    created = new_pad(client, pin="")
    pad = created["pad"]
    owner = {"X-Owner-Token": created["owner_token"]}
    client.post("/api/cards", data={"text": SECRET, "pad": pad["id"], **DEV})
    client.post("/api/cards", data={"pad": pad["id"], **DEV}, files={"file": ("n.txt", b"filebody", "text/plain")})
    assert SECRET.encode() in disk_bytes(data)

    r = client.patch(f"/api/pads/{pad['id']}", data={"pin": "4321"}, headers=owner)
    assert r.status_code == 200
    token = r.json()["token"]
    assert SECRET.encode() not in disk_bytes(data) and b"filebody" not in disk_bytes(data)
    cards = client.get(f"/api/cards?pad={pad['id']}", headers={"X-Pad-Token": token}).json()["cards"]
    assert {c["text"] or c["file_name"] for c in cards} == {SECRET, "n.txt"}

    r = client.patch(f"/api/pads/{pad['id']}", data={"remove_pin": "true"}, headers={**owner, "X-Pad-Token": token})
    assert r.status_code == 200 and not r.json()["pad"]["locked"]
    raw = disk_bytes(data)
    assert SECRET.encode() in raw and b"filebody" in raw
    assert sorted(p.suffix for p in (data / "files").iterdir()) == [".txt"]
    file_card = next(c for c in client.get(f"/api/cards?pad={pad['id']}").json()["cards"] if c["file_name"])
    assert client.get(f"/api/cards/{file_card['id']}/content").content == b"filebody"


def test_keys_survive_restart(data):
    with TestClient(create_app(data)) as c:
        created = new_pad(c)
        c.post("/api/cards", data={"text": SECRET, "pad": created["pad"]["id"], **DEV},
               headers={"X-Pad-Token": created["token"]})
    with TestClient(create_app(data)) as c:
        cards = c.get(f"/api/cards?pad={created['pad']['id']}", headers={"X-Pad-Token": created["token"]}).json()
        assert cards["cards"][0]["text"] == SECRET


def test_database_alone_needs_the_host_secret(client, data):
    """The PIN-made key is mixed with secret.key, so a copied database plus the PIN isn't enough."""
    created = new_pad(client)
    row = sqlite3.connect(data / "lanpad.db").execute(
        "SELECT key_salt, wrapped_key FROM pads WHERE id = ?", (created["pad"]["id"],)
    ).fetchone()
    aad = f"lanpad:pad-key:{created['pad']['id']}".encode()
    with pytest.raises(crypto.DecryptError):
        crypto.unwrap_key(crypto.pin_key("1234", row[0], b"\0" * 32), row[1], aad)
    pepper = Tokens(data).pepper
    assert len(crypto.unwrap_key(crypto.pin_key("1234", row[0], pepper), row[1], aad)) == 32


# ---------- PIN cards ----------

def test_pin_card_is_encrypted_with_its_own_key(client, data):
    mine = client.post("/api/cards", data={"text": SECRET, "pin": "2468", **DEV}).json()
    assert mine["text"] == SECRET
    assert SECRET.encode() not in disk_bytes(data)
    listed = client.get("/api/cards").json()["cards"][0]
    assert listed["locked"] and listed["text"] is None
    assert client.post(f"/api/cards/{mine['id']}/unlock", data={"pin": "1111"}).status_code == 403
    r = client.post(f"/api/cards/{mine['id']}/unlock", data={"pin": "2468"}).json()
    assert r["card"]["text"] == SECRET and r["token"]
    # The sender reopens it with the owner token, without the PIN.
    r = client.post(f"/api/cards/{mine['id']}/unlock", data={"owner": mine["owner_token"]}).json()
    assert r["card"]["text"] == SECRET


def test_pin_file_card_in_pin_pad(client, data):
    created = new_pad(client)
    h = {"X-Pad-Token": created["token"]}
    card = client.post(
        "/api/cards", data={"pad": created["pad"]["id"], "pin": "9876", **DEV}, headers=h,
        files={"file": ("tax.pdf", b"%PDF " + SECRET.encode(), "application/pdf")},
    ).json()
    assert SECRET.encode() not in disk_bytes(data)
    url = f"/api/cards/{card['id']}/content?pt={created['token']}"
    assert client.get(url).status_code == 403  # the pad's key is not enough
    token = client.post(f"/api/cards/{card['id']}/unlock", data={"pin": "9876"}, headers=h).json()["token"]
    assert client.get(f"{url}&ct={token}").content == b"%PDF " + SECRET.encode()
    assert client.get(f"{url}&ct={card['owner_token']}").content == b"%PDF " + SECRET.encode()


# ---------- Pads and cards locked before encryption existed ----------

def legacy_setup(data):
    """A database as the previous release left it: PIN hashes, plain content, plain tokens."""
    store, tokens = Store(data), Tokens(data)
    salt, digest = hash_pin("1234")
    pad = store.add_pad(name="Old", creator_id="dev1", pin_salt=salt, pin_hash=digest)
    store.add_card(kind="text", text=SECRET, pad_id=pad.id, **DEV)
    (store.files_dir / "old1.txt").write_bytes(b"old file body")
    store.add_card(card_id="old1", kind="file", pad_id=pad.id, file_name="old.txt", mime="text/plain",
                   size=13, path="old1.txt", **DEV)
    csalt, cdigest = hash_pin("5555")
    card = store.add_card(kind="text", text="card secret", pin_salt=csalt, pin_hash=cdigest, **DEV)
    store.close()
    return {
        "pad": pad,
        "pad_token": tokens.issue(f"pad:{pad.id}:{digest}"),
        "pad_owner": tokens.issue(f"padowner:{pad.id}"),
        "card": card,
        "card_owner": tokens.issue(f"cardowner:{card.id}"),
    }


def test_legacy_pin_pad_is_encrypted_on_first_pin_entry(data):
    old = legacy_setup(data)
    pad_id = old["pad"].id
    with TestClient(create_app(data)) as c:
        # Before anyone enters the PIN, old tokens work and nothing is encrypted yet.
        assert c.get(f"/api/cards?pad={pad_id}", headers={"X-Pad-Token": old["pad_token"]}).status_code == 200
        assert SECRET.encode() in disk_bytes(data)

        token = c.post(f"/api/pads/{pad_id}/join", data={"pin": "1234"}).json()["token"]
        assert SECRET.encode() not in disk_bytes(data) and b"old file body" not in disk_bytes(data)
        cards = c.get(f"/api/cards?pad={pad_id}", headers={"X-Pad-Token": token}).json()["cards"]
        assert {c_["text"] or c_["file_name"] for c_ in cards} == {SECRET, "old.txt"}
        assert c.get(f"/api/cards/old1/content?pt={token}").content == b"old file body"
        # Old tokens carry no key, so those devices enter the PIN once more.
        assert c.get(f"/api/cards?pad={pad_id}", headers={"X-Pad-Token": old["pad_token"]}).status_code == 403
        assert c.get(f"/api/cards?pad={pad_id}", headers={"X-Pad-Token": old["pad_owner"]}).status_code == 403
        # The creator can still manage the pad with the old owner token.
        r = c.patch(f"/api/pads/{pad_id}", data={"name": "Renamed"}, headers={"X-Owner-Token": old["pad_owner"]})
        assert r.status_code == 200
        # The same PIN still works for everyone else.
        assert c.post(f"/api/pads/{pad_id}/join", data={"pin": "1234"}).status_code == 200


def test_legacy_pin_card_is_encrypted_on_first_unlock(data):
    old = legacy_setup(data)
    card_id = old["card"].id
    with TestClient(create_app(data)) as c:
        r = c.post(f"/api/cards/{card_id}/unlock", data={"pin": "5555", "owner": old["card_owner"]}).json()
        assert r["card"]["text"] == "card secret" and r["owner_token"]
        assert b"card secret" not in disk_bytes(data)
        # The old owner token no longer opens it; the upgraded one does.
        assert c.post(f"/api/cards/{card_id}/unlock", data={"owner": old["card_owner"]}).status_code == 403
        r2 = c.post(f"/api/cards/{card_id}/unlock", data={"owner": r["owner_token"]}).json()
        assert r2["card"]["text"] == "card secret"
