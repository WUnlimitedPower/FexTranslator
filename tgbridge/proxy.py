"""SOCKS5 routing for every Telegram Bot API request.

This module is deliberately tiny: PBridge uses the Python standard library
(``urllib``), which has no built-in SOCKS support.  PySocks installs a
SOCKS5-capable socket class at the process level, so *all* Telegram traffic
from that process goes through the configured proxy and DNS is resolved by
the proxy (``socks5h``).

Security rules:

* Only ``socks5://`` and ``socks5h://`` URIs are accepted.  An HTTP proxy is
  never used, and there is no direct-connection fallback.
* If PySocks is missing, :class:`ProxyConfigurationError` is raised; callers
  must queue the report instead of trying a direct request.
* This function is intended for short-lived reporter processes and the
  dedicated PBridge daemon.  Do not call it from the GUI process.
"""

from __future__ import annotations

import socket
import urllib.parse
from dataclasses import dataclass

DEFAULT_PROXY = "socks5h://127.0.0.1:10808"
ALLOWED_SCHEMES = {"socks5", "socks5h"}
_REAL_SOCKET = socket.socket  # captured before any PySocks monkey-patch


class ProxyConfigurationError(RuntimeError):
    """The SOCKS5 proxy could not be configured safely."""


@dataclass(frozen=True)
class ProxyEndpoint:
    scheme: str
    host: str
    port: int
    rdns: bool

    @property
    def uri(self) -> str:
        return f"{self.scheme}://{self.host}:{self.port}"


def parse_proxy(uri: str | None) -> ProxyEndpoint:
    """Parse and validate a SOCKS5 URI.  Never returns a direct mode."""
    raw = (uri or "").strip() or DEFAULT_PROXY
    parsed = urllib.parse.urlsplit(raw)
    scheme = (parsed.scheme or "").lower()
    if scheme not in ALLOWED_SCHEMES:
        raise ProxyConfigurationError(
            "Telegram proxy must be SOCKS5 (socks5:// or socks5h://); "
            f"refusing scheme {scheme!r}."
        )
    host = parsed.hostname
    try:
        port = int(parsed.port or 0)
    except ValueError as exc:
        raise ProxyConfigurationError("Telegram proxy port is invalid.") from exc
    if not host or not (1 <= port <= 65535):
        raise ProxyConfigurationError("Telegram proxy host/port is invalid.")
    # socks5h resolves DNS on the proxy side; that is the safer default.
    return ProxyEndpoint(scheme=scheme, host=host, port=port, rdns=scheme == "socks5h")


def configure_socks_proxy(uri: str | None) -> ProxyEndpoint:
    """Install a process-wide PySocks SOCKS5 socket; never fall back direct."""
    endpoint = parse_proxy(uri)
    try:
        import socks  # type: ignore[import-not-found]
    except Exception as exc:  # pragma: no cover - depends on optional package
        raise ProxyConfigurationError(
            "PySocks is required for Telegram SOCKS5 routing. "
            "Install it with: pip install PySocks"
        ) from exc
    try:
        socks.set_default_proxy(
            socks.SOCKS5,
            endpoint.host,
            endpoint.port,
            rdns=endpoint.rdns,
        )
        # PySocks' documented monkey-patch: every new TCP socket in this
        # process is a SOCKS5 socket.  If the proxy is down, connects fail;
        # they do not silently fall back to a direct connection.
        socket.socket = socks.socksocket  # type: ignore[assignment]
    except Exception as exc:
        raise ProxyConfigurationError(f"Could not configure SOCKS5 proxy: {exc}") from exc
    return endpoint


def proxy_reachable(uri: str | None = None, timeout: float = 3.0) -> bool:
    """Raw SOCKS5 greeting check (no Telegram traffic, no direct fallback)."""
    endpoint = parse_proxy(uri)
    sock = None
    try:
        sock = _REAL_SOCKET(socket.AF_INET, socket.SOCK_STREAM)
        sock.settimeout(timeout)
        sock.connect((endpoint.host, endpoint.port))
        sock.sendall(b"\x05\x01\x00")
        reply = sock.recv(2)
        return reply == b"\x05\x00"
    except OSError:
        return False
    finally:
        if sock is not None:
            try:
                sock.close()
            except OSError:
                pass
