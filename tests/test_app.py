import pytest
from fastapi.testclient import TestClient

from lanpad.app import create_app


@pytest.fixture
def client(tmp_path):
    with TestClient(create_app(tmp_path / "data")) as c:
        yield c


def post(client, text, **extra):
    data = {"text": text, "sender_id": "dev1", "sender_name": "Laptop", **extra}
    return client.post("/api/cards", data=data)


def test_index_and_static(client):
    r = client.get("/")
    assert r.status_code == 200
    assert "LAN Pad" in r.text
    for path in ("/static/app.js", "/static/app.css", "/static/vendor/marked.umd.js", "/static/vendor/purify.min.js"):
        assert client.get(path).status_code == 200, path


def test_data_dir_is_created(tmp_path):
    data = tmp_path / "nested" / "data"
    create_app(data)
    assert (data / "lanpad.db").exists()


def test_create_list_delete(client):
    r = post(client, "hello there")
    assert r.status_code == 201
    card = r.json()
    assert card["kind"] == "text"
    assert card["sender_name"] == "Laptop"
    assert card["pad_id"] == "main"

    post(client, "second")
    cards = client.get("/api/cards").json()["cards"]
    assert [c["text"] for c in cards] == ["second", "hello there"]  # newest first

    assert client.delete(f"/api/cards/{card['id']}").status_code == 204
    assert client.delete(f"/api/cards/{card['id']}").status_code == 404
    assert [c["text"] for c in client.get("/api/cards").json()["cards"]] == ["second"]


def test_cards_persist_across_restarts(tmp_path):
    data = tmp_path / "data"
    with TestClient(create_app(data)) as c1:
        post(c1, "keep me")
    with TestClient(create_app(data)) as c2:
        assert [c["text"] for c in c2.get("/api/cards").json()["cards"]] == ["keep me"]


def test_markdown_is_detected_when_kind_missing(client):
    assert post(client, "# Title\n\n- one\n- two").json()["kind"] == "markdown"
    assert post(client, "just a sentence with a * star").json()["kind"] == "text"


def test_explicit_kind_wins(client):
    assert post(client, "# Title\n\n- one", kind="text").json()["kind"] == "text"
    assert post(client, "plain", kind="markdown").json()["kind"] == "markdown"
    assert post(client, "x", kind="video").status_code == 400


def test_rejects_bad_input(client):
    assert post(client, "   ").status_code == 400
    assert client.post("/api/cards", data={"text": "x", "sender_id": "bad id!"}).status_code == 400
    assert post(client, "x" * 1_000_001).status_code == 413


def test_sender_name_is_cleaned(client):
    assert post(client, "a", sender_name="  My   Mac  ").json()["sender_name"] == "My Mac"
    assert post(client, "a", sender_name="").json()["sender_name"] == "Unnamed device"
    assert len(post(client, "a", sender_name="n" * 100).json()["sender_name"]) == 40


def test_websocket_receives_live_events_and_presence(client):
    with client.websocket_connect("/ws?device_id=phone&name=Phone") as ws:
        presence = ws.receive_json()
        assert presence["type"] == "presence"
        assert presence["devices"] == [{"id": "phone", "name": "Phone", "address": "testclient"}]

        card = post(client, "live!").json()
        msg = ws.receive_json()
        assert msg == {"type": "card.created", "card": card}

        client.delete(f"/api/cards/{card['id']}")
        assert ws.receive_json() == {"type": "card.deleted", "id": card["id"]}

        ws.send_json({"type": "rename", "name": "My Phone"})
        assert ws.receive_json()["devices"] == [{"id": "phone", "name": "My Phone", "address": "testclient"}]

        ws.send_json({"type": "ping"})
        assert ws.receive_json() == {"type": "pong"}


def test_websocket_rejects_missing_device_id(client):
    from starlette.websockets import WebSocketDisconnect

    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect("/ws") as ws:
            ws.receive_json()
