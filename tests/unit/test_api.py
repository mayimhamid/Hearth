"""HTTP API behaviour for the local user, plus who is allowed to call what."""

from __future__ import annotations

import inspect
import json
import re

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from backend.app import create_app
from backend.config.settings import AppSettings, SettingsStore
from backend.models.devices import DeviceIdentity
from backend.networking.interfaces import Interface
from backend.runtime import HubRuntime
from backend.security.access import TOKEN_HEADER, is_peer_route

PORT = 8765
LAN_IP = "192.168.50.10"
PEER_ID, PEER_IP = "b" * 32, "192.168.50.20"
API = "/api/v1"
WS = f"ws://127.0.0.1:{PORT}{API}/ws"


@pytest.fixture
def runtime(tmp_path, monkeypatch):
    from backend.cs2 import detect

    monkeypatch.setattr(detect, "_steam_root", lambda: None)
    monkeypatch.setattr(detect, "find_steamcmd", lambda settings: None)
    monkeypatch.setenv("SystemDrive", str(tmp_path / "none"))
    settings = AppSettings(device={"name": "PC A"}, files={"download_dir": str(tmp_path / "downloads")})
    runtime = HubRuntime(tmp_path / "data", store=SettingsStore(tmp_path / "data", settings), check_firewall=False)
    runtime.interfaces = [Interface("Ethernet", LAN_IP, 24)]
    return runtime


@pytest.fixture
def app(runtime):
    return create_app(runtime)


@pytest.fixture
def local(app, runtime):
    client = TestClient(app, base_url=f"http://127.0.0.1:{PORT}", client=("127.0.0.1", 50000))
    client.headers[TOKEN_HEADER] = runtime.auth.token
    return client


@pytest.fixture
def stranger(app):
    """A computer on the LAN that has not introduced itself."""
    return TestClient(app, base_url=f"http://{LAN_IP}:{PORT}", client=(PEER_IP, 50000))


@pytest.fixture
def peer(stranger, runtime):
    """Another hub on the LAN."""
    identity = DeviceIdentity(device_id=PEER_ID, name="PC B", version="1.0.0", http_port=8765)
    runtime.registry.observe(identity, PEER_IP)
    stranger.headers["X-LGH-Device"] = PEER_ID
    return stranger


# Local user -------------------------------------------------------------------------------------


def test_health(local):
    body = local.get(f"{API}/health").json()
    assert body["status"] == "ok" and body["name"] == "PC A" and re.fullmatch(r"[0-9a-f]{32}", body["device_id"])


@pytest.mark.parametrize("path", ["devices", "sessions", "files", "settings", "status", "messages", "cs2/status", "logs"])
def test_read_endpoints_work_on_an_idle_hub(local, path):
    assert local.get(f"{API}/{path}").status_code == 200


def test_errors_have_one_shape(local):
    for response, status, code in (
        (local.get(f"{API}/sessions/{'0' * 32}"), 404, "session_not_found"),
        (local.get(f"{API}/nothing-here"), 404, "not_found"),
        (local.get(f"{API}/sessions/not-an-id"), 422, "validation_error"),
        (local.put(f"{API}/settings"), 405, "method_not_allowed"),
        (local.post(f"{API}/sessions", json={"name": "x", "server": {"max_players": 500}}), 422, "validation_error"),
        (local.post(f"{API}/sessions", content=b"{broken", headers={"content-type": "application/json"}), 422,
         "validation_error"),
    ):  # fmt: skip
        assert response.status_code == status, response.text
        assert response.json()["error"]["code"] == code and response.json()["error"]["message"]


def test_rejected_passwords_are_not_echoed(local):
    body = {"name": "x", "server": {"game_password": "secret with spaces"}}
    assert "secret with spaces" not in local.post(f"{API}/sessions", json=body).text


def test_creating_a_session_without_cs2_fails_honestly(local):
    session = local.post(f"{API}/sessions", json={"name": "Friday", "password": "hunter2"}).json()
    assert session["state"] == "server_failed" and "No CS2 server installation" in session["state_detail"]
    assert session["announced"] is False and session["connection"] is None
    assert "hunter2" not in local.get(f"{API}/status").text
    assert local.post(f"{API}/sessions", json={"name": "Second"}).status_code == 409
    assert local.delete(f"{API}/sessions/{session['id']}").status_code == 200
    assert local.get(f"{API}/sessions").json() == {"sessions": []}


def test_settings_update_and_validation(local):
    assert local.patch(f"{API}/settings", json={"device_name": "Desk"}).json()["settings"]["device"]["name"] == "Desk"
    assert local.get(f"{API}/health").json()["name"] == "Desk"
    assert local.patch(f"{API}/settings", json={"http_port": 9000}).json()["restart_required"] is True
    for bad in ({"download_dir": "\\\\server\\x"}, {"cs2_server_dir": "C:\\nope"}, {"steamcmd_path": "C:\\no.exe"},
                {"discovery_timeout_seconds": 3, "discovery_interval_seconds": 30}, {"extra": 1}):  # fmt: skip
        assert local.patch(f"{API}/settings", json=bad).status_code == 422, bad


def test_probe_refuses_public_addresses(local):
    for ip in ("8.8.8.8", "127.0.0.1", LAN_IP, "not.an.ip.x"):
        assert local.post(f"{API}/devices/probe", json={"ip": ip}).status_code == 422, ip


def test_unknown_downloads_are_not_found(local):
    assert local.get(f"{API}/files/{'0' * 32}/download").status_code == 404
    assert local.get(f"{API}/files/..%2F..%2Fconfig.json/download").status_code in (404, 422)


def test_dashboard_page_sets_the_token_cookie(app, runtime):
    client = TestClient(app, base_url=f"http://127.0.0.1:{PORT}", client=("127.0.0.1", 50000))
    assert client.get(f"{API}/settings").status_code == 403
    cookie = client.get("/").headers["set-cookie"].lower()
    assert "httponly" in cookie and "samesite=strict" in cookie
    assert client.get(f"{API}/settings").status_code == 200


def test_openapi_describes_every_required_endpoint(local):
    paths = local.get(f"{API}/openapi.json").json()["paths"]
    required = {
        ("get", "/health"), ("get", "/devices"), ("get", "/discover"), ("get", "/sessions"),
        ("get", "/sessions/{session_id}"), ("post", "/sessions"), ("post", "/sessions/{session_id}/join"),
        ("post", "/sessions/{session_id}/leave"), ("delete", "/sessions/{session_id}"), ("get", "/files"),
        ("post", "/files/upload"), ("get", "/files/{file_id}/download"), ("get", "/settings"),
    }  # fmt: skip
    assert not {(m, p) for m, p in required if m not in paths.get(API + p, {})}


def test_schema_is_valid_for_the_bundled_swagger_page(local):
    """The bundled Swagger UI refuses OpenAPI 3.1, so nothing specific to 3.1 may appear."""
    schema = local.get(f"{API}/openapi.json").json()
    text = json.dumps(schema)
    assert schema["openapi"].startswith("3.0.")
    assert '"type": "null"' not in text and '"const"' not in text
    password = schema["components"]["schemas"]["JoinRequest"]["properties"]["password"]
    assert password["nullable"] is True and password["maxLength"] == 64


def test_api_page_works_without_internet(local):
    page = local.get("/docs").text
    sources = re.findall(r'(?:src|href)="([^"]+)"', page)
    assert sources and all(source.startswith("/") for source in sources)
    assert all(local.get(source).status_code == 200 for source in sources)


def test_handlers_run_on_the_event_loop():
    """FastAPI runs plain functions in threads, where opening links and publishing events fails."""
    from backend.api import cs2, devices, files, health, sessions, settings, ws

    routes = [route for module in (cs2, devices, files, health, sessions, settings, ws) for route in module.router.routes]
    assert len(routes) > 40
    assert [route.path for route in routes if not inspect.iscoroutinefunction(route.endpoint)] == []


# Access control ---------------------------------------------------------------------------------


def _all_routes(app):
    for path, methods in app.openapi()["paths"].items():
        for method in methods:
            yield method.upper(), path.replace("{index}", "0").replace("{", "").replace("}", "")


def test_only_listed_routes_are_reachable_from_the_lan(app, peer):
    """Every route is tried as a peer. A new route is local-only unless it is deliberately listed."""
    reachable = set()
    for method, path in _all_routes(app):
        url = re.sub(r"(session|transfer|file)_id", "0" * 32, path)
        response = peer.request(method, url)
        refused = response.status_code == 403 and response.json()["error"]["code"] == "forbidden"
        assert refused != is_peer_route(method, url), f"{method} {url} -> {response.status_code}"
        if not refused:
            reachable.add(f"{method} {path.removeprefix(API)}")
    assert reachable == {
        "GET /health", "POST /peer/hello", "POST /messages", "GET /sessions", "GET /sessions/session_id",
        "POST /sessions/session_id/join", "POST /sessions/session_id/leave", "POST /sessions/session_id/member-status",
        "POST /files/offers", "GET /files/offers/transfer_id", "POST /files/offers/transfer_id/cancel",
        "POST /files/offers/transfer_id/items/0/complete", "POST /files/upload",
    }  # fmt: skip


@pytest.mark.parametrize("path", ["/", "/docs", f"{API}/openapi.json", "/js/main.js", f"{API}/settings", f"{API}/logs"])
def test_dashboard_is_not_served_to_the_lan(peer, path):
    assert peer.get(path).status_code == 403


def test_the_token_does_not_work_from_the_lan(peer, runtime):
    assert peer.get(f"{API}/settings", headers={TOKEN_HEADER: runtime.auth.token}).status_code == 403


def test_hosts_outside_the_lan_are_refused(app):
    for ip in ("8.8.8.8", "192.168.99.9"):
        client = TestClient(app, base_url=f"http://{LAN_IP}:{PORT}", client=(ip, 50000))
        assert client.get(f"{API}/health").status_code == 403


def test_web_pages_cannot_use_the_local_api(app, runtime):
    client = TestClient(app, base_url=f"http://127.0.0.1:{PORT}", client=("127.0.0.1", 50000))
    client.get("/")  # The browser now holds the cookie.
    assert client.get(f"{API}/settings", headers={"Origin": "https://evil.example"}).status_code == 403
    assert client.get(f"{API}/settings", headers={"Host": "evil.example:8765"}).status_code == 403
    assert client.get(f"{API}/settings", headers={"Origin": f"http://127.0.0.1:{PORT}"}).status_code == 200


def test_web_pages_cannot_pose_as_a_peer(peer):
    offer = {"items": [{"path": "a.txt", "size": 1}]}
    assert peer.post(f"{API}/files/offers", json=offer, headers={"Origin": "http://192.168.50.20"}).status_code == 403


def test_unknown_and_spoofed_devices_are_refused(app, runtime, stranger, peer):
    other = TestClient(app, base_url=f"http://{LAN_IP}:{PORT}", client=("192.168.50.66", 50000))
    message = {"id": "c" * 32, "text": "hi"}
    assert other.post(f"{API}/messages", json=message).json()["error"]["code"] == "unknown_device"
    spoofed = other.post(f"{API}/messages", json=message, headers={"X-LGH-Device": PEER_ID})
    assert spoofed.json()["error"]["code"] == "unknown_device", "an ID only counts from its own address"


def test_large_json_bodies_are_refused(peer):
    assert peer.post(f"{API}/messages", content=b"x" * (5 << 20)).status_code == 413


def test_message_flood_is_limited(peer, runtime):
    codes = [peer.post(f"{API}/messages", json={"id": f"{n:032x}", "text": "x"}).status_code for n in range(25)]
    assert codes.count(200) == 20 and codes[-1] == 429
    assert len(runtime.messages.all()) == 20


# WebSocket --------------------------------------------------------------------------------------


def test_socket_sends_snapshot_then_events(local, runtime):
    with local.websocket_connect(WS, headers={TOKEN_HEADER: runtime.auth.token}) as socket:
        first = socket.receive_json()
        assert first["type"] == "snapshot"
        assert first["data"]["device"]["name"] == "PC A" and first["data"]["server"]["state"] == "stopped"
        local.patch(f"{API}/settings", json={"device_name": "Renamed"})
        event = socket.receive_json()
        assert event["type"] == "settings.updated" and event["data"]["settings"]["device"]["name"] == "Renamed"


def test_socket_reconnect_gets_a_fresh_snapshot(local, runtime):
    headers = {TOKEN_HEADER: runtime.auth.token}
    with local.websocket_connect(WS, headers=headers) as socket:
        socket.receive_json()
    local.patch(f"{API}/settings", json={"device_name": "While away"})
    with local.websocket_connect(WS, headers=headers) as socket:
        assert socket.receive_json()["data"]["device"]["name"] == "While away"
    assert not runtime.bus._subscriptions, "closed connections must not leak"


def test_dashboard_socket_is_refused_without_the_token(app, peer):
    client = TestClient(app, base_url=f"http://127.0.0.1:{PORT}", client=("127.0.0.1", 50000))
    for bad, url in ((client, WS), (peer, f"ws://{LAN_IP}:{PORT}{API}/ws")):
        with pytest.raises(WebSocketDisconnect), bad.websocket_connect(url):
            pass
