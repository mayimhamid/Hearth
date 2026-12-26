"""Receives files from other hubs, after the local user approves each offer.

Data is written to numbered ``.part`` files in a staging folder and hashed as it arrives. A file only
gets its real name, inside the download folder, after its SHA-256 matches the sender's.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import secrets
import shutil
import time
import uuid
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ValidationError
from starlette.requests import ClientDisconnect

from backend.config.settings import FileSettings, validate_directory_setting
from backend.errors import ConflictError, ForbiddenError, HubError, NotFoundError, TooManyRequestsError
from backend.files.progress import ProgressReporter
from backend.models.devices import Device
from backend.models.files import (
    FINAL_STATES,
    FileOffer,
    OfferResponse,
    OfferStatus,
    ReceivedFile,
    TransferState,
    TransferView,
)
from backend.security.paths import UnsafePathError, resolve_inside, sanitize_relative_path, unique_path
from backend.services.events import EventBus

log = logging.getLogger(__name__)

STAGING_NAME = ".lgh-incoming"
WRITE_SIZE = 1 << 20
SPARE_DISK_BYTES = 256 * 1024 * 1024


class _Record(BaseModel):
    """A received file remembered across restarts. The path never leaves this PC."""

    info: ReceivedFile
    root: str
    path: str


@dataclass
class _Item:
    size: int
    relative: Path
    received: int = 0
    verified: bool = False
    hasher: Any = field(default_factory=hashlib.sha256)
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)


@dataclass
class _Incoming:
    view: TransferView
    report: ProgressReporter
    token: str
    items: list[_Item]
    root: Path | None = None
    last_activity: float = field(default_factory=time.monotonic)

    @property
    def staging(self) -> Path:
        assert self.root is not None
        return self.root / STAGING_NAME / self.view.id


class FileReceiver:
    MAX_WAITING_PER_DEVICE = 3
    MAX_WAITING_TOTAL = 20
    MAX_HISTORY = 100
    #: A pulled cable sends no disconnect, so a silent upload is treated as interrupted.
    STALL_SECONDS = 20.0

    def __init__(self, settings: Callable[[], FileSettings], data_dir: Path, bus: EventBus) -> None:
        self._settings = settings
        self._bus = bus
        self._index_path = data_dir / "received.json"
        self._incoming: dict[str, _Incoming] = {}
        self._records: dict[str, _Record] = self._load_index()

    # Offers -----------------------------------------------------------------------------------

    def views(self) -> list[TransferView]:
        return [item.view for item in self._incoming.values()]

    def offer(self, offer: FileOffer, sender: Device, ip: str) -> OfferResponse:
        """Register an offer. Nothing is written until the user accepts it."""
        waiting = [t for t in self._incoming.values() if t.view.state is TransferState.WAITING_APPROVAL]
        if (
            sum(t.view.device_id == sender.device_id for t in waiting) >= self.MAX_WAITING_PER_DEVICE
            or len(waiting) >= self.MAX_WAITING_TOTAL
        ):
            raise TooManyRequestsError("Earlier offers are still waiting for an answer.")
        total = sum(item.size for item in offer.items)
        limit = self._settings().max_transfer_gb * 1024**3
        if total > limit:
            raise HubError("The transfer is larger than the receiver allows.", code="too_large", status_code=413)
        try:
            items = [_Item(item.size, sanitize_relative_path(item.path)) for item in offer.items]
        except UnsafePathError as exc:
            raise HubError(str(exc), code="unsafe_path", status_code=422) from exc

        first = items[0].relative
        folder = len(first.parts) > 1 and all(item.relative.parts[0] == first.parts[0] for item in items)
        title = first.parts[0] if folder or len(items) == 1 else f"{len(items)} files"
        view = TransferView(
            id=uuid.uuid4().hex,
            direction="incoming",
            device_id=sender.device_id,
            device_name=sender.name,
            device_ip=ip,
            state=TransferState.WAITING_APPROVAL,
            title=title,
            file_count=len(items),
            total_bytes=total,
            created_at=time.time(),
            # Show the names that would really be written, not what the sender claims.
            preview=[{"path": i.relative.as_posix(), "size": i.size} for i in items[:20]],  # type: ignore[misc]
        )
        transfer = _Incoming(view, ProgressReporter(view, self._bus.publish), secrets.token_urlsafe(24), items)
        self._trim_history()
        self._incoming[view.id] = transfer
        log.info("%s (%s) offers %s file(s), %s bytes", sender.name, ip, len(items), total)
        transfer.report.publish()
        return OfferResponse(transfer_id=view.id, token=transfer.token, state=view.state)

    async def accept(self, transfer_id: str) -> TransferView:
        transfer = self._get(transfer_id)
        if transfer.view.state is not TransferState.WAITING_APPROVAL:
            raise ConflictError("This offer is no longer waiting for an answer.", code="transfer_closed")
        root = await asyncio.to_thread(self._prepare_destination, transfer)
        if transfer.view.state is not TransferState.WAITING_APPROVAL:  # Withdrawn while preparing.
            raise ConflictError("This offer is no longer waiting for an answer.", code="transfer_closed")
        transfer.root = root
        await asyncio.to_thread(transfer.staging.mkdir, parents=True, exist_ok=True)
        transfer.last_activity = time.monotonic()
        log.info("Accepted files from %s", transfer.view.device_name)
        transfer.report.state(TransferState.TRANSFERRING)
        return transfer.view

    def _prepare_destination(self, transfer: _Incoming) -> Path:
        try:
            root = validate_directory_setting(self._settings().download_dir)
            root.mkdir(parents=True, exist_ok=True)
            root = root.resolve()
            free = shutil.disk_usage(root).free
        except (OSError, ValueError) as exc:
            raise HubError(f"The download folder cannot be used: {exc}", code="destination_unavailable") from exc
        if free < transfer.view.total_bytes + SPARE_DISK_BYTES:
            raise ConflictError("There is not enough free disk space for these files.", code="disk_full")
        self._rename_existing_folders(root, transfer.items)
        return root

    @staticmethod
    def _rename_existing_folders(root: Path, items: list[_Item]) -> None:
        """Never merge into a folder that already exists: ``maps`` becomes ``maps (2)``."""
        renamed: dict[str, str] = {}
        for item in items:
            if len(item.relative.parts) > 1:
                top = item.relative.parts[0]
                name = renamed.setdefault(top, unique_path(root / top).name)
                item.relative = Path(name, *item.relative.parts[1:])

    def reject(self, transfer_id: str) -> TransferView:
        transfer = self._get(transfer_id)
        if transfer.view.state is not TransferState.WAITING_APPROVAL:
            raise ConflictError("This offer is no longer waiting for an answer.", code="transfer_closed")
        self._finish(transfer, TransferState.REJECTED)
        return transfer.view

    async def cancel(self, transfer_id: str, by_sender: bool = False) -> TransferView:
        transfer = self._get(transfer_id)
        if transfer.view.state not in FINAL_STATES:
            self._finish(transfer, TransferState.CANCELLED, "Cancelled by the sender" if by_sender else "")
        return transfer.view

    # Data from the sender ---------------------------------------------------------------------

    def authenticate(self, transfer_id: str, token: str, device_id: str) -> None:
        """Each transfer has its own token, known only to the hub that made the offer."""
        transfer = self._incoming.get(transfer_id)
        if (
            transfer is None
            or transfer.view.device_id != device_id
            or not secrets.compare_digest(transfer.token.encode(), token.encode())
        ):
            raise ForbiddenError("Unknown transfer.", code="unknown_transfer")

    def status(self, transfer_id: str) -> OfferStatus:
        transfer = self._get(transfer_id)
        return OfferStatus(
            transfer_id=transfer_id,
            state=transfer.view.state,
            error=transfer.view.error,
            received=[item.received for item in transfer.items],
            verified=[index for index, item in enumerate(transfer.items) if item.verified],
        )

    async def receive(self, transfer_id: str, index: int, offset: int, stream: AsyncIterator[bytes]) -> int:
        """Append a stream to one file. Returns the total number of bytes received for it."""
        transfer, item = self._open_item(transfer_id, index)
        if item.lock.locked():
            raise ConflictError("This file is already being received.", code="upload_busy")
        async with item.lock:
            if offset != item.received:
                raise ConflictError(f"Resume from byte {item.received}.", code="offset_mismatch")
            transfer.view.current_file = item.relative.name
            if transfer.view.state is TransferState.INTERRUPTED:
                transfer.report.state(TransferState.TRANSFERRING)
            part = transfer.staging / f"{index}.part"
            try:
                handle = await asyncio.to_thread(self._open_part, part, offset)
            except OSError as exc:
                self._finish(transfer, TransferState.FAILED, f"Could not write to the disk: {exc.strerror}")
                raise HubError("The receiver could not write the file.", code="write_failed", status_code=507) from exc
            try:
                await self._write_stream(transfer, item, handle, stream)
            except (ClientDisconnect, TimeoutError) as exc:
                if transfer.view.state not in FINAL_STATES:
                    log.info("The connection from %s dropped, waiting for it to resume", transfer.view.device_name)
                    transfer.report.state(TransferState.INTERRUPTED, "Connection lost, waiting for the sender")
                raise ConflictError("The upload was interrupted.", code="upload_interrupted") from exc
            except OSError as exc:
                self._finish(transfer, TransferState.FAILED, f"Could not write to the disk: {exc.strerror}")
                raise HubError("The receiver could not write the file.", code="write_failed", status_code=507) from exc
            finally:
                await asyncio.to_thread(handle.close)
                if transfer.view.state in FINAL_STATES:
                    await asyncio.to_thread(self._remove_staging, transfer)
            return item.received

    async def _write_stream(self, transfer: _Incoming, item: _Item, handle: Any, stream: AsyncIterator[bytes]) -> None:
        buffer = bytearray()

        def store(data: bytes) -> None:
            handle.write(data)
            item.hasher.update(data)
            item.received += len(data)

        try:
            iterator = aiter(stream)
            while True:
                try:
                    async with asyncio.timeout(self.STALL_SECONDS):
                        chunk = await anext(iterator)
                except StopAsyncIteration:
                    break
                if transfer.view.state is not TransferState.TRANSFERRING:
                    raise ConflictError("The transfer was stopped.", code="transfer_closed")
                if item.received + len(buffer) + len(chunk) > item.size:
                    self._finish(transfer, TransferState.FAILED, "The sender sent more data than announced")
                    raise HubError("More data than announced.", code="size_mismatch", status_code=422)
                buffer += chunk
                if len(buffer) >= WRITE_SIZE:
                    data = bytes(buffer)
                    buffer.clear()
                    await asyncio.to_thread(store, data)
                    transfer.last_activity = time.monotonic()
                    transfer.report.progress(sum(entry.received for entry in transfer.items))
        finally:
            # Keep what already arrived, so a resumed transfer continues from here.
            if buffer and transfer.view.state not in FINAL_STATES:
                await asyncio.to_thread(store, bytes(buffer))
            transfer.last_activity = time.monotonic()
        transfer.report.progress(sum(entry.received for entry in transfer.items))

    async def complete(self, transfer_id: str, index: int, sha256: str) -> str:
        """Verify one file and move it into the download folder."""
        transfer, item = self._open_item(transfer_id, index)
        async with item.lock:
            if item.received != item.size:
                raise ConflictError(f"Resume from byte {item.received}.", code="offset_mismatch")
            digest = item.hasher.hexdigest()
            if not secrets.compare_digest(digest, sha256):
                name = item.relative.name
                log.error("SHA-256 mismatch for %s from %s", name, transfer.view.device_name)
                self._finish(transfer, TransferState.FAILED, f"Integrity check failed for {name}. Nothing was kept.")
                await asyncio.to_thread(self._remove_staging, transfer)
                raise HubError("The SHA-256 checksum does not match.", code="integrity_failed", status_code=422)
            try:
                target = await asyncio.to_thread(self._store_final, transfer, item, index)
            except (OSError, UnsafePathError) as exc:
                self._finish(transfer, TransferState.FAILED, f"Could not save {item.relative.name}: {exc}")
                raise HubError("The receiver could not save the file.", code="write_failed", status_code=507) from exc
            item.verified = True
            transfer.last_activity = time.monotonic()
            self._remember(transfer, target, item.size, digest)
        transfer.view.files_done = sum(entry.verified for entry in transfer.items)
        if transfer.view.files_done == len(transfer.items):
            self._finish(transfer, TransferState.COMPLETED)
            await asyncio.to_thread(self._remove_staging, transfer)
        else:
            transfer.report.publish()
        return digest

    def _open_item(self, transfer_id: str, index: int) -> tuple[_Incoming, _Item]:
        transfer = self._get(transfer_id)
        if transfer.view.state is TransferState.WAITING_APPROVAL:
            raise ForbiddenError("The receiver has not accepted these files.", code="not_approved")
        if transfer.view.state in FINAL_STATES:
            raise ConflictError("The transfer is closed.", code="transfer_closed")
        if not 0 <= index < len(transfer.items):
            raise NotFoundError("No such file in this transfer.")
        item = transfer.items[index]
        if item.verified:
            raise ConflictError("This file was already received.", code="already_verified")
        return transfer, item

    @staticmethod
    def _open_part(part: Path, offset: int) -> Any:
        handle = open(part, "ab" if part.exists() else "xb")
        try:
            handle.truncate(offset)
            handle.seek(offset)
        except OSError:
            handle.close()
            raise
        return handle

    @staticmethod
    def _store_final(transfer: _Incoming, item: _Item, index: int) -> Path:
        assert transfer.root is not None
        part = transfer.staging / f"{index}.part"
        if item.size == 0:
            part.touch()
        target = resolve_inside(transfer.root, item.relative)
        target.parent.mkdir(parents=True, exist_ok=True)
        # Resolve again, because the parent folders exist only now.
        target = unique_path(resolve_inside(transfer.root, item.relative))
        os.rename(part, target)  # On Windows this fails instead of replacing an existing file.
        return target

    @staticmethod
    def _remove_staging(transfer: _Incoming) -> None:
        if transfer.root is None:
            return
        shutil.rmtree(transfer.staging, ignore_errors=True)
        try:
            transfer.staging.parent.rmdir()
        except OSError:
            log.debug("Other transfers still use the staging folder")

    # Lifecycle --------------------------------------------------------------------------------

    def _get(self, transfer_id: str) -> _Incoming:
        transfer = self._incoming.get(transfer_id)
        if transfer is None:
            raise NotFoundError("That transfer does not exist.", code="transfer_not_found")
        return transfer

    def _finish(self, transfer: _Incoming, state: TransferState, error: str = "") -> None:
        transfer.view.finished_at = time.time()
        transfer.view.current_file = ""
        log.info("Transfer from %s: %s %s", transfer.view.device_name, state.value, error)
        transfer.report.state(state, error)

    async def tick(self) -> None:
        """Expire unanswered offers and abandoned transfers."""
        settings = self._settings()
        now = time.monotonic()
        for transfer in list(self._incoming.values()):
            idle = now - transfer.last_activity
            if transfer.view.state is TransferState.WAITING_APPROVAL and idle > settings.approval_timeout_seconds:
                self._finish(transfer, TransferState.EXPIRED, "Not answered in time")
            elif (
                transfer.view.state in (TransferState.TRANSFERRING, TransferState.INTERRUPTED)
                and idle > settings.resume_window_seconds
            ):
                self._finish(transfer, TransferState.FAILED, "The sender did not come back")
            if transfer.view.state in FINAL_STATES and not any(item.lock.locked() for item in transfer.items):
                if transfer.root is not None and await asyncio.to_thread(transfer.staging.exists):
                    await asyncio.to_thread(self._remove_staging, transfer)

    async def close(self) -> None:
        for transfer in self._incoming.values():
            if transfer.view.state not in FINAL_STATES:
                self._finish(transfer, TransferState.CANCELLED, "The application was closed")
                await asyncio.to_thread(self._remove_staging, transfer)

    def _trim_history(self) -> None:
        finished = [key for key, value in self._incoming.items() if value.view.state in FINAL_STATES]
        for key in finished[: max(0, len(finished) - self.MAX_HISTORY)]:
            del self._incoming[key]

    # Received files ---------------------------------------------------------------------------

    def received(self) -> list[ReceivedFile]:
        files = []
        for record in reversed(self._records.values()):
            files.append(record.info.model_copy(update={"available": Path(record.path).is_file()}))
        return files

    def locate(self, file_id: str) -> tuple[Path, ReceivedFile]:
        """Find a received file by ID. Only files this hub received itself can be returned."""
        record = self._records.get(file_id)
        if record is None:
            raise NotFoundError("That file does not exist.", code="file_not_found")
        path = Path(record.path)
        if not path.is_file() or not path.resolve().is_relative_to(Path(record.root).resolve()):
            raise NotFoundError("That file was moved or deleted.", code="file_not_found")
        return path, record.info

    def _remember(self, transfer: _Incoming, target: Path, size: int, digest: str) -> None:
        info = ReceivedFile(
            file_id=uuid.uuid4().hex,
            name=target.name,
            size=size,
            sha256=digest,
            from_name=transfer.view.device_name,
            received_at=time.time(),
        )
        self._records[info.file_id] = _Record(info=info, root=str(transfer.root), path=str(target))
        while len(self._records) > 500:
            del self._records[next(iter(self._records))]
        self._save_index()
        self._bus.publish("file.received", info)

    def _save_index(self) -> None:
        temp = self._index_path.with_suffix(".tmp")
        try:
            temp.write_text(json.dumps([r.model_dump() for r in self._records.values()]), encoding="utf-8")
            os.replace(temp, self._index_path)
        except OSError:
            log.exception("Could not save the list of received files")

    def _load_index(self) -> dict[str, _Record]:
        try:
            records = [_Record.model_validate(item) for item in json.loads(self._index_path.read_text("utf-8"))]
            return {record.info.file_id: record for record in records}
        except FileNotFoundError:
            return {}
        except (OSError, ValueError, ValidationError, TypeError):
            log.exception("The list of received files is unreadable and was reset")
            return {}
