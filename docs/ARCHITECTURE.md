# Architecture

Every PC runs the same application. There is no central server: each hub is host and client at once.

```
 PC A                                                     PC B
┌───────────────────────────────────┐                    ┌──────────────────────────┐
│ Desktop window (WebView2)         │                    │ Desktop window           │
│   │ HTTP + WebSocket, loopback    │                    │   │                      │
│   ▼ 127.0.0.1:8765, token         │                    │   ▼                      │
│ FastAPI app ── access control     │                    │ FastAPI app              │
│   │                               │   UDP 8766         │                          │
│   ├─ discovery ───────────────────┼── broadcast ───────┼─ discovery               │
│   ├─ peer links ──────────────────┼── WebSocket 8765 ──┼─ peer links              │
│   ├─ sessions, messages, files ───┼── HTTP 8765 ───────┼─ sessions, messages, ... │
│   └─ CS2 server manager           │                    │                          │
│        │ process, A2S, RCON       │   UDP 27015+       │                          │
│        ▼                          │                    │                          │
│      cs2.exe -dedicated ──────────┼── game traffic ────┼─ CS2 client (Steam)      │
└───────────────────────────────────┘                    └──────────────────────────┘
```

Game traffic never passes through the hub. The hub starts the real server and hands out its address.

## Modules

| Folder | Responsibility |
| --- | --- |
| `backend/main.py` | Command line, single-instance lock, hub thread, desktop window |
| `backend/runtime.py` | Creates and wires all services, startup and shutdown order, network changes |
| `backend/app.py`, `backend/api/` | FastAPI application, routes, error format |
| `backend/security/` | Who may call what, rate limits, safe file names |
| `backend/discovery/` | UDP packets, device registry, expiry |
| `backend/networking/` | Adapter selection, listeners per address, HTTP client and WebSocket links to other hubs |
| `backend/sessions/` | Hosted and remote sessions, members, connection checks |
| `backend/files/` | Offers, streaming, resume, SHA-256 |
| `backend/cs2/` | Detection, configuration, process supervision, A2S, RCON, client launch |
| `backend/services/` | Event bus, logs, messages, native dialogs, firewall check |
| `backend/config/`, `backend/models/` | Settings and all request and response models |
| `frontend/` | Dashboard in plain HTML, CSS and JavaScript modules. No build step |

## Decisions

- **One event loop owns all state.** Services are plain objects without locks. Blocking work (disk, process, blocking
  sockets, dialogs) runs in worker threads. Route handlers must be coroutines, and a test enforces it.
- **Listeners per address.** The API binds loopback and each chosen LAN address, never `0.0.0.0`. When Wi-Fi reconnects
  with a new address, the listeners and discovery sockets follow within a few seconds.
- **Local or peer.** One middleware classifies every request before any route runs. Routes are local-only unless listed.
- **The host decides.** The host owns its session. Other hubs hold copies that arrive over the peer link, and mark them
  unreachable when the link drops.
- **Evidence for states.** "Connected" needs an open WebSocket. "Server ready" needs our process, owning the port,
  answering a query with our server name. "In game" needs the server to list a player from that PC's address.
- **A job object ties the CS2 server to the app.** If the app crashes, Windows ends the server too.
- **Live updates keep page nodes.** The dashboard patches the page in place, so buttons stay clickable during transfers.

## Session states

A practice room has only two states: `room_open` while CS2 runs on the host, and `server_stopped` when it is closed. A session
with a dedicated server goes through these:

```
created ─► server_starting ─► server_ready ─► server_stopped
                 │                  │               │
                 └──► server_failed ◄┘   start again ┘
```

Other hubs see a session from the first `server_ready` on, and every later change.
