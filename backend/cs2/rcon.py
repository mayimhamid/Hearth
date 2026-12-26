"""Source RCON client, used only by the host to talk to its own server."""

from __future__ import annotations

import re
import socket
import struct

from backend.models.cs2 import Player

_AUTH, _AUTH_RESPONSE, _EXEC = 3, 2, 2
_MAX_PACKET = 1 << 20


class RconError(Exception):
    """The command could not be delivered or authentication failed."""


class RconClient:
    def __init__(self, ip: str, port: int, password: str, timeout: float = 3.0) -> None:
        self._address = (ip, port)
        self._password = password
        self._timeout = timeout

    def execute(self, command: str, expect_reply: bool = True) -> str:
        """Blocking. Opens a connection, authenticates and runs one command."""
        try:
            with socket.create_connection(self._address, self._timeout) as sock:
                sock.settimeout(self._timeout)
                self._send(sock, 1, _AUTH, self._password)
                request_id, kind, _body = self._receive(sock)
                if kind != _AUTH_RESPONSE:  # Some servers send an empty response value first.
                    request_id, kind, _body = self._receive(sock)
                if kind != _AUTH_RESPONSE or request_id != 1:
                    raise RconError("The game server rejected the RCON password")
                self._send(sock, 2, _EXEC, command)
                return self._receive(sock)[2] if expect_reply else ""
        except (OSError, EOFError, struct.error) as exc:
            raise RconError(f"RCON is not available: {exc}") from exc

    @staticmethod
    def _send(sock: socket.socket, request_id: int, kind: int, body: str) -> None:
        payload = struct.pack("<ii", request_id, kind) + body.encode("utf-8") + b"\x00\x00"
        sock.sendall(struct.pack("<i", len(payload)) + payload)

    @classmethod
    def _receive(cls, sock: socket.socket) -> tuple[int, int, str]:
        (length,) = struct.unpack("<i", cls._exactly(sock, 4))
        if not 10 <= length <= _MAX_PACKET:
            raise RconError("Invalid RCON packet")
        data = cls._exactly(sock, length)
        request_id, kind = struct.unpack_from("<ii", data)
        return request_id, kind, data[8:-2].decode("utf-8", "replace")

    @staticmethod
    def _exactly(sock: socket.socket, count: int) -> bytes:
        chunks = bytearray()
        while len(chunks) < count:
            chunk = sock.recv(count - len(chunks))
            if not chunk:
                raise EOFError("connection closed")
            chunks += chunk
        return bytes(chunks)


_PLAYER_LINE = re.compile(
    r"^\s*(?P<id>\d+)\s+(?P<time>\S+)\s+(?P<ping>\d+)\s+(?P<loss>\d+)\s+(?P<state>[a-z]+)\s+(?P<rate>\d+)\s*"
    r"(?P<adr>[^\s']*)\s*'(?P<name>.*)'\s*$"
)
_IPV4 = re.compile(r"(\d{1,3}(?:\.\d{1,3}){3})(?::\d+)?$")


def parse_players(status: str) -> tuple[list[Player], int]:
    """Read humans and the number of bots from the output of the ``status`` command."""
    humans: list[Player] = []
    bots = 0
    in_table = False
    for line in status.splitlines():
        if "---players---" in line:
            in_table = True
            continue
        if line.startswith("#end"):
            break
        match = _PLAYER_LINE.match(line) if in_table else None
        if match is None or match["time"] == "[NoChan]":
            continue
        if match["time"] == "BOT":
            bots += 1
            continue
        address = _IPV4.search(match["adr"])
        humans.append(
            Player(
                name=match["name"],
                address=address.group(1) if address else None,
                ping_ms=int(match["ping"]),
                state=match["state"],
            )
        )
    return humans, bots
