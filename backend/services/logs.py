"""Log configuration: rotating file, console, and an in-memory tail for the UI."""

from __future__ import annotations

import logging
import sys
import threading
from collections import deque
from collections.abc import Callable
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any

FORMAT = "%(asctime)s %(levelname)-7s %(name)s: %(message)s"


class LogTail(logging.Handler):
    """Keeps recent records in memory and forwards new ones to an optional sink."""

    def __init__(self, capacity: int = 1000) -> None:
        super().__init__(logging.INFO)
        self._records: deque[dict[str, Any]] = deque(maxlen=capacity)
        self._records_lock = threading.Lock()
        self.sink: Callable[[dict[str, Any]], None] | None = None

    def emit(self, record: logging.LogRecord) -> None:
        try:
            entry = {
                "ts": record.created,
                "level": record.levelname,
                "source": record.name.removeprefix("backend."),
                "message": record.getMessage(),
            }
            with self._records_lock:
                self._records.append(entry)
            if self.sink is not None:
                self.sink(entry)
        except Exception:
            self.handleError(record)

    def tail(self, limit: int) -> list[dict[str, Any]]:
        with self._records_lock:
            return list(self._records)[-limit:]


def configure_logging(log_dir: Path, verbose: bool = False) -> LogTail:
    log_dir.mkdir(parents=True, exist_ok=True)
    formatter = logging.Formatter(FORMAT)
    root = logging.getLogger()
    root.setLevel(logging.DEBUG if verbose else logging.INFO)
    for handler in list(root.handlers):
        root.removeHandler(handler)
        handler.close()

    file_handler = RotatingFileHandler(log_dir / "hub.log", maxBytes=2_000_000, backupCount=4, encoding="utf-8")
    file_handler.setFormatter(formatter)
    root.addHandler(file_handler)
    # A windowed executable has no console streams.
    if sys.stderr is not None:
        console = logging.StreamHandler()
        console.setFormatter(formatter)
        root.addHandler(console)
    tail = LogTail()
    root.addHandler(tail)
    for noisy in ("httpx", "httpcore", "websockets", "uvicorn"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
    return tail
