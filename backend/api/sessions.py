"""Game sessions. Local and hub-to-hub callers share these paths but not their permissions."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Header, Path

from backend.api.deps import CallerDep, Runtime
from backend.models.common import OkResponse
from backend.models.sessions import (
    JoinRequest,
    JoinResponse,
    LaunchResponse,
    LocalJoinResponse,
    MemberSessionResponse,
    MemberStatusRequest,
    SessionCreate,
    SessionInfo,
    SessionView,
)
from backend.sessions.manager import MEMBER_HEADER

router = APIRouter(prefix="/sessions", tags=["Sessions"])

SessionPath = Annotated[str, Path(pattern=r"^[0-9a-f]{32}$")]
MemberToken = Annotated[str, Header(alias=MEMBER_HEADER, max_length=128)]


@router.get("", summary="List sessions")
async def list_sessions(caller: CallerDep, runtime: Runtime) -> dict[str, list[SessionView] | list[SessionInfo]]:
    """The local user sees every session. Other hubs only see announced sessions hosted here."""
    return {"sessions": runtime.sessions.views() if caller.is_local else runtime.sessions.announced()}


@router.post("", status_code=201, summary="Create a session and start its game server")
async def create_session(request: SessionCreate, runtime: Runtime) -> SessionView:
    return await runtime.sessions.create(request)


@router.get("/{session_id}", summary="Get one session")
async def get_session(
    session_id: SessionPath, caller: CallerDep, runtime: Runtime, member: MemberToken = ""
) -> SessionView | MemberSessionResponse:
    if caller.is_local:
        return runtime.sessions.view(session_id)
    device = caller.require_peer()
    return runtime.sessions.peer_view(session_id, device.device_id, member, caller.reached_ip)


@router.post("/{session_id}/join", summary="Join a session")
async def join_session(
    session_id: SessionPath, request: JoinRequest, caller: CallerDep, runtime: Runtime
) -> LocalJoinResponse | JoinResponse:
    """Joins the application session only. Whether a player is in the game is reported separately."""
    if caller.is_local:
        return await runtime.sessions.join(session_id, request.password)
    return runtime.sessions.peer_join(
        session_id, caller.require_peer(), caller.ip, caller.reached_ip, request.password
    )


@router.post("/{session_id}/leave", summary="Leave a session")
async def leave_session(
    session_id: SessionPath, caller: CallerDep, runtime: Runtime, member: MemberToken = ""
) -> OkResponse:
    if caller.is_local:
        await runtime.sessions.leave(session_id)
    else:
        runtime.sessions.peer_leave(session_id, caller.require_peer().device_id, member)
    return OkResponse()


@router.post("/{session_id}/member-status", tags=["Hub to hub"], summary="Report that a member is starting CS2")
async def member_status(
    session_id: SessionPath, request: MemberStatusRequest, caller: CallerDep, runtime: Runtime, member: MemberToken = ""
) -> OkResponse:
    runtime.sessions.peer_status(session_id, caller.require_peer().device_id, member, request.state)
    return OkResponse()


@router.delete("/{session_id}", summary="Close a hosted session and stop its server")
async def delete_session(session_id: SessionPath, runtime: Runtime) -> OkResponse:
    await runtime.sessions.delete(session_id)
    return OkResponse()


@router.post("/{session_id}/server/start", summary="Start the game server of a hosted session again")
async def start_server(session_id: SessionPath, runtime: Runtime) -> SessionView:
    return await runtime.sessions.start_server(session_id)


@router.post("/{session_id}/server/stop", summary="Stop the game server but keep the session")
async def stop_server(session_id: SessionPath, runtime: Runtime) -> SessionView:
    return await runtime.sessions.stop_server(session_id)


@router.post("/{session_id}/launch", summary="Start CS2 on this PC and connect to the session's server")
async def launch(session_id: SessionPath, runtime: Runtime) -> LaunchResponse:
    return await runtime.sessions.launch(session_id)


@router.post("/{session_id}/verify", summary="Check whether this PC can reach the game server")
async def verify(session_id: SessionPath, runtime: Runtime) -> SessionView:
    return await runtime.sessions.verify(session_id)
