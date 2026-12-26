"""Settings of this hub. Only the local user can read or change them."""

from __future__ import annotations

import asyncio
from typing import Literal

from fastapi import APIRouter
from pydantic import BaseModel

from backend.api.deps import Runtime
from backend.config.settings import SettingsUpdate
from backend.models.common import OkResponse, SettingsResponse
from backend.services.firewall import start_setup
from backend.services.native_dialog import choose_paths

router = APIRouter(prefix="/settings", tags=["Settings"])

_TITLES = {"download_dir": "Choose the folder for received files", "cs2_server_dir": "Choose the CS2 server folder"}


class BrowseRequest(BaseModel):
    field: Literal["download_dir", "cs2_server_dir"]


@router.get("", summary="Read settings")
async def read_settings(runtime: Runtime) -> SettingsResponse:
    return runtime.settings_response()


@router.patch("", summary="Change settings")
async def change_settings(update: SettingsUpdate, runtime: Runtime) -> SettingsResponse:
    return await runtime.update_settings(update)


@router.post("/browse", summary="Choose a folder in a native dialog and save it")
async def browse(request: BrowseRequest, runtime: Runtime) -> SettingsResponse:
    paths = await asyncio.to_thread(choose_paths, "folder", _TITLES[request.field])
    if not paths:
        return runtime.settings_response()
    return await runtime.update_settings(SettingsUpdate(**{request.field: str(paths[0])}))


@router.post("/firewall", summary="Start the firewall setup. Windows asks for administrator rights")
async def firewall() -> OkResponse:
    await asyncio.to_thread(start_setup)
    return OkResponse()
