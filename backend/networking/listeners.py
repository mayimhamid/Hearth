"""Serves the API on loopback and on each chosen LAN address, never on all interfaces."""

from __future__ import annotations

import asyncio
import logging
import socket
from typing import Any

import uvicorn

log = logging.getLogger(__name__)

LOOPBACK = "127.0.0.1"


def _bind(ip: str, port: int) -> socket.socket:
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        sock.bind((ip, port))
        sock.listen(128)
        sock.setblocking(False)
    except OSError:
        sock.close()
        raise
    return sock


class _Listener:
    def __init__(self, app: Any, sock: socket.socket) -> None:
        self._socket = sock
        config = uvicorn.Config(
            app,
            lifespan="off",
            log_config=None,
            access_log=False,
            server_header=False,
            ws_ping_interval=10,
            ws_ping_timeout=10,
            ws_max_size=2**20,
            timeout_graceful_shutdown=3,
        )
        self._server = uvicorn.Server(config)
        self._task = asyncio.create_task(self._server.serve(sockets=[sock]))

    async def wait_started(self) -> None:
        while not self._server.started:
            if self._task.done():
                self._task.result()
                raise RuntimeError("The web server stopped during startup")
            await asyncio.sleep(0.01)

    async def close(self) -> None:
        self._server.should_exit = True
        await asyncio.gather(self._task, return_exceptions=True)
        self._socket.close()


class ListenerManager:
    def __init__(self, app: Any, first_port: int, attempts: int) -> None:
        self._app = app
        self._first_port = first_port
        self._attempts = attempts
        self._listeners: dict[str, _Listener] = {}
        self.port = first_port
        #: LAN address -> human-readable problem.
        self.errors: dict[str, str] = {}

    async def start(self, addresses: list[str]) -> None:
        """Find a port that is free on loopback and on every address, then start serving."""
        for port in range(self._first_port, min(self._first_port + self._attempts, 65536)):
            sockets: dict[str, socket.socket] = {}
            try:
                for ip in dict.fromkeys([LOOPBACK, *addresses]):
                    sockets[ip] = _bind(ip, port)
            except OSError as exc:
                for sock in sockets.values():
                    sock.close()
                log.warning("Port %s cannot be used on %s: %s", port, ip, exc.strerror or exc)
                continue
            self.port = port
            for ip, sock in sockets.items():
                self._listeners[ip] = _Listener(self._app, sock)
            await asyncio.gather(*(listener.wait_started() for listener in self._listeners.values()))
            log.info("The API is listening on port %s at %s", port, ", ".join(sockets))
            return
        last = self._first_port + self._attempts - 1
        raise RuntimeError(f"All ports from {self._first_port} to {last} are in use.")

    async def update(self, addresses: list[str]) -> None:
        """Follow network changes such as a new DHCP address."""
        wanted = {LOOPBACK, *addresses}
        for ip in [ip for ip in self._listeners if ip not in wanted]:
            log.info("Stopped listening on %s", ip)
            await self._listeners.pop(ip).close()
        self.errors = {}
        for ip in addresses:
            if ip in self._listeners:
                continue
            try:
                listener = _Listener(self._app, _bind(ip, self.port))
                await listener.wait_started()
                self._listeners[ip] = listener
                log.info("The API is now also listening on %s:%s", ip, self.port)
            except (OSError, RuntimeError) as exc:
                self.errors[ip] = f"TCP port {self.port} could not be opened on {ip}: {exc}"
                log.error("%s", self.errors[ip])

    async def stop(self) -> None:
        listeners = list(self._listeners.values())
        self._listeners.clear()
        await asyncio.gather(*(listener.close() for listener in listeners))
