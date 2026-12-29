"""Device identity and discovery models."""

from __future__ import annotations

import time
from enum import StrEnum
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

from backend.config.settings import DisplayName

DeviceId = Annotated[str, Field(pattern=r"^[0-9a-f]{32}$")]


class DeviceState(StrEnum):
    #: Seen through UDP discovery, no application connection yet.
    DISCOVERED = "discovered"
    #: The hub-to-hub connection is open right now.
    CONNECTED = "connected"
    #: Seen through UDP discovery, but TCP connections fail (usually a firewall).
    UNREACHABLE = "unreachable"


class DeviceIdentity(BaseModel):
    """What a hub tells others about itself."""

    model_config = ConfigDict(extra="ignore")

    device_id: DeviceId
    name: DisplayName
    version: str = Field(min_length=1, max_length=20, pattern=r"^[0-9A-Za-z.+-]+$")
    http_port: int = Field(ge=1, le=65535)
    capabilities: list[Annotated[str, Field(max_length=32, pattern=r"^[a-z0-9_-]+$")]] = Field(
        default_factory=list, max_length=16
    )


class DiscoveryPacket(DeviceIdentity):
    """One UDP datagram. ``ip`` is informational, the datagram source address is what gets used."""

    magic: Literal["LGH1"] = "LGH1"
    type: Literal["announce", "query", "goodbye"]
    ip: str = Field(default="", max_length=45)


class Device(DeviceIdentity):
    """A remote hub as known by this computer."""

    ip: str
    addresses: list[str] = Field(default_factory=list)
    state: DeviceState = DeviceState.DISCOVERED
    state_reason: str = ""
    latency_ms: float | None = None
    first_seen: float = Field(default_factory=time.time)
    last_seen: float = Field(default_factory=time.time)


class DeviceList(BaseModel):
    devices: list[Device]


class ProbeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    ip: str = Field(min_length=7, max_length=15)
    remember: bool = True
    direct_wifi: bool = False
