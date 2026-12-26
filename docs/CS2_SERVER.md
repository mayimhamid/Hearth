# CS2 dedicated server

Hearth runs Valve's own server. It does not replace, modify or emulate any part of it.

## Practice rooms and the dedicated server

The main flow announces a room that the host made in CS2 under Play > Practice. The hub does not run that room. It finds the
UDP port of the running game, shows the room to other PCs, and passes on the address.

- The game holds that port in its main menu too, so the hub cannot see whether a room is really open. It says "announced, not
  confirmed" unless the room answers a server query.
- **Joining a Practice room from another PC was not tested.** No current source documents it. One guide from December 2026 reports
  that the lobby invitation failed, and says without a test that connecting by IP works on a home network.
- The dedicated server is the dependable alternative. The rest of this page is about it.

## Installation

### Option 1: use the game (recommended)

CS2 and its dedicated server are one Steam package, app 730. If CS2 is installed through Steam, the hub finds it in
any Steam library and can host immediately. Steam keeps server and game at the same version.

### Option 2: a separate server with SteamCMD

Useful for a PC that only hosts. Needs internet and about 70 GB.

1. Download SteamCMD for Windows from [Valve's SteamCMD page](https://developer.valvesoftware.com/wiki/SteamCMD) and
   extract `steamcmd.exe` to `C:\steamcmd`.
2. Run the script. It calls `app_update 730 validate` with an anonymous login:

```powershell
powershell -ExecutionPolicy Bypass -File scripts\install_cs2_server.ps1
```

The hub detects `C:\cs2-ds` and SteamCMD's default folder. Choose any other folder under Settings.
Run the script again after CS2 updates, otherwise clients refuse to connect because the versions differ.

The hub looks in this order: folder from Settings, SteamCMD library, `C:\cs2-ds`, Steam libraries.

## Configuration

| Field | How it reaches the server |
| --- | --- |
| Map | `+map`, limited to maps that exist in the installation |
| Mode | `+game_alias` with `competitive`, `casual`, `deathmatch`, `wingman` or `armsrace` |
| Maximum players | `-maxplayers`, 2 to 64 |
| Server name | `hostname` in the cfg file |
| Game password | `sv_password` in the cfg file. Letters, digits, `-` and `_` |
| Bots | Off: `bot_quota 0` and `bot_kick` once the server is up. On: CS2 decides |

The full command line is:

```
cs2.exe -dedicated -ip <LAN address> -port <port> -maxplayers <n>
        +servercfgfile <cfg> +exec <cfg> +game_alias <mode> +map <map>
```

`<cfg>` is `game\csgo\cfg\hearth_<process id>.cfg`. It holds the passwords, because other programs can read command
lines. The hub deletes it when the server stops, and removes leftovers of a crashed hub at the next start.
Your own `server.cfg` is not used or changed.

The server runs with `sv_lan 1`, so it is not listed publicly and needs no login token. It still has to reach Steam: see the table below.

## What was checked, and how

Checked on 2026-12-26 with the genuine server from a Steam installation, version 1.42.0.2, build 27459479, Windows 11.

| Fact | Evidence |
| --- | --- |
| Server starts with the command line above and is ready after 6 to 12 seconds | Observed |
| `-maxplayers`, map and name take effect | Seen in the A2S_INFO reply |
| `sv_password`, `sv_lan` and the mode take effect | Read back over RCON |
| RCON works without `-usercon`, which guides often recommend | Observed |
| `quit` over RCON ends the server cleanly | Exit code 0 |
| `-ip` limits RCON (TCP) but not the game port, which listens on all adapters | Socket list of the process |
| The server starts even if a running CS2 client uses the same port | Observed. The hub avoids this by choosing the next free port |
| `bot_quota` in the cfg is overwritten by the mode's own cfg | Observed. The hub therefore sets it later |
| A2S_INFO does not show that a password is set | Observed |
| SteamCMD commands and option names | Search results quoting Valve's wiki. The wiki refused automated reading, so its full pages were not read. SteamCMD was not run |

| **A real player was refused** because the server was not signed in to Steam. The host's VPN was on without a working connection | Server output and the open sockets |

With a working connection the server signs in about 5 seconds after the map has loaded, also with `sv_lan 1`. Its output then shows
`Gameserver logged on to Steam` and `AuthStatus ... OK`. The `steamid` line of `status` stays `[I:1:0]`, so Hearth reads the output instead.

**Not checked**, because it needs a second PC or would have taken over a running game: a human player connecting,
`password ...; connect ...` in the client console, `steam.exe -applaunch 730 +connect`, the `steam://connect` link, and the
layout of a human player's line in the `status` output.

## Ready, healthy, in game

- **Ready:** the hub's own server process is alive, that process owns the UDP port, and the port answers A2S_INFO with the
  configured name. Until then the session is not announced.
- **Not responding:** three checks in a row (about 12 seconds) without an answer. The process still runs.
- **Failed:** the process ended or did not become ready within the startup limit. The last output line is shown.
- **In game:** the server's `status` output lists an active player from a member's address. This is read every few seconds.

## Joining

The joining hub receives address, port and game password from the host, checks that the address belongs to the host, and sends
its own A2S query to it. Only then does it show "Server answers". Then it asks Steam to start CS2:

- CS2 closed: `steam.exe -applaunch 730 +connect <ip>:<port>`
- CS2 already running: `steam://connect/<ip>:<port>`

There are public reports of `steam://connect` not working for community servers. **Copy connection command** is the
dependable way: paste it into the CS2 console, for example `connect 192.168.1.105:27015`.

Steam decides whether CS2 may run offline. If Steam is offline and CS2 refuses to connect, go online once and try again.
