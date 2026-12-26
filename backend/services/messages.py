"""Short text messages between hubs. Kept in memory only."""

from __future__ import annotations

import time
import uuid
from collections import deque

from backend.errors import HubError, TooManyRequestsError
from backend.models.common import Message, MessageIn
from backend.models.devices import Device
from backend.networking.peer_client import PeerClient
from backend.security.limits import RateLimiter
from backend.services.events import EventBus


class MessageService:
    def __init__(self, client: PeerClient, bus: EventBus) -> None:
        self._client = client
        self._bus = bus
        self._messages: deque[Message] = deque(maxlen=500)
        self._limiter = RateLimiter(limit=20, window_seconds=10)

    def all(self) -> list[Message]:
        return list(self._messages)

    def receive(self, message: MessageIn, sender: Device) -> None:
        if any(known.id == message.id and known.device_id == sender.device_id for known in self._messages):
            return  # A repeated delivery of a message that already arrived.
        if not self._limiter.hit(sender.device_id):
            raise TooManyRequestsError("Too many messages. Wait a few seconds.")
        self._store(message.id, sender, "incoming", message.text, "delivered")

    async def send(self, device_id: str, text: str) -> Message:
        """Deliver a message. ``delivered`` is only set after the other hub confirms it."""
        device = self._client.device(device_id)
        message = self._store(uuid.uuid4().hex, device, "outgoing", text, "sending")
        try:
            await self._client.request(device_id, "POST", "/messages", json={"id": message.id, "text": text})
            message.state = "delivered"
        except HubError as exc:
            message.state, message.error = "failed", exc.message
        self._bus.publish("message", message)
        return message

    def _store(self, message_id: str, device: Device, direction: str, text: str, state: str) -> Message:
        message = Message(
            id=message_id,
            device_id=device.device_id,
            device_name=device.name,
            direction=direction,  # type: ignore[arg-type]
            text=text,
            ts=time.time(),
            state=state,  # type: ignore[arg-type]
        )
        self._messages.append(message)
        self._bus.publish("message", message)
        return message
