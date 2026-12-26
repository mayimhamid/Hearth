"""Transfer speed measurement and event throttling."""

from __future__ import annotations

import time
from collections import deque
from collections.abc import Callable

from backend.models.files import TransferState, TransferView


class ProgressReporter:
    """Publishes a transfer at most a few times per second, and always on a state change."""

    INTERVAL = 0.25
    WINDOW = 3.0

    def __init__(self, view: TransferView, publish: Callable[[str, TransferView], None]) -> None:
        self.view = view
        self._publish = publish
        self._last = 0.0
        self._samples: deque[tuple[float, int]] = deque()

    def progress(self, transferred: int) -> None:
        now = time.monotonic()
        self.view.transferred_bytes = transferred
        self._samples.append((now, transferred))
        while len(self._samples) > 2 and now - self._samples[0][0] > self.WINDOW:
            self._samples.popleft()
        if now - self._last < self.INTERVAL:
            return
        started, first = self._samples[0]
        if now > started:
            self.view.bytes_per_second = max(0.0, (transferred - first) / (now - started))
        self._last = now
        self._publish("transfer.updated", self.view)

    def state(self, state: TransferState, error: str = "") -> None:
        self.view.state = state
        self.view.error = error[:500]
        if state is not TransferState.TRANSFERRING:
            self.view.bytes_per_second = 0.0
            self._samples.clear()
        self.publish()

    def publish(self) -> None:
        self._last = time.monotonic()
        self._publish("transfer.updated", self.view)
