"""Finds hubs over TCP on networks that drop broadcasts, which many company access points do.

Broadcast discovery stays the normal way. This only asks the hub port of the neighbours in this PC's own
subnet, at most 254 addresses per adapter, and never leaves the local network.
"""

from __future__ import annotations

import asyncio
import ipaddress
import logging
from collections.abc import Awaitable, Callable, Iterable

from backend.networking.interfaces import Interface

log = logging.getLogger(__name__)

CONCURRENCY = 64
CONNECT_TIMEOUT = 0.8


def neighbours(interface: Interface) -> list[str]:
    """Addresses to try. In a larger subnet only the /24 around this PC is searched."""
    prefix = max(interface.prefix, 24)
    network = ipaddress.IPv4Network(f"{interface.ip}/{prefix}", strict=False)
    return [str(host) for host in network.hosts() if str(host) != interface.ip]


async def _is_open(ip: str, port: int) -> bool:
    try:
        async with asyncio.timeout(CONNECT_TIMEOUT):
            _reader, writer = await asyncio.open_connection(ip, port)
    except (OSError, TimeoutError):
        return False
    writer.close()
    return True


class SubnetScanner:
    def __init__(self, introduce: Callable[[str, int], Awaitable[bool]]) -> None:
        self._introduce = introduce
        self._running = asyncio.Lock()

    async def scan(self, interfaces: Iterable[Interface], port: int) -> int:
        """Try every neighbour once and return how many hubs answered. Overlapping calls share one scan."""
        if self._running.locked():
            async with self._running:
                return 0
        async with self._running:
            gate = asyncio.Semaphore(CONCURRENCY)

            async def check(ip: str) -> bool:
                async with gate:
                    return await _is_open(ip, port) and await self._introduce(ip, port)

            addresses = dict.fromkeys(ip for interface in interfaces for ip in neighbours(interface))
            found = sum(await asyncio.gather(*(check(ip) for ip in addresses)))
            log.info("Searched %s addresses over TCP, %s answered", len(addresses), found)
            return found
