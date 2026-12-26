"""Sends files to other hubs, with resume after connection problems."""

from __future__ import annotations

import asyncio
import hashlib
import logging
import os
import stat
import time
import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx

from backend.errors import ConflictError, HubError, NotFoundError, PeerUnavailableError
from backend.files.progress import ProgressReporter
from backend.models.files import (
    FINAL_STATES,
    MAX_ITEMS,
    OfferResponse,
    OfferStatus,
    Selection,
    TransferState,
    TransferView,
)
from backend.networking.peer_client import PeerClient
from backend.services.events import EventBus

log = logging.getLogger(__name__)

READ_SIZE = 1 << 20
TRANSFER_HEADER = "X-LGH-Transfer"
_UPLOAD_TIMEOUT = httpx.Timeout(60.0, connect=4.0)


@dataclass(frozen=True)
class _Source:
    path: Path
    relative: str
    size: int
    mtime_ns: int


@dataclass
class _Outgoing:
    view: TransferView
    report: ProgressReporter
    sources: list[_Source]
    selection_id: str
    remote_id: str = ""
    token: str = ""
    task: asyncio.Task[None] | None = None
    hashers: dict[int, tuple[Any, int]] = field(default_factory=dict)
    last_progress: float = field(default_factory=time.monotonic)


class SourceChangedError(HubError):
    code = "source_changed"


def _is_link(info: os.stat_result) -> bool:
    """True for symbolic links and Windows junctions, which could lead outside the folder."""
    reparse = getattr(info, "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
    return stat.S_ISLNK(info.st_mode) or (bool(reparse) and getattr(info, "st_reparse_tag", 0) in (0xA0000003, 0xA000000C))


def collect_sources(paths: list[Path]) -> tuple[list[_Source], int]:
    """Expand chosen files and folders. Links and unreadable entries are skipped and counted."""
    sources: list[_Source] = []
    skipped = 0

    def add(path: Path, relative: str) -> None:
        nonlocal skipped
        try:
            info = path.lstat()
            if _is_link(info) or not stat.S_ISREG(info.st_mode):
                skipped += 1
                return
        except OSError:
            skipped += 1
            return
        if len(sources) >= MAX_ITEMS:
            raise HubError(f"Too many files. The limit is {MAX_ITEMS} per transfer.", code="too_many_files")
        sources.append(_Source(path, relative, info.st_size, info.st_mtime_ns))

    for chosen in paths:
        if not chosen.is_dir():
            add(chosen, chosen.name)
            continue
        for folder, subfolders, names in os.walk(chosen):
            current = Path(folder)
            links = [name for name in subfolders if _is_link((current / name).lstat())]
            skipped += len(links)
            subfolders[:] = sorted(name for name in subfolders if name not in links)
            for name in sorted(names):
                path = current / name
                add(path, (Path(chosen.name) / path.relative_to(chosen)).as_posix())
    return sources, skipped


class FileSender:
    MAX_SELECTIONS = 20
    MAX_HISTORY = 100
    #: Give up after this long without any progress.
    GIVE_UP_SECONDS = 120.0
    POLL_SECONDS = 1.0

    def __init__(self, client: PeerClient, bus: EventBus) -> None:
        self._client = client
        self._bus = bus
        self._selections: dict[str, tuple[str, list[_Source]]] = {}
        self._outgoing: dict[str, _Outgoing] = {}

    def views(self) -> list[TransferView]:
        return [item.view for item in self._outgoing.values()]

    async def select(self, paths: list[Path]) -> Selection:
        """Register files picked in a native dialog and return an opaque handle for the UI."""
        if not paths:
            return Selection()
        sources, skipped = await asyncio.to_thread(collect_sources, paths)
        if not sources:
            raise HubError("There are no readable files in that selection.", code="empty_selection")
        title = paths[0].name if len(paths) == 1 else f"{len(sources)} files"
        selection_id = uuid.uuid4().hex
        self._selections[selection_id] = (title, sources)
        while len(self._selections) > self.MAX_SELECTIONS:
            del self._selections[next(iter(self._selections))]
        return Selection(
            selection_id=selection_id,
            title=title,
            file_count=len(sources),
            total_bytes=sum(source.size for source in sources),
            skipped=skipped,
        )

    def send(self, device_id: str, selection_id: str) -> TransferView:
        device = self._client.device(device_id)
        if selection_id not in self._selections:
            raise NotFoundError("Choose the files again.", code="selection_not_found")
        title, sources = self._selections[selection_id]
        view = TransferView(
            id=uuid.uuid4().hex,
            direction="outgoing",
            device_id=device_id,
            device_name=device.name,
            device_ip=device.ip,
            state=TransferState.WAITING_APPROVAL,
            title=title,
            file_count=len(sources),
            total_bytes=sum(source.size for source in sources),
            created_at=time.time(),
        )
        transfer = _Outgoing(view, ProgressReporter(view, self._bus.publish), sources, selection_id)
        self._trim_history()
        self._outgoing[view.id] = transfer
        transfer.report.publish()
        transfer.task = asyncio.create_task(self._run(transfer), name=f"send-{view.id[:8]}")
        return view

    def retry(self, transfer_id: str) -> TransferView:
        """Offer the same files again after a failure."""
        transfer = self._get(transfer_id)
        if not transfer.view.can_retry:
            raise ConflictError("This transfer cannot be repeated.", code="cannot_retry")
        self._selections.setdefault(transfer.selection_id, (transfer.view.title, transfer.sources))
        view = self.send(transfer.view.device_id, transfer.selection_id)
        transfer.view.can_retry = False
        transfer.report.publish()
        return view

    async def cancel(self, transfer_id: str) -> TransferView:
        transfer = self._get(transfer_id)
        if transfer.view.state in FINAL_STATES:
            return transfer.view
        self._finish(transfer, TransferState.CANCELLED)
        if transfer.task is not None:
            transfer.task.cancel()
            await asyncio.gather(transfer.task, return_exceptions=True)
        if transfer.remote_id:
            try:
                await self._call(transfer, "POST", "/cancel")
            except HubError as exc:
                log.info("The receiver was not told about the cancellation: %s", exc.message)
        return transfer.view

    async def close(self) -> None:
        for transfer_id in list(self._outgoing):
            await self.cancel(transfer_id)

    def has(self, transfer_id: str) -> bool:
        return transfer_id in self._outgoing

    # Worker -----------------------------------------------------------------------------------

    async def _run(self, transfer: _Outgoing) -> None:
        try:
            await self._offer(transfer)
            await self._deliver(transfer)
        except HubError as exc:
            log.warning("Sending to %s failed: %s", transfer.view.device_name, exc.message)
            self._finish(transfer, TransferState.FAILED, exc.message)
        except OSError as exc:
            self._finish(transfer, TransferState.FAILED, f"Could not read a file: {exc.strerror or exc}")
        except Exception:
            log.exception("Sending failed unexpectedly")
            self._finish(transfer, TransferState.FAILED, "An internal error stopped the transfer.")

    async def _offer(self, transfer: _Outgoing) -> None:
        body = {"items": [{"path": source.relative, "size": source.size} for source in transfer.sources]}
        data = await self._client.request(transfer.view.device_id, "POST", "/files/offers", json=body)
        answer = OfferResponse.model_validate(data)
        transfer.remote_id, transfer.token = answer.transfer_id, answer.token

    async def _deliver(self, transfer: _Outgoing) -> None:
        """Follow the receiver's state until the transfer ends, resuming after interruptions."""
        backoff = 0.5
        transfer.last_progress = time.monotonic()
        while True:
            before = transfer.last_progress
            try:
                status = OfferStatus.model_validate(await self._call(transfer, "GET", ""))
                if status.state in FINAL_STATES:
                    self._finish(transfer, status.state, status.error)
                    return
                if status.state is TransferState.WAITING_APPROVAL:
                    transfer.last_progress = time.monotonic()
                    await asyncio.sleep(self.POLL_SECONDS)
                    continue
                if len(status.received) != len(transfer.sources):
                    raise HubError("The receiver gave an invalid answer.", code="peer_error")
                await self._send_missing(transfer, status)
                continue  # Ask once more: the receiver confirms completion itself.
            except HubError as exc:
                recoverable = isinstance(exc, PeerUnavailableError) or exc.code in (
                    "device_not_found", "unknown_device", "offset_mismatch", "upload_busy", "upload_interrupted",
                    "transfer_closed", "already_verified",
                )  # fmt: skip
                if not recoverable:
                    raise
                if transfer.last_progress > before:
                    backoff = 0.5
                if time.monotonic() - transfer.last_progress > self.GIVE_UP_SECONDS:
                    raise HubError(f"The connection did not recover: {exc.message}") from exc
                if isinstance(exc, PeerUnavailableError) or exc.code == "device_not_found":
                    transfer.report.state(TransferState.INTERRUPTED, "Connection lost, trying to resume")
                await asyncio.sleep(backoff)
                backoff = min(backoff * 2, 8.0)

    async def _send_missing(self, transfer: _Outgoing, status: OfferStatus) -> None:
        done = set(status.verified)
        confirmed = sum(source.size for index, source in enumerate(transfer.sources) if index in done)
        transfer.view.files_done = len(done)
        transfer.report.state(TransferState.TRANSFERRING)
        for index, source in enumerate(transfer.sources):
            if index in done:
                continue
            offset = status.received[index]
            transfer.view.current_file = Path(source.relative).name
            if offset < source.size:
                await self._client.request(
                    transfer.view.device_id,
                    "POST",
                    "/files/upload",
                    params={"transfer_id": transfer.remote_id, "index": index, "offset": offset},
                    headers={
                        TRANSFER_HEADER: transfer.token,
                        "Content-Length": str(source.size - offset),
                        "Content-Type": "application/octet-stream",
                    },
                    content=self._read(transfer, index, offset, confirmed),
                    timeout=_UPLOAD_TIMEOUT,
                )
            digest = await self._digest(transfer, index)
            await self._call(transfer, "POST", f"/items/{index}/complete", {"sha256": digest})
            confirmed += source.size
            transfer.view.files_done += 1
            transfer.last_progress = time.monotonic()
            transfer.report.progress(confirmed)

    async def _read(self, transfer: _Outgoing, index: int, offset: int, confirmed: int) -> AsyncIterator[bytes]:
        """Stream a file from ``offset``, hashing every byte exactly once across retries."""
        source = transfer.sources[index]
        hasher, hashed = transfer.hashers.get(index, (hashlib.sha256(), 0))
        if hashed < offset:  # The receiver has bytes this hasher never saw. Start the hash again.
            await self._digest(transfer, index)
            hasher, hashed = transfer.hashers[index]
        handle = await asyncio.to_thread(self._open, source)
        try:
            await asyncio.to_thread(handle.seek, offset)
            position = offset

            def read() -> bytes:
                nonlocal hashed
                data = handle.read(min(READ_SIZE, source.size - position))
                fresh = data[max(0, hashed - position) :]
                if fresh:
                    hasher.update(fresh)
                    hashed += len(fresh)
                return data

            while position < source.size:
                data = await asyncio.to_thread(read)
                if not data:
                    raise SourceChangedError(f"{source.path.name} changed while it was being sent.")
                transfer.hashers[index] = (hasher, hashed)
                yield data
                position += len(data)
                transfer.last_progress = time.monotonic()
                transfer.report.progress(confirmed + position)
        finally:
            await asyncio.to_thread(handle.close)

    @staticmethod
    def _open(source: _Source) -> Any:
        handle = open(source.path, "rb")
        info = os.fstat(handle.fileno())
        if (info.st_size, info.st_mtime_ns) != (source.size, source.mtime_ns):
            handle.close()
            raise SourceChangedError(f"{source.path.name} changed after it was selected. Choose it again.")
        return handle

    async def _digest(self, transfer: _Outgoing, index: int) -> str:
        source = transfer.sources[index]
        hasher, hashed = transfer.hashers.get(index, (hashlib.sha256(), 0))
        if hashed != source.size:

            def full_hash() -> Any:
                with self._open(source) as handle:
                    return hashlib.file_digest(handle, "sha256")

            hasher = await asyncio.to_thread(full_hash)
            transfer.hashers[index] = (hasher, source.size)
        return hasher.hexdigest()

    async def _call(self, transfer: _Outgoing, method: str, suffix: str, body: Any = None) -> Any:
        return await self._client.request(
            transfer.view.device_id,
            method,
            f"/files/offers/{transfer.remote_id}{suffix}",
            json=body,
            headers={TRANSFER_HEADER: transfer.token},
        )

    # Helpers ----------------------------------------------------------------------------------

    def _get(self, transfer_id: str) -> _Outgoing:
        transfer = self._outgoing.get(transfer_id)
        if transfer is None:
            raise NotFoundError("That transfer does not exist.", code="transfer_not_found")
        return transfer

    def _finish(self, transfer: _Outgoing, state: TransferState, error: str = "") -> None:
        if transfer.view.state in FINAL_STATES:
            return
        transfer.view.finished_at = time.time()
        transfer.view.current_file = ""
        transfer.view.can_retry = state is not TransferState.COMPLETED
        if state is TransferState.COMPLETED:
            transfer.view.files_done = transfer.view.file_count
            transfer.view.transferred_bytes = transfer.view.total_bytes
        transfer.report.state(state, error)

    def _trim_history(self) -> None:
        finished = [key for key, value in self._outgoing.items() if value.view.state in FINAL_STATES]
        for key in finished[: max(0, len(finished) - self.MAX_HISTORY)]:
            del self._outgoing[key]
