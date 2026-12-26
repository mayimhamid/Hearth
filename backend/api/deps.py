"""Shared request dependencies."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated

from fastapi import Depends
from starlette.requests import HTTPConnection

from backend.errors import ForbiddenError
from backend.models.devices import Device
from backend.networking.peer_client import DEVICE_HEADER
from backend.runtime import HubRuntime


@dataclass(frozen=True)
class Caller:
    """Who is calling, as decided by the access control middleware."""

    is_local: bool
    ip: str
    #: The address of this PC that the caller connected to.
    reached_ip: str
    device: Device | None = None

    def require_peer(self) -> Device:
        if self.device is None:
            raise ForbiddenError("Only another hub can do this.", code="peer_only")
        return self.device


def get_runtime(connection: HTTPConnection) -> HubRuntime:
    return connection.app.state.runtime


Runtime = Annotated[HubRuntime, Depends(get_runtime)]


def get_caller(connection: HTTPConnection, runtime: Runtime) -> Caller:
    ip = connection.scope["state"]["client_ip"]
    reached_ip = connection.scope["server"][0]
    if connection.scope["state"]["access"] == "local":
        return Caller(True, ip, reached_ip)
    device_id = connection.headers.get(DEVICE_HEADER, "")
    device = runtime.registry.get(device_id)
    if device is None or not runtime.registry.knows_address(device_id, ip):
        raise ForbiddenError("Introduce this device first.", code="unknown_device")
    return Caller(False, ip, reached_ip, device)


CallerDep = Annotated[Caller, Depends(get_caller)]
