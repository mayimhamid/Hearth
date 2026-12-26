<div align="center">

<img src="frontend/assets/icon.svg" width="84" alt="">

# Hearth

**Host a Counter-Strike 2 room. Friends on the same network see its name and press Join.**

Windows 10/11 · Python 3.12+ · FastAPI · no cloud, no accounts, no typing IP addresses

<img src="docs/images/connect.png" width="820" alt="The Connect page listing a room on the network">

</div>

## What it does

- **Host:** make a Practice room in CS2, give it a name, announce it.
- **Connect:** everyone on the same Wi-Fi or cable network sees the room and joins with one button.
- **Dedicated server:** if CS2 does not let others into a Practice room, start the official CS2 server from the same page.
- **Works on strict networks:** if the Wi-Fi drops broadcasts, Hearth searches its neighbours over TCP.
- **Files:** send files straight to another PC. The receiver approves, and SHA-256 checks every file.
- **Status at a glance:** API, CS2 and Network boxes with your IP. **Help** says what is wrong and how to fix it.

## Start

```powershell
git clone https://github.com/mayimhamid/Hearth.git
cd Hearth
.\start.bat
```

Or double-click **`start.bat`**. It takes care of everything:

1. installs Python 3.13 with winget if it is missing,
2. creates a private environment and installs the packages,
3. asks once for permission to open the Windows Firewall for your local network,
4. opens the app.

The first start needs internet and takes about a minute. Later starts take a few seconds. After a `git pull`, run it again: it
updates the packages when they changed.

To play, each PC needs Steam and CS2.

## Play

| Admin | Everyone else |
| --- | --- |
| 1. In CS2: **Play > Practice**, make a room, enter the map | 1. Open **Connect** |
| 2. In the app: **Host**, name the room, **Announce room** | 2. Press **Join** |

If CS2 does not connect by itself, press **Copy** and paste the command into the CS2 console (`~`).

<div align="center"><img src="docs/images/host.png" width="820" alt="The Host page with an announced room"></div>

## Project status

This is an early version. Automated tests cover discovery, rooms, file transfer and access control, and the app was run with the genuine
CS2 dedicated server. **Not tested yet:** two physical PCs, and a real player joining a Practice room or the server.
Results and a two-PC checklist are in [docs/TESTING.md](docs/TESTING.md). Reports are welcome.

## Something does not work?

Press **Help** in the app first. Then see [troubleshooting](docs/TROUBLESHOOTING.md). The most common reasons:

- Hearth is not allowed in Windows Firewall on both PCs. **Help** has a button for it.
- The PCs are on different networks, or one is on guest Wi-Fi.
- A VPN is on, or the router isolates Wi-Fi devices.

## Development

| Task | Command |
| --- | --- |
| Install development tools | `.\scripts\install.ps1 -Dev` |
| Run the tests | `.\scripts\test.ps1` |
| Test with the real CS2 server | `.\scripts\test.ps1 -RealCS2` |
| Build an exe that needs no Python | `.\scripts\build.ps1` |
| Run in the browser | `.\start.bat --browser` |

Two copies on one PC, without touching the network:

```powershell
.\start.bat --data-dir .dev\a --device-name "PC A" --loopback 127.0.0.1
```

```powershell
.\start.bat --data-dir .dev\b --device-name "PC B" --loopback 127.0.0.2 --http-port 8775
```

```
backend/    FastAPI app: discovery, rooms, files, CS2 server, security
frontend/   Interface in plain HTML, CSS and JavaScript
scripts/    Install, start, test, build, firewall
tests/      Unit tests and tests with two running copies
docs/       Guides and reference
```

| Port | Protocol | Purpose |
| --- | --- | --- |
| 8765 to 8770 | TCP | App and file transfer |
| 8766 | UDP | Finding other PCs |
| 27015 to 27030 | UDP | CS2 |

More: [quick start](docs/QUICK_START.md) · [architecture](docs/ARCHITECTURE.md) · [discovery](docs/DISCOVERY.md) ·
[CS2 server](docs/CS2_SERVER.md) · [API](docs/API.md) · [security](docs/SECURITY.md)

## Security

Made for networks you trust. Only devices on your local network can reach the app, and only you can control it. Traffic between PCs is
**not encrypted**. Read [the limits](docs/SECURITY.md) before using it at a public event.

## Credits

The interface uses the [Vazirmatn](https://github.com/rastikerdar/vazirmatn) font (SIL Open Font License 1.1).
Counter-Strike 2 and Steam belong to Valve. This project is not affiliated with Valve and does not touch Steam login, licensing or anti-cheat.
