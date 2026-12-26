"""Game session models."""

from __future__ import annotations

from enum import StrEnum
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

from backend.config.settings import DisplayName
from backend.models.cs2 import ConnectionInfo, GameMode, GameServerConfig
from backend.models.devices import DeviceId

SessionId = Annotated[str, Field(pattern=r"^[0-9a-f]{32}$")]
SessionPassword = Annotated[str, Field(min_length=1, max_length=64)]


class SessionState(StrEnum):
    CREATED = "created"
    #: A room the host made inside CS2 (Practice). The hub announces it but does not run it.
    ROOM_OPEN = "room_open"
    SERVER_STARTING = "server_starting"
    SERVER_READY = "server_ready"
    SERVER_STOPPED = "server_stopped"
    SERVER_FAILED = "server_failed"


class MemberState(StrEnum):
    #: Joined the application session. Says nothing about the game.
    JOINED = "joined"
    #: The member's hub asked Steam to open CS2.
    LAUNCHING = "launching"
    #: The game server itself reports a player from this member's address.
    IN_GAME = "in_game"
    DISCONNECTED = "disconnected"


class Member(BaseModel):
    device_id: DeviceId
    name: DisplayName
    is_host: bool = False
    state: MemberState = MemberState.JOINED
    joined_at: float


class SessionCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: DisplayName
    game: Literal["cs2"] = "cs2"
    #: ``practice`` announces the host's own CS2 room, ``dedicated`` starts a dedicated server.
    source: Literal["practice", "dedicated"] = "dedicated"
    password: SessionPassword | None = None
    server: GameServerConfig = Field(default_factory=GameServerConfig)
    auto_start: bool = True


class SessionInfo(BaseModel):
    """What every hub on the LAN may see. Contains no passwords and no connection details."""

    model_config = ConfigDict(extra="ignore")

    id: SessionId
    name: DisplayName
    game: Literal["cs2"]
    source: Literal["practice", "dedicated"] = "dedicated"
    #: For practice rooms: whether the room answered a server query on the host. Never guessed.
    room_answers: bool = False
    #: False when a dedicated server is not signed in to Steam and therefore refuses every player.
    #: None while it is still signing in.
    accepts_players: bool | None = True
    host_device_id: DeviceId
    host_name: DisplayName
    state: SessionState
    state_detail: str = Field(default="", max_length=500)
    created_at: float
    password_required: bool
    map: str = Field(max_length=64)
    mode: GameMode
    max_players: int = Field(ge=1, le=64)
    members: list[Member] = Field(default_factory=list, max_length=128)
    #: Players on the game server, or ``None`` when unknown.
    players_in_game: int | None = None


class PlayerConnection(BaseModel):
    """Connection details for the local UI, with ready-to-use commands."""

    address: str
    command: str
    #: True once this PC received an answer from the game server at that address.
    verified: bool = False
    latency_ms: float | None = None
    detail: str = ""


class SessionView(SessionInfo):
    """A session as shown to the local user."""

    is_host: bool = False
    joined: bool = False
    host_reachable: bool = True
    announced: bool = True
    connection: PlayerConnection | None = None


class JoinRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    password: SessionPassword | None = None


class JoinResponse(BaseModel):
    """Returned to a joining hub. ``connection`` is null until the server is ready."""

    session: SessionInfo
    member_token: str = Field(min_length=16, max_length=128)
    connection: ConnectionInfo | None = None


class MemberSessionResponse(BaseModel):
    session: SessionInfo
    connection: ConnectionInfo | None = None


class MemberStatusRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    #: A member can only say that it is launching. Being in the game is decided by the server.
    state: Literal["joined", "launching"]


class LocalJoinResponse(BaseModel):
    session: SessionView
    launch_message: str = ""


class LaunchResponse(BaseModel):
    method: str
    message: str
    command: str
