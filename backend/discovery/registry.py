"""Tracks known devices, their addresses and when they were last heard from."""

from __future__ import annotations

import logging
import time
from collections.abc import Callable

from backend.models.devices import Device, DeviceIdentity, DeviceState
from backend.services.events import EventBus

log = logging.getLogger(__name__)


class DeviceRegistry:
    """One entry per device ID, no matter how many interfaces or packets it is seen through."""

    MAX_DEVICES = 256
    MAX_ADDRESSES = 8

    def __init__(
        self, own_id: str, bus: EventBus, timeout_seconds: float, clock: Callable[[], float] = time.time
    ) -> None:
        self.own_id = own_id
        self.timeout_seconds = timeout_seconds
        self._bus = bus
        self._clock = clock
        self._devices: dict[str, Device] = {}
        self._address_seen: dict[str, dict[str, float]] = {}

    def all(self) -> list[Device]:
        return sorted(self._devices.values(), key=lambda device: device.name.casefold())

    def get(self, device_id: str) -> Device | None:
        return self._devices.get(device_id)

    def knows_address(self, device_id: str, ip: str) -> bool:
        return ip in self._address_seen.get(device_id, {})

    def observe(self, identity: DeviceIdentity, ip: str) -> bool:
        """Record that a device was heard from ``ip``. Returns True for a newly seen device."""
        if identity.device_id == self.own_id:
            return False
        now = self._clock()
        device = self._devices.get(identity.device_id)
        if device is None:
            if len(self._devices) >= self.MAX_DEVICES:
                log.warning("Ignoring device %s: the device list is full", ip)
                return False
            device = Device(
                **identity.model_dump(include=set(DeviceIdentity.model_fields)),
                ip=ip,
                addresses=[ip],
                first_seen=now,
                last_seen=now,
            )
            self._devices[identity.device_id] = device
            self._address_seen[identity.device_id] = {ip: now}
            log.info("Discovered %s at %s:%s", device.name, ip, device.http_port)
            self._bus.publish("device.updated", device)
            return True

        seen = self._address_seen[identity.device_id]
        seen[ip] = now
        for old in [addr for addr, ts in seen.items() if now - ts > self.timeout_seconds]:
            del seen[old]
        while len(seen) > self.MAX_ADDRESSES:
            del seen[min(seen, key=seen.__getitem__)]
        before = device.model_dump(exclude={"last_seen"})
        for field in ("name", "version", "http_port", "capabilities"):
            setattr(device, field, getattr(identity, field))
        # Keep the current address while it is still being heard, so links do not flap.
        if device.ip not in seen:
            device.ip = ip
        device.addresses = sorted(seen)
        device.last_seen = now
        if device.model_dump(exclude={"last_seen"}) != before:
            self._bus.publish("device.updated", device)
        return False

    def touch(self, device_id: str, latency_ms: float | None = None) -> None:
        """Refresh a device that proved it is alive over its application connection."""
        device = self._devices.get(device_id)
        if device is None:
            return
        device.last_seen = self._clock()
        self._address_seen[device_id][device.ip] = device.last_seen
        if latency_ms is not None:
            device.latency_ms = round(latency_ms, 1)
            self._bus.publish("device.updated", device)

    def set_state(self, device_id: str, state: DeviceState, reason: str = "") -> None:
        device = self._devices.get(device_id)
        if device is None or (device.state == state and device.state_reason == reason):
            return
        log.info("%s is now %s%s", device.name, state.value, f" ({reason})" if reason else "")
        device.state, device.state_reason = state, reason
        if state is not DeviceState.CONNECTED:
            device.latency_ms = None
        self._bus.publish("device.updated", device)

    def try_next_address(self, device_id: str) -> None:
        """Switch to another live address after the current one refused a connection."""
        device = self._devices.get(device_id)
        if device is None or len(device.addresses) < 2:
            return
        index = device.addresses.index(device.ip) if device.ip in device.addresses else -1
        device.ip = device.addresses[(index + 1) % len(device.addresses)]

    def remove(self, device_id: str, reason: str) -> None:
        device = self._devices.pop(device_id, None)
        self._address_seen.pop(device_id, None)
        if device is not None:
            log.info("Removed %s: %s", device.name, reason)
            self._bus.publish("device.removed", {"device_id": device_id, "name": device.name, "reason": reason})

    def expire(self) -> list[str]:
        """Drop devices that have been silent for longer than the timeout."""
        cutoff = self._clock() - self.timeout_seconds
        stale = [device.device_id for device in self._devices.values() if device.last_seen < cutoff]
        for device_id in stale:
            self.remove(device_id, "no heartbeat")
        return stale
