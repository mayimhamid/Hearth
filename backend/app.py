"""Builds the FastAPI application."""

from __future__ import annotations

import logging
import sys
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.openapi.docs import get_swagger_ui_html
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException
from swagger_ui_bundle import swagger_ui_path

from backend import APP_NAME, __version__
from backend.api import cs2, devices, files, health, sessions, settings, ws
from backend.api.openapi import use_openapi_30
from backend.errors import HubError
from backend.models.common import ErrorBody, ErrorResponse
from backend.runtime import HubRuntime
from backend.security.access import API, AccessControlMiddleware, LocalAuth

log = logging.getLogger(__name__)

DESCRIPTION = """
API of one Hearth.

Routes tagged **Hub to hub** are called by other hubs on the same network. All other routes only work
from this PC and need the token that the dashboard receives as a cookie.

Real-time updates: `ws://127.0.0.1:8765/api/v1/ws` (dashboard) and `/api/v1/peer/ws` (hub to hub).
"""


def frontend_dir() -> Path:
    """The frontend folder, both from source and inside a PyInstaller build."""
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent.parent))
    return base / "frontend"


def _error(status: int, code: str, message: str, details: list[dict] | None = None) -> JSONResponse:
    body = ErrorResponse(error=ErrorBody(code=code, message=message, details=details))
    return JSONResponse(body.model_dump(exclude_none=True), status_code=status)


def _add_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(HubError)
    async def hub_error(_request: Request, exc: HubError) -> JSONResponse:
        return _error(exc.status_code, exc.code, exc.message)

    @app.exception_handler(RequestValidationError)
    async def validation_error(_request: Request, exc: RequestValidationError) -> JSONResponse:
        # Only the location and message are returned, so a rejected password is never echoed.
        details = [{"field": ".".join(map(str, item["loc"][1:])), "message": item["msg"]} for item in exc.errors()]
        first = details[0] if details else {"field": "", "message": "invalid"}
        message = f"{first['field'] or 'Request'}: {first['message']}"
        return _error(422, "validation_error", message, details)

    @app.exception_handler(HTTPException)
    async def http_error(_request: Request, exc: HTTPException) -> JSONResponse:
        code = {404: "not_found", 405: "method_not_allowed"}.get(exc.status_code, "http_error")
        return _error(exc.status_code, code, str(exc.detail))

    @app.exception_handler(Exception)
    async def unexpected(request: Request, exc: Exception) -> JSONResponse:
        log.error("Unhandled error in %s %s", request.method, request.url.path, exc_info=exc)
        return _error(500, "internal_error", "Something went wrong. Details are on the Logs page.")


def create_app(runtime: HubRuntime) -> FastAPI:
    app = FastAPI(
        title=APP_NAME,
        version=__version__,
        description=DESCRIPTION,
        docs_url=None,
        redoc_url=None,
        openapi_url=f"{API}/openapi.json",
        responses={"4XX": {"model": ErrorResponse, "description": "The request was refused"}},
    )
    app.state.runtime = runtime
    use_openapi_30(app)
    _add_error_handlers(app)
    for module in (health, devices, sessions, files, cs2, settings, ws):
        app.include_router(module.router, prefix=API)

    def with_token(request: Request, response: Response) -> Response:
        port = request.scope["server"][1]
        response.set_cookie(
            LocalAuth.cookie_name(port), runtime.auth.token, httponly=True, samesite="strict", path="/"
        )
        return response

    root = frontend_dir()

    # Handlers must be coroutines. FastAPI runs plain functions in worker threads, and the services
    # behind these routes only work on the event loop.
    @app.get("/", include_in_schema=False)
    async def index(request: Request) -> Response:
        return with_token(request, FileResponse(root / "index.html"))

    @app.get("/docs", include_in_schema=False)
    async def docs(request: Request) -> Response:
        page = get_swagger_ui_html(
            openapi_url=f"{API}/openapi.json",
            title=f"{APP_NAME} API",
            swagger_js_url="/swagger/swagger-ui-bundle.js",
            swagger_css_url="/swagger/swagger-ui.css",
            swagger_favicon_url="/assets/icon.svg",
        )
        return with_token(request, page)

    @app.get("/favicon.ico", include_in_schema=False)
    async def favicon() -> Response:
        return FileResponse(root / "assets" / "icon.svg", media_type="image/svg+xml")

    for folder in ("css", "js", "assets"):
        app.mount(f"/{folder}", StaticFiles(directory=root / folder, check_dir=False), name=folder)
    # Served from this PC, so the API page works without internet and runs no third-party code.
    app.mount("/swagger", StaticFiles(directory=swagger_ui_path), name="swagger")
    app.add_middleware(AccessControlMiddleware, auth=runtime.auth, peer_allowed=runtime.peer_allowed)
    return app
