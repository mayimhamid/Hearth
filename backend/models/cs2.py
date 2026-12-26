"""Counter-Strike 2 server models."""

from __future__ import annotations

import re
from enum import StrEnum
from typing import Annotated

from pydantic import AfterValidator, BaseModel, ConfigDict, Field

#: Characters that could end a quoted console argument or start another command.
_UNSAFE_CONSOLE = re.compile(r'["\\;\r\n\x00-\x1f\x7f]')


def _console_safe(value: str) -> str:
    text = value.strip()
    if not text or _UNSAFE_CONSOLE.search(text) or not text.isprintable():
        raise ValueError('must not be empty or contain quotes, backslashes, semicolons or control characters')
    return text


ConsoleText = Annotated[str, Field(min_length=1, max_length=60), AfterValidator(_console_safe)]
#: Restricted so the password is safe in a console command, a launch argument and a steam:// link.
GamePassword = Annotated[str, Field(pattern=r"^[A-Za-z0-9_-]{1,32}$")]
MapName = Annotated[str, Field(pattern=r"^[a-z0-9_]{3,64}$")]


class GameMode(StrEnum):
    """Values accepted by the ``game_alias`` command in the CS2 build this was verified against."""

    COMPETITIVE = "competitive"
    CASUAL = "casual"
    DEATHMATCH = "deathmatch"
    WINGMAN = "wingman"
    ARMS_RACE = "armsrace"


class GameServerConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    server_name: ConsoleText = "Hearth"
    map: MapName = "de_dust2"
    mode: GameMode = GameMode.COMPETITIVE
    max_players: int = Field(default=10, ge=2, le=64)
    game_password: GamePassword | None = None
    bots: bool = False


class ServerState(StrEnum):
    STOPPED = "stopped"
    STARTING = "starting"
    READY = "ready"
    STOPPING = "stopping"
    FAILED = "failed"


class Player(BaseModel):
    name: str
    address: str | None = None
    ping_ms: int = 0
    state: str = ""


class ServerStatus(BaseModel):
    state: ServerState = ServerState.STOPPED
    detail: str = ""
    session_id: str | None = None
    pid: int | None = None
    ip: str | None = None
    port: int | None = None
    server_name: str | None = None
    map: str | None = None
    mode: GameMode | None = None
    max_players: int | None = None
    #: ``None`` means unknown, not zero.
    players: list[Player] | None = None
    bots: int | None = None
    #: Without a Steam sign-in the server runs and answers queries, but refuses every player.
    #: None while the sign-in is still running.
    steam_signed_in: bool | None = None
    #: False when a running server stopped answering queries.
    responding: bool = False
    started_at: float | None = None
    ready_at: float | None = None


class InstallationStatus(BaseModel):
    server_found: bool
    server_path: str | None = None
    server_source: str | None = None
    build_id: str | None = None
    maps: list[str] = Field(default_factory=list)
    steamcmd_found: bool
    steamcmd_path: str | None = None
    steam_found: bool
    client_installed: bool
    client_running: bool
    problems: list[str] = Field(default_factory=list)


class InstallStep(BaseModel):
    title: str
    detail: str
    command: str | None = None
    url: str | None = None


class ConnectionInfo(BaseModel):
    """Everything a player needs to reach the actual game server."""

    ip: str
    port: int = Field(ge=1, le=65535)
    game_password: GamePassword | None = None

    @property
    def address(self) -> str:
        return f"{self.ip}:{self.port}"
