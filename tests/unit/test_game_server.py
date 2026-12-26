"""Server process management against the stand-in server script (MOCK, not the real game)."""

from __future__ import annotations

import socket

import psutil
import pytest

from backend.config.settings import CS2Settings
from backend.cs2.config import CFG_NAME
from backend.cs2.server import GameServer, choose_port
from backend.errors import ConflictError, HubError
from backend.models.cs2 import GameServerConfig, ServerState
from backend.services.events import EventBus
from tests.support.helpers import fake_installation, free_game_port, until

IP = "127.0.0.1"


@pytest.fixture
def installation(tmp_path, monkeypatch):
    return fake_installation(tmp_path / "cs2", monkeypatch)


@pytest.fixture
async def server(installation):
    port = free_game_port()
    settings = CS2Settings(port=port, port_range_end=port + 5, ready_timeout_seconds=15)
    bus = EventBus()
    server = GameServer(lambda: settings, bus, lambda _settings: installation)
    server.POLL_SECONDS = 0.1
    server.MONITOR_SECONDS = 0.2
    server.STOP_GRACE_SECONDS = 1.0
    server.states = []
    server.notices = []
    server.settings = settings
    server.add_listener(lambda status: server.states.append(status.state))
    bus.add_listener(lambda kind, data: server.notices.append(data["message"]) if kind == "notification" else None)
    yield server
    await server.stop()


async def test_ready_is_only_reported_after_the_port_answers(server, installation, monkeypatch):
    monkeypatch.setenv("FAKE_CS2_DELAY", "0.8")
    await server.start(GameServerConfig(server_name="Test LAN"), IP, "s1")
    assert server.status.state is ServerState.STARTING
    assert (installation.cfg_dir / CFG_NAME).exists()
    await until(lambda: server.status.state is ServerState.READY)
    assert server.status.ready_at - server.status.started_at >= 0.8
    pid = server.status.pid
    await server.stop()
    assert server.status.state is ServerState.STOPPED
    assert not psutil.pid_exists(pid)
    assert not (installation.cfg_dir / CFG_NAME).exists(), "passwords must not stay on disk"
    assert [s for i, s in enumerate(server.states) if i == 0 or s != server.states[i - 1]] == [
        ServerState.STARTING, ServerState.READY, ServerState.STOPPING, ServerState.STOPPED,
    ]  # fmt: skip


@pytest.mark.parametrize("offline", [False, True])
async def test_steam_sign_in_follows_what_the_server_says(server, monkeypatch, offline):
    if offline:
        monkeypatch.setenv("FAKE_CS2_NO_STEAM", "1")
    await server.start(GameServerConfig(), IP, "s1")
    await until(lambda: server.status.steam_signed_in is not None)
    assert server.status.steam_signed_in is not offline


async def test_silent_server_never_becomes_ready(server, monkeypatch):
    monkeypatch.setenv("FAKE_CS2_SILENT", "1")
    server.settings.ready_timeout_seconds = 5
    server._settings = lambda: server.settings.model_copy(update={"ready_timeout_seconds": 3})
    await server.start(GameServerConfig(), IP, "s1")
    pid = server.status.pid
    await until(lambda: server.status.state is ServerState.FAILED)
    assert ServerState.READY not in server.states
    assert "did not become ready" in server.status.detail
    assert not psutil.pid_exists(pid)


async def test_crash_is_reported_with_exit_code(server, monkeypatch):
    monkeypatch.setenv("FAKE_CS2_CRASH", "1.5")
    await server.start(GameServerConfig(), IP, "s1")
    await until(lambda: server.status.state is ServerState.FAILED)
    assert "exit code 3" in server.status.detail and "simulated crash" in server.status.detail
    assert server.notices, "the user must be told"


async def test_server_that_ignores_quit_is_ended(server, monkeypatch):
    monkeypatch.setenv("FAKE_CS2_STUBBORN", "1")
    await server.start(GameServerConfig(), IP, "s1")
    await until(lambda: server.status.state is ServerState.READY)
    processes = [psutil.Process(server.status.pid), *psutil.Process(server.status.pid).children(recursive=True)]
    await server.stop()
    assert not any(process.is_running() for process in processes)


async def test_stop_while_starting(server, monkeypatch):
    monkeypatch.setenv("FAKE_CS2_DELAY", "30")
    await server.start(GameServerConfig(), IP, "s1")
    await server.stop()
    assert server.status.state is ServerState.STOPPED and ServerState.READY not in server.states


async def test_second_start_is_refused(server):
    await server.start(GameServerConfig(), IP, "s1")
    with pytest.raises(ConflictError, match="already running"):
        await server.start(GameServerConfig(), IP, "s2")


async def test_busy_port_moves_to_the_next_one_and_says_so(server):
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as blocker:
        blocker.bind((IP, server.settings.port))
        await server.start(GameServerConfig(), IP, "s1")
        assert server.status.port > server.settings.port
        assert any(str(server.settings.port) in notice for notice in server.notices)
        await until(lambda: server.status.state is ServerState.READY)


def test_all_ports_busy_is_an_error():
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as blocker:
        blocker.bind((IP, 0))
        port = blocker.getsockname()[1]
        with pytest.raises(ConflictError, match="in use"):
            choose_port(IP, port, port)


async def test_missing_installation_and_map_are_refused(server):
    with pytest.raises(HubError, match="not installed"):
        await server.start(GameServerConfig(map="de_nuke"), IP, "s1")
    server._locate = lambda _settings: None
    with pytest.raises(ConflictError, match="No CS2 server installation"):
        await server.start(GameServerConfig(), IP, "s1")
    assert server.status.state is ServerState.STOPPED


async def test_players_come_from_the_server_and_secrets_stay_out_of_the_log(server, tmp_path, monkeypatch):
    players = tmp_path / "players.json"
    players.write_text('[["Sam", "192.168.1.20"]]', encoding="utf-8")
    monkeypatch.setenv("FAKE_CS2_PLAYERS", str(players))
    await server.start(GameServerConfig(), IP, "s1")
    await until(lambda: server.status.players)
    assert (server.status.players[0].name, server.status.players[0].address) == ("Sam", "192.168.1.20")
    log = "\n".join(line["text"] for line in server.log_tail())
    assert "rcon password is [hidden]" in log
    assert "GetNumberOfConsoleInputEvents" not in log
