"""CS2 installation, server status and logs. Passwords never appear in these responses."""

from __future__ import annotations

import asyncio
from typing import Annotated

from fastapi import APIRouter, Query

from backend.api.deps import Runtime
from backend.cs2.detect import inspect_installation, install_steps
from backend.models.cs2 import InstallationStatus, InstallStep, ServerStatus

router = APIRouter(prefix="/cs2", tags=["CS2 server"])


@router.get("/installation", summary="Detect Steam, SteamCMD and CS2")
async def installation(runtime: Runtime) -> InstallationStatus:
    return await asyncio.to_thread(inspect_installation, runtime.store.current.cs2)


@router.get("/instructions", summary="How to install a dedicated server")
async def instructions() -> list[InstallStep]:
    return install_steps()


@router.get("/status", summary="Status of the local game server")
async def status(runtime: Runtime) -> ServerStatus:
    return runtime.game_server.status


@router.get("/logs", summary="Recent output of the game server")
async def logs(runtime: Runtime, limit: Annotated[int, Query(ge=1, le=2000)] = 500) -> list[dict]:
    return runtime.game_server.log_tail(limit)
