"""Real-time updates for the dashboard.

The first message is a full snapshot. Every later message is ``{"type", "data", "ts"}``. A client
that falls too far behind is disconnected, reconnects, and starts again from a new snapshot.
"""

from __future__ import annotations

import asyncio
import logging
import time

from fastapi import APIRouter, WebSocket, WebSocketDisconnect
from fastapi.encoders import jsonable_encoder

from backend.api.deps import Runtime

router = APIRouter()
log = logging.getLogger(__name__)

HEARTBEAT_SECONDS = 15.0
#: Events that only matter inside the backend.
_INTERNAL = frozenset({"session.hosted_changed"})


@router.websocket("/ws")
async def dashboard_socket(socket: WebSocket, runtime: Runtime) -> None:
    await socket.accept()
    subscription = runtime.bus.subscribe()
    reader = asyncio.create_task(_drain(socket))
    try:
        await socket.send_json({"type": "snapshot", "data": jsonable_encoder(runtime.snapshot()), "ts": time.time()})
        while not reader.done():
            if subscription.overflowed:
                await socket.close(1013, "Too far behind")
                return
            getter = asyncio.create_task(subscription.queue.get())
            done, _ = await asyncio.wait(
                {getter, reader}, timeout=HEARTBEAT_SECONDS, return_when=asyncio.FIRST_COMPLETED
            )
            if getter not in done:
                getter.cancel()
                if reader not in done:
                    await socket.send_json({"type": "heartbeat", "data": None, "ts": time.time()})
                continue
            event = getter.result()
            if event["type"] not in _INTERNAL:
                await socket.send_json(jsonable_encoder(event))
    except (WebSocketDisconnect, RuntimeError, OSError):
        log.debug("A dashboard connection closed")
    finally:
        runtime.bus.unsubscribe(subscription)
        reader.cancel()


async def _drain(socket: WebSocket) -> None:
    """Notice when the client goes away. The dashboard never sends anything that matters."""
    try:
        while True:
            await socket.receive_text()
    except (WebSocketDisconnect, RuntimeError):
        return
