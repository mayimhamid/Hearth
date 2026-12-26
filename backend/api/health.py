"""Health, introduction and status."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Query, Request, WebSocket

from backend.api.deps import Runtime, get_caller
from backend.errors import HubError
from backend.models.common import Health, Snapshot
from backend.models.devices import DeviceIdentity

router = APIRouter()


@router.get("/health", tags=["Status"], summary="Check that this hub is running")
async def health(runtime: Runtime) -> Health:
    return Health(**runtime.identity().model_dump())


@router.get("/status", tags=["Status"], summary="Everything the dashboard shows")
async def status(runtime: Runtime) -> Snapshot:
    return runtime.snapshot()


@router.get("/logs", tags=["Status"], summary="Recent application log entries")
async def logs(runtime: Runtime, limit: Annotated[int, Query(ge=1, le=1000)] = 300) -> list[dict]:
    return runtime.log_tail.tail(limit)


@router.post("/peer/hello", tags=["Hub to hub"], summary="Introduce another hub over HTTP")
async def hello(identity: DeviceIdentity, request: Request, runtime: Runtime) -> Health:
    """Registers the caller under its real source address, the same as a discovery packet does."""
    runtime.registry.observe(identity, request.scope["state"]["client_ip"])
    return Health(**runtime.identity().model_dump())


@router.websocket("/peer/ws")
async def peer_socket(socket: WebSocket, runtime: Runtime) -> None:
    try:
        caller = get_caller(socket, runtime)
        device = caller.require_peer()
    except HubError as exc:
        await socket.close(1008, exc.message)
        return
    await runtime.links.serve(socket, device.device_id)


