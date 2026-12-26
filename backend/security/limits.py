"""A small sliding-window rate limiter."""

from __future__ import annotations

import time
from collections import deque
from collections.abc import Callable


class RateLimiter:
    def __init__(self, limit: int, window_seconds: float, clock: Callable[[], float] = time.monotonic) -> None:
        self._limit = limit
        self._window = window_seconds
        self._clock = clock
        self._hits: dict[str, deque[float]] = {}

    def _recent(self, key: str) -> deque[float]:
        now = self._clock()
        hits = self._hits.setdefault(key, deque())
        while hits and now - hits[0] > self._window:
            hits.popleft()
        return hits

    def blocked(self, key: str) -> bool:
        return len(self._recent(key)) >= self._limit

    def hit(self, key: str) -> bool:
        """Count one event. Returns False when the limit was already reached."""
        if len(self._hits) > 1000:
            self._hits = {name: hits for name, hits in self._hits.items() if hits}
        hits = self._recent(key)
        if len(hits) >= self._limit:
            return False
        hits.append(self._clock())
        return True
