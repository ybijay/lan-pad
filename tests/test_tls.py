import ssl

from cryptography import x509
from fastapi.testclient import TestClient

from lanpad import cli, tls
from lanpad.app import create_app


def test_certificate_is_made_once_and_reused(tmp_path):
    first = tls.ensure_certificate(tmp_path, ["192.168.4.55"])
    ca_bytes, server_bytes = first.ca.read_bytes(), first.cert.read_bytes()
    again = tls.ensure_certificate(tmp_path, ["192.168.4.55"])
    assert again.ca.read_bytes() == ca_bytes and again.cert.read_bytes() == server_bytes
    # A new address renews only the server certificate; the trusted CA stays.
    moved = tls.ensure_certificate(tmp_path, ["192.168.4.60"])
    assert moved.ca.read_bytes() == ca_bytes and moved.cert.read_bytes() != server_bytes


def test_server_certificate_covers_lan_addresses_only(tmp_path):
    files = tls.ensure_certificate(tmp_path, ["192.168.4.55", "10.1.2.3", "8.8.8.8"])
    cert = x509.load_pem_x509_certificate(files.cert.read_bytes())
    san = cert.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
    ips = {str(i) for i in san.get_values_for_type(x509.IPAddress)}
    assert {"192.168.4.55", "10.1.2.3", "127.0.0.1"} <= ips and "8.8.8.8" not in ips
    assert {"localhost", "lanpad.local"} <= set(san.get_values_for_type(x509.DNSName))
    cert.verify_directly_issued_by(x509.load_pem_x509_certificate(files.ca.read_bytes()))


def test_ca_is_limited_to_local_names(tmp_path):
    files = tls.ensure_certificate(tmp_path, [])
    ca = x509.load_pem_x509_certificate(files.ca.read_bytes())
    nc = ca.extensions.get_extension_for_class(x509.NameConstraints)
    assert nc.critical
    assert "local" in nc.value.permitted_subtrees[0].value
    assert ca.extensions.get_extension_for_class(x509.BasicConstraints).value.path_length == 0


def test_python_ssl_accepts_the_pair(tmp_path):
    files = tls.ensure_certificate(tmp_path, ["192.168.1.2"])
    ctx = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH)
    ctx.load_cert_chain(files.cert, files.key)
    client = ssl.create_default_context(cafile=str(files.ca))
    assert client.verify_mode == ssl.CERT_REQUIRED


def test_ca_download(tmp_path):
    files = tls.ensure_certificate(tmp_path, [])
    with TestClient(create_app(tmp_path, ca_cert=files.ca)) as c:
        r = c.get("/lanpad-ca.crt")
        assert r.status_code == 200 and r.content == files.ca.read_bytes()
        assert c.get("/api/info").json()["ca_url"] == "/lanpad-ca.crt"
    with TestClient(create_app(tmp_path / "plain")) as c:
        assert c.get("/lanpad-ca.crt").status_code == 404
        assert c.get("/api/info").json()["ca_url"] is None


def test_cli_flags():
    args = cli.parse_args(["--http"])
    assert args.http and args.cert is None
    args = cli.parse_args(["--cert", "a.pem", "--key", "b.pem"])
    assert str(args.cert) == "a.pem" and str(args.key) == "b.pem"
