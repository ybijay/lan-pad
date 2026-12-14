import pytest
from fastapi.testclient import TestClient

from lanpad.app import create_app
from lanpad.security import FailureLimiter, hash_pin, verify_pin

DEV = {"sender_id": "dev1", "sender_name": "Laptop"}


@pytest.fixture
def data(tmp_path):
    return tmp_path / "data"


@pytest.fixture
def client(data):
    with TestClient(create_app(data)) as c:
        yield c


def new_pad(client, name="Family", pin="1234"):
    r = client.post("/api/pads", data={"name": name, "pin": pin, "creator_id": "dev1"})
    assert r.status_code == 201, r.text
    return r.json()


# ---------- PIN basics ----------

def test_pin_hash_roundtrip():
    salt, digest = hash_pin("4321")
    assert "4321" not in digest
    assert verify_pin("4321", salt, digest)
    assert not verify_pin("4320", salt, digest)
    assert not verify_pin("abcd", salt, digest)


def test_failure_limiter():
    lim = FailureLimiter(max_failures=3, window=60)
    for _ in range(2):
        lim.fail("k")
    assert not lim.blocked("k")
    lim.fail("k")
    assert lim.blocked("k")
    lim.clear("k")
    assert not lim.blocked("k")


# ---------- Master PIN ----------

def test_master_pin_gates_the_api(data):
    with TestClient(create_app(data, join_pin="2468")) as c:
        assert c.get("/").status_code == 200  # the page itself loads, to show the PIN screen
        info = c.get("/api/info").json()
        assert info["join_required"] and not info["joined"]
        assert c.get("/api/cards").status_code == 401
        assert c.post("/api/cards", data={"text": "x", **DEV}).status_code == 401

        assert c.post("/api/join", data={"pin": "0000"}).status_code == 403
        assert c.post("/api/join", data={"pin": "2468"}).status_code == 200
        assert c.get("/api/info").json()["joined"]
        assert c.get("/api/cards").status_code == 200


def test_master_pin_websocket_needs_join(data):
    from starlette.websockets import WebSocketDisconnect

    with TestClient(create_app(data, join_pin="2468")) as c:
        with pytest.raises(WebSocketDisconnect):
            with c.websocket_connect("/ws?device_id=a&name=A") as ws:
                ws.receive_json()
        c.post("/api/join", data={"pin": "2468"})
        with c.websocket_connect("/ws?device_id=a&name=A") as ws:
            assert ws.receive_json()["type"] == "presence"


def test_master_pin_change_invalidates_old_devices(data):
    with TestClient(create_app(data, join_pin="2468")) as c:
        c.post("/api/join", data={"pin": "2468"})
        cookie = c.cookies.get("lanpad_join")
    with TestClient(create_app(data, join_pin="1357")) as c:
        c.cookies.set("lanpad_join", cookie)
        assert c.get("/api/cards").status_code == 401


def test_wrong_join_pins_are_limited(data):
    with TestClient(create_app(data, join_pin="2468")) as c:
        for _ in range(5):
            assert c.post("/api/join", data={"pin": "1111"}).status_code == 403
        assert c.post("/api/join", data={"pin": "2468"}).status_code == 429


def test_invalid_master_pin_rejected(data):
    with pytest.raises(ValueError):
        create_app(data, join_pin="12")


# ---------- Private pads ----------

def test_pad_list_hides_nothing_but_content(client):
    new_pad(client, "Family", "1234")
    new_pad(client, "Open pad", "")
    pads = client.get("/api/pads").json()["pads"]
    assert [(p["name"], p["locked"]) for p in pads] == [("Main", False), ("Family", True), ("Open pad", False)]
    assert all("pin_hash" not in p and "pin_salt" not in p for p in pads)


def test_locked_pad_needs_pin(client):
    pad = new_pad(client)["pad"]
    assert client.get(f"/api/cards?pad={pad['id']}").status_code == 403
    assert client.post("/api/cards", data={"text": "x", "pad": pad["id"], **DEV}).status_code == 403

    assert client.post(f"/api/pads/{pad['id']}/join", data={"pin": "9999"}).status_code == 403
    token = client.post(f"/api/pads/{pad['id']}/join", data={"pin": "1234"}).json()["token"]
    h = {"X-Pad-Token": token}
    assert client.post("/api/cards", data={"text": "secret plan", "pad": pad["id"], **DEV}, headers=h).status_code == 201
    cards = client.get(f"/api/cards?pad={pad['id']}", headers=h).json()["cards"]
    assert [c["text"] for c in cards] == ["secret plan"]
    # Main pad does not show private pad cards.
    assert client.get("/api/cards").json()["cards"] == []


def test_private_pad_files_need_pad_token(client):
    created = new_pad(client)
    pad, token = created["pad"], created["token"]
    card = client.post(
        "/api/cards", data={"pad": pad["id"], **DEV}, files={"file": ("a.txt", b"hi", "text/plain")},
        headers={"X-Pad-Token": token},
    ).json()
    assert client.get(f"/api/cards/{card['id']}/content").status_code == 403
    assert client.get(f"/api/cards/{card['id']}/content?pt={token}").content == b"hi"


def test_pad_creator_can_change_pin_and_old_tokens_stop_working(client):
    created = new_pad(client)
    pad, old = created["pad"], created["token"]
    owner = {"X-Owner-Token": created["owner_token"], "X-Pad-Token": old}
    client.post("/api/cards", data={"text": "kept", "pad": pad["id"], **DEV}, headers={"X-Pad-Token": old})
    assert client.patch(f"/api/pads/{pad['id']}", data={"pin": "5678"}, headers={"X-Pad-Token": old}).status_code == 403  # not the owner
    # The owner also needs the pad's key, which comes with a pad token.
    no_key = {"X-Owner-Token": created["owner_token"]}
    assert client.patch(f"/api/pads/{pad['id']}", data={"pin": "5678", "name": "X"}, headers=no_key).status_code == 403
    r = client.patch(f"/api/pads/{pad['id']}", data={"pin": "5678", "name": "Fam"}, headers=owner)
    assert r.status_code == 200
    assert r.json()["pad"]["name"] == "Fam"
    assert client.get(f"/api/cards?pad={pad['id']}", headers={"X-Pad-Token": old}).status_code == 403
    assert client.post(f"/api/pads/{pad['id']}/join", data={"pin": "1234"}).status_code == 403
    joined = client.post(f"/api/pads/{pad['id']}/join", data={"pin": "5678"}).json()["token"]
    # Same content key, new PIN: the cards are still readable, with either new token.
    for t in (joined, r.json()["token"]):
        cards = client.get(f"/api/cards?pad={pad['id']}", headers={"X-Pad-Token": t}).json()["cards"]
        assert [c["text"] for c in cards] == ["kept"]
    # The owner token alone manages the pad but can't read it.
    assert client.get(f"/api/cards?pad={pad['id']}", headers={"X-Pad-Token": created["owner_token"]}).status_code == 403


def test_pad_creator_can_delete_pad_with_its_files(client, data):
    created = new_pad(client)
    pad, token = created["pad"], created["token"]
    client.post(
        "/api/cards", data={"pad": pad["id"], **DEV}, files={"file": ("a.txt", b"hi", "text/plain")},
        headers={"X-Pad-Token": token},
    )
    assert len(list((data / "files").iterdir())) == 1
    assert client.delete(f"/api/pads/{pad['id']}", headers={"X-Pad-Token": token}).status_code == 403
    assert client.delete(f"/api/pads/{pad['id']}", headers={"X-Owner-Token": created["owner_token"]}).status_code == 204
    assert list((data / "files").iterdir()) == []
    assert [p["id"] for p in client.get("/api/pads").json()["pads"]] == ["main"]


def test_main_pad_cannot_be_deleted(client):
    assert client.delete("/api/pads/main").status_code == 404


def test_bad_pad_input(client):
    assert client.post("/api/pads", data={"name": " ", "creator_id": "d"}).status_code == 400
    assert client.post("/api/pads", data={"name": "x", "pin": "12ab", "creator_id": "d"}).status_code == 400


def test_websocket_pad_subscription(client):
    created = new_pad(client)
    pad, token = created["pad"], created["token"]
    with client.websocket_connect("/ws?device_id=phone&name=Phone") as ws:
        ws.receive_json()  # presence
        ws.send_json({"type": "subscribe", "pad": pad["id"], "token": "wrong"})
        assert ws.receive_json() == {"type": "pad.locked", "pad": pad["id"]}
        ws.send_json({"type": "subscribe", "pad": pad["id"], "token": token})
        assert ws.receive_json() == {"type": "subscribed", "pad": pad["id"]}
        # Main pad cards no longer arrive; this pad's do.
        client.post("/api/cards", data={"text": "main", **DEV})
        card = client.post(
            "/api/cards", data={"text": "private", "pad": pad["id"], **DEV}, headers={"X-Pad-Token": token}
        ).json()
        msg = ws.receive_json()
        assert msg["type"] == "card.created" and msg["card"]["id"] == card["id"]

        # Changing the PIN drops this device from the pad.
        client.patch(
            f"/api/pads/{pad['id']}", data={"pin": "0000"},
            headers={"X-Owner-Token": created["owner_token"], "X-Pad-Token": token},
        )
        assert ws.receive_json() == {"type": "pad.locked", "pad": pad["id"]}
        assert ws.receive_json() == {"type": "pads.changed"}


# ---------- Locked cards ----------

def test_locked_text_card(client):
    r = client.post("/api/cards", data={"text": "the code is 42", "pin": "1111", **DEV})
    assert r.status_code == 201
    mine = r.json()
    assert mine["locked"] and mine["text"] == "the code is 42"  # the sender sees it
    assert mine["token"] and mine["owner_token"]

    listed = client.get("/api/cards").json()["cards"][0]
    assert listed["locked"] and listed["text"] is None

    assert client.post(f"/api/cards/{mine['id']}/unlock", data={"pin": "2222"}).status_code == 403
    r = client.post(f"/api/cards/{mine['id']}/unlock", data={"pin": "1111"})
    assert r.status_code == 200
    assert r.json()["card"]["text"] == "the code is 42"

    # The creator can reopen it later with the owner token, without the PIN.
    r = client.post(f"/api/cards/{mine['id']}/unlock", data={"owner": mine["owner_token"]})
    assert r.json()["card"]["text"] == "the code is 42"


def test_locked_card_broadcast_is_redacted(client):
    with client.websocket_connect("/ws?device_id=phone&name=Phone") as ws:
        ws.receive_json()
        client.post("/api/cards", data={"text": "hidden", "pin": "1111", **DEV})
        msg = ws.receive_json()
        assert msg["card"]["locked"] and msg["card"]["text"] is None


def test_locked_file_card(client):
    card = client.post(
        "/api/cards", data={"pin": "1111", **DEV}, files={"file": ("plan.pdf", b"%PDF", "application/pdf")}
    ).json()
    listed = client.get("/api/cards").json()["cards"][0]
    assert listed["file_name"] is None and listed["size"] is None
    assert client.get(f"/api/cards/{card['id']}/content").status_code == 403
    token = client.post(f"/api/cards/{card['id']}/unlock", data={"pin": "1111"}).json()["token"]
    assert client.get(f"/api/cards/{card['id']}/content?ct={token}").content == b"%PDF"


def test_locked_card_delete_needs_pin_or_owner(client):
    card = client.post("/api/cards", data={"text": "x", "pin": "1111", **DEV}).json()
    assert client.delete(f"/api/cards/{card['id']}").status_code == 403
    assert client.delete(f"/api/cards/{card['id']}", headers={"X-Owner-Token": card["owner_token"]}).status_code == 204


def test_wrong_card_pins_are_limited(client):
    card = client.post("/api/cards", data={"text": "x", "pin": "1111", **DEV}).json()
    for _ in range(5):
        assert client.post(f"/api/cards/{card['id']}/unlock", data={"pin": "0000"}).status_code == 403
    assert client.post(f"/api/cards/{card['id']}/unlock", data={"pin": "1111"}).status_code == 429


def test_bad_card_pin(client):
    assert client.post("/api/cards", data={"text": "x", "pin": "12", **DEV}).status_code == 400


def test_tokens_survive_restart(data):
    with TestClient(create_app(data)) as c:
        created = new_pad(c)
    with TestClient(create_app(data)) as c:
        h = {"X-Pad-Token": created["token"]}
        assert c.get(f"/api/cards?pad={created['pad']['id']}", headers=h).status_code == 200
