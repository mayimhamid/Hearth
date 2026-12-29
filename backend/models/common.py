"""Health, messages, status and error models."""

from __future__ import annotations

from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from backend.config.settings import AppSettings
from backend.models.cs2 import ServerStatus
from backend.models.devices import Device, DeviceId, DeviceIdentity
from backend.models.files import FilesResponse
from backend.models.sessions import SessionView


class ErrorBody(BaseModel):
    code: str
    message: str
    details: list[dict[str, Any]] | None = None


class ErrorResponse(BaseModel):
    error: ErrorBody


class Health(DeviceIdentity):
    status: Literal["ok"] = "ok"


class OkResponse(BaseModel):
    ok: Literal[True] = True


MessageText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1000)]


class MessageIn(BaseModel):
    """A chat message sent from one hub to another."""

    model_config = ConfigDict(extra="forbid")
    id: str = Field(pattern=r"^[0-9a-f]{32}$")
    text: MessageText


class MessageSend(BaseModel):
    model_config = ConfigDict(extra="forbid")
    device_id: DeviceId
    text: MessageText


class Message(BaseModel):
    id: str
    device_id: DeviceId
    device_name: str
    direction: Literal["incoming", "outgoing"]
    text: str
    ts: float
    state: Literal["sending", "delivered", "failed"]
    error: str = ""


class MessageList(BaseModel):
    messages: list[Message]


class InterfaceView(BaseModel):
    name: str
    ip: str
    prefix: int
    kind: str
    active: bool


class NetworkStatus(BaseModel):
    state: Literal["online", "degraded", "offline"]
    primary_ip: str | None
    interfaces: list[InterfaceView]
    http_port: int
    discovery_port: int
    problems: list[str]
    #: True or false when known, null when it cannot be checked.
    firewall_rules: bool | None = None


class SettingsResponse(BaseModel):
    settings: AppSettings
    restart_required: bool
    data_dir: str


class Snapshot(BaseModel):
    """Everything the dashboard needs, sent when its WebSocket opens."""

    device: DeviceIdentity
    network: NetworkStatus
    devices: list[Device]
    sessions: list[SessionView]
    server: ServerStatus
    files: FilesResponse
    messages: list[Message]
    settings: SettingsResponse
