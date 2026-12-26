"""Runs the GENUINE CS2 dedicated server installed on this PC. Nothing here is mocked except Steam's client.

Opt in with ``pytest --real-cs2``. The server is bound to this PC's LAN address, protected by a random
password, and stopped again after about a minute. No human player takes part, so an actual match over
two PCs still has to be checked by hand (docs/TESTING.md).
"""

from __future__ import annotations

import asyncio
import secrets

import psutil
import pytest

from backend.config.settings import AppSettings, SettingsStore
from backend.cs2.a2s import query_info
from backend.cs2.config import CFG_NAME
from backend.cs2.detect import find_server, find_steam
from backend.networking.interfaces import select_interfaces
from backend.runtime import HubRuntime
from backend.models.cs2 import GameServerConfig, GameMode
from backend.models.sessions import SessionCreate
from tests.support.helpers import until

pytestmark = pytest.mark.real_cs2
MIN_FREE_MEMORY = 1800 << 20


async def test_real_dedicated_server_lifecycle(tmp_path):
    if psutil.virtual_memory().available < MIN_FREE_MEMORY:
        pytest.skip("not enough free memory to start CS2 safely")
    store = SettingsStore(tmp_path, AppSettings())
    installation = find_server(store.current.cs2)
    if installation is None or find_steam() is None:
        pytest.skip("CS2 is not installed on this PC")
    runtime = HubRuntime(tmp_path, store=store, check_firewall=False)
    runtime.interfaces = select_interfaces(store.current.network)[:1]
    if not runtime.interfaces:
        pytest.skip("this PC is not connected to a network")
    before = {p.pid for p in psutil.process_iter(["name"]) if (p.info["name"] or "").lower() == "cs2.exe"}
    password = secrets.token_hex(8)
    config = GameServerConfig(
        server_name="LGH integration test", map="de_mirage", mode=GameMode.WINGMAN, max_players=4, game_password=password
    )
    server = runtime.game_server
    try:
        session = await runtime.sessions.create(SessionCreate(name="Real server test", server=config))
        assert session.state == "server_starting" and not session.announced
        await until(lambda: server.status.state in ("ready", "failed"), 90)
        assert server.status.state == "ready", server.status.detail

        view = runtime.sessions.views()[0]
        ip = runtime.primary_ip()
        assert view.announced and view.connection.verified
        assert view.connection.command == f"password {password}; connect {ip}:{server.status.port}"
        info = await asyncio.to_thread(query_info, ip, server.status.port, 2.0)
        assert (info.name, info.map, info.app_id, info.max_players) == ("LGH integration test", "de_mirage", 730, 4)

        assert await asyncio.to_thread(server._rcon.execute, "sv_password") == f"sv_password = {password}\n"
        assert "sv_lan = true" in await asyncio.to_thread(server._rcon.execute, "sv_lan")
        assert "game_mode = 2" in await asyncio.to_thread(server._rcon.execute, "game_mode")
        assert "bot_quota = 0" in await asyncio.to_thread(server._rcon.execute, "bot_quota")
        await until(lambda: server.status.players is not None, 15)
        await until(lambda: server.status.bots == 0, 15)
        assert server.status.players == []
        output = "\n".join(line["text"] for line in server.log_tail(2000))
        assert "Network socket 'server' opened" in output and password not in output
        assert not [line for line in output.splitlines() if "Unknown command 'bot_" in line]

        pid = server.status.pid
        await runtime.sessions.delete(session.id)
        assert server.status.state == "stopped" and not psutil.pid_exists(pid)
        assert not (installation.cfg_dir / CFG_NAME).exists()
    finally:
        await server.stop()
        await runtime.client.close()
    after = {p.pid for p in psutil.process_iter(["name"]) if (p.info["name"] or "").lower() == "cs2.exe"}
    assert after == before, "no other CS2 process may be touched or left behind"
