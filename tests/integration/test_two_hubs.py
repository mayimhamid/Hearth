"""Two complete application instances talking over real UDP, HTTP and WebSocket connections.

Both run on this PC, on separate loopback addresses. The game server is the MOCK from
``tests/support/fake_cs2_server.py``. A test with two physical PCs is described in docs/TESTING.md.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import socket
from contextlib import aclosing

import httpx
import pytest
from websockets.asyncio.client import connect

from backend.cs2.server import _process_tree
from backend.networking import listeners
from backend.security.access import TOKEN_HEADER
from tests.support.helpers import fake_installation, free_game_port, free_port, until
from tests.support.hub import Hub

pytestmark = pytest.mark.integration

A_IP, B_IP = "127.0.0.2", "127.0.0.3"


@pytest.fixture
async def hubs(tmp_path, monkeypatch):
    installation = fake_installation(tmp_path / "cs2", monkeypatch)
    udp, cs2 = free_port(socket.SOCK_DGRAM), free_game_port(11)
    async with (
        Hub(tmp_path / "a", "PC A", A_IP, free_port(), udp, cs2, installation) as a,
        Hub(tmp_path / "b", "PC B", B_IP, free_port(), udp) as b,
    ):
        await until(lambda: a.sees(b) and b.sees(a), 4)
        yield a, b


async def _send(sender: Hub, receiver: Hub, paths: list) -> tuple[dict, dict]:
    """Select and offer files. Returns the outgoing and the incoming transfer."""
    selection = await sender.runtime.sender.select(paths)
    body = {"device_id": receiver.id, "selection_id": selection.selection_id}
    outgoing = (await sender.ok("POST", "/files/send", json=body))["transfer"]
    waiting = lambda: next((v for v in receiver.runtime.receiver.views() if v.state == "waiting_approval"), None)  # noqa: E731
    return outgoing, (await until(waiting)).model_dump()


def _state(hub: Hub, transfer_id: str) -> str:
    return next(v.state for v in hub.runtime.files().transfers if v.id == transfer_id)


async def _ready_session(host: Hub, client: Hub, **extra) -> str:
    session = await host.ok("POST", "/sessions", json={"name": "Friday LAN", **extra})
    await until(lambda: any(s.state == "server_ready" for s in client.runtime.sessions.views()))
    return session["id"]


# Discovery and messages -------------------------------------------------------------------------


async def test_hubs_discover_and_connect_without_any_address_entered(hubs):
    a, b = hubs
    device = (await a.ok("GET", "/devices"))["devices"][0]
    assert (device["name"], device["ip"], device["state"]) == ("PC B", B_IP, "connected")
    await until(lambda: a.runtime.registry.get(b.id).latency_ms is not None)
    assert [d["device_id"] for d in (await b.ok("GET", "/discover"))["devices"]] == [a.id]
    assert a.runtime.store.current.discovery.static_peers == []


async def test_messages_are_delivered_both_ways(hubs):
    a, b = hubs
    sent = await a.ok("POST", "/messages/send", json={"device_id": b.id, "text": "ready? <b>گیم</b>"})
    assert sent["state"] == "delivered"
    received = (await b.ok("GET", "/messages"))["messages"][0]
    assert (received["text"], received["device_name"], received["direction"]) == ("ready? <b>گیم</b>", "PC A", "incoming")
    assert (await b.ok("POST", "/messages/send", json={"device_id": a.id, "text": "yes"}))["state"] == "delivered"


async def test_closing_an_app_removes_it_from_the_other(hubs):
    a, b = hubs
    await b.runtime.discovery.stop()
    await b.runtime.links.stop()
    await until(lambda: a.runtime.registry.get(b.id) is None)
    failed = await a.api.post("/messages/send", json={"device_id": b.id, "text": "hello?"})
    assert failed.status_code == 404 and failed.json()["error"]["code"] == "device_not_found"


async def test_crashed_hub_expires_and_returns(tmp_path):
    udp = free_port(socket.SOCK_DGRAM)
    async with Hub(tmp_path / "a", "PC A", A_IP, free_port(), udp) as a:
        b = Hub(tmp_path / "b", "PC B", B_IP, free_port(), udp)
        async with b:
            await until(lambda: a.sees(b))
            b.runtime.discovery._broadcast = lambda kind: None  # No goodbye, like a crash or a pulled cable.
        await until(lambda: a.runtime.registry.get(b.id) is None)
        async with Hub(tmp_path / "b", "PC B", B_IP, free_port(), udp) as again:
            await until(lambda: a.sees(again))


async def test_link_opens_both_ways_when_broadcasts_only_work_in_one_direction(tmp_path):
    udp = free_port(socket.SOCK_DGRAM)
    b = Hub(tmp_path / "b", "PC B", B_IP, free_port(), udp)
    b.runtime.discovery.handle_datagram = lambda data, ip: None  # B never hears any UDP packet.
    async with Hub(tmp_path / "a", "PC A", A_IP, free_port(), udp) as a, b:
        await until(lambda: a.sees(b) and b.sees(a))


async def test_hubs_find_each_other_when_broadcasts_are_dropped(tmp_path):
    """A company Wi-Fi that filters UDP but lets TCP through."""
    udp, port = free_port(socket.SOCK_DGRAM), free_port()
    a, b = Hub(tmp_path / "a", "PC A", A_IP, port, udp), Hub(tmp_path / "b", "PC B", B_IP, port, udp)
    for hub in (a, b):
        hub.runtime.discovery.handle_datagram = lambda data, ip: None
    original = listeners.LOOPBACK
    try:
        async with a:
            listeners.LOOPBACK = "127.0.0.9"  # Both hubs use the same port, so B needs its own local address.
            await b.runtime.start(b.app)
            try:
                assert a.runtime.registry.all() == []
                found = await a.ok("GET", "/discover")
                assert [d["name"] for d in found["devices"]] == ["PC B"]
                await until(lambda: a.sees(b) and b.sees(a))
            finally:
                await b.runtime.stop()
    finally:
        listeners.LOOPBACK = original


async def test_blocked_application_port_is_shown_as_unreachable(tmp_path):
    udp = free_port(socket.SOCK_DGRAM)
    async with Hub(tmp_path / "a", "PC A", A_IP, free_port(), udp) as a:
        b = Hub(tmp_path / "b", "PC B", B_IP, free_port(), udp)
        await b.runtime._refresh_interfaces()
        await b.runtime.discovery.start(b.runtime.interfaces)  # UDP works, but nothing answers on TCP.
        try:
            await until(lambda: a.sees(b, "unreachable"))
            assert "firewall" in a.runtime.registry.get(b.id).state_reason
        finally:
            await b.runtime.discovery.stop()
            await b.runtime.client.close()


# Sessions ---------------------------------------------------------------------------------------


async def test_full_session_workflow_with_mock_server(hubs, tmp_path, monkeypatch):
    a, b = hubs
    players = tmp_path / "players.json"
    players.write_text("[]", encoding="utf-8")
    monkeypatch.setenv("FAKE_CS2_PLAYERS", str(players))
    monkeypatch.setenv("FAKE_CS2_DELAY", "0.8")

    server = {"server_name": "Friday LAN", "map": "de_mirage", "game_password": "abc123", "max_players": 4}
    created = await a.ok("POST", "/sessions", json={"name": "Friday LAN", "password": "hub-pass", "server": server})
    session_id = created["id"]
    assert (created["state"], created["announced"], created["connection"]) == ("server_starting", False, None)
    await asyncio.sleep(0.3)
    assert b.runtime.sessions.views() == [], "a session is only announced once the server is ready"

    await until(lambda: b.runtime.sessions.views())
    seen = (await b.ok("GET", "/sessions"))["sessions"][0]
    assert (seen["state"], seen["map"], seen["joined"], seen["password_required"]) == ("server_ready", "de_mirage", False, True)
    assert seen["connection"] is None and "abc123" not in json.dumps(seen), "details are for members only"

    wrong = await b.api.post(f"/sessions/{session_id}/join", json={"password": "nope"})
    assert wrong.status_code == 403 and wrong.json()["error"]["code"] == "wrong_password"

    joined = await b.ok("POST", f"/sessions/{session_id}/join", json={"password": "hub-pass"})
    connection = joined["session"]["connection"]
    assert connection["command"] == f"password abc123; connect {connection['address']}"
    assert connection["address"].startswith(f"{A_IP}:") and connection["verified"] is True
    assert [c.address for c in b.launches] == [connection["address"]]

    def member(name: str):
        return next(m for m in a.runtime.sessions.views()[0].members if m.name == name)

    await until(lambda: member("PC B").state == "launching")
    assert member("PC B").state != "in_game", "launching must never be shown as playing"
    players.write_text(json.dumps([["Sam", B_IP]]), encoding="utf-8")
    await until(lambda: member("PC B").state == "in_game")
    await until(lambda: b.runtime.sessions.views()[0].players_in_game == 1)
    players.write_text("[]", encoding="utf-8")
    await until(lambda: member("PC B").state == "joined")

    await b.ok("POST", f"/sessions/{session_id}/leave")
    await until(lambda: len(a.runtime.sessions.views()[0].members) == 1)
    assert (await b.api.delete(f"/sessions/{session_id}")).json()["error"]["code"] == "not_host"
    await a.ok("DELETE", f"/sessions/{session_id}")
    await until(lambda: not b.runtime.sessions.views())
    assert a.runtime.game_server.status.state == "stopped"


async def test_a_server_without_steam_sign_in_is_not_shown_as_ready_to_play(hubs, monkeypatch):
    a, b = hubs
    monkeypatch.setenv("FAKE_CS2_NO_STEAM", "1")
    session_id = await _ready_session(a, b)
    await until(lambda: b.runtime.sessions.view(session_id).accepts_players is False)


async def test_wrong_password_attempts_are_limited(hubs):
    a, b = hubs
    session_id = await _ready_session(a, b, password="right")
    codes = [(await b.api.post(f"/sessions/{session_id}/join", json={"password": "x"})).status_code for _ in range(6)]
    assert codes == [403] * 5 + [429]
    blocked = await b.api.post(f"/sessions/{session_id}/join", json={"password": "right"})
    assert blocked.status_code == 429


async def test_full_session_is_refused(hubs):
    a, b = hubs
    session_id = await _ready_session(a, b, server={"max_players": 2})
    a.runtime.sessions._hosted.members["f" * 32] = a.runtime.sessions._hosted.members[a.id]
    assert (await b.api.post(f"/sessions/{session_id}/join", json={})).json()["error"]["code"] == "session_full"


async def test_client_learns_about_a_crashed_server_and_a_new_port(hubs):
    a, b = hubs
    session_id = await _ready_session(a, b)
    first = (await b.ok("POST", f"/sessions/{session_id}/join", json={}))["session"]["connection"]["address"]
    for process in reversed(_process_tree(a.runtime.game_server.status.pid)):
        process.kill()
    await until(lambda: b.runtime.sessions.views()[0].state == "server_failed")
    assert b.runtime.sessions.views()[0].connection is None, "old connection details must disappear"

    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as blocker:
        blocker.bind((A_IP, int(first.rsplit(":", 1)[1])))
        await a.ok("POST", f"/sessions/{session_id}/server/start")
        await until(lambda: (c := b.runtime.sessions.views()[0].connection) and c.verified)
    assert b.runtime.sessions.views()[0].connection.address != first


async def test_disconnected_member_is_marked_then_removed(hubs):
    a, b = hubs
    a.runtime.sessions.MEMBER_GRACE_SECONDS = 0.5
    session_id = await _ready_session(a, b)
    await b.ok("POST", f"/sessions/{session_id}/join", json={})
    states = []
    a.runtime.bus.add_listener(
        lambda kind, data: states.extend(m.state for m in data.members if m.name == "PC B") if kind == "session.updated" else None
    )
    await b.runtime.links.stop()
    await b.runtime.discovery.stop()
    await until(lambda: len(a.runtime.sessions.views()[0].members) == 1)
    assert "disconnected" in states


async def test_lost_host_is_shown_as_unreachable_not_ready(hubs):
    a, b = hubs
    await _ready_session(a, b)
    b.runtime.registry.timeout_seconds = 60
    await a.runtime._listeners.stop()
    await until(lambda: not b.runtime.sessions.views()[0].host_reachable)


async def test_practice_room_is_listed_joined_and_follows_the_game(hubs):
    a, b = hubs
    refused = await a.api.post("/sessions", json={"name": "Host room", "source": "practice"})
    assert refused.json()["error"]["code"] == "cs2_not_running"

    a.room_port = free_game_port(1)  # Nothing answers there, like a room that ignores queries.
    room = await a.ok("POST", "/sessions", json={"name": "Host room", "source": "practice"})
    assert (room["state"], room["room_answers"]) == ("room_open", False)
    await until(lambda: b.runtime.sessions.views())
    joined = await b.ok("POST", f"/sessions/{room['id']}/join", json={})
    connection = joined["session"]["connection"]
    assert connection["command"] == f"connect {A_IP}:{a.room_port}"
    assert connection["verified"] is False, "an unanswered room must not be shown as verified"
    assert [c.address for c in b.launches] == [connection["address"]], "the game still gets its chance"

    a.room_port = None  # The host closes CS2.
    await until(lambda: b.runtime.sessions.views()[0].state == "server_stopped")
    assert b.runtime.sessions.views()[0].connection is None


async def test_practice_room_that_answers_is_verified(hubs, monkeypatch):
    a, b = hubs
    helper = await a.ok("POST", "/sessions", json={"name": "server"})
    await until(lambda: a.runtime.game_server.status.state == "ready")
    a.room_port = a.runtime.game_server.status.port
    a.runtime.sessions._hosted = None  # Keep the stand-in running and pretend it is the host's room.
    room = await a.ok("POST", "/sessions", json={"name": "Host room", "source": "practice"})
    assert room["id"] != helper["id"]
    await until(lambda: any(s.room_answers and s.map == "de_dust2" for s in b.runtime.sessions.views()))


# Files ------------------------------------------------------------------------------------------


async def test_file_transfer_with_approval_and_checksum(hubs, tmp_path):
    a, b = hubs
    data = os.urandom(5_000_003)
    source = tmp_path / "دمو match.dem"
    source.write_bytes(data)
    outgoing, incoming = await _send(a, b, [source])
    assert (incoming["title"], incoming["total_bytes"], incoming["device_ip"]) == (source.name, len(data), A_IP)
    await asyncio.sleep(0.2)
    assert not b.downloads.exists(), "nothing may be written before approval"

    await b.ok("POST", f"/files/offers/{incoming['id']}/accept")
    await until(lambda: _state(a, outgoing["id"]) == "completed")
    received = (await b.ok("GET", "/files"))["received"][0]
    assert (b.downloads / source.name).read_bytes() == data
    assert received["sha256"] == hashlib.sha256(data).hexdigest()
    download = await b.api.get(f"/files/{received['file_id']}/download")
    assert download.content == data and download.headers["x-content-sha256"] == received["sha256"]
    assert [p.name for p in b.downloads.iterdir()] == [source.name], "no temporary files may remain"


async def test_folder_transfer_keeps_structure_and_never_overwrites(hubs, tmp_path):
    a, b = hubs
    folder = tmp_path / "maps"
    (folder / "sub").mkdir(parents=True)
    (folder / "a.txt").write_text("one")
    (folder / "sub" / "empty.bin").write_bytes(b"")
    for expected in ("maps", "maps (2)"):
        outgoing, incoming = await _send(a, b, [folder])
        assert incoming["title"] == "maps" and incoming["file_count"] == 2
        await b.ok("POST", f"/files/offers/{incoming['id']}/accept")
        await until(lambda o=outgoing: _state(a, o["id"]) == "completed")
        assert (b.downloads / expected / "a.txt").read_text() == "one"
        assert (b.downloads / expected / "sub" / "empty.bin").read_bytes() == b""


async def test_rejected_and_cancelled_offers(hubs, tmp_path):
    a, b = hubs
    source = tmp_path / "x.bin"
    source.write_bytes(b"x")
    outgoing, incoming = await _send(a, b, [source])
    await b.ok("POST", f"/files/offers/{incoming['id']}/reject")
    await until(lambda: _state(a, outgoing["id"]) == "rejected")

    outgoing, incoming = await _send(a, b, [source])
    await a.ok("POST", f"/files/transfers/{outgoing['id']}/cancel")
    assert _state(b, incoming["id"]) == "cancelled"
    assert (await b.api.post(f"/files/offers/{incoming['id']}/accept")).status_code == 409
    assert not b.downloads.exists()


async def test_unanswered_offer_expires(hubs, tmp_path):
    a, b = hubs
    source = tmp_path / "x.bin"
    source.write_bytes(b"x")
    outgoing, incoming = await _send(a, b, [source])
    b.runtime.receiver._incoming[incoming["id"]].last_activity -= 10_000
    await until(lambda: _state(a, outgoing["id"]) == "expired")


async def test_transfer_resumes_after_the_connection_is_cut(hubs, tmp_path):
    a, b = hubs
    data = os.urandom(24 << 20)
    source = tmp_path / "big.bin"
    source.write_bytes(data)
    outgoing, incoming = await _send(a, b, [source])

    # Fail once in the middle of the upload, the way a dropped Wi-Fi connection would.
    original = a.runtime.sender._read
    offsets = []

    async def flaky(transfer, index, offset, confirmed):
        offsets.append(offset)
        sent = 0
        async for chunk in original(transfer, index, offset, confirmed):
            if len(offsets) == 1 and sent >= 8 << 20:
                raise httpx.ReadError("simulated cable pull")
            sent += len(chunk)
            yield chunk

    a.runtime.sender._read = flaky
    states = []
    a.runtime.bus.add_listener(lambda kind, view: states.append(view.state) if kind == "transfer.updated" else None)
    await b.ok("POST", f"/files/offers/{incoming['id']}/accept")
    await until(lambda: _state(a, outgoing["id"]) == "completed", 20)
    assert "interrupted" in states
    assert offsets[0] == 0 and offsets[-1] > 0, "the second attempt must continue, not start over"
    assert (b.downloads / "big.bin").read_bytes() == data


async def test_receiver_can_stop_a_running_transfer(hubs, tmp_path):
    a, b = hubs
    source = tmp_path / "big.bin"
    source.write_bytes(os.urandom(1 << 20) * 64)
    original = a.runtime.sender._read

    async def slow(*args):
        async for chunk in original(*args):
            await asyncio.sleep(0.02)
            yield chunk

    a.runtime.sender._read = slow
    outgoing, incoming = await _send(a, b, [source])
    await b.ok("POST", f"/files/offers/{incoming['id']}/accept")
    await until(lambda: b.runtime.receiver.views()[-1].transferred_bytes > 0)
    await b.ok("POST", f"/files/transfers/{incoming['id']}/cancel")
    await until(lambda: _state(a, outgoing["id"]) == "cancelled")
    await until(lambda: not (b.downloads / ".lgh-incoming").exists())
    assert list(b.downloads.iterdir()) == []


async def _raw_offer(b: Hub, a: Hub, items: list[dict]) -> tuple[httpx.AsyncClient, dict]:
    """Talk to hub B directly from hub A's address, the way a hostile hub could."""
    client = httpx.AsyncClient(
        base_url=f"http://{B_IP}:{b.runtime.http_port}/api/v1",
        headers={"X-LGH-Device": a.id},
        transport=httpx.AsyncHTTPTransport(local_address=A_IP),
        trust_env=False,
    )
    return client, (await client.post("/files/offers", json={"items": items})).json()


async def test_corrupted_file_is_rejected_and_deleted(hubs):
    a, b = hubs
    client, offer = await _raw_offer(b, a, [{"path": "a.txt", "size": 5}])
    async with aclosing(client):
        client.headers["X-LGH-Transfer"] = offer["token"]
        await b.ok("POST", f"/files/offers/{offer['transfer_id']}/accept")
        query = {"transfer_id": offer["transfer_id"], "index": 0, "offset": 0}
        assert (await client.post("/files/upload", params=query, content=b"hello")).json() == {"received": 5}
        wrong = {"sha256": hashlib.sha256(b"other").hexdigest()}
        answer = await client.post(f"/files/offers/{offer['transfer_id']}/items/0/complete", json=wrong)
    assert answer.status_code == 422 and answer.json()["error"]["code"] == "integrity_failed"
    assert _state(b, offer["transfer_id"]) == "failed" and list(b.downloads.iterdir()) == []
    assert b.runtime.receiver.received() == []


async def test_a_sender_cannot_approve_its_own_files_or_skip_approval(hubs):
    a, b = hubs
    client, offer = await _raw_offer(b, a, [{"path": "a.txt", "size": 5}])
    transfer = offer["transfer_id"]
    async with aclosing(client):
        assert (await client.post(f"/files/offers/{transfer}/accept")).json()["error"]["code"] == "forbidden"
        query = {"transfer_id": transfer, "index": 0, "offset": 0}
        assert (await client.post("/files/upload", params=query, content=b"hello")).json()["error"]["code"] == "unknown_transfer"
        client.headers["X-LGH-Transfer"] = offer["token"]
        assert (await client.post("/files/upload", params=query, content=b"hello")).json()["error"]["code"] == "not_approved"
        await b.ok("POST", f"/files/offers/{transfer}/accept")
        too_much = await client.post("/files/upload", params=query, content=b"hello world")
        assert too_much.json()["error"]["code"] == "size_mismatch"
    assert _state(b, transfer) == "failed"


@pytest.mark.parametrize("path", ["../../evil.exe", "C:\\Windows\\evil.exe", "\\\\server\\share\\evil", "ok/../../evil"])
async def test_path_traversal_offers_are_refused(hubs, path):
    a, b = hubs
    client, answer = await _raw_offer(b, a, [{"path": path, "size": 1}])
    await client.aclose()
    assert answer["error"]["code"] == "unsafe_path"
    assert b.runtime.receiver.views() == []


# Dashboard --------------------------------------------------------------------------------------


async def test_dashboard_socket_shows_remote_events_live(hubs):
    a, b = hubs
    url = f"ws://127.0.0.1:{b.runtime.http_port}/api/v1/ws"
    async with connect(url, additional_headers={TOKEN_HEADER: b.runtime.auth.token}, proxy=None) as dashboard:
        snapshot = json.loads(await dashboard.recv())["data"]
        assert [d["name"] for d in snapshot["devices"]] == ["PC A"]
        await a.ok("POST", "/messages/send", json={"device_id": b.id, "text": "live"})
        async with asyncio.timeout(5):
            while (event := json.loads(await dashboard.recv()))["type"] != "message":
                pass
        assert event["data"]["text"] == "live"


async def test_direct_wifi_32_room_and_join(tmp_path, monkeypatch):
    from backend.networking.interfaces import Interface

    installation = fake_installation(tmp_path / "cs2", monkeypatch)
    udp = free_port(socket.SOCK_DGRAM)
    a = Hub(tmp_path / "a", "A", A_IP, free_port(), udp, free_game_port(11), installation)
    b = Hub(tmp_path / "b", "B", B_IP, free_port(), udp)
    closed = []
    monkeypatch.setattr("backend.runtime.open_wifi_path", lambda local, peer, *_: lambda: closed.append(peer))
    monkeypatch.setattr("backend.runtime.is_private_lan_address", lambda ip: ip in (A_IP, B_IP))
    for hub in (a, b):
        hub.runtime._list_interfaces = lambda h=hub: [Interface("Wi-Fi", h.ip, 32)]
    async with a, b:
        assert not a.runtime.peer_allowed(B_IP)
        for sender, peer in ((a, b), (b, a)):
            await sender.ok("POST", "/devices/probe", json={"ip": peer.ip, "direct_wifi": True})
            assert sender.runtime.peer_allowed(peer.ip)
            assert not sender.runtime.peer_allowed("10.1.1.2")
            assert not sender.runtime.store.current.discovery.static_peers
        await until(lambda: a.sees(b) and b.sees(a), 5)
        room = await _ready_session(a, b)
        await b.ok("POST", f"/sessions/{room}/join", json={})
        assert b.launches[0].ip == A_IP
    assert sorted(closed) == [A_IP, B_IP]
