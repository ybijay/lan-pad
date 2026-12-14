import pytest
from fastapi.testclient import TestClient

from lanpad import cli
from lanpad.app import create_app
from lanpad.discovery import Announcer


def test_info_reports_share_urls(tmp_path):
    app = create_app(tmp_path, share_urls=["http://192.168.1.5:8765"], name_url="http://lanpad.local:8765")
    with TestClient(app) as c:
        info = c.get("/api/info").json()
    assert info["share_urls"] == ["http://192.168.1.5:8765"]
    assert info["name_url"] == "http://lanpad.local:8765"


def test_qr_svg(tmp_path):
    with TestClient(create_app(tmp_path)) as c:
        r = c.get("/api/qr.svg", params={"text": "http://192.168.1.5:8765/#pad=abc"})
        assert r.status_code == 200
        assert r.headers["content-type"].startswith("image/svg+xml")
        assert r.text.lstrip().startswith("<?xml") or "<svg" in r.text
        assert c.get("/api/qr.svg", params={"text": "x" * 513}).status_code == 400


def test_qr_needs_join_when_pin_set(tmp_path):
    with TestClient(create_app(tmp_path, join_pin="2468")) as c:
        assert c.get("/api/qr.svg", params={"text": "hi"}).status_code == 401


def test_announcer_without_addresses_does_nothing():
    a = Announcer(8765, [])
    assert a.start() is False
    a.close()  # safe to call anyway


def test_announcer_start_and_close_never_raise():
    a = Announcer(8765, ["127.0.0.1"], hostname="lanpad-test")
    assert a.url == "https://lanpad-test.local:8765"
    assert Announcer(8765, ["127.0.0.1"], hostname="x", https=False).url == "http://x.local:8765"
    assert a.start() in (True, False)  # False on networks without multicast
    a.close()
    a.close()


def test_cli_options():
    args = cli.parse_args(["--port", "9000", "--pin", "1234", "--no-mdns", "--no-qr"])
    assert (args.port, args.pin, args.no_mdns, args.no_qr) == (9000, "1234", True, True)


def test_cli_rejects_bad_pin():
    with pytest.raises(SystemExit):
        cli.main(["--pin", "12"])


def test_lan_addresses_are_not_loopback():
    assert all(not ip.startswith("127.") for ip in cli.lan_addresses())


def test_print_qr_never_raises():
    # Output depends on the terminal (Windows may draw it through the console API).
    cli.print_qr("http://192.168.1.5:8765")
