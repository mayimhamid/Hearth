"""Decides who may call what, before any route code runs.

There are two kinds of caller:

* ``local``: the person at this PC. The connection is on loopback, the Host header is a loopback
  name, any Origin header is our own page, and the per-launch token matches.
* ``peer``: another hub on the LAN. It may only use the routes in ``PEER_ROUTES`` below.

Anything else is refused. New routes are therefore local-only until they are listed here.
"""

from __future__ import annotations

import ipaddress
import json
import logging
import re
import secrets
from collections.abc import Callable
from http.cookies import CookieError, SimpleCookie
from typing import Any

log = logging.getLogger(__name__)

API = "/api/v1"
_ID = r"[0-9a-f]{32}"
PEER_ROUTES: tuple[tuple[str, re.Pattern[str]], ...] = tuple(
    (method, re.compile(f"{API}{path}"))
    for method, path in (
        ("GET", r"/health"),
        ("POST", r"/peer/hello"),
        ("WEBSOCKET", r"/peer/ws"),
        ("POST", r"/messages"),
        ("GET", r"/sessions"),
        ("GET", rf"/sessions/{_ID}"),
        ("POST", rf"/sessions/{_ID}/(?:join|leave|member-status)"),
        ("POST", r"/files/offers"),
        ("GET", rf"/files/offers/{_ID}"),
        ("POST", rf"/files/offers/{_ID}/cancel"),
        ("POST", rf"/files/offers/{_ID}/items/\d{{1,5}}/complete"),
        ("POST", r"/files/upload"),
    )
)

TOKEN_HEADER = "x-lgh-token"
MAX_JSON_BODY = 4 * 1024 * 1024
UPLOAD_PATH = f"{API}/files/upload"

SECURITY_HEADERS = [
    (
        b"content-security-policy",
        b"default-src 'self'; img-src 'self' data:; style-src 'self'; script-src 'self'; connect-src 'self'; "
        b"object-src 'none'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'",
    ),
    (b"x-content-type-options", b"nosniff"),
    (b"referrer-policy", b"no-referrer"),
    (b"cache-control", b"no-store"),
]
#: The Swagger page starts itself with an inline script, which the strict policy would block.
_DOCS_PATH = "/docs"


def is_loopback(ip: str) -> bool:
    try:
        return ipaddress.ip_address(ip).is_loopback
    except ValueError:
        return False


def is_peer_route(method: str, path: str) -> bool:
    return any(method == allowed and pattern.fullmatch(path) for allowed, pattern in PEER_ROUTES)


class LocalAuth:
    """The secret that separates this PC's own window from everything else."""

    def __init__(self) -> None:
        self.token = secrets.token_urlsafe(32)

    @staticmethod
    def cookie_name(port: int) -> str:
        # Cookies ignore the port, so two hubs on one PC need different names.
        return f"lgh_token_{port}"

    def matches(self, headers: dict[bytes, bytes], port: int) -> bool:
        supplied = headers.get(TOKEN_HEADER.encode(), b"").decode("latin-1")
        if not supplied:
            try:
                cookies = SimpleCookie(headers.get(b"cookie", b"").decode("latin-1"))
            except CookieError:
                return False
            morsel = cookies.get(self.cookie_name(port))
            supplied = morsel.value if morsel else ""
        return secrets.compare_digest(supplied.encode(), self.token.encode())


class AccessControlMiddleware:
    """Pure ASGI middleware, so it covers HTTP, WebSocket and static files alike."""

    def __init__(self, app: Any, auth: LocalAuth, peer_allowed: Callable[[str], bool]) -> None:
        self._app = app
        self._auth = auth
        self._peer_allowed = peer_allowed

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        if scope["type"] not in ("http", "websocket"):
            await self._app(scope, receive, send)
            return
        headers = dict(scope["headers"])
        method = "WEBSOCKET" if scope["type"] == "websocket" else scope["method"]
        path = scope["path"]
        client_ip = scope["client"][0] if scope.get("client") else ""
        server_ip, port = scope.get("server") or ("", 0)

        access = None
        own_page = self._is_own_page(headers, client_ip, server_ip, port or 0)
        if own_page and (self._auth.matches(headers, port or 0) or self._is_page_load(method, path)):
            access = "local"
        elif is_peer_route(method, path) and b"origin" not in headers and self._peer_allowed(client_ip):
            # Browsers send Origin, hubs do not, so web pages cannot act as a peer.
            access = "peer"
        if access is None:
            log.warning("Refused %s %s from %s", method, path, client_ip or "unknown")
            await self._refuse(scope, receive, send, 403, "forbidden", "This action is not allowed from here.")
            return
        if path != UPLOAD_PATH and self._too_large(headers):
            await self._refuse(scope, receive, send, 413, "too_large", "The request is too large.")
            return
        scope.setdefault("state", {})["access"] = access
        scope["state"]["client_ip"] = client_ip

        async def send_with_headers(message: dict[str, Any]) -> None:
            if message["type"] == "http.response.start":
                extra = SECURITY_HEADERS[1:] if path == _DOCS_PATH else SECURITY_HEADERS
                message["headers"] = [*message.get("headers", []), *extra]
            await send(message)

        await self._app(scope, receive, send_with_headers)

    @staticmethod
    def _is_own_page(headers: dict[bytes, bytes], client_ip: str, server_ip: str, port: int) -> bool:
        """Loopback on both ends, plus Host and Origin checks against DNS rebinding and CSRF."""
        if not (is_loopback(client_ip) and is_loopback(server_ip)):
            return False
        hosts = {f"127.0.0.1:{port}".encode(), f"localhost:{port}".encode()}
        origin = headers.get(b"origin")
        return headers.get(b"host", b"") in hosts and (
            origin is None or origin.removeprefix(b"http://").removeprefix(b"ws://") in hosts
        )

    @staticmethod
    def _is_page_load(method: str, path: str) -> bool:
        """The page, its assets and the API description load before the token cookie exists."""
        return method in ("GET", "HEAD") and (
            path in ("/", "/docs", "/favicon.ico", f"{API}/openapi.json") or path.startswith(("/css/", "/js/", "/assets/", "/swagger/"))
        )

    @staticmethod
    def _too_large(headers: dict[bytes, bytes]) -> bool:
        length = headers.get(b"content-length")
        if length is None:
            return b"transfer-encoding" in headers
        return not length.isdigit() or int(length) > MAX_JSON_BODY

    @staticmethod
    async def _refuse(scope: dict[str, Any], receive: Any, send: Any, status: int, code: str, message: str) -> None:
        if scope["type"] == "websocket":
            await receive()
            await send({"type": "websocket.close", "code": 1008, "reason": message})
            return
        body = json.dumps({"error": {"code": code, "message": message}}).encode()
        headers = [(b"content-type", b"application/json"), (b"content-length", str(len(body)).encode())]
        await send({"type": "http.response.start", "status": status, "headers": headers})
        await send({"type": "http.response.body", "body": body})
