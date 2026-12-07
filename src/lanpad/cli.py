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
    p.add_argument("--version", action="version", version=f"lanpad {__version__}")
    return p.parse_args(argv)


def main(argv: list[str] | None = None) -> None:
    args = parse_args(argv)
    from lanpad.security import PIN_RULE, valid_pin

    if args.pin is not None and not valid_pin(args.pin):
        raise SystemExit(f"lanpad: --pin: {PIN_RULE}")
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
    ip_urls = [f"http://{ip}:{args.port}" for ip in addrs]

    announcer = None
    if addrs and not args.no_mdns:
        announcer = Announcer(args.port, addrs)
        if not announcer.start():
            announcer = None
    name_url = announcer.url if announcer else None

    app = create_app(
        data_dir,
        max_file_bytes=args.max_size * 1024 * 1024,
        join_pin=args.pin,
        share_urls=ip_urls,
        name_url=name_url,
    )

    print(f"\n  LAN Pad {__version__}")
    print(f"  Data:  {data_dir}")
    print(f"  Join:  {'PIN required' if args.pin else 'open to anyone on this network (use --pin to require one)'}")
    print(f"  Local: http://localhost:{args.port}")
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
    print("  Press Ctrl+C to stop.\n")

    try:
        uvicorn.run(app, host=args.host, port=args.port, log_level="warning")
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
