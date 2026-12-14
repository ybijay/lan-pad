"""HTTPS certificates for a LAN, where no public certificate can be had.

On first start LAN Pad makes its own small certificate authority (CA) and
uses it to sign the server's certificate. Trusting the CA once on a device
removes the browser warning for good: when the host's address changes, only
the server certificate is renewed, signed by the same CA.

The CA is limited with name constraints to private addresses and local names
(`.local`, `localhost`, this computer's name), so even if its key leaked it
could not be used to impersonate a real website on a device that trusts it.
"""

from __future__ import annotations

import datetime as dt
import ipaddress
import os
import socket
from dataclasses import dataclass
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

CA_DAYS = 3650
# Browsers and Apple devices reject longer-lived server certificates.
SERVER_DAYS = 397
RENEW_BEFORE_DAYS = 30

PRIVATE_NETWORKS = [
    ipaddress.ip_network(n)
    for n in (
        "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "127.0.0.0/8", "169.254.0.0/16",
        "100.64.0.0/10",  # carrier-grade NAT, also used by VPNs such as Tailscale
        "::1/128", "fc00::/7", "fe80::/10",
    )
]


@dataclass
class CertFiles:
    cert: Path
    key: Path
    ca: Path | None  # None when the user supplied their own certificate


def _now() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


def _write_private(path: Path, data: bytes) -> None:
    path.write_bytes(data)
    try:
        os.chmod(path, 0o600)
    except OSError:  # pragma: no cover - some Windows file systems
        pass


def _key_pem(key: ec.EllipticCurvePrivateKey) -> bytes:
    return key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
    )


def is_private(ip: str) -> bool:
    try:
        addr = ipaddress.ip_address(ip)
    except ValueError:
        return False
    return any(addr in net for net in PRIVATE_NETWORKS)


def local_names() -> list[str]:
    """DNS names the server certificate covers."""
    names = ["localhost", "lanpad.local"]
    host = socket.gethostname().split(".")[0].lower()
    if host and host.replace("-", "").isalnum() and host.isascii():
        names += [host, f"{host}.local"]
    return list(dict.fromkeys(names))


def _make_ca(tls_dir: Path) -> tuple[x509.Certificate, ec.EllipticCurvePrivateKey]:
    key = ec.generate_private_key(ec.SECP256R1())
    host = socket.gethostname().split(".")[0] or "this computer"
    name = x509.Name([
        x509.NameAttribute(NameOID.COMMON_NAME, f"LAN Pad local CA ({host})"[:64]),
        x509.NameAttribute(NameOID.ORGANIZATION_NAME, "LAN Pad"),
    ])
    permitted = [x509.DNSName("local"), x509.DNSName("localhost")]
    permitted += [x509.DNSName(n) for n in local_names() if "." not in n and n != "localhost"]
    permitted += [x509.IPAddress(net) for net in PRIVATE_NETWORKS]
    ski = x509.SubjectKeyIdentifier.from_public_key(key.public_key())
    cert = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(_now() - dt.timedelta(days=1))
        .not_valid_after(_now() + dt.timedelta(days=CA_DAYS))
        .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
        .add_extension(
            x509.KeyUsage(
                digital_signature=False, content_commitment=False, key_encipherment=False,
                data_encipherment=False, key_agreement=False, key_cert_sign=True, crl_sign=True,
                encipher_only=False, decipher_only=False,
            ),
            critical=True,
        )
        .add_extension(x509.NameConstraints(permitted_subtrees=permitted, excluded_subtrees=None), critical=True)
        .add_extension(ski, critical=False)
        .sign(key, hashes.SHA256())
    )
    _write_private(tls_dir / "ca.key", _key_pem(key))
    (tls_dir / "ca.crt").write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    return cert, key


def _load_ca(tls_dir: Path) -> tuple[x509.Certificate, ec.EllipticCurvePrivateKey] | None:
    try:
        cert = x509.load_pem_x509_certificate((tls_dir / "ca.crt").read_bytes())
        key = serialization.load_pem_private_key((tls_dir / "ca.key").read_bytes(), password=None)
    except (OSError, ValueError):
        return None
    if cert.not_valid_after_utc - _now() < dt.timedelta(days=RENEW_BEFORE_DAYS):
        return None
    return cert, key


def _server_ok(path: Path, ca: x509.Certificate, names: list[str], ips: list[str]) -> bool:
    """Is the existing server certificate signed by `ca`, current, and covering every address?"""
    try:
        cert = x509.load_pem_x509_certificate(path.read_bytes())
        san = cert.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
    except (OSError, ValueError, x509.ExtensionNotFound):
        return False
    if cert.issuer != ca.subject:
        return False
    try:
        cert.verify_directly_issued_by(ca)
    except Exception:
        return False
    if cert.not_valid_after_utc - _now() < dt.timedelta(days=RENEW_BEFORE_DAYS):
        return False
    have_ips = {str(ip) for ip in san.get_values_for_type(x509.IPAddress)}
    have_names = set(san.get_values_for_type(x509.DNSName))
    return set(ips) <= have_ips and set(names) <= have_names


def _make_server(tls_dir: Path, ca: x509.Certificate, ca_key, names: list[str], ips: list[str]) -> None:
    key = ec.generate_private_key(ec.SECP256R1())
    alt = [x509.DNSName(n) for n in names] + [x509.IPAddress(ipaddress.ip_address(ip)) for ip in ips]
    cert = (
        x509.CertificateBuilder()
        .subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, names[0])]))
        .issuer_name(ca.subject)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(_now() - dt.timedelta(days=1))
        .not_valid_after(_now() + dt.timedelta(days=SERVER_DAYS))
        .add_extension(x509.SubjectAlternativeName(alt), critical=False)
        .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
        .add_extension(
            x509.KeyUsage(
                digital_signature=True, content_commitment=False, key_encipherment=False,
                data_encipherment=False, key_agreement=False, key_cert_sign=False, crl_sign=False,
                encipher_only=False, decipher_only=False,
            ),
            critical=True,
        )
        .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
        .add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()), critical=False)
        .add_extension(
            x509.AuthorityKeyIdentifier.from_issuer_public_key(ca.public_key()), critical=False
        )
        .sign(ca_key, hashes.SHA256())
    )
    _write_private(tls_dir / "server.key", _key_pem(key))
    (tls_dir / "server.crt").write_bytes(cert.public_bytes(serialization.Encoding.PEM))


def ensure_certificate(data_dir: Path, addresses: list[str]) -> CertFiles:
    """Make or reuse the CA and a server certificate covering `addresses`.

    Public (non-LAN) addresses are left out: the CA may not sign for them.
    """
    tls_dir = Path(data_dir) / "tls"
    tls_dir.mkdir(parents=True, exist_ok=True)
    loaded = _load_ca(tls_dir)
    ca, ca_key = loaded if loaded else _make_ca(tls_dir)
    ips = list(dict.fromkeys(["127.0.0.1", "::1", *[a for a in addresses if is_private(a)]]))
    names = local_names()
    if not _server_ok(tls_dir / "server.crt", ca, names, ips):
        _make_server(tls_dir, ca, ca_key, names, ips)
    return CertFiles(cert=tls_dir / "server.crt", key=tls_dir / "server.key", ca=tls_dir / "ca.crt")


def fingerprint(path: Path) -> str:
    """SHA-256 fingerprint of a PEM certificate, as browsers show it."""
    cert = x509.load_pem_x509_certificate(path.read_bytes())
    return ":".join(f"{b:02X}" for b in cert.fingerprint(hashes.SHA256()))
