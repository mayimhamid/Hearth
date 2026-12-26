"""Runs complete hubs on loopback addresses, each with its own real sockets."""

from __future__ import annotations

from functools import partial
from pathlib import Path

import httpx
from websockets.asyncio.client import connect

from backend.app import create_app
from backend.config.settings import AppSettings, SettingsStore
from backend.cs2.detect import ServerInstallation
from backend.cs2.launcher import LaunchResult
from backend.cs2.server import GameServer
from backend.models.cs2 import ConnectionInfo
from backend.networking.interfaces import Interface
from backend.runtime import HubRuntime
from backend.security.access import TOKEN_HEADER


class Hub:
    """One application instance with a client that acts as its local dashboard."""

    def __init__(
        self,
        root: Path,
        name: str,
        ip: str,
        http_port: int,
        discovery_port: int,
        cs2_port: int = 27500,
        installation: ServerInstallation | None = None,
    ) -> None:
        settings = AppSettings(
            device={"name": name},
            network={"http_port": http_port, "http_port_attempts": 1},
            discovery={"port": discovery_port, "interval_seconds": 0.2, "timeout_seconds": 1.5},
            files={"download_dir": str(root / "downloads"), "resume_window_seconds": 10},
            cs2={"port": cs2_port, "port_range_end": cs2_port + 10, "ready_timeout_seconds": 20},
        )
        self.ip = ip
        self.launches: list[ConnectionInfo] = []

        def make_server(runtime: HubRuntime) -> GameServer:
            server = GameServer(lambda: runtime.store.current.cs2, runtime.bus, lambda _settings: installation)
            server.POLL_SECONDS, server.MONITOR_SECONDS, server.STOP_GRACE_SECONDS = 0.1, 0.2, 2.0
            return server

        self.runtime = HubRuntime(
            root / "data",
            store=SettingsStore(root / "data", settings),
            interfaces=lambda: [Interface(f"test-{name}", ip, 8)],
            game_server=make_server,
            check_firewall=False,
        )
        self.runtime.INTERFACE_POLL_SECONDS = 0.3
        self.runtime.links.PING_SECONDS = 0.2
        self.runtime.links.MAX_BACKOFF = 1.0
        self.runtime.sender.POLL_SECONDS = 0.05
        self.runtime.sessions._launch = self._record_launch
        # On a real network the source address is this PC's LAN address. On loopback Windows would pick
        # 127.0.0.1 for both hubs, so it is set explicitly.
        self.runtime.client._http = httpx.AsyncClient(
            transport=httpx.AsyncHTTPTransport(local_address=ip), timeout=self.runtime.client._http.timeout
        )
        self.runtime.links._connect = partial(connect, local_addr=(ip, 0))
        #: Port of this hub's pretended CS2 room, or None while CS2 is "closed".
        self.room_port: int | None = None
        self.runtime.sessions._find_room_port = lambda: self.room_port
        self.runtime.sessions.ROOM_CHECK_SECONDS = 0.2
        self.app = create_app(self.runtime)
        self.id = self.runtime.store.current.device.id
        self.api: httpx.AsyncClient

    def _record_launch(self, connection: ConnectionInfo) -> LaunchResult:
        """Stands in for Steam, so tests never start the real game."""
        self.launches.append(connection)
        return LaunchResult("test", "launched")

    async def __aenter__(self) -> Hub:
        await self.runtime.start(self.app)
        self.api = httpx.AsyncClient(
            base_url=f"http://127.0.0.1:{self.runtime.http_port}/api/v1",
            headers={TOKEN_HEADER: self.runtime.auth.token},
            trust_env=False,
            timeout=30,
        )
        return self

    async def __aexit__(self, *_exc: object) -> None:
        await self.api.aclose()
        await self.runtime.stop()

    @property
    def downloads(self) -> Path:
        return Path(self.runtime.store.current.files.download_dir)

    def sees(self, other: Hub, state: str = "connected") -> bool:
        device = self.runtime.registry.get(other.id)
        return device is not None and device.state == state

    async def ok(self, method: str, path: str, **kwargs: object) -> dict:
        response = await self.api.request(method, path, **kwargs)
        assert response.is_success, f"{method} {path}: {response.status_code} {response.text}"
        return response.json()
