"""A stand-in for cs2.exe, used by automated tests only.

It understands the same command line, reads the same cfg file, answers A2S_INFO over UDP and
implements the RCON commands the hub uses. It is NOT a game server and nobody can play on it.

Behaviour is changed through environment variables:
  FAKE_CS2_DELAY    seconds before the UDP port opens
  FAKE_CS2_CRASH    exit with code 3 after this many seconds
  FAKE_CS2_STUBBORN ignore the quit command
  FAKE_CS2_SILENT   open the port but never answer queries
  FAKE_CS2_NO_STEAM report that the server is not signed in to Steam
  FAKE_CS2_PLAYERS  JSON file with a list of [name, ip] that are "playing"
"""

from __future__ import annotations

import json
import os
import re
import socket
import struct
import sys
import threading
import time
from pathlib import Path


def option(name: str) -> str:
    return sys.argv[sys.argv.index(name) + 1]


def players() -> list[list[str]]:
    path = os.environ.get("FAKE_CS2_PLAYERS")
    try:
        return json.loads(Path(path).read_text(encoding="utf-8")) if path else []
    except (OSError, ValueError):
        return []


def status_text() -> str:
    rows = [f"  {n + 1}    00:42   12    0     active 786432 {ip}:27005 '{name}'" for n, (name, ip) in enumerate(players())]
    table = "\n".join(["---------players--------", "  id     time ping loss      state   rate adr name", *rows, "#end"])
    steam_id = "[I:1:0]"  # The real server shows this with sv_lan 1 even when it is signed in.
    return f"Server:  Running\n----- Status -----\nsteamid  : {steam_id} (90000000000000000)\n{table}\n"


def serve_rcon(ip: str, port: int, password: str) -> None:
    listener = socket.create_server((ip, port))

    def exactly(conn: socket.socket, count: int) -> bytes:
        data = b""
        while len(data) < count:
            part = conn.recv(count - len(data))
            if not part:
                raise EOFError
            data += part
        return data

    def handle(conn: socket.socket) -> None:
        authed = False

        def send(request_id: int, kind: int, body: str) -> None:
            payload = struct.pack("<ii", request_id, kind) + body.encode() + b"\0\0"
            conn.sendall(struct.pack("<i", len(payload)) + payload)

        with conn:
            try:
                while True:
                    size = struct.unpack("<i", exactly(conn, 4))[0]
                    data = exactly(conn, size)
                    request_id, kind = struct.unpack_from("<ii", data)
                    body = data[8:-2].decode()
                    if kind == 3:
                        authed = body == password
                        send(request_id if authed else -1, 2, "")
                    elif authed and body == "quit":
                        if not os.environ.get("FAKE_CS2_STUBBORN"):
                            print("Quitting", flush=True)
                            os._exit(0)
                    elif authed:
                        send(request_id, 0, status_text() if body == "status" else f"Unknown command '{body}'!")
            except (OSError, EOFError):
                return

    while True:
        conn, _ = listener.accept()
        threading.Thread(target=handle, args=(conn,), daemon=True).start()


def main() -> None:
    assert sys.argv[1] == "-dedicated"
    ip, port, slots, map_name = option("-ip"), int(option("-port")), int(option("-maxplayers")), option("+map")
    cfg = Path(os.environ["FAKE_CS2_CFG_DIR"], option("+exec")).read_text(encoding="utf-8")
    values = dict(re.findall(r'^(\w+) "(.*)"$', cfg, re.MULTILINE))
    print("FAKE CS2 SERVER FOR TESTS", flush=True)
    print("CTextConsoleWin::GetLine: !GetNumberOfConsoleInputEvents", flush=True)
    print(f"rcon password is {values['rcon_password']}", flush=True)
    if crash := os.environ.get("FAKE_CS2_CRASH"):
        threading.Timer(float(crash), lambda: (print("Fatal: simulated crash", flush=True), os._exit(3))).start()
    time.sleep(float(os.environ.get("FAKE_CS2_DELAY", "0")))
    threading.Thread(target=serve_rcon, args=(ip, port, values["rcon_password"]), daemon=True).start()

    if os.environ.get("FAKE_CS2_NO_STEAM"):
        print("Cert request for invalid failed with reason code 5005.  We're not logged into Steam", flush=True)
    else:
        print("Gameserver logged on to Steam, assigned identity steamid:90000000000000000", flush=True)
    query = b"\xff\xff\xff\xffTSource Engine Query\x00"
    challenge = b"\x01\x02\x03\x04"
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    # The real server binds 0.0.0.0. On loopback that would make replies come from another address.
    sock.bind((ip, port))
    print(f"Network socket 'server' opened on port {port}", flush=True)
    while True:
        try:
            data, address = sock.recvfrom(2048)
        except ConnectionResetError:
            continue
        if os.environ.get("FAKE_CS2_SILENT"):
            continue
        if data == query:
            sock.sendto(b"\xff\xff\xff\xffA" + challenge, address)
        elif data == query + challenge:
            strings = b"".join(s.encode() + b"\0" for s in (values["hostname"], map_name, "csgo", "Counter-Strike 2"))
            numbers = struct.pack("<HBBB", 730, len(players()), slots, 0) + b"dw\0\0"
            sock.sendto(b"\xff\xff\xff\xffI\x11" + strings + numbers + b"0.0-fake\0\x80" + struct.pack("<H", port), address)


if __name__ == "__main__":
    main()
