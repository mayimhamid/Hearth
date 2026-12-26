"""Keeps one WebSocket open to every discovered hub.

The link is what turns "device discovered" into "application connected". It carries session updates
from the other hub, measures latency and notices when that hub disappears.
"""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import Callable
from typing import Any

from starlette.websockets import WebSocket, WebSocketDisconnect, WebSocketState
from websockets.asyncio.client import ClientConnection, connect
from websockets.exceptions import WebSocketException

from backend.discovery.registry import DeviceRegistry
from backend.errors import HubError
from backend.models.devices import Device, DeviceState
from backend.networking.peer_client import API, PeerClient

log = logging.getLogger(__name__)


class PeerLinks:
    PING_SECONDS = 4.0
    PING_TIMEOUT = 6.0
    MAX_BACKOFF = 15.0

    def __init__(
        self,
        registry: DeviceRegistry,
        client: PeerClient,
        sessions_snapshot: Callable[[], list[dict[str, Any]]],
        on_sessions: Callable[[str, Any], None],
        on_presence: Callable[[str, bool], None],
    ) -> None:
        self._registry = registry
        self._client = client
        self._sessions_snapshot = sessions_snapshot
        self._on_sessions = on_sessions
        self._on_presence = on_presence
        self._connect = connect
        self._outbound: dict[str, asyncio.Task[None]] = {}
        self._inbound: dict[WebSocket, str] = {}
        self._changed = asyncio.Event()
        self._sender: asyncio.Task[None] | None = None

    def start(self) -> None:
        self._sender = asyncio.create_task(self._push_changes(), name="peer-push")

    async def stop(self) -> None:
        tasks = [*self._outbound.values(), *([self._sender] if self._sender else [])]
        self._outbound.clear()
        self._sender = None  # From here on, events no longer open new links.
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        for socket in list(self._inbound):
            await self._close(socket)

    def handle_event(self, event_type: str, data: Any) -> None:
        """Bus listener: follow discovery and forward changes of hosted sessions."""
        if event_type == "device.updated" and data.device_id not in self._outbound and self._sender:
            task = asyncio.create_task(self._maintain(data.device_id), name=f"peer-link-{data.device_id[:8]}")
            task.add_done_callback(self._log_crash)
            self._outbound[data.device_id] = task
        elif event_type == "device.removed":
            task = self._outbound.pop(data["device_id"], None)
            if task is not None:
                task.cancel()
        elif event_type == "session.hosted_changed":
            self._changed.set()

    @staticmethod
    def _log_crash(task: asyncio.Task[None]) -> None:
        if not task.cancelled() and task.exception() is not None:
            log.error("A peer connection stopped unexpectedly", exc_info=task.exception())

    def is_present(self, device_id: str) -> bool:
        """True while that hub keeps a connection open to this one."""
        return device_id in self._inbound.values()

    # Outbound: we connect to them -------------------------------------------------------------

    async def _maintain(self, device_id: str) -> None:
        backoff = 1.0
        while (device := self._registry.get(device_id)) is not None:
            try:
                await self._client.hello(device)
                url = f"ws://{device.ip}:{device.http_port}{API}/peer/ws"
                async with self._connect(
                    url,
                    additional_headers=self._client.headers(),
                    proxy=None,
                    open_timeout=5,
                    close_timeout=2,
                    ping_interval=None,
                    max_size=2**20,
                ) as socket:
                    backoff = 1.0
                    self._registry.set_state(device_id, DeviceState.CONNECTED)
                    async with asyncio.TaskGroup() as group:
                        group.create_task(self._receive(device, socket))
                        group.create_task(self._ping(device_id, socket))
            except* (OSError, TimeoutError, WebSocketException, HubError) as errors:
                self._link_failed(device_id, errors)
            await asyncio.sleep(backoff)
            backoff = min(backoff * 2, self.MAX_BACKOFF)

    def _link_failed(self, device_id: str, errors: BaseExceptionGroup[BaseException]) -> None:
        device = self._registry.get(device_id)
        if device is None:
            return
        error = errors.exceptions[0]
        while isinstance(error, BaseExceptionGroup):
            error = error.exceptions[0]
        log.debug("Link to %s failed: %r", device.name, error)
        if device.state is DeviceState.CONNECTED:
            self._registry.set_state(device_id, DeviceState.DISCOVERED, "Connection lost, reconnecting")
        else:
            reason = "Discovered, but its application port does not answer. Check the firewall on that PC."
            self._registry.set_state(device_id, DeviceState.UNREACHABLE, reason)
        self._on_sessions(device_id, None)
        self._registry.try_next_address(device_id)

    async def _receive(self, device: Device, socket: ClientConnection) -> None:
        async for raw in socket:
            try:
                message = json.loads(raw)
            except ValueError:
                continue
            if isinstance(message, dict) and message.get("type") == "sessions":
                self._on_sessions(device.device_id, message.get("data"))
        raise ConnectionError("the other side closed the connection")

    async def _ping(self, device_id: str, socket: ClientConnection) -> None:
        while True:
            # Work in this process can delay a single ping. The best of three shows the network itself.
            async with asyncio.timeout(self.PING_TIMEOUT):
                latency = min([await (await socket.ping()) for _ in range(3)])
            self._registry.touch(device_id, latency_ms=latency * 1000)
            await asyncio.sleep(self.PING_SECONDS)

    # Inbound: they connect to us --------------------------------------------------------------

    async def serve(self, socket: WebSocket, device_id: str) -> None:
        """Handle a connection from another hub until it closes."""
        await socket.accept()
        self._inbound[socket] = device_id
        self._on_presence(device_id, True)
        try:
            await self._send_sessions(socket)
            while True:
                await socket.receive_text()
        except (WebSocketDisconnect, RuntimeError):
            pass
        finally:
            self._inbound.pop(socket, None)
            if not self.is_present(device_id):
                self._on_presence(device_id, False)

    async def _push_changes(self) -> None:
        while True:
            await self._changed.wait()
            self._changed.clear()
            await asyncio.gather(*(self._send_sessions(socket) for socket in list(self._inbound)))

    async def _send_sessions(self, socket: WebSocket) -> None:
        try:
            async with asyncio.timeout(5):
                await socket.send_json({"type": "sessions", "data": self._sessions_snapshot()})
        except (WebSocketDisconnect, RuntimeError, TimeoutError, OSError):
            await self._close(socket)

    @staticmethod
    async def _close(socket: WebSocket) -> None:
        if socket.application_state is WebSocketState.CONNECTED:
            try:
                await socket.close(1001)
            except (RuntimeError, WebSocketDisconnect, OSError):
                log.debug("A peer connection was already closed")
