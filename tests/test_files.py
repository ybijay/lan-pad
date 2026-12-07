import sqlite3

import pytest
from fastapi.testclient import TestClient

from lanpad.app import clean_file_name, create_app

PNG = (
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06\x00\x00\x00\x1f\x15\xc4\x89"
    b"\x00\x00\x00\rIDATx\x9cc\xf8\xcf\xc0\xf0\x1f\x00\x05\x00\x01\xff\x89\x99=\x1d\x00\x00\x00\x00IEND\xaeB`\x82"
)
SENDER = {"sender_id": "dev1", "sender_name": "Laptop"}


@pytest.fixture
def data(tmp_path):
    return tmp_path / "data"


@pytest.fixture
def client(data):
    with TestClient(create_app(data, max_file_bytes=64 * 1024)) as c:
        yield c


def upload(client, name, content, mime):
    return client.post("/api/cards", data=SENDER, files={"file": (name, content, mime)})


def test_image_upload_and_preview(client, data):
    r = upload(client, "shot.png", PNG, "image/png")
    assert r.status_code == 201
    card = r.json()
    assert card["kind"] == "image"
    assert card["file_name"] == "shot.png"
    assert card["mime"] == "image/png"
    assert card["size"] == len(PNG)
    assert "path" not in card  # the server's file path is never sent to browsers

    r = client.get(f"/api/cards/{card['id']}/content")
    assert r.status_code == 200
    assert r.content == PNG
    assert r.headers["content-type"] == "image/png"
    assert r.headers["content-disposition"].startswith("inline")
    assert r.headers["content-security-policy"] == "sandbox"

    r = client.get(f"/api/cards/{card['id']}/content?download=1")
    assert r.headers["content-disposition"].startswith("attachment")
    assert 'filename="shot.png"' in r.headers["content-disposition"]


def test_other_files_are_downloads(client):
    for name, mime in [("song.mp3", "audio/mpeg"), ("clip.mp4", "video/mp4"), ("page.html", "text/html"), ("blob.bin", "")]:
        card = upload(client, name, b"some bytes", mime).json()
        assert card["kind"] == "file", name
        r = client.get(f"/api/cards/{card['id']}/content")
        assert r.headers["content-disposition"].startswith("attachment"), name
        assert r.headers["x-content-type-options"] == "nosniff"


def test_mime_is_guessed_from_name(client):
    card = upload(client, "photo.jpg", PNG, "application/octet-stream").json()
    assert card["mime"] == "image/jpeg"
    assert card["kind"] == "image"


def test_file_size_limit(client, data):
    r = upload(client, "big.bin", b"x" * (64 * 1024 + 1), "application/octet-stream")
    assert r.status_code == 413
    assert list((data / "files").iterdir()) == []  # partial file cleaned up
    assert client.get("/api/cards").json()["cards"] == []


def test_empty_file_rejected(client, data):
    assert upload(client, "empty.txt", b"", "text/plain").status_code == 400
    assert list((data / "files").iterdir()) == []


def test_delete_removes_file(client, data):
    card = upload(client, "notes.pdf", b"%PDF-1.4", "application/pdf").json()
    assert len(list((data / "files").iterdir())) == 1
    assert client.delete(f"/api/cards/{card['id']}").status_code == 204
    assert list((data / "files").iterdir()) == []
    assert client.get(f"/api/cards/{card['id']}/content").status_code == 404


def test_text_card_has_no_content(client):
    card = client.post("/api/cards", data={"text": "hi", **SENDER}).json()
    assert client.get(f"/api/cards/{card['id']}/content").status_code == 404


def test_upload_is_broadcast(client):
    with client.websocket_connect("/ws?device_id=phone&name=Phone") as ws:
        ws.receive_json()  # presence
        card = upload(client, "a.txt", b"hello", "text/plain").json()
        assert ws.receive_json() == {"type": "card.created", "card": card}


@pytest.mark.parametrize(
    "raw, expected",
    [
        ("report.pdf", "report.pdf"),
        ("../../etc/passwd", "passwd"),
        ("C:\\Users\\me\\photo.png", "photo.png"),
        ("bad\x00name\n.txt", "badname.txt"),
        ("", "file"),
        ("...", "file"),
    ],
)
def test_clean_file_name(raw, expected):
    assert clean_file_name(raw) == expected


def test_old_database_is_upgraded(data):
    data.mkdir(parents=True)
    db = sqlite3.connect(data / "lanpad.db")
    db.executescript(
        "CREATE TABLE cards (id TEXT PRIMARY KEY, pad_id TEXT NOT NULL DEFAULT 'main', kind TEXT NOT NULL,"
        " created_at REAL NOT NULL, sender_id TEXT NOT NULL, sender_name TEXT NOT NULL, text TEXT);"
        "INSERT INTO cards VALUES ('0001', 'main', 'text', 1.0, 'd', 'Old', 'from v0.1');"
    )
    db.commit()
    db.close()
    with TestClient(create_app(data)) as c:
        assert [x["text"] for x in c.get("/api/cards").json()["cards"]] == ["from v0.1"]
        assert upload(c, "a.png", PNG, "image/png").status_code == 201
