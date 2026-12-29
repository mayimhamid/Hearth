"""Discovered devices and messages."""

from __future__ import annotations

import asyncio

from fastapi import APIRouter

from backend.api.deps import CallerDep, Runtime
from backend.models.common import Message, MessageIn, MessageList, MessageSend, OkResponse
from backend.models.devices import DeviceList, ProbeRequest

router = APIRouter()

DISCOVERY_WAIT_SECONDS = 1.2


@router.get("/devices", tags=["Devices"], summary="List known devices")
async def devices(runtime: Runtime) -> DeviceList:
    return DeviceList(devices=runtime.registry.all())


@router.get("/discover", tags=["Devices"], summary="Broadcast a query and list who answers")
async def discover(runtime: Runtime) -> DeviceList:
    """If nobody answers the broadcast, the neighbours in the subnet are asked over TCP."""
    runtime.discovery.query()
    await asyncio.sleep(DISCOVERY_WAIT_SECONDS)
    if not runtime.registry.all():
        await runtime.search()
    return DeviceList(devices=runtime.registry.all())


@router.post("/devices/probe", tags=["Devices"], status_code=202, summary="Contact one address directly")
async def probe(request: ProbeRequest, runtime: Runtime) -> OkResponse:
    """A fallback for networks that block broadcasts. Normal discovery never needs it."""
    await runtime.probe(request.ip, request.remember, request.direct_wifi)
    return OkResponse()


@router.get("/messages", tags=["Messages"], summary="List messages of this run")
async def messages(runtime: Runtime) -> MessageList:
    return MessageList(messages=runtime.messages.all())


@router.post("/messages/send", tags=["Messages"], summary="Send a message to a device")
async def send_message(request: MessageSend, runtime: Runtime) -> Message:
    return await runtime.messages.send(request.device_id, request.text)


@router.post("/messages", tags=["Hub to hub"], summary="Receive a message from another hub")
async def receive_message(message: MessageIn, caller: CallerDep, runtime: Runtime) -> OkResponse:
    runtime.messages.receive(message, caller.require_peer())
    return OkResponse()
