"""Enumerates local IPv4 interfaces and decides which ones belong to the LAN."""

from __future__ import annotations

import ipaddress
import re
import socket
from collections.abc import Iterable
from dataclasses import dataclass

import psutil

from backend.config.settings import NetworkSettings

#: Adapter names that usually belong to virtual machines, containers or VPNs.
_VIRTUAL = re.compile(
    r"vethernet|vmware|vmnet|virtualbox|vbox|hyper-v|docker|wsl|\bvpn\b|openvpn|wireguard|tailscale"
    r"|zerotier|hamachi|radmin|\btap\b|\btun\b|bluetooth|loopback|pseudo|npcap",
    re.IGNORECASE,
)
_WIRELESS = re.compile(r"wi-?fi|wireless|wlan", re.IGNORECASE)
_PRIVATE_NETWORKS = tuple(
    ipaddress.IPv4Network(net) for net in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "169.254.0.0/16")
)


@dataclass(frozen=True)
class Interface:
    name: str
    ip: str
    prefix: int
    virtual: bool = False

    @property
    def network(self) -> ipaddress.IPv4Network:
        return ipaddress.IPv4Network(f"{self.ip}/{self.prefix}", strict=False)

    @property
    def broadcast(self) -> str:
        return str(self.network.broadcast_address)

    @property
    def link_local(self) -> bool:
        return ipaddress.IPv4Address(self.ip).is_link_local

    @property
    def kind(self) -> str:
        if self.virtual:
            return "virtual"
        return "wifi" if _WIRELESS.search(self.name) else "ethernet"


def is_private_lan_address(value: str) -> bool:
    """True for RFC 1918 and link-local IPv4 addresses. Public addresses are never used."""
    try:
        address = ipaddress.IPv4Address(value)
    except ValueError:
        return False
    return any(address in network for network in _PRIVATE_NETWORKS)


def list_interfaces() -> list[Interface]:
    """Every active, private IPv4 interface on this computer, most useful first."""
    stats = psutil.net_if_stats()
    found: list[Interface] = []
    for name, addresses in psutil.net_if_addrs().items():
        if name not in stats or not stats[name].isup:
            continue
        for address in addresses:
            if address.family != socket.AF_INET or not address.netmask or not is_private_lan_address(address.address):
                continue
            prefix = ipaddress.IPv4Network(f"0.0.0.0/{address.netmask}").prefixlen
            # Routed Wi-Fi may assign one host address and a separate gateway.
            if prefix <= 30 or (prefix == 32 and _WIRELESS.search(name) and not _VIRTUAL.search(name)):
                found.append(Interface(name, address.address, prefix, bool(_VIRTUAL.search(name))))
    return sorted(found, key=lambda item: (item.virtual, item.link_local, item.kind != "ethernet", item.name))


def select_interfaces(settings: NetworkSettings, available: Iterable[Interface] | None = None) -> list[Interface]:
    """Choose the interfaces the hub may use. The first one is treated as primary."""
    candidates = list(available) if available is not None else list_interfaces()
    if settings.interface_mode == "selected" and settings.selected_interfaces:
        wanted = set(settings.selected_interfaces)
        return [item for item in candidates if item.name in wanted]
    physical = [item for item in candidates if not item.virtual]
    return physical or candidates


def is_on_link(ip: str, interfaces: Iterable[Interface]) -> bool:
    """True when ``ip`` belongs to the subnet of one of the given interfaces."""
    try:
        address = ipaddress.IPv4Address(ip)
    except ValueError:
        return False
    return any(address in interface.network for interface in interfaces)
