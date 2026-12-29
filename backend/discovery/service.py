"""UDP broadcast discovery with one socket per LAN interface.

Each interface gets its own bound socket and sends to that subnet's directed broadcast address.
This keeps discovery off VPN adapters even when a VPN owns the default route.
"""

from __future__ import annotations

import asyncio
import logging
import socket
import threading
import time
from collections.abc import Callable

from pydantic import ValidationError

from backend.config.settings import DiscoverySettings
from backend.discovery.registry import DeviceRegistry
from backend.models.devices import DeviceIdentity, DiscoveryPacket
from backend.networking.interfaces import Interface, is_on_link

log = logging.getLogger(__name__)

MAX_DATAGRAM = 1400


class _InterfaceSocket:
    """A bound broadcast socket with a blocking receive thread.

    A thread is used instead of asyncio datagrams because Windows reports ICMP "port unreachable"
    as a receive error, which would otherwise end the asyncio read loop.
    """

    def __init__(self, interface: Interface, port: int, shared: bool, on_datagram: Callable[[bytes, str], None]):
        self.interface = interface
        self._port = port
        self._on_datagram = on_datagram
        self._closed = threading.Event()
        self._socket = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            self._socket.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
            if shared:
                self._socket.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            elif hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
                self._socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            self._socket.bind((interface.ip, port))
            self._socket.settimeout(0.5)
        except OSError:
            self._socket.close()
            raise
        self._thread = threading.Thread(target=self._receive, name=f"discovery-{interface.ip}", daemon=True)
        self._thread.start()

    def _receive(self) -> None:
        while not self._closed.is_set():
            try:
                data, (ip, _port) = self._socket.recvfrom(MAX_DATAGRAM + 1)
            except (TimeoutError, ConnectionResetError):
                continue
            except OSError as exc:
                if not self._closed.is_set():
                    log.warning("Discovery receive failed on %s: %s", self.interface.name, exc)
                    self._closed.wait(1.0)
                continue
            self._on_datagram(data, ip)

    def send(self, payload: bytes, ip: str) -> None:
        self._socket.sendto(payload, (ip, self._port))

    def close(self) -> None:
        self._closed.set()
        self._socket.close()
        self._thread.join(timeout=2)


class DiscoveryService:
    def __init__(
        self,
        settings: DiscoverySettings,
        registry: DeviceRegistry,
        identity: Callable[[], DeviceIdentity],
    ) -> None:
        self.settings = settings
        self.direct_peers: set[str] = set()
        self._registry = registry
        self._identity = identity
        self._sockets: dict[str, _InterfaceSocket] = {}
        self._interfaces: list[Interface] = []
        self._loop: asyncio.AbstractEventLoop | None = None
        self._task: asyncio.Task[None] | None = None
        self._last_reply: dict[str, float] = {}
        #: Interface name -> human-readable problem, shown on the dashboard.
        self.errors: dict[str, str] = {}
        #: Address of another PC that uses this PC's device ID, usually after copying the data folder.
        self.duplicate_id_at: str | None = None

    @property
    def active(self) -> bool:
        return bool(self._sockets)

    async def start(self, interfaces: list[Interface]) -> None:
        self._loop = asyncio.get_running_loop()
        self.update_interfaces(interfaces)
        self._task = asyncio.create_task(self._heartbeat(), name="discovery-heartbeat")

    async def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)
            self._task = None
        self._broadcast("goodbye")
        for sock in self._sockets.values():
            await asyncio.to_thread(sock.close)
        self._sockets.clear()

    def update_interfaces(self, interfaces: list[Interface]) -> None:
        """Open sockets for new interfaces and close those that disappeared."""
        self._interfaces = interfaces
        wanted = {interface.ip: interface for interface in interfaces}
        for ip in [ip for ip, sock in self._sockets.items() if wanted.get(ip) != sock.interface]:
            self._sockets.pop(ip).close()
        self.errors = {}
        for ip, interface in wanted.items():
            if ip in self._sockets:
                continue
            try:
                self._sockets[ip] = _InterfaceSocket(
                    interface, self.settings.port, self.settings.shared_port, self._from_thread
                )
                log.info("Discovery is listening on %s (%s:%s)", interface.name, ip, self.settings.port)
            except OSError as exc:
                self.errors[interface.name] = f"UDP port {self.settings.port} could not be opened: {exc.strerror or exc}"
                log.error("Discovery is unavailable on %s: %s", interface.name, self.errors[interface.name])

    def probe(self, ip: str) -> None:
        """Ask one address directly, for networks that drop broadcasts."""
        self._send_to(self._packet("query"), ip)

    def query(self) -> None:
        """Ask every hub on the LAN to announce itself now."""
        self._broadcast("query")

    async def _heartbeat(self) -> None:
        self._broadcast("query")
        while True:
            self._broadcast("announce")
            self._registry.expire()
            await asyncio.sleep(self.settings.interval_seconds)

    def _packet(self, kind: str, ip: str = "") -> bytes:
        packet = DiscoveryPacket(type=kind, ip=ip, **self._identity().model_dump())  # type: ignore[arg-type]
        return packet.model_dump_json().encode("utf-8")

    def _broadcast(self, kind: str) -> None:
        for sock in list(self._sockets.values()):
            if sock.interface.prefix >= 31:
                continue
            try:
                sock.send(self._packet(kind, sock.interface.ip), sock.interface.broadcast)
            except OSError as exc:
                log.debug("Broadcast on %s failed: %s", sock.interface.name, exc)
        for ip in self.direct_peers.union(self.settings.static_peers):
            self._send_to(self._packet(kind), ip)

    def _send_to(self, payload: bytes, ip: str) -> None:
        """Send from the socket on the same subnet, or from the primary one for routed addresses."""
        sockets = list(self._sockets.values())
        on_link = [sock for sock in sockets if is_on_link(ip, [sock.interface])]
        for sock in (on_link or sockets)[:1]:
            try:
                sock.send(payload, ip)
            except OSError as exc:
                log.debug("Could not send a discovery packet to %s: %s", ip, exc)

    def _from_thread(self, data: bytes, ip: str) -> None:
        if self._loop is not None and not self._loop.is_closed():
            try:
                self._loop.call_soon_threadsafe(self.handle_datagram, data, ip)
            except RuntimeError:
                log.debug("Dropped a discovery packet during shutdown")

    def handle_datagram(self, data: bytes, ip: str) -> None:
        """Validate and process one datagram. Anything malformed is ignored."""
        if len(data) > MAX_DATAGRAM:
            return
        if not is_on_link(ip, self._interfaces) and ip not in self.settings.static_peers and ip not in self.direct_peers:
            return
        try:
            packet = DiscoveryPacket.model_validate_json(data)
        except (ValidationError, ValueError):
            log.debug("Ignored an invalid discovery packet from %s", ip)
            return
        if packet.device_id == self._registry.own_id:
            if ip != self.duplicate_id_at and all(ip != interface.ip for interface in self._interfaces):
                self.duplicate_id_at = ip
                log.error("The PC at %s uses the same device ID as this one", ip)
            return
        if packet.type == "goodbye":
            if self._registry.knows_address(packet.device_id, ip):
                self._registry.remove(packet.device_id, "the application was closed")
            return
        is_new = self._registry.observe(packet, ip)
        # Answer directly so that both sides see each other even if broadcasts only work one way.
        if (is_new or packet.type == "query") and self._may_reply(ip):
            self._send_to(self._packet("announce"), ip)

    def _may_reply(self, ip: str) -> bool:
        now = time.monotonic()
        if now - self._last_reply.get(ip, float("-inf")) < 0.5:
            return False
        if len(self._last_reply) > 512:
            self._last_reply.clear()
        self._last_reply[ip] = now
        return True
