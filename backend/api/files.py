"""File transfer endpoints. No endpoint accepts or returns a filesystem path from another device."""

from __future__ import annotations

import asyncio
import os
from pathlib import Path as FilePath
from typing import Annotated

from fastapi import APIRouter, Header, Path, Query, Request
from fastapi.responses import FileResponse

from backend.api.deps import CallerDep, Runtime
from backend.config.settings import validate_directory_setting
from backend.errors import HubError
from backend.files.sender import TRANSFER_HEADER
from backend.models.common import OkResponse
from backend.models.files import (
    CompleteRequest,
    CompleteResponse,
    FileOffer,
    FilesResponse,
    OfferResponse,
    OfferStatus,
    Selection,
    SelectRequest,
    SendRequest,
    SendResponse,
    TransferView,
    UploadResponse,
)
from backend.services.native_dialog import choose_paths

router = APIRouter(prefix="/files", tags=["Files"])

HexId = Annotated[str, Path(pattern=r"^[0-9a-f]{32}$")]
TransferToken = Annotated[str, Header(alias=TRANSFER_HEADER, max_length=128)]


# Local user -------------------------------------------------------------------------------------


@router.get("", summary="List transfers and received files")
async def list_files(runtime: Runtime) -> FilesResponse:
    return runtime.files()


@router.post("/select", summary="Open a native dialog to choose files or a folder")
async def select(request: SelectRequest, runtime: Runtime) -> Selection:
    return await runtime.sender.select(await asyncio.to_thread(choose_paths, request.kind))


@router.post("/send", status_code=202, summary="Offer selected files to a device")
async def send(request: SendRequest, runtime: Runtime) -> SendResponse:
    return SendResponse(transfer=runtime.sender.send(request.device_id, request.selection_id))


@router.post("/offers/{transfer_id}/accept", summary="Accept an incoming offer")
async def accept(transfer_id: HexId, runtime: Runtime) -> TransferView:
    return await runtime.receiver.accept(transfer_id)


@router.post("/offers/{transfer_id}/reject", summary="Reject an incoming offer")
async def reject(transfer_id: HexId, runtime: Runtime) -> TransferView:
    return runtime.receiver.reject(transfer_id)


@router.post("/transfers/{transfer_id}/cancel", summary="Cancel a transfer in either direction")
async def cancel(transfer_id: HexId, runtime: Runtime) -> TransferView:
    if runtime.sender.has(transfer_id):
        return await runtime.sender.cancel(transfer_id)
    return await runtime.receiver.cancel(transfer_id)


@router.post("/transfers/{transfer_id}/retry", status_code=202, summary="Offer a failed transfer again")
async def retry(transfer_id: HexId, runtime: Runtime) -> TransferView:
    return runtime.sender.retry(transfer_id)


@router.post("/open-folder", summary="Open the download folder in Explorer")
async def open_folder(runtime: Runtime) -> OkResponse:
    try:
        folder: FilePath = validate_directory_setting(runtime.store.current.files.download_dir)
        await asyncio.to_thread(folder.mkdir, parents=True, exist_ok=True)
        await asyncio.to_thread(os.startfile, folder)
    except (OSError, ValueError, AttributeError) as exc:
        raise HubError(f"The folder could not be opened: {exc}", code="open_failed") from exc
    return OkResponse()


@router.get("/{file_id}/download", summary="Download a file this hub received", response_class=FileResponse)
async def download(file_id: HexId, runtime: Runtime) -> FileResponse:
    path, info = runtime.receiver.locate(file_id)
    return FileResponse(
        path, filename=info.name, media_type="application/octet-stream", headers={"X-Content-SHA256": info.sha256}
    )


# Other hubs -------------------------------------------------------------------------------------


@router.post("/offers", tags=["Hub to hub"], status_code=202, summary="Offer files to this hub")
async def offer(request: FileOffer, caller: CallerDep, runtime: Runtime) -> OfferResponse:
    return runtime.receiver.offer(request, caller.require_peer(), caller.ip)


@router.get("/offers/{transfer_id}", tags=["Hub to hub"], summary="Check an offer and where to resume")
async def offer_status(
    transfer_id: HexId, caller: CallerDep, runtime: Runtime, token: TransferToken = ""
) -> OfferStatus:
    runtime.receiver.authenticate(transfer_id, token, caller.require_peer().device_id)
    return runtime.receiver.status(transfer_id)


@router.post("/offers/{transfer_id}/cancel", tags=["Hub to hub"], summary="Withdraw an offer")
async def withdraw(transfer_id: HexId, caller: CallerDep, runtime: Runtime, token: TransferToken = "") -> OkResponse:
    runtime.receiver.authenticate(transfer_id, token, caller.require_peer().device_id)
    await runtime.receiver.cancel(transfer_id, by_sender=True)
    return OkResponse()


@router.post("/upload", tags=["Hub to hub"], summary="Stream the contents of one approved file")
async def upload(
    request: Request,
    caller: CallerDep,
    runtime: Runtime,
    transfer_id: Annotated[str, Query(pattern=r"^[0-9a-f]{32}$")],
    index: Annotated[int, Query(ge=0)],
    offset: Annotated[int, Query(ge=0)] = 0,
    token: TransferToken = "",
) -> UploadResponse:
    """The raw body is written to disk as it arrives. ``offset`` continues an interrupted upload."""
    runtime.receiver.authenticate(transfer_id, token, caller.require_peer().device_id)
    return UploadResponse(received=await runtime.receiver.receive(transfer_id, index, offset, request.stream()))


@router.post("/offers/{transfer_id}/items/{index}/complete", tags=["Hub to hub"], summary="Verify a file's SHA-256")
async def complete(
    transfer_id: HexId,
    index: Annotated[int, Path(ge=0)],
    request: CompleteRequest,
    caller: CallerDep,
    runtime: Runtime,
    token: TransferToken = "",
) -> CompleteResponse:
    runtime.receiver.authenticate(transfer_id, token, caller.require_peer().device_id)
    return CompleteResponse(sha256=await runtime.receiver.complete(transfer_id, index, request.sha256))
