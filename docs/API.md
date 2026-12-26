# API reference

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

### Status

| Endpoint | Caller | Purpose |
| --- | --- | --- |
| `GET /health` | **LAN** | Check that this hub is running |
| `GET /status` | This PC | Everything the dashboard shows |
| `GET /logs` | This PC | Recent application log entries |

### Hub to hub

| Endpoint | Caller | Purpose |
| --- | --- | --- |
| `POST /peer/hello` | **LAN** | Introduce another hub over HTTP |
| `POST /messages` | **LAN** | Receive a message from another hub |

### Devices

| Endpoint | Caller | Purpose |
| --- | --- | --- |
| `GET /devices` | This PC | List known devices |
| `GET /discover` | This PC | Broadcast a query and list who answers |
| `POST /devices/probe` | This PC | Contact one address directly |

### Messages

| Endpoint | Caller | Purpose |
| --- | --- | --- |
| `GET /messages` | This PC | List messages of this run |
| `POST /messages/send` | This PC | Send a message to a device |

### Sessions

| Endpoint | Caller | Purpose |
| --- | --- | --- |
| `GET /sessions` | **LAN** | List sessions |
| `POST /sessions` | This PC | Create a session and start its game server |
| `GET /sessions/{session_id}` | **LAN** | Get one session |
| `DELETE /sessions/{session_id}` | This PC | Close a hosted session and stop its server |
| `POST /sessions/{session_id}/join` | **LAN** | Join a session |
| `POST /sessions/{session_id}/leave` | **LAN** | Leave a session |
| `POST /sessions/{session_id}/member-status` | **LAN** | Report that a member is starting CS2 |
| `POST /sessions/{session_id}/server/start` | This PC | Start the game server of a hosted session again |
| `POST /sessions/{session_id}/server/stop` | This PC | Stop the game server but keep the session |
| `POST /sessions/{session_id}/launch` | This PC | Start CS2 on this PC and connect to the session's server |
| `POST /sessions/{session_id}/verify` | This PC | Check whether this PC can reach the game server |

### Files

| Endpoint | Caller | Purpose |
| --- | --- | --- |
| `GET /files` | This PC | List transfers and received files |
| `POST /files/select` | This PC | Open a native dialog to choose files or a folder |
| `POST /files/send` | This PC | Offer selected files to a device |
| `POST /files/offers/{transfer_id}/accept` | This PC | Accept an incoming offer |
| `POST /files/offers/{transfer_id}/reject` | This PC | Reject an incoming offer |
| `POST /files/transfers/{transfer_id}/cancel` | This PC | Cancel a transfer in either direction |
| `POST /files/transfers/{transfer_id}/retry` | This PC | Offer a failed transfer again |
| `POST /files/open-folder` | This PC | Open the download folder in Explorer |
| `GET /files/{file_id}/download` | This PC | Download a file this hub received |
| `POST /files/offers` | **LAN** | Offer files to this hub |
| `GET /files/offers/{transfer_id}` | **LAN** | Check an offer and where to resume |
| `POST /files/offers/{transfer_id}/cancel` | **LAN** | Withdraw an offer |
| `POST /files/upload` | **LAN** | Stream the contents of one approved file |
| `POST /files/offers/{transfer_id}/items/{index}/complete` | **LAN** | Verify a file's SHA-256 |

### CS2 server

| Endpoint | Caller | Purpose |
| --- | --- | --- |
| `GET /cs2/installation` | This PC | Detect Steam, SteamCMD and CS2 |
| `GET /cs2/instructions` | This PC | How to install a dedicated server |
| `GET /cs2/status` | This PC | Status of the local game server |
| `GET /cs2/logs` | This PC | Recent output of the game server |

### Settings

| Endpoint | Caller | Purpose |
| --- | --- | --- |
| `GET /settings` | This PC | Read settings |
| `PATCH /settings` | This PC | Change settings |
| `POST /settings/browse` | This PC | Choose a folder in a native dialog and save it |
| `POST /settings/firewall` | This PC | Start the firewall setup. Windows asks for administrator rights |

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
