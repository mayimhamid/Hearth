"""A2S_INFO, Valve's documented UDP server query. A valid reply proves a game server is answering."""

from __future__ import annotations

import socket
import struct
import time
from dataclasses import dataclass

_PREFIX = b"\xff\xff\xff\xff"
_INFO_REQUEST = _PREFIX + b"TSource Engine Query\x00"
_INFO_REPLY = 0x49
_CHALLENGE_REPLY = 0x41


class QueryError(Exception):
    """The server did not answer, or the answer was not a valid A2S_INFO reply."""


@dataclass(frozen=True)
class ServerInfo:
    name: str
    map: str
    app_id: int
    players: int
    max_players: int
    bots: int
    version: str
    port: int | None
    latency_ms: float


def _cstring(data: bytes, offset: int) -> tuple[str, int]:
    end = data.index(b"\x00", offset)
    return data[offset:end].decode("utf-8", "replace"), end + 1


def parse_info(data: bytes, latency_ms: float = 0.0) -> ServerInfo:
    if len(data) < 6 or data[:4] != _PREFIX or data[4] != _INFO_REPLY:
        raise QueryError("Unexpected reply to the server query")
    try:
        name, offset = _cstring(data, 6)
        map_name, offset = _cstring(data, offset)
        _folder, offset = _cstring(data, offset)
        _game, offset = _cstring(data, offset)
        app_id, players, max_players, bots = struct.unpack_from("<HBBB", data, offset)
        # Skip the fields above, then server type, environment, visibility and VAC.
        version, offset = _cstring(data, offset + 5 + 4)
        port = None
        if offset < len(data) and data[offset] & 0x80:
            (port,) = struct.unpack_from("<H", data, offset + 1)
    except (ValueError, struct.error) as exc:
        raise QueryError("Truncated reply to the server query") from exc
    return ServerInfo(name, map_name, app_id, players, max_players, bots, version, port, round(latency_ms, 1))


def query_info(ip: str, port: int, timeout: float = 1.0) -> ServerInfo:
    """Blocking query. Run it in a worker thread from async code."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.settimeout(timeout)
        try:
            sock.connect((ip, port))
            request = _INFO_REQUEST
            # A server may answer with a challenge that has to be echoed back.
            for _attempt in range(3):
                started = time.perf_counter()
                sock.send(request)
                reply = sock.recv(4096)
                latency = (time.perf_counter() - started) * 1000
                if len(reply) >= 9 and reply[:4] == _PREFIX and reply[4] == _CHALLENGE_REPLY:
                    request = _INFO_REQUEST + reply[5:9]
                    continue
                return parse_info(reply, latency)
        except OSError as exc:
            raise QueryError(f"No answer from {ip}:{port}") from exc
    raise QueryError("The server kept asking for a new challenge")
