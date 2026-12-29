"""Creates every service, wires them together, and owns startup and shutdown."""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Callable
from pathlib import Path

from backend import __version__
from backend.config.settings import RESTART_FIELDS, SettingsStore, SettingsUpdate, validate_directory_setting
from backend.cs2.detect import find_server
from backend.cs2.server import GameServer
from backend.discovery.registry import DeviceRegistry
from backend.discovery.scanner import SubnetScanner
from backend.discovery.service import DiscoveryService
from backend.errors import HubError
from backend.files.receiver import FileReceiver
from backend.files.sender import FileSender
from backend.models.common import InterfaceView, NetworkStatus, SettingsResponse, Snapshot
from backend.models.devices import DeviceIdentity
from backend.models.files import FilesResponse
from backend.networking.interfaces import (
    Interface,
    is_on_link,
    is_private_lan_address,
    list_interfaces,
    select_interfaces,
)
from backend.networking.listeners import ListenerManager
from backend.networking.peer_client import PeerClient
from backend.networking.peer_links import PeerLinks
from backend.security.access import LocalAuth
from backend.services.direct_wifi import open_wifi_path
from backend.services.events import EventBus
from backend.services.firewall import rules_present
from backend.services.logs import LogTail
from backend.services.messages import MessageService
from backend.sessions.manager import SessionManager

log = logging.getLogger(__name__)

CAPABILITIES = ["files", "messages", "sessions", "cs2"]


class HubRuntime:
    INTERFACE_POLL_SECONDS = 4.0
    #: Broadcasts get this long before the TCP search starts, and it repeats while nobody is found.
    SEARCH_DELAY_SECONDS = 6.0
    SEARCH_REPEAT_SECONDS = 60.0

    def __init__(
        self,
        data_dir: Path,
        *,
        store: SettingsStore | None = None,
        interfaces: Callable[[], list[Interface]] = list_interfaces,
        log_tail: LogTail | None = None,
        game_server: Callable[[HubRuntime], GameServer] | None = None,
        check_firewall: bool = True,
    ) -> None:
        self.data_dir = data_dir
        self.store = store or SettingsStore(data_dir)
        self.log_tail = log_tail or LogTail()
        self.auth = LocalAuth()
        self.bus = EventBus()
        self._list_interfaces = interfaces
        self._all_interfaces: list[Interface] = []
        self._check_firewall = check_firewall
        self.interfaces: list[Interface] = []
        self._wifi_paths: dict[str, Callable[[], None]] = {}
        self._wifi_lock = asyncio.Lock()
        self.firewall_rules: bool | None = None
        self.started_at = time.time()
        self.restart_required = False
        self._network_problem = ""
        self._tasks: list[asyncio.Task[None]] = []
        self._listeners: ListenerManager | None = None
        self._last_network: NetworkStatus | None = None

        settings = self.store.current
        self.registry = DeviceRegistry(settings.device.id, self.bus, settings.discovery.timeout_seconds)
        self.discovery = DiscoveryService(settings.discovery, self.registry, self.identity)
        self.client = PeerClient(self.registry, self.identity)
        self.scanner = SubnetScanner(self.client.introduce)
        self.messages = MessageService(self.client, self.bus)
        self.game_server = game_server(self) if game_server else GameServer(lambda: self.store.current.cs2, self.bus)
        self.sessions = SessionManager(
            self.identity, self.primary_ip, lambda: self.store.current.cs2, self.registry, self.client,
            self.game_server, self.bus,
        )  # fmt: skip
        self.receiver = FileReceiver(lambda: self.store.current.files, data_dir, self.bus)
        self.sender = FileSender(self.client, self.bus)
        self.links = PeerLinks(
            self.registry,
            self.client,
            lambda: [info.model_dump(mode="json") for info in self.sessions.announced()],
            self.sessions.update_remote,
            self.sessions.peer_presence,
        )
        self.bus.add_listener(self.links.handle_event)
        self.bus.add_listener(self._on_event)

    # Identity and network ---------------------------------------------------------------------

    @property
    def http_port(self) -> int:
        return self._listeners.port if self._listeners else self.store.current.network.http_port

    def identity(self) -> DeviceIdentity:
        device = self.store.current.device
        return DeviceIdentity(
            device_id=device.id,
            name=device.name,
            version=__version__,
            http_port=self.http_port,
            capabilities=CAPABILITIES,
        )

    def primary_ip(self) -> str | None:
        return self.interfaces[0].ip if self.interfaces else None

    def peer_allowed(self, ip: str) -> bool:
        """Peers must be on the same subnet, or have been added by the user."""
        return (is_on_link(ip, self.interfaces) or ip in self.store.current.discovery.static_peers
                or ip in self.discovery.direct_peers)

    def network_status(self) -> NetworkStatus:
        problems = [f"{name}: {text}" for name, text in self.discovery.errors.items()]
        if self._listeners is not None:
            problems += self._listeners.errors.values()
        if self._network_problem:
            problems.append(self._network_problem)
        if self.discovery.duplicate_id_at:
            problems.append(
                f"The PC at {self.discovery.duplicate_id_at} uses the same device ID, so the two cannot see each other. "
                "Close the app on one of them, delete config.json from its settings folder and start it again."
            )
        if not self.interfaces:
            problems.append("Not connected to a network. Join Wi-Fi or plug in a cable.")
        active = {interface.ip for interface in self.interfaces}
        listed = {interface.ip: interface for interface in [*self.interfaces, *self._all_interfaces]}
        return NetworkStatus(
            state="offline" if not self.interfaces else "degraded" if problems else "online",
            primary_ip=self.primary_ip(),
            interfaces=[
                InterfaceView(name=item.name, ip=item.ip, prefix=item.prefix, kind=item.kind, active=item.ip in active)
                for item in listed.values()
            ],
            http_port=self.http_port,
            discovery_port=self.store.current.discovery.port,
            problems=problems,
            firewall_rules=self.firewall_rules,
        )

    async def _refresh_interfaces(self) -> None:
        self._all_interfaces = await asyncio.to_thread(self._list_interfaces)
        available = select_interfaces(self.store.current.network, self._all_interfaces)
        if available == self.interfaces and self.discovery.active and not self.discovery.errors:
            return
        changed = available != self.interfaces
        if available[:1] != self.interfaces[:1]:
            self._close_wifi_paths()
        self.interfaces = available
        if self._listeners is not None:
            if changed:
                log.info("Network changed: %s", ", ".join(f"{i.name} {i.ip}" for i in available) or "offline")
                await self._listeners.update([item.ip for item in available])
            self.discovery.update_interfaces(available)
            self.discovery.query()
        self._publish_network()

    def _publish_network(self) -> None:
        status = self.network_status()
        if status != self._last_network:
            self._last_network = status
            self.bus.publish("network.updated", status)

    # Lifecycle --------------------------------------------------------------------------------

    async def start(self, app: object | None = None) -> None:
        """Start all services. Without ``app`` no network listener is opened (used by API tests)."""
        loop = asyncio.get_running_loop()
        self.log_tail.sink = lambda entry: loop.call_soon_threadsafe(self.bus.publish, "log", entry)
        await self._refresh_interfaces()
        if app is not None:
            network = self.store.current.network
            listeners = ListenerManager(app, network.http_port, network.http_port_attempts)
            await listeners.start([item.ip for item in self.interfaces])
            self._listeners = listeners
            if listeners.port != network.http_port:
                self._network_problem = (
                    f"Port {network.http_port} is in use, so port {listeners.port} is used until the next start."
                )
            self.links.start()
            await self.discovery.start(self.interfaces)
            self._tasks.append(asyncio.create_task(self._watch_network(), name="network-watch"))
            self._tasks.append(asyncio.create_task(self._search_while_alone(), name="tcp-search"))
        self._tasks.append(asyncio.create_task(self._housekeeping(), name="housekeeping"))
        if self._check_firewall:
            self._tasks.append(asyncio.create_task(self._read_firewall(), name="firewall-check"))
        await asyncio.to_thread(self.game_server.remove_stale_files)
        log.info("Hearth %s started as %r", __version__, self.store.current.device.name)

    async def stop(self) -> None:
        log.info("Shutting down")
        for task in self._tasks:
            task.cancel()
        await asyncio.gather(*self._tasks, return_exceptions=True)
        self._tasks.clear()
        for name, step in (
            ("sessions", self.sessions.close),
            ("game server", self.game_server.stop),
            ("sending", self.sender.close),
            ("receiving", self.receiver.close),
            ("discovery", self.discovery.stop),
            ("links", self.links.stop),
            ("client", self.client.close),
        ):
            try:
                await step()
            except Exception:
                log.exception("Stopping %s failed", name)
        if self._listeners is not None:
            await self._listeners.stop()
        self._close_wifi_paths()
        self.log_tail.sink = None
        log.info("Shutdown complete")

    async def _watch_network(self) -> None:
        while True:
            await asyncio.sleep(self.INTERFACE_POLL_SECONDS)
            try:
                await self._refresh_interfaces()
            except Exception:
                log.exception("Reading the network interfaces failed")

    async def search(self) -> None:
        """Look for hubs over TCP. All hubs of a network normally use the same configured port."""
        await asyncio.gather(*(self.client.introduce(ip, self.store.current.network.http_port)
                               for ip in self.discovery.direct_peers))
        await self.scanner.scan(self.interfaces, self.store.current.network.http_port)

    async def _search_while_alone(self) -> None:
        await asyncio.sleep(self.SEARCH_DELAY_SECONDS)
        while True:
            if not self.registry.all():
                try:
                    await self.search()
                except Exception:
                    log.exception("The TCP search failed")
            await asyncio.sleep(self.SEARCH_REPEAT_SECONDS)

    async def _housekeeping(self) -> None:
        while True:
            await asyncio.sleep(1.0)
            try:
                await self.receiver.tick()
                self.sessions.drop_absent_members()
                await self.sessions.check_room()
                self._publish_network()
            except Exception:
                log.exception("Housekeeping failed")

    async def _read_firewall(self) -> None:
        while True:
            self.firewall_rules = await asyncio.to_thread(rules_present)
            self._publish_network()
            await asyncio.sleep(60 if self.firewall_rules else 5)

    def _on_event(self, event_type: str, data: object) -> None:
        if event_type == "device.removed":
            self.sessions.device_removed(data["device_id"])  # type: ignore[index]

    # Settings and snapshot --------------------------------------------------------------------

    def settings_response(self) -> SettingsResponse:
        return SettingsResponse(
            settings=self.store.current, restart_required=self.restart_required, data_dir=str(self.data_dir)
        )

    async def update_settings(self, update: SettingsUpdate) -> SettingsResponse:
        if update.download_dir is not None:
            try:
                update.download_dir = str(validate_directory_setting(update.download_dir))
            except ValueError as exc:
                raise HubError(str(exc), code="invalid_directory", status_code=422) from exc
        if update.cs2_server_dir:
            probe = self.store.current.cs2.model_copy(update={"server_dir": update.cs2_server_dir})
            if await asyncio.to_thread(find_server, probe) is None:
                raise HubError(
                    "That folder does not contain game\\bin\\win64\\cs2.exe.", code="invalid_directory", status_code=422
                )
        if update.steamcmd_path and not Path(update.steamcmd_path).is_file():
            raise HubError("SteamCMD was not found at that path.", code="invalid_path", status_code=422)
        try:
            changed = self.store.apply(update)
        except ValueError as exc:
            raise HubError("These settings contradict each other. Check the discovery times.", status_code=422) from exc
        self.restart_required = self.restart_required or bool(changed & RESTART_FIELDS)
        self.discovery.settings = self.store.current.discovery.model_copy(update={"port": self.discovery.settings.port})
        self.registry.timeout_seconds = self.store.current.discovery.timeout_seconds
        if changed & {"interface_mode", "selected_interfaces"}:
            await self._refresh_interfaces()
        if "device_name" in changed:
            self.discovery.query()
        response = self.settings_response()
        self.bus.publish("settings.updated", response)
        self._publish_network()
        return response

    def _close_wifi_paths(self) -> None:
        self.discovery.direct_peers.clear()
        for close in self._wifi_paths.values():
            close()
        self._wifi_paths.clear()

    async def _allow_wifi_peer(self, ip: str) -> None:
        async with self._wifi_lock:
            if ip in self._wifi_paths:
                return
            adapter = self.interfaces[0] if self.interfaces else None
            if not adapter or adapter.kind != "wifi" or adapter.prefix != 32:
                raise HubError("Select a /32 Wi-Fi adapter in Settings.", status_code=409)
            if len(self._wifi_paths) >= 32:
                raise HubError("Too many direct peers. Restart Hearth to clear them.", status_code=409)
            game = self.store.current.cs2
            close = await asyncio.to_thread(open_wifi_path, adapter.ip, ip, self.http_port,
                                            self.discovery.settings.port, game.port, game.port_range_end)
            if self.interfaces[:1] != [adapter]:
                close()
                raise HubError("Wi-Fi changed. Check your IP and try again.", status_code=409)
            self._wifi_paths[ip] = close
            self.discovery.direct_peers.add(ip)

    async def probe(self, ip: str, remember: bool, direct_wifi: bool = False) -> None:
        """Contact one address directly, for networks where broadcasts do not work."""
        if not is_private_lan_address(ip) and not is_on_link(ip, self.interfaces):
            raise HubError("Enter a private address such as 192.168.1.20.", code="invalid_address", status_code=422)
        if ip in {item.ip for item in self.interfaces + self._all_interfaces}:
            raise HubError("That is the address of this PC.", code="invalid_address", status_code=422)
        if direct_wifi:
            await self._allow_wifi_peer(ip)
            self.discovery.probe(ip)
            await self.client.introduce(ip, self.store.current.network.http_port)
            return
        peers = self.store.current.discovery.static_peers
        if remember and ip not in peers:
            self.store.current.discovery.static_peers = [*peers, ip][-32:]
            self.store.save()
            self.discovery.settings.static_peers = self.store.current.discovery.static_peers
        self.discovery.probe(ip)

    def files(self) -> FilesResponse:
        transfers = sorted([*self.receiver.views(), *self.sender.views()], key=lambda view: -view.created_at)
        return FilesResponse(
            transfers=transfers,
            received=self.receiver.received(),
            download_dir=self.store.current.files.download_dir,
        )

    def snapshot(self) -> Snapshot:
        return Snapshot(
            device=self.identity(),
            network=self.network_status(),
            devices=self.registry.all(),
            sessions=self.sessions.views(),
            server=self.game_server.status,
            files=self.files(),
            messages=self.messages.all(),
            settings=self.settings_response(),
        )
