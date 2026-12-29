"""Interface selection on computers with VPN and virtual adapters."""

from backend.config.settings import NetworkSettings
from backend.discovery.scanner import neighbours
from backend.networking.interfaces import Interface, is_on_link, is_private_lan_address, list_interfaces, select_interfaces

WIFI = Interface("Wi-Fi", "172.20.10.4", 28)
VMWARE = Interface("VMware Network Adapter VMnet8", "192.168.37.1", 24, virtual=True)


def test_auto_mode_skips_virtual_adapters():
    assert select_interfaces(NetworkSettings(), [WIFI, VMWARE]) == [WIFI]


def test_auto_mode_falls_back_when_only_virtual_adapters_exist():
    assert select_interfaces(NetworkSettings(), [VMWARE]) == [VMWARE]


def test_selected_mode_uses_only_the_chosen_adapters():
    settings = NetworkSettings(interface_mode="selected", selected_interfaces=[VMWARE.name])
    assert select_interfaces(settings, [WIFI, VMWARE]) == [VMWARE]


def test_broadcast_uses_the_real_netmask():
    assert WIFI.broadcast == "172.20.10.15"


def test_private_address_rules():
    assert all(is_private_lan_address(ip) for ip in ("10.0.0.1", "172.31.0.1", "192.168.1.1", "169.254.3.4"))
    assert not any(is_private_lan_address(ip) for ip in ("8.8.8.8", "198.18.0.1", "127.0.0.1", "172.32.0.1", "x", ""))


def test_tcp_search_stays_in_the_neighbourhood():
    assert len(neighbours(Interface("Wi-Fi", "10.1.2.3", 8))) == 253, "a huge company subnet is not swept"
    small = neighbours(WIFI)
    assert len(small) == 13 and WIFI.ip not in small and "172.20.10.15" not in small


def test_on_link_check():
    assert is_on_link("172.20.10.9", [WIFI])
    assert not is_on_link("172.20.10.99", [WIFI])
    assert not is_on_link("not-an-ip", [WIFI])


def test_real_enumeration_returns_only_private_addresses():
    assert all(is_private_lan_address(item.ip) and (item.prefix <= 30 or (item.kind == "wifi" and item.prefix == 32))
               for item in list_interfaces())


def test_routed_wifi_is_selected_without_broadcast_or_neighbours(monkeypatch):
    import socket
    from types import SimpleNamespace

    import psutil

    def address(ip):
        return SimpleNamespace(family=socket.AF_INET, netmask="255.255.255.255", address=ip)

    adapters = {"Wi-Fi": [address("192.168.50.10")], "Test VPN": [address("10.1.2.3")]}
    monkeypatch.setattr(psutil, "net_if_addrs", lambda: adapters)
    monkeypatch.setattr(psutil, "net_if_stats", lambda: {name: SimpleNamespace(isup=True) for name in adapters})
    wifi = Interface("Wi-Fi", "192.168.50.10", 32)
    assert select_interfaces(NetworkSettings()) == [wifi]
    assert not neighbours(wifi)
    assert not is_on_link("192.168.50.11", [wifi])
