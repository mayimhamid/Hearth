"""File transfer models."""

from __future__ import annotations

from enum import StrEnum
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

from backend.models.devices import DeviceId

TransferId = Annotated[str, Field(pattern=r"^[0-9a-f]{32}$")]
Sha256 = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
MAX_ITEMS = 5000


class TransferState(StrEnum):
    WAITING_APPROVAL = "waiting_approval"
    TRANSFERRING = "transferring"
    #: The connection dropped and the transfer is waiting to resume.
    INTERRUPTED = "interrupted"
    COMPLETED = "completed"
    REJECTED = "rejected"
    CANCELLED = "cancelled"
    EXPIRED = "expired"
    FAILED = "failed"


FINAL_STATES = frozenset(
    {
        TransferState.COMPLETED,
        TransferState.REJECTED,
        TransferState.CANCELLED,
        TransferState.EXPIRED,
        TransferState.FAILED,
    }
)


class FileItem(BaseModel):
    model_config = ConfigDict(extra="forbid")
    #: Relative path with forward slashes, for example ``maps/readme.txt``.
    path: str = Field(min_length=1, max_length=1024)
    size: int = Field(ge=0, le=1 << 50)


class FileOffer(BaseModel):
    model_config = ConfigDict(extra="forbid")
    items: list[FileItem] = Field(min_length=1, max_length=MAX_ITEMS)


class OfferResponse(BaseModel):
    transfer_id: TransferId
    token: str = Field(min_length=16, max_length=128)
    state: TransferState


class OfferStatus(BaseModel):
    """Lets the sender see the decision and where to resume."""

    transfer_id: TransferId
    state: TransferState
    error: str = Field(default="", max_length=500)
    #: Bytes safely received per item index.
    received: list[int] = Field(max_length=MAX_ITEMS)
    #: Indexes whose SHA-256 was verified.
    verified: list[int] = Field(max_length=MAX_ITEMS)


class UploadResponse(BaseModel):
    received: int


class CompleteRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    sha256: Sha256


class CompleteResponse(BaseModel):
    verified: Literal[True] = True
    sha256: Sha256


class TransferView(BaseModel):
    """One transfer as shown to the local user."""

    id: TransferId
    direction: Literal["incoming", "outgoing"]
    device_id: DeviceId
    device_name: str
    device_ip: str
    state: TransferState
    title: str
    file_count: int
    files_done: int = 0
    total_bytes: int
    transferred_bytes: int = 0
    bytes_per_second: float = 0.0
    current_file: str = ""
    error: str = ""
    created_at: float
    finished_at: float | None = None
    can_retry: bool = False
    #: The first files of the offer, so the receiver can see what is being approved.
    preview: list[FileItem] = Field(default_factory=list)


class ReceivedFile(BaseModel):
    file_id: TransferId
    name: str
    size: int
    sha256: Sha256
    from_name: str
    received_at: float
    available: bool = True


class FilesResponse(BaseModel):
    transfers: list[TransferView]
    received: list[ReceivedFile]
    download_dir: str


class SelectRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: Literal["files", "folder"]


class Selection(BaseModel):
    """Files chosen in a native dialog. The UI only ever sees this opaque ID, not paths."""

    selection_id: TransferId | None = None
    title: str = ""
    file_count: int = 0
    total_bytes: int = 0
    skipped: int = 0


class SendRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    device_id: DeviceId
    selection_id: TransferId


class SendResponse(BaseModel):
    transfer: TransferView
