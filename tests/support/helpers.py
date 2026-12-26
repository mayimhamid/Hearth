"""Shared helpers for tests."""

from __future__ import annotations

import asyncio
import random
import socket
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

from backend.cs2.detect import EXECUTABLE, ServerInstallation

FAKE_SERVER = Path(__file__).with_name("fake_cs2_server.py")


async def until(condition: Callable[[], Any], timeout: float = 10.0) -> Any:
    """Wait for a condition to become true and return its value."""
    try:
        async with asyncio.timeout(timeout):
            while not (value := condition()):
                await asyncio.sleep(0.02)
            return value
    except TimeoutError:
        raise AssertionError("condition was not met in time") from None


def free_port(kind: int = socket.SOCK_STREAM, ip: str = "127.0.0.1") -> int:
    with socket.socket(socket.AF_INET, kind) as probe:
        probe.bind((ip, 0))
        return probe.getsockname()[1]


def free_game_port(count: int = 6) -> int:
    """First of ``count`` ports that are free for UDP and TCP.

    Stays below the dynamic range, where Hyper-V and others reserve blocks of TCP ports.
    """
    for _attempt in range(200):
        first = random.randrange(28000, 48000)
        opened = []
        try:
            for port in range(first, first + count):
                for kind in (socket.SOCK_DGRAM, socket.SOCK_STREAM):
                    probe = socket.socket(socket.AF_INET, kind)
                    opened.append(probe)
                    probe.bind(("127.0.0.1", port))
            return first
        except OSError:
            continue
        finally:
            for probe in opened:
                probe.close()
    raise RuntimeError("no free ports for the test")


def fake_installation(root: Path, monkeypatch) -> ServerInstallation:
    """A folder laid out like CS2, launching the stand-in server script. No real game involved."""
    executable = root / EXECUTABLE
    executable.parent.mkdir(parents=True)
    executable.write_bytes(b"")
    maps = root / "game" / "csgo" / "maps"
    maps.mkdir(parents=True)
    for name in ("de_dust2", "de_dust2_vanity", "de_mirage", "cs_office", "graphics_settings", "lobby_mapveto"):
        (maps / f"{name}.vpk").write_bytes(b"")
    cfg = root / "game" / "csgo" / "cfg"
    cfg.mkdir()
    monkeypatch.setenv("FAKE_CS2_CFG_DIR", str(cfg))
    return ServerInstallation(root, "test stand-in", command=(sys.executable, str(FAKE_SERVER)))
