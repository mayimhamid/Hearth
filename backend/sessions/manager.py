"""Game sessions: the ones hosted here and the ones announced by other hubs.

Joining a session and joining the game are separate steps on purpose. Joining the session gives a
hub the connection details. Whether a player is in the game is decided only by the game server.
"""

from __future__ import annotations

import asyncio
import logging
import secrets
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from pydantic import TypeAdapter, ValidationError

from backend.config.settings import CS2Settings
from backend.cs2 import launcher
from backend.cs2.a2s import QueryError, query_info
from backend.cs2.detect import client_game_port
from backend.cs2.server import GameServer
from backend.discovery.registry import DeviceRegistry
from backend.errors import ConflictError, ForbiddenError, HubError, NotFoundError, TooManyRequestsError
from backend.models.cs2 import ConnectionInfo, ServerState, ServerStatus
from backend.models.devices import Device, DeviceIdentity
from backend.models.sessions import (
    JoinResponse,
    LaunchResponse,
    LocalJoinResponse,
    Member,
    MemberSessionResponse,
    MemberState,
    PlayerConnection,
    SessionCreate,
    SessionInfo,
    SessionState,
    SessionView,
)
from backend.networking.peer_client import PeerClient
from backend.security.limits import RateLimiter
from backend.services.events import EventBus

log = logging.getLogger(__name__)

_SESSION_STATES = {
    ServerState.STARTING: SessionState.SERVER_STARTING,
    ServerState.READY: SessionState.SERVER_READY,
    ServerState.STOPPING: SessionState.SERVER_STOPPED,
    ServerState.STOPPED: SessionState.SERVER_STOPPED,
    ServerState.FAILED: SessionState.SERVER_FAILED,
}
#: States in which players can connect to the game.
_OPEN_STATES = (SessionState.SERVER_READY, SessionState.ROOM_OPEN)
_REMOTE_SESSIONS = TypeAdapter(list[SessionInfo])
MEMBER_HEADER = "X-LGH-Member"


@dataclass
class _HostedMember:
    member: Member
    token: str
    ip: str
    disconnected_at: float | None = None


@dataclass
class _HostedSession:
    info: SessionInfo
    request: SessionCreate
    members: dict[str, _HostedMember] = field(default_factory=dict)
    #: Set once the server has been ready. Other hubs only see announced sessions.
    announced: bool = False
    #: Port of the host's own CS2 room. Only used for practice rooms.
    room_port: int | None = None


@dataclass
class _JoinedSession:
    host_id: str
    token: str
    connection: ConnectionInfo | None = None
    verified: bool = False
    latency_ms: float | None = None
    detail: str = ""


class SessionManager:
    #: How long a member may be offline before being removed from a session.
    MEMBER_GRACE_SECONDS = 60.0
    MAX_REMOTE_SESSIONS_PER_HOST = 8
    ROOM_CHECK_SECONDS = 3.0

    def __init__(
        self,
        identity: Callable[[], DeviceIdentity],
        host_ip: Callable[[], str | None],
        settings: Callable[[], CS2Settings],
        registry: DeviceRegistry,
        client: PeerClient,
        server: GameServer,
        bus: EventBus,
        launch: Callable[[ConnectionInfo], launcher.LaunchResult] = launcher.launch_client,
        find_room_port: Callable[[], int | None] = client_game_port,
    ) -> None:
        self._identity = identity
        self._host_ip = host_ip
        self._settings = settings
        self._registry = registry
        self._client = client
        self._server = server
        self._bus = bus
        self._launch = launch
        self._find_room_port = find_room_port
        self._next_room_check = 0.0
        self._hosted: _HostedSession | None = None
        self._remote: dict[str, dict[str, SessionInfo]] = {}
        self._joined: dict[str, _JoinedSession] = {}
        #: Hosts whose link is down. Their sessions stay visible but are marked unreachable.
        self._offline_hosts: set[str] = set()
        self._password_failures = RateLimiter(limit=5, window_seconds=60)
        self._tasks: set[asyncio.Task[None]] = set()
        server.add_listener(self._on_server_status)

    # Views ------------------------------------------------------------------------------------

    def announced(self) -> list[SessionInfo]:
        """Hosted sessions that other hubs may see."""
        return [self._hosted.info] if self._hosted and self._hosted.announced else []

    def views(self) -> list[SessionView]:
        views = [self._hosted_view(self._hosted)] if self._hosted else []
        for host_id, sessions in self._remote.items():
            views += [self._remote_view(host_id, info) for info in sessions.values()]
        return sorted(views, key=lambda view: view.created_at)

    def view(self, session_id: str) -> SessionView:
        view = next((item for item in self.views() if item.id == session_id), None)
        if view is None:
            raise NotFoundError("That session no longer exists.", code="session_not_found")
        return view

    def _hosted_view(self, session: _HostedSession) -> SessionView:
        connection = None
        info = self._hosted_connection(session)
        if info is not None:
            practice = session.info.source == "practice"
            connection = PlayerConnection(
                address=info.address,
                command=launcher.console_command(info),
                verified=session.info.room_answers if practice else self._server.status.responding,
            )
        return SessionView(
            **session.info.model_dump(),
            is_host=True,
            joined=True,
            announced=session.announced,
            connection=connection,
        )

    def _hosted_connection(self, session: _HostedSession) -> ConnectionInfo | None:
        """Address of the hosted game as seen from this PC."""
        if session.info.state not in _OPEN_STATES:
            return None
        if session.info.source == "practice":
            ip, port, password = self._host_ip(), session.room_port, None
        else:
            status = self._server.status
            ip, port, password = status.ip, status.port, session.request.server.game_password
        return ConnectionInfo(ip=ip, port=port, game_password=password) if ip and port else None

    def _remote_view(self, host_id: str, info: SessionInfo) -> SessionView:
        joined = self._joined.get(info.id)
        connection = None
        if joined and joined.connection:
            connection = PlayerConnection(
                address=joined.connection.address,
                command=launcher.console_command(joined.connection),
                verified=joined.verified,
                latency_ms=joined.latency_ms,
                detail=joined.detail,
            )
        return SessionView(
            **info.model_dump(),
            joined=joined is not None,
            host_reachable=host_id not in self._offline_hosts,
            connection=connection,
        )

    # Hosting ----------------------------------------------------------------------------------

    async def create(self, request: SessionCreate) -> SessionView:
        if self._hosted is not None:
            raise ConflictError("This PC already hosts a session. Close it first.", code="session_exists")
        me = self._identity()
        now = time.time()
        info = SessionInfo(
            id=uuid.uuid4().hex,
            name=request.name,
            game=request.game,
            source=request.source,
            host_device_id=me.device_id,
            host_name=me.name,
            state=SessionState.CREATED,
            created_at=now,
            password_required=request.password is not None,
            map=request.server.map,
            mode=request.server.mode,
            max_players=request.server.max_players,
        )
        session = _HostedSession(info, request)
        if request.source == "practice":
            session.room_port = await asyncio.to_thread(self._find_room_port)
            if session.room_port is None:
                raise ConflictError("CS2 is not running. Open the game and make your room first.", code="cs2_not_running")
            if self._hosted is not None:
                raise ConflictError("This PC already hosts a session. Close it first.", code="session_exists")
            info.map, info.state, session.announced = "", SessionState.ROOM_OPEN, True
            self._next_room_check = 0.0
        host = Member(device_id=me.device_id, name=me.name, is_host=True, joined_at=now)
        session.members[me.device_id] = _HostedMember(host, secrets.token_urlsafe(24), self._host_ip() or "")
        self._hosted = session
        self._sync_members(session)
        log.info("Created session %r", request.name)
        self._hosted_changed()
        if request.source == "dedicated" and request.auto_start:
            try:
                await self.start_server(info.id)
            except HubError as exc:
                self._set_hosted_state(SessionState.SERVER_FAILED, exc.message)
        return self._hosted_view(session)

    async def check_room(self) -> None:
        """Follow the host's own CS2 room: is the game still open, and does the room answer?"""
        session = self._hosted
        now = time.monotonic()
        if session is None or session.info.source != "practice" or now < self._next_room_check:
            return
        self._next_room_check = now + self.ROOM_CHECK_SECONDS
        port = await asyncio.to_thread(self._find_room_port)
        ip = self._host_ip()
        answer = None
        if port is not None and ip is not None:
            try:
                answer = await asyncio.to_thread(query_info, ip, port, 1.0)
            except QueryError:
                log.debug("The practice room does not answer queries on %s:%s", ip, port)
        if self._hosted is not session:  # Closed while waiting.
            return
        before = (session.info.model_dump(), session.room_port)
        session.room_port = port or session.room_port
        session.info.state = SessionState.ROOM_OPEN if port else SessionState.SERVER_STOPPED
        session.info.state_detail = "" if port else "CS2 was closed on the host."
        session.info.room_answers = answer is not None
        session.info.map = answer.map[:64] if answer else ""
        session.info.players_in_game = answer.players if answer else None
        if (session.info.model_dump(), session.room_port) != before:
            self._hosted_changed()

    async def start_server(self, session_id: str) -> SessionView:
        session = self._require_hosted(session_id)
        if session.info.source == "practice":
            raise ConflictError("This room runs inside CS2, not on a dedicated server.", code="practice_room")
        ip = self._host_ip()
        if ip is None:
            raise ConflictError("This PC is not connected to a local network.", code="network_offline")
        session.members[self._identity().device_id].ip = ip
        await self._server.start(session.request.server, ip, session_id)
        return self._hosted_view(session)

    async def stop_server(self, session_id: str) -> SessionView:
        session = self._require_hosted(session_id)
        await self._server.stop()
        return self._hosted_view(session)

    async def delete(self, session_id: str) -> None:
        """Close a hosted session and stop its server."""
        session = self._require_hosted(session_id)
        await self._server.stop()
        self._hosted = None
        log.info("Closed session %r", session.info.name)
        self._bus.publish("session.removed", {"id": session_id, "name": session.info.name})
        self._bus.publish("session.hosted_changed", None)

    def _require_hosted(self, session_id: str) -> _HostedSession:
        if self._hosted is not None and self._hosted.info.id == session_id:
            return self._hosted
        if any(session_id in sessions for sessions in self._remote.values()):
            raise ForbiddenError("Only the host can do this.", code="not_host")
        raise NotFoundError("That session no longer exists.", code="session_not_found")

    def _on_server_status(self, status: ServerStatus) -> None:
        session = self._hosted
        if session is None or status.session_id != session.info.id:
            return
        state = _SESSION_STATES[status.state]
        session.info.map = status.map or session.info.map
        session.info.accepts_players = status.steam_signed_in
        session.info.players_in_game = len(status.players) if status.players is not None else None
        in_game = {player.address for player in status.players or [] if player.address and player.state == "active"}
        # While the server runs without a readable player list, the last known state is kept.
        known = status.players is not None or state is not SessionState.SERVER_READY
        for hosted in session.members.values():
            self._apply_game_presence(hosted, in_game, known)
        if state is SessionState.SERVER_READY and not session.announced:
            session.announced = True
            log.info("Announcing session %r to the LAN", session.info.name)
        self._set_hosted_state(state, status.detail)

    @staticmethod
    def _apply_game_presence(hosted: _HostedMember, in_game: set[str], known: bool) -> None:
        if hosted.ip in in_game:
            hosted.member.state = MemberState.IN_GAME
        elif known and hosted.member.state is MemberState.IN_GAME:
            hosted.member.state = MemberState.DISCONNECTED if hosted.disconnected_at else MemberState.JOINED

    def _set_hosted_state(self, state: SessionState, detail: str) -> None:
        if self._hosted is not None:
            self._hosted.info.state, self._hosted.info.state_detail = state, detail[:500]
            self._sync_members(self._hosted)
            self._hosted_changed()

    @staticmethod
    def _sync_members(session: _HostedSession) -> None:
        session.info.members = [hosted.member for hosted in session.members.values()]

    def _hosted_changed(self) -> None:
        if self._hosted is not None:
            self._bus.publish("session.updated", self._hosted_view(self._hosted))
        self._bus.publish("session.hosted_changed", None)

    # Requests from other hubs -----------------------------------------------------------------

    def _require_announced(self, session_id: str) -> _HostedSession:
        if self._hosted is None or not self._hosted.announced or self._hosted.info.id != session_id:
            raise NotFoundError("That session no longer exists.", code="session_not_found")
        return self._hosted

    def _connection_for_peer(self, session: _HostedSession, reached_ip: str) -> ConnectionInfo | None:
        """Use the address the peer already reached us on, so it is valid on that peer's network."""
        info = self._hosted_connection(session)
        return info.model_copy(update={"ip": reached_ip}) if info else None

    def peer_join(self, session_id: str, device: Device, ip: str, reached_ip: str, password: str | None) -> JoinResponse:
        session = self._require_announced(session_id)
        expected = session.request.password
        if expected is not None:
            if self._password_failures.blocked(ip):
                raise TooManyRequestsError("Too many wrong passwords. Wait a minute.")
            if not secrets.compare_digest((password or "").encode(), expected.encode()):
                self._password_failures.hit(ip)
                raise ForbiddenError("Wrong session password.", code="wrong_password")
        existing = session.members.get(device.device_id)
        if existing is None and len(session.members) >= session.info.max_players:
            raise ConflictError("The session is full.", code="session_full")
        joined_at = existing.member.joined_at if existing else time.time()
        member = Member(device_id=device.device_id, name=device.name, joined_at=joined_at)
        hosted = _HostedMember(member, secrets.token_urlsafe(24), ip)
        session.members[device.device_id] = hosted
        self._sync_members(session)
        log.info("%s joined the session", device.name)
        self._hosted_changed()
        return JoinResponse(
            session=session.info,
            member_token=hosted.token,
            connection=self._connection_for_peer(session, reached_ip),
        )

    def _authenticated_member(self, session_id: str, device_id: str, token: str) -> tuple[_HostedSession, _HostedMember]:
        session = self._require_announced(session_id)
        hosted = session.members.get(device_id)
        if hosted is None or not secrets.compare_digest(hosted.token.encode(), token.encode()):
            raise ForbiddenError("Join the session first.", code="not_a_member")
        return session, hosted

    def peer_view(self, session_id: str, device_id: str, token: str, reached_ip: str) -> MemberSessionResponse:
        """Session details. The connection is only included for authenticated members."""
        if not token:
            return MemberSessionResponse(session=self._require_announced(session_id).info)
        session, _member = self._authenticated_member(session_id, device_id, token)
        return MemberSessionResponse(session=session.info, connection=self._connection_for_peer(session, reached_ip))

    def peer_leave(self, session_id: str, device_id: str, token: str) -> None:
        session, hosted = self._authenticated_member(session_id, device_id, token)
        self._remove_member(session, device_id, f"{hosted.member.name} left the session")

    def peer_status(self, session_id: str, device_id: str, token: str, state: str) -> None:
        _session, hosted = self._authenticated_member(session_id, device_id, token)
        if hosted.member.state is not MemberState.IN_GAME:
            hosted.member.state = MemberState(state)
            self._hosted_changed()

    def _remove_member(self, session: _HostedSession, device_id: str, reason: str) -> None:
        if session.members.pop(device_id, None) is not None:
            log.info("%s", reason)
            self._sync_members(session)
            self._hosted_changed()

    def peer_presence(self, device_id: str, present: bool) -> None:
        """Called when another hub opens or loses its connection to this one."""
        session = self._hosted
        hosted = session.members.get(device_id) if session else None
        if hosted is None:
            return
        if present:
            hosted.disconnected_at = None
            if hosted.member.state is MemberState.DISCONNECTED:
                hosted.member.state = MemberState.JOINED
        else:
            hosted.disconnected_at = time.monotonic()
            if hosted.member.state is not MemberState.IN_GAME:
                hosted.member.state = MemberState.DISCONNECTED
        self._hosted_changed()

    def drop_absent_members(self) -> None:
        """Remove members whose hub has been gone for a while and who are not in the game."""
        session = self._hosted
        if session is None:
            return
        now = time.monotonic()
        for device_id, hosted in list(session.members.items()):
            gone = hosted.disconnected_at is not None and now - hosted.disconnected_at > self.MEMBER_GRACE_SECONDS
            if gone and hosted.member.state is not MemberState.IN_GAME:
                self._remove_member(session, device_id, f"{hosted.member.name} was removed after losing connection")

    # Sessions on other hubs -------------------------------------------------------------------

    def update_remote(self, host_id: str, raw: Any) -> None:
        """Store what a host announced. ``None`` means the link to that host is down."""
        known = self._remote.get(host_id, {})
        if raw is None:
            if known and host_id not in self._offline_hosts:
                self._offline_hosts.add(host_id)
                self._publish_remote(host_id)
            return
        try:
            sessions = _REMOTE_SESSIONS.validate_python(raw)[: self.MAX_REMOTE_SESSIONS_PER_HOST]
        except ValidationError:
            log.warning("Ignored invalid session data from %s", host_id[:8])
            return
        self._offline_hosts.discard(host_id)
        current = {info.id: info for info in sessions if info.host_device_id == host_id}
        me = self._identity().device_id
        for info in current.values():
            joined = self._joined.get(info.id)
            if joined is None:
                continue
            if all(member.device_id != me for member in info.members):
                del self._joined[info.id]
                self._bus.notify("warning", f"You are no longer in {info.name}.")
            elif info.state not in _OPEN_STATES:
                joined.connection, joined.verified, joined.detail = None, False, ""
            elif joined.connection is None:
                self._spawn(self._refresh_connection(info.id, joined))
        self._remote[host_id] = current
        for session_id in known.keys() - current.keys():
            self._forget_remote(session_id, known[session_id].name)
        self._publish_remote(host_id)

    def device_removed(self, host_id: str) -> None:
        self._offline_hosts.discard(host_id)
        for session_id, info in self._remote.pop(host_id, {}).items():
            self._forget_remote(session_id, info.name)

    def _forget_remote(self, session_id: str, name: str) -> None:
        if self._joined.pop(session_id, None) is not None:
            self._bus.notify("warning", f"{name} was closed or its host left the network.")
        self._bus.publish("session.removed", {"id": session_id, "name": name})

    def _publish_remote(self, host_id: str) -> None:
        for info in self._remote.get(host_id, {}).values():
            self._bus.publish("session.updated", self._remote_view(host_id, info))

    def _find_remote(self, session_id: str) -> tuple[str, SessionInfo]:
        for host_id, sessions in self._remote.items():
            if session_id in sessions:
                return host_id, sessions[session_id]
        raise NotFoundError("That session no longer exists.", code="session_not_found")

    # Actions of the local user ----------------------------------------------------------------

    async def join(self, session_id: str, password: str | None) -> LocalJoinResponse:
        """Join the application session, check the game server, then optionally start CS2."""
        if self._hosted is not None and self._hosted.info.id == session_id:
            return LocalJoinResponse(session=self._hosted_view(self._hosted))
        host_id, _info = self._find_remote(session_id)
        data = await self._client.request(
            host_id, "POST", f"/sessions/{session_id}/join", json={"password": password}
        )
        try:
            answer = JoinResponse.model_validate(data)
        except ValidationError as exc:
            raise HubError("The host gave an invalid answer.", code="peer_error", status_code=502) from exc
        joined = _JoinedSession(host_id, answer.member_token)
        self._joined[session_id] = joined
        self._remote.setdefault(host_id, {})[session_id] = answer.session
        await self._accept_connection(joined, answer.connection)
        self._publish_remote(host_id)
        message = ""
        # A practice room may not answer queries at all, so there the game itself has to try.
        try_game = joined.verified or (joined.connection is not None and answer.session.source == "practice")
        if try_game and self._settings().launch_client_on_join:
            try:
                message = (await self.launch(session_id)).message
            except HubError as exc:
                message = exc.message
        return LocalJoinResponse(session=self.view(session_id), launch_message=message)

    async def leave(self, session_id: str) -> None:
        joined = self._joined.get(session_id)
        if joined is None:
            if self._hosted is not None and self._hosted.info.id == session_id:
                raise ConflictError("The host cannot leave. Close the session instead.", code="host_cannot_leave")
            raise NotFoundError("You are not in that session.", code="not_a_member")
        try:
            await self._member_call(session_id, joined, "leave")
        except HubError as exc:
            # The host drops absent members by itself, so leaving always works locally.
            log.info("The host did not confirm leaving: %s", exc.message)
        self._joined.pop(session_id, None)
        self._publish_remote(joined.host_id)

    async def launch(self, session_id: str) -> LaunchResponse:
        """Start CS2 on this PC and point it at the session's game server."""
        connection = self._local_connection(session_id)
        result = await asyncio.to_thread(self._launch, connection)
        joined = self._joined.get(session_id)
        if joined is not None:
            try:
                await self._member_call(session_id, joined, "member-status", {"state": "launching"})
            except HubError as exc:
                log.info("Could not tell the host that CS2 is starting: %s", exc.message)
        elif self._hosted is not None:
            host = self._hosted.members[self._identity().device_id].member
            if host.state is not MemberState.IN_GAME:
                host.state = MemberState.LAUNCHING
                self._hosted_changed()
        return LaunchResponse(method=result.method, message=result.message, command=launcher.console_command(connection))

    async def verify(self, session_id: str) -> SessionView:
        """Check again whether this PC can reach the game server."""
        joined = self._joined.get(session_id)
        if joined is not None:
            await self._refresh_connection(session_id, joined)
        return self.view(session_id)

    def _local_connection(self, session_id: str) -> ConnectionInfo:
        joined = self._joined.get(session_id)
        if joined is not None and joined.connection is not None:
            return joined.connection
        session = self._hosted
        if session and session.info.id == session_id and (info := self._hosted_connection(session)):
            return info
        raise ConflictError("The game server is not ready.", code="server_not_ready")

    async def _member_call(self, session_id: str, joined: _JoinedSession, action: str, body: Any = None) -> Any:
        headers = {MEMBER_HEADER: joined.token}
        return await self._client.request(
            joined.host_id, "POST", f"/sessions/{session_id}/{action}", json=body, headers=headers
        )

    async def _refresh_connection(self, session_id: str, joined: _JoinedSession) -> None:
        try:
            data = await self._client.request(
                joined.host_id, "GET", f"/sessions/{session_id}", headers={MEMBER_HEADER: joined.token}
            )
            connection = MemberSessionResponse.model_validate(data).connection
        except (HubError, ValidationError) as exc:
            log.info("Could not refresh the connection details: %s", exc)
            return
        await self._accept_connection(joined, connection)
        self._publish_remote(joined.host_id)

    async def _accept_connection(self, joined: _JoinedSession, connection: ConnectionInfo | None) -> None:
        """Only trust an address that belongs to the host, then test it from this PC."""
        joined.connection, joined.verified, joined.latency_ms, joined.detail = None, False, None, ""
        if connection is None:
            return
        if not self._registry.knows_address(joined.host_id, connection.ip):
            joined.detail = "The host sent an address that does not belong to it."
            log.warning("Ignored connection details with a foreign address")
            return
        joined.connection = connection
        try:
            info = await asyncio.to_thread(query_info, connection.ip, connection.port, 1.5)
        except QueryError:
            joined.detail = (
                f"The game server did not answer from this PC. Allow UDP port {connection.port} in the host's firewall."
            )
            return
        joined.verified, joined.latency_ms, joined.detail = True, info.latency_ms, "Answered a query from this PC"

    # Lifecycle --------------------------------------------------------------------------------

    def _spawn(self, coroutine: Any) -> None:
        task = asyncio.create_task(coroutine)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def close(self) -> None:
        """Leave joined sessions and close the hosted one."""
        for session_id in list(self._joined):
            await self.leave(session_id)
        if self._hosted is not None:
            await self.delete(self._hosted.info.id)
        for task in list(self._tasks):
            task.cancel()
        await asyncio.gather(*self._tasks, return_exceptions=True)
