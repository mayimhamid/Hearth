"""In-process publish/subscribe used to push real-time updates to the UI and peer links."""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Callable
from typing import Any

log = logging.getLogger(__name__)

Listener = Callable[[str, Any], None]


class Subscription:
    """A bounded queue of events. ``overflowed`` means the consumer must resynchronise."""

    def __init__(self, maxsize: int) -> None:
        self.queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize)
        self.overflowed = False


class EventBus:
    def __init__(self) -> None:
        self._subscriptions: set[Subscription] = set()
        self._listeners: list[Listener] = []

    def subscribe(self, maxsize: int = 1000) -> Subscription:
        subscription = Subscription(maxsize)
        self._subscriptions.add(subscription)
        return subscription

    def unsubscribe(self, subscription: Subscription) -> None:
        self._subscriptions.discard(subscription)

    def add_listener(self, listener: Listener) -> None:
        self._listeners.append(listener)

    def publish(self, event_type: str, data: Any) -> None:
        """Publish from the event loop thread. Never blocks."""
        event = {"type": event_type, "data": data, "ts": time.time()}
        for subscription in self._subscriptions:
            try:
                subscription.queue.put_nowait(event)
            except asyncio.QueueFull:
                subscription.overflowed = True
        for listener in self._listeners:
            try:
                listener(event_type, data)
            except Exception:
                log.exception("Event listener failed for %s", event_type)

    def notify(self, level: str, message: str) -> None:
        """Show a short message to the local user. ``level`` is info, success, warning or error."""
        log.log(logging.ERROR if level == "error" else logging.INFO, "Notification: %s", message)
        self.publish("notification", {"level": level, "message": message})
