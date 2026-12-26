"""Runs and supervises one CS2 dedicated server process.

"Ready" is only reported when all of these hold at the same time: our process is alive, that same
process owns the UDP port, and the port answers an A2S_INFO query with the configured server name.
"""

from __future__ import annotations

import asyncio
import logging
import secrets
import socket
import subprocess
import sys
import threading
import time
from collections import deque
from collections.abc import Callable
from typing import Any

import psutil

from backend.config.settings import CS2Settings
from backend.cs2 import config as server_config
from backend.cs2.a2s import QueryError, ServerInfo, query_info
from backend.cs2.detect import ServerInstallation, find_server
from backend.cs2.rcon import RconClient, RconError, parse_players
from backend.cs2.winjob import ProcessJob
from backend.errors import ConflictError, HubError
from backend.models.cs2 import GameServerConfig, ServerState, ServerStatus
from backend.services.events import EventBus

log = logging.getLogger(__name__)

LOG_LINES = 2000
#: Printed on every server tick when the server has no interactive console. It carries no information.
_CONSOLE_NOISE = b"!GetNumberOfConsoleInputEvents"
#: Printed many times per second when the PC is short of time. It would push everything useful out of the log.
_FRAME_NOISE = b"UNEXPECTED LONG FRAME DETECTED"
#: The server's own words about its Steam sign-in. The ``steamid`` in ``status`` cannot be used: with
#: ``sv_lan 1`` it stays empty even after a successful sign-in.
_SIGNED_IN = ("Gameserver logged on to Steam", "logged on to Steam, assigned identity")
_NOT_SIGNED_IN = ("We're not logged into Steam", "Failed to connect to Steam", "Unable to determine local identity")
#: A sign-in normally takes a few seconds after the map has loaded.
SIGN_IN_SECONDS = 40.0


def udp_port_users(port: int) -> list[str]:
    """Names of the processes that use a UDP port on any address."""
    users = []
    for connection in psutil.net_connections(kind="udp"):
        if connection.laddr and connection.laddr.port == port:
            try:
                users.append(psutil.Process(connection.pid).name() if connection.pid else "another program")
            except psutil.Error:
                users.append("another program")
    return users


def _tcp_port_free(ip: str, port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        try:
            probe.bind((ip, port))
        except OSError:
            return False
    return True


def choose_port(ip: str, first: int, last: int) -> tuple[int, str | None]:
    """Return the first free game port and, if it is not the preferred one, the reason why.

    CS2 can start on a port that a running CS2 client already uses, which leaves two programs
    sharing it. Checking every UDP user first avoids that.
    """
    reason = None
    for port in range(first, last + 1):
        users = udp_port_users(port)
        if not users and _tcp_port_free(ip, port):
            return port, reason
        if port == first:
            reason = f"Port {first} is used by {users[0] if users else 'another program'}"
    raise ConflictError(
        f"All game ports from {first} to {last} are in use. Close the programs using them or change the CS2 port "
        "in Settings.",
        code="port_conflict",
    )


def _process_tree(pid: int) -> list[psutil.Process]:
    try:
        process = psutil.Process(pid)
        return [process, *process.children(recursive=True)]
    except psutil.Error:
        return []


def _owns_udp_port(pid: int, port: int) -> bool:
    for process in _process_tree(pid):
        try:
            if any(conn.laddr and conn.laddr.port == port for conn in process.net_connections(kind="udp")):
                return True
        except psutil.Error:
            continue
    return False


class GameServer:
    """Start, monitor and stop the dedicated server. All methods run on the event loop."""

    POLL_SECONDS = 1.0
    MONITOR_SECONDS = 4.0
    STOP_GRACE_SECONDS = 12.0

    def __init__(
        self,
        settings: Callable[[], CS2Settings],
        bus: EventBus,
        locate: Callable[[CS2Settings], ServerInstallation | None] = find_server,
    ) -> None:
        self._settings = settings
        self._bus = bus
        self._locate = locate
        self.status = ServerStatus()
        self._listeners: list[Callable[[ServerStatus], None]] = []
        self._process: subprocess.Popen[bytes] | None = None
        self._job: ProcessJob | None = None
        self._installation: ServerInstallation | None = None
        self._rcon: RconClient | None = None
        self._bots_allowed = True
        #: What the server last said about its Steam sign-in, or None while it has said nothing.
        self._signed_in: bool | None = None
        self._supervisor: asyncio.Task[None] | None = None
        self._lock = asyncio.Lock()
        self._lines: deque[dict[str, Any]] = deque(maxlen=LOG_LINES)
        self._pending_lines: list[dict[str, Any]] = []
        self._lines_lock = threading.Lock()
        self._secrets: tuple[str, ...] = ()

    # Public API -------------------------------------------------------------------------------

    def add_listener(self, listener: Callable[[ServerStatus], None]) -> None:
        self._listeners.append(listener)

    @property
    def running(self) -> bool:
        return self.status.state in (ServerState.STARTING, ServerState.READY, ServerState.STOPPING)

    def remove_stale_files(self) -> None:
        """Blocking. Clean up after a hub that crashed while its server was running."""
        installation = self._locate(self._settings())
        if installation is not None:
            server_config.remove_stale_cfgs(installation.cfg_dir)

    def log_tail(self, limit: int = 500) -> list[dict[str, Any]]:
        with self._lines_lock:
            return list(self._lines)[-limit:]

    async def start(self, config: GameServerConfig, ip: str, session_id: str) -> None:
        """Launch the process and return. Readiness is reported later through the status."""
        async with self._lock:
            if self.running:
                raise ConflictError("A game server is already running on this PC.", code="server_running")
            settings = self._settings()
            installation = await asyncio.to_thread(self._locate, settings)
            if installation is None:
                raise ConflictError(
                    "No CS2 server installation was found. Open the CS2 Server page for installation steps.",
                    code="cs2_server_missing",
                )
            maps = await asyncio.to_thread(installation.maps)
            if config.map not in maps:
                raise HubError(f"The map {config.map} is not installed.", code="map_not_installed", status_code=422)
            port, moved = await asyncio.to_thread(choose_port, ip, settings.port, settings.port_range_end)
            if moved:
                log.warning("%s", moved)
                self._bus.notify("info", f"Port {settings.port} is in use, so the server uses port {port}.")

            rcon_password = secrets.token_urlsafe(24)
            self._secrets = tuple(value for value in (rcon_password, config.game_password) if value)
            with self._lines_lock:
                self._lines.clear()
            try:
                await asyncio.to_thread(server_config.write_cfg, installation.cfg_dir, config, rcon_password)
                process = await asyncio.to_thread(self._spawn, installation, config, ip, port)
            except OSError as exc:
                await asyncio.to_thread(server_config.remove_cfg, installation.cfg_dir)
                log.exception("The CS2 server could not be started")
                raise HubError(
                    f"Windows could not start the CS2 server: {exc.strerror or exc}",
                    code="server_start_failed",
                    status_code=500,
                ) from exc
            self._installation = installation
            self._process = process
            self._job = ProcessJob(process)
            self._rcon = RconClient(ip, port, rcon_password)
            self._bots_allowed = config.bots
            self._signed_in = None
            threading.Thread(target=self._read_output, args=(process,), name="cs2-output", daemon=True).start()
            self._set_status(
                ServerStatus(
                    state=ServerState.STARTING,
                    detail="Loading the game server",
                    session_id=session_id,
                    pid=process.pid,
                    ip=ip,
                    port=port,
                    server_name=config.server_name,
                    map=config.map,
                    mode=config.mode,
                    max_players=config.max_players,
                    started_at=time.time(),
                )
            )
            log.info("Started the CS2 server on %s:%s (pid %s, %s)", ip, port, process.pid, installation.source)
            self._supervisor = asyncio.create_task(
                self._supervise(process, settings.ready_timeout_seconds), name="cs2-supervisor"
            )

    async def stop(self) -> None:
        """Ask the server to quit, then end the process if it does not."""
        async with self._lock:
            process, supervisor = self._process, self._supervisor
            if process is None:
                return
            if supervisor is not None:
                supervisor.cancel()
                await asyncio.gather(supervisor, return_exceptions=True)
            if process.poll() is None:
                self._update(state=ServerState.STOPPING, detail="Shutting down", responding=False)
                await self._shut_down(process)
            await self._cleanup()
            log.info("The CS2 server has stopped")
            self._set_status(ServerStatus(state=ServerState.STOPPED, session_id=self.status.session_id))

    # Process handling -------------------------------------------------------------------------

    @staticmethod
    def _spawn(
        installation: ServerInstallation, config: GameServerConfig, ip: str, port: int
    ) -> subprocess.Popen[bytes]:
        flags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
        return subprocess.Popen(
            [*installation.launch_command, *server_config.launch_arguments(config, ip, port)],
            cwd=installation.executable.parent,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            creationflags=flags,
        )

    def _read_output(self, process: subprocess.Popen[bytes]) -> None:
        assert process.stdout is not None
        with process.stdout:
            for raw in process.stdout:
                if _CONSOLE_NOISE in raw or _FRAME_NOISE in raw:
                    continue
                text = "".join(ch for ch in raw.decode("utf-8", "replace") if ch.isprintable() or ch == "\t").rstrip()
                for secret in self._secrets:
                    text = text.replace(secret, "[hidden]")
                if not text:
                    continue
                if any(words in text for words in _SIGNED_IN):
                    self._signed_in = True
                elif any(words in text for words in _NOT_SIGNED_IN):
                    self._signed_in = False
                entry = {"ts": time.time(), "text": text[:1000]}
                with self._lines_lock:
                    self._lines.append(entry)
                    self._pending_lines.append(entry)

    def _flush_lines(self) -> None:
        with self._lines_lock:
            lines, self._pending_lines = self._pending_lines, []
        if lines:
            self._bus.publish("server.log", {"lines": lines[-LOG_LINES:]})

    async def _shut_down(self, process: subprocess.Popen[bytes]) -> None:
        if self._rcon is not None:
            try:
                await asyncio.to_thread(self._rcon.execute, "quit", False)
                await asyncio.to_thread(process.wait, self.STOP_GRACE_SECONDS)
                return
            except RconError as exc:
                log.info("The server did not accept the quit command: %s", exc)
            except subprocess.TimeoutExpired:
                log.warning("The server ignored the quit command")
        tree = _process_tree(process.pid)
        for owned in reversed(tree):
            try:
                owned.kill()
            except psutil.Error:
                continue
        # Children can outlive their parent for a moment. Stopped has to mean that all of them are gone.
        await asyncio.to_thread(psutil.wait_procs, tree, 10)
        try:
            await asyncio.to_thread(process.wait, 10)
        except subprocess.TimeoutExpired:
            log.error("The CS2 server process %s could not be ended", process.pid)

    async def _cleanup(self) -> None:
        self._flush_lines()
        if self._job is not None:
            self._job.close()
        if self._installation is not None:
            await asyncio.to_thread(server_config.remove_cfg, self._installation.cfg_dir)
        self._process = self._job = self._rcon = self._supervisor = self._installation = None

    # Supervision ------------------------------------------------------------------------------

    async def _supervise(self, process: subprocess.Popen[bytes], ready_timeout: float) -> None:
        try:
            if await self._wait_until_ready(process, ready_timeout):
                await self._monitor(process)
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("Server supervision failed")
            await self._fail(process, "An internal error interrupted server monitoring. See the Logs page.")

    async def _wait_until_ready(self, process: subprocess.Popen[bytes], timeout: float) -> bool:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            self._flush_lines()
            if process.poll() is not None:
                await self._fail(process, self._exit_reason(process))
                return False
            info = await self._verified_info(process)
            if info is not None:
                await self._remove_unwanted_bots()
                self._update(
                    state=ServerState.READY,
                    detail="Accepting players",
                    responding=True,
                    ready_at=time.time(),
                )
                log.info("The CS2 server is ready on %s:%s", self.status.ip, self.status.port)
                return True
            await asyncio.sleep(self.POLL_SECONDS)
        await self._fail(process, f"The server did not become ready within {timeout:.0f} seconds.")
        return False

    async def _verified_info(self, process: subprocess.Popen[bytes]) -> ServerInfo | None:
        ip, port = self.status.ip, self.status.port
        if ip is None or port is None or not await asyncio.to_thread(_owns_udp_port, process.pid, port):
            return None
        try:
            info = await asyncio.to_thread(query_info, ip, port, 1.0)
        except QueryError:
            return None
        return info if info.name == self.status.server_name else None

    async def _monitor(self, process: subprocess.Popen[bytes]) -> None:
        misses = 0
        next_check = 0.0
        while True:
            self._flush_lines()
            if process.poll() is not None:
                await self._fail(process, self._exit_reason(process))
                return
            if time.monotonic() >= next_check:
                info = await self._verified_info(process)
                misses = 0 if info else misses + 1
                changes: dict[str, Any] = {}
                if info:
                    changes = {"responding": True, "map": info.map, "detail": "Accepting players"}
                    changes["steam_signed_in"] = self._sign_in_state()
                    changes.update(await self._read_players())
                elif misses >= 3:
                    changes = {"responding": False, "detail": "Running, but not answering queries", "players": None}
                self._update(**changes)
                next_check = time.monotonic() + self.MONITOR_SECONDS
            await asyncio.sleep(min(self.POLL_SECONDS, self.MONITOR_SECONDS))

    def _sign_in_state(self) -> bool | None:
        if self._signed_in is None and time.time() - (self.status.ready_at or time.time()) > SIGN_IN_SECONDS:
            return False
        return self._signed_in

    async def _read_players(self) -> dict[str, Any]:
        """Player details come from the server itself, never from what clients claim."""
        if self._rcon is None:
            return {}
        try:
            players, bots = parse_players(await asyncio.to_thread(self._rcon.execute, "status"))
        except RconError as exc:
            log.debug("Player list is unavailable: %s", exc)
            return {"players": None, "bots": None}
        if bots and not self._bots_allowed:  # A map change runs the game mode cfg again.
            await self._remove_unwanted_bots()
        return {"players": players, "bots": bots}

    async def _remove_unwanted_bots(self) -> None:
        """Game mode files set a bot quota after our cfg, so bots are switched off at run time."""
        if self._bots_allowed or self._rcon is None:
            return
        try:
            for command in ("bot_quota 0", "bot_kick"):
                await asyncio.to_thread(self._rcon.execute, command)
        except RconError as exc:
            log.warning("Could not switch off bots: %s", exc)

    def _exit_reason(self, process: subprocess.Popen[bytes]) -> str:
        last = next((line["text"] for line in reversed(self.log_tail(20))), "")
        code = process.returncode
        return f"The server process ended unexpectedly (exit code {code}).{f' Last output: {last[:200]}' if last else ''}"

    async def _fail(self, process: subprocess.Popen[bytes], reason: str) -> None:
        if process.poll() is None:
            await self._shut_down(process)
        # This runs inside the supervisor task, so it must not cancel itself.
        self._supervisor = None
        await self._cleanup()
        log.error("CS2 server failure: %s", reason)
        failed = self.status.model_copy(
            update={"state": ServerState.FAILED, "detail": reason, "responding": False, "pid": None, "players": None}
        )
        self._set_status(failed)
        self._bus.notify("error", reason)

    # Status -----------------------------------------------------------------------------------

    def _update(self, **changes: Any) -> None:
        if changes:
            self._set_status(self.status.model_copy(update=changes))

    def _set_status(self, status: ServerStatus) -> None:
        if status == self.status:
            return
        self.status = status
        self._bus.publish("server.status", status)
        for listener in self._listeners:
            listener(status)
