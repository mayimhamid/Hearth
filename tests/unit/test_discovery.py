"""Device discovery, expiry and packet validation."""

from __future__ import annotations

import json
import socket

import pytest

from backend.config.settings import DiscoverySettings
from backend.discovery.registry import DeviceRegistry
from backend.discovery.service import DiscoveryService
from backend.models.devices import DeviceIdentity, DeviceState
from backend.networking.interfaces import Interface
from backend.services.events import EventBus
from tests.support.helpers import until

OWN, PEER = "a" * 32, "b" * 32
LAN = Interface("Ethernet", "192.168.50.10", 24)


def identity(device_id: str = PEER, name: str = "PC B", port: int = 8765) -> DeviceIdentity:
    return DeviceIdentity(device_id=device_id, name=name, version="1.0.0", http_port=port, capabilities=["files"])


def packet(kind: str = "announce", device_id: str = PEER, **extra: object) -> bytes:
    fields = {**identity().model_dump(), "device_id": device_id, **extra}
    return json.dumps({"magic": "LGH1", "type": kind, **fields}).encode()


class Clock:
    now = 1000.0

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def clock() -> Clock:
    return Clock()


@pytest.fixture
def events() -> list[tuple[str, object]]:
    return []


@pytest.fixture
def registry(clock: Clock, events: list) -> DeviceRegistry:
    bus = EventBus()
    bus.add_listener(lambda kind, data: events.append((kind, data)))
    return DeviceRegistry(OWN, bus, timeout_seconds=12, clock=clock)


@pytest.fixture
def service(registry: DeviceRegistry) -> DiscoveryService:
    service = DiscoveryService(DiscoverySettings(static_peers=["10.1.2.3"]), registry, lambda: identity(OWN, "PC A"))
    service._interfaces = [LAN]
    return service


def test_announce_adds_device_with_source_address(service, registry):
    service.handle_datagram(packet(ip="1.2.3.4"), "192.168.50.20")
    device = registry.get(PEER)
    assert device.ip == "192.168.50.20", "the claimed address must not be trusted"
    assert (device.name, device.version, device.capabilities) == ("PC B", "1.0.0", ["files"])
    assert device.state is DeviceState.DISCOVERED


def test_same_device_on_two_interfaces_is_listed_once(service, registry):
    service._interfaces = [LAN, Interface("Wi-Fi", "192.168.60.10", 24)]
    service.handle_datagram(packet(), "192.168.50.20")
    service.handle_datagram(packet(), "192.168.60.20")
    assert len(registry.all()) == 1
    assert registry.get(PEER).addresses == ["192.168.50.20", "192.168.60.20"]
    assert registry.get(PEER).ip == "192.168.50.20", "a working address must not flap"


def test_own_packets_are_ignored(service, registry):
    service.handle_datagram(packet(device_id=OWN), LAN.ip)
    assert registry.all() == [] and service.duplicate_id_at is None


def test_a_copied_device_id_is_reported(service, registry):
    service.handle_datagram(packet(device_id=OWN), "192.168.50.20")
    assert registry.all() == [] and service.duplicate_id_at == "192.168.50.20"


@pytest.mark.parametrize(
    "data",
    [
        b"",
        b"not json",
        b"[]",
        b"\xff\xfe\x00",
        packet(magic="OTHER"),
        packet(device_id="../../etc"),
        packet(http_port=0),
        packet(name="x" * 200),
        packet(name="\x00\x01"),
        packet(kind="execute"),
        packet(ip="x" * 2000),
    ],
)
def test_malformed_packets_are_ignored(service, registry, data):
    service.handle_datagram(data, "192.168.50.20")
    assert registry.all() == []


def test_packets_from_outside_the_lan_are_ignored(service, registry):
    service.handle_datagram(packet(), "8.8.8.8")
    service.handle_datagram(packet(), "192.168.99.5")
    assert registry.all() == []
    service.handle_datagram(packet(), "10.1.2.3")
    assert registry.get(PEER) is not None, "a manually added peer on another subnet is allowed"


def test_silent_device_expires_after_timeout(registry, clock, events):
    registry.observe(identity(), "192.168.50.20")
    clock.now += 11
    assert registry.expire() == []
    clock.now += 2
    assert registry.expire() == [PEER]
    assert registry.all() == []
    assert events[-1][0] == "device.removed"


def test_live_connection_prevents_expiry(registry, clock):
    registry.observe(identity(), "192.168.50.20")
    clock.now += 11
    registry.touch(PEER, latency_ms=1.23)
    clock.now += 11
    assert registry.expire() == []
    assert registry.get(PEER).latency_ms == 1.2


def test_goodbye_only_counts_from_a_known_address(service, registry):
    service.handle_datagram(packet(), "192.168.50.20")
    service.handle_datagram(packet("goodbye"), "192.168.50.66")
    assert registry.get(PEER) is not None
    service.handle_datagram(packet("goodbye"), "192.168.50.20")
    assert registry.get(PEER) is None


def test_unchanged_heartbeats_do_not_spam_events(registry, events):
    for _ in range(5):
        registry.observe(identity(), "192.168.50.20")
    assert [kind for kind, _ in events] == ["device.updated"]


def test_address_changes_when_old_one_goes_silent(registry, clock):
    registry.observe(identity(), "192.168.50.20")
    clock.now += 13
    registry.observe(identity(), "192.168.50.21")
    assert registry.get(PEER).ip == "192.168.50.21"


def _free_udp_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


async def test_two_services_find_each_other_over_real_udp_broadcast():
    port = _free_udp_port()
    settings = DiscoverySettings(port=port, interval_seconds=0.2, timeout_seconds=1)
    registries, services = [], []
    for device_id, name, ip in ((OWN, "PC A", "127.0.0.2"), (PEER, "PC B", "127.0.0.3")):
        registry = DeviceRegistry(device_id, EventBus(), timeout_seconds=1)
        service = DiscoveryService(settings, registry, lambda i=device_id, n=name: identity(i, n))
        await service.start([Interface(f"test-{ip}", ip, 8)])
        registries.append(registry)
        services.append(service)
    try:
        await until(lambda: registries[0].get(PEER) and registries[1].get(OWN))
        assert registries[0].get(PEER).ip == "127.0.0.3"
        assert registries[1].get(OWN).ip == "127.0.0.2"
        await services[1].stop()
        await until(lambda: registries[0].get(PEER) is None)
    finally:
        for service in services:
            await service.stop()


async def test_port_conflict_is_reported_not_raised():
    port = _free_udp_port()
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as blocker:
        blocker.bind(("127.0.0.2", port))
        registry = DeviceRegistry(OWN, EventBus(), timeout_seconds=12)
        service = DiscoveryService(DiscoverySettings(port=port), registry, lambda: identity(OWN))
        await service.start([Interface("test", "127.0.0.2", 8)])
        assert not service.active
        assert str(port) in service.errors["test"]
        await service.stop()


