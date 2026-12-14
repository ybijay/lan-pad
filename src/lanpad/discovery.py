"""Announce LAN Pad on the local network with mDNS (Bonjour / Avahi).

Other devices can then open https://lanpad.local:PORT instead of an IP
address. Uses the pure-Python `zeroconf` package, so it works the same on
Windows, macOS and Linux without Bonjour or Avahi being installed.
"""

from __future__ import annotations

import logging
import socket

log = logging.getLogger("lanpad")

SERVICE_TYPE = "_http._tcp.local."
SERVICE_TYPE_TLS = "_https._tcp.local."
DEFAULT_HOSTNAME = "lanpad"


class Announcer:
    """Registers `<hostname>.local` and an HTTP service; call close() to stop."""

    def __init__(self, port: int, addresses: list[str], hostname: str = DEFAULT_HOSTNAME, https: bool = True):
        self.port = port
        self.https = https
        self.addresses = addresses
        self.hostname = hostname
        self._zc = None
        self._info = None

    @property
    def url(self) -> str:
        return f"{'https' if self.https else 'http'}://{self.hostname}.local:{self.port}"

    def start(self) -> bool:
        """Return True if the announcement is live."""
        if not self.addresses:
            return False
        try:
            from zeroconf import IPVersion, ServiceInfo, Zeroconf
        except ImportError:  # pragma: no cover - zeroconf is a dependency
            return False
        try:
            self._zc = Zeroconf(ip_version=IPVersion.V4Only)
            service = SERVICE_TYPE_TLS if self.https else SERVICE_TYPE
            self._info = ServiceInfo(
                service,
                f"LAN Pad on {socket.gethostname()}.{service}",
                addresses=[socket.inet_aton(a) for a in self.addresses],
                port=self.port,
                properties={"path": "/"},
                server=f"{self.hostname}.local.",
            )
            self._zc.register_service(self._info, allow_name_change=True)
            return True
        except Exception as exc:  # network without multicast, name clash, etc.
            log.debug("mDNS announcement failed: %s", exc)
            self.close()
            return False

    def close(self) -> None:
        if self._zc is None:
            return
        try:
            if self._info is not None:
                self._zc.unregister_service(self._info)
        except Exception:  # pragma: no cover
            pass
        finally:
            self._zc.close()
            self._zc = None
            self._info = None
