"""Writes docs/API.md and docs/openapi.json from the running code. Usage: python scripts/export_api_docs.py"""

from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from backend.app import create_app  # noqa: E402
from backend.runtime import HubRuntime  # noqa: E402
from backend.security.access import API, is_peer_route  # noqa: E402

INTRO = """# API reference

Generated from the code by `scripts/export_api_docs.py`. The full schema is in [openapi.json](openapi.json).
While the app runs, an interactive Swagger page is at <http://127.0.0.1:8765/docs>. It works without internet.

All paths start with `/api/v1`.

## Who can call what

| Caller | How it is recognised | What it may use |
| --- | --- | --- |
| This PC | Loopback connection, loopback `Host`, no foreign `Origin`, and the per-launch token. The dashboard gets the token as an HttpOnly, SameSite=Strict cookie. | Everything |
| Another hub | An address on the same subnet, no `Origin` header, and an `X-LGH-Device` ID that is known for that address | Only the endpoints marked **LAN** below |
| Anyone else | | Refused with 403 |

Members of a session also send `X-LGH-Member`, and senders of files `X-LGH-Transfer`. Both are random tokens that
the host or receiver issued to that one hub.

## Errors

Every error has the same shape. `details` is only present for validation errors.

```json
{ "error": { "code": "wrong_password", "message": "Wrong session password." } }
```

| Status | Meaning |
| --- | --- |
| 400 | The request makes no sense right now |
| 403 | Not allowed from here, unknown device, wrong password, or not approved |
| 404 | No such device, session, transfer or file |
| 409 | Conflict: session full, port in use, server already running, wrong resume offset |
| 413 | Request or transfer too large |
| 422 | Invalid input, unsafe path, or failed SHA-256 check |
| 429 | Too many messages, offers or wrong passwords |
| 502 | Another hub could not be reached |

## Endpoints
"""

SOCKETS = """
## WebSockets

### `/ws` (this PC)

The first message is `{"type": "snapshot", "data": {...}}` with the same content as `GET /status`. After that, each
change arrives as `{"type", "data", "ts"}`:

| Type | Sent when |
| --- | --- |
| `device.updated`, `device.removed` | A device appears, changes state or ping, or disappears |
| `session.updated`, `session.removed` | A session, its server state or its players change |
| `server.status`, `server.log` | The local CS2 server changes state or prints output |
| `transfer.updated`, `file.received` | Transfer progress (up to 4 per second) and verified files |
| `message` | A chat message arrives or its delivery state changes |
| `network.updated`, `settings.updated` | Adapters, problems or settings change |
| `notification`, `log` | Messages for the user, and application log lines |
| `heartbeat` | Every 15 seconds without other events |

A client that falls 1000 events behind is disconnected with code 1013 and should reconnect for a new snapshot.

### `/peer/ws` (LAN)

Every hub keeps one connection to each other hub. The server side sends `{"type": "sessions", "data": [...]}` on
connect and after every change of its announced sessions. WebSocket pings measure latency and detect lost hubs.

## Sending files between hubs

1. `POST /files/offers` with relative paths and sizes. The answer contains the transfer ID and token.
2. Poll `GET /files/offers/{transfer_id}` until the receiver accepts. It also reports how many bytes of each file arrived.
3. For each file, `POST /files/upload?transfer_id=&index=&offset=` with the raw bytes from `offset` on.
4. `POST /files/offers/{transfer_id}/items/{index}/complete` with the SHA-256. The file gets its final name only if it matches.

After an interruption, continue with step 2.
"""


def main() -> None:
    with tempfile.TemporaryDirectory() as folder:
        schema = create_app(HubRuntime(Path(folder), check_firewall=False)).openapi()
    (ROOT / "docs" / "openapi.json").write_text(json.dumps(schema, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    groups: dict[str, list[str]] = {}
    for path, methods in schema["paths"].items():
        for method, operation in methods.items():
            example = path.replace("{index}", "0")
            for name in ("session_id", "transfer_id", "file_id"):
                example = example.replace(f"{{{name}}}", "0" * 32)
            reach = "**LAN**" if is_peer_route(method.upper(), example) else "This PC"
            row = f"| `{method.upper()} {path.removeprefix(API)}` | {reach} | {operation['summary']} |"
            tags = [tag for tag in operation["tags"] if tag != "Hub to hub"] or ["Hub to hub"]
            groups.setdefault(tags[0], []).append(row)
    tables = [
        "\n".join([f"\n### {tag}\n", "| Endpoint | Caller | Purpose |", "| --- | --- | --- |", *rows])
        for tag, rows in groups.items()
    ]
    (ROOT / "docs" / "API.md").write_text(INTRO + "\n".join(tables) + "\n" + SOCKETS, encoding="utf-8")
    print(f"Documented {sum(map(len, groups.values()))} endpoints")


if __name__ == "__main__":
    main()
