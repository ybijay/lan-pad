"""Command line entry point: `lanpad`."""

from __future__ import annotations

import argparse
import socket
import sys
from pathlib import Path

import platformdirs

from lanpad import __version__

DEFAULT_PORT = 8765


def default_data_dir() -> Path:
    # %LOCALAPPDATA%\LANPad on Windows, ~/Library/Application Support/LANPad on
    # macOS, ~/.local/share/lanpad on Linux.
    name = "lanpad" if sys.platform.startswith("linux") else "LANPad"
    return Path(platformdirs.user_data_dir(name, appauthor=False))


def lan_addresses() -> list[str]:
    """Best guess at this machine's LAN IPv4 addresses, without sending packets."""
    addrs: list[str] = []
    try:
        # Connecting a UDP socket only picks the outgoing interface.
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("10.255.255.255", 1))
            addrs.append(s.getsockname()[0])
    except OSError:
        pass
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ip = info[4][0]
            if ip not in addrs:
                addrs.append(ip)
    except OSError:
        pass
    return [a for a in addrs if not a.startswith("127.")]


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(prog="lanpad", description="Share text, images and files between devices on your local network.")
    p.add_argument("--host", default="0.0.0.0", help="address to listen on (default: all interfaces)")
    p.add_argument("--port", type=int, default=DEFAULT_PORT, help=f"port to listen on (default: {DEFAULT_PORT})")
    p.add_argument("--data-dir", type=Path, default=None, help="where cards and files are stored")
    p.add_argument("--max-size", type=int, default=1024, metavar="MB", help="largest file allowed, in MB (default: 1024)")
    p.add_argument("--pin", default=None, help="master PIN (4 to 8 digits) every device must enter once to join")
    p.add_argument("--no-mdns", action="store_true", help="don't announce lanpad.local on the network")
    p.add_argument("--no-qr", action="store_true", help="don't print a QR code in the terminal")
    p.add_argument("--http", action="store_true", help="use plain HTTP instead of HTTPS (not encrypted on the network)")
    p.add_argument("--cert", type=Path, default=None, metavar="FILE", help="your own HTTPS certificate (PEM), instead of LAN Pad's own")
    p.add_argument("--key", type=Path, default=None, metavar="FILE", help="private key (PEM) for --cert")
    p.add_argument("--version", action="version", version=f"lanpad {__version__}")
    return p.parse_args(argv)


def main(argv: list[str] | None = None) -> None:
    args = parse_args(argv)
    from lanpad.security import PIN_RULE, valid_pin

    if args.pin is not None and not valid_pin(args.pin):
        raise SystemExit(f"lanpad: --pin: {PIN_RULE}")
    if bool(args.cert) != bool(args.key):
        raise SystemExit("lanpad: --cert and --key go together")
    if args.http and args.cert:
        raise SystemExit("lanpad: --http can't be used with --cert")
    data_dir = args.data_dir or default_data_dir()

    import uvicorn

    from lanpad.app import create_app
    from lanpad.discovery import Announcer

    if args.host in ("0.0.0.0", ""):
        addrs = lan_addresses()
    elif args.host.startswith("127.") or args.host == "localhost":
        addrs = []
    else:
        addrs = [args.host]
    certs = None
    if args.cert:
        from lanpad.tls import CertFiles

        certs = CertFiles(cert=args.cert, key=args.key, ca=None)
    elif not args.http:
        from lanpad.tls import ensure_certificate

        certs = ensure_certificate(data_dir, addrs)
    scheme = "https" if certs else "http"
    ip_urls = [f"{scheme}://{ip}:{args.port}" for ip in addrs]

    announcer = None
    if addrs and not args.no_mdns:
        announcer = Announcer(args.port, addrs, https=bool(certs))
        if not announcer.start():
            announcer = None
    name_url = announcer.url if announcer else None

    app = create_app(
        data_dir,
        max_file_bytes=args.max_size * 1024 * 1024,
        join_pin=args.pin,
        share_urls=ip_urls,
        name_url=name_url,
        ca_cert=certs.ca if certs else None,
    )

    print(f"\n  LAN Pad {__version__}")
    print(f"  Data:  {data_dir}")
    print(f"  Join:  {'PIN required' if args.pin else 'open to anyone on this network (use --pin to require one)'}")
    print(f"  Local: {scheme}://localhost:{args.port}")
    if name_url:
        print(f"  Name:  {name_url}")
    for url in ip_urls:
        print(f"  LAN:   {url}")
    if not ip_urls:
        print("  LAN:   none found. Is this machine connected to a network?")
    else:
        print("\n  Open one of these addresses in a browser on any device, or scan:")
        if not args.no_qr:
            print_qr(ip_urls[0])
    if certs and certs.ca:
        from lanpad.tls import fingerprint

        print("  HTTPS: browsers warn until you trust LAN Pad's certificate once per device.")
        print(f"         Get it from {ip_urls[0] if ip_urls else scheme + '://localhost:' + str(args.port)}/lanpad-ca.crt (see README).")
        print(f"         Its SHA-256 fingerprint: {fingerprint(certs.ca)}")
    elif not certs:
        print("  HTTP:  plain HTTP (--http); traffic on the network is not encrypted.")
    print("  Press Ctrl+C to stop.\n")

    tls = {"ssl_certfile": str(certs.cert), "ssl_keyfile": str(certs.key)} if certs else {}
    try:
        uvicorn.run(app, host=args.host, port=args.port, log_level="warning", **tls)
    finally:
        if announcer:
            announcer.close()


def print_qr(url: str) -> None:
    """Print a QR code for `url`, if the terminal can show it."""
    try:
        import segno

        segno.make(url, error="m").terminal(compact=True, border=2)
    except (UnicodeEncodeError, OSError, ImportError):
        # Old Windows consoles can't draw the block characters; the URL is printed above.
        pass

if __name__ == "__main__":
    main()
