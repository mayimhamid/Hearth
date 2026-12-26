# Testing

## Running the tests

```powershell
.\scripts\test.ps1
```

```powershell
.\scripts\test.ps1 -RealCS2
```

The first command needs no game and stays on loopback. The second also starts the CS2 server installed on this PC for about
15 seconds, on the LAN address and with a random password. It needs about 2 GB of free memory and never touches other CS2 processes.

## What each part proves

| Part | Real | Mocked |
| --- | --- | --- |
| `tests/unit` | Validation, packets, expiry, path safety, access control for every route, process handling of a real child process | The CS2 server is `tests/support/fake_cs2_server.py`. The A2S reply it is checked against was captured from the real server |
| `tests/integration/test_two_hubs.py` | Two complete app instances on two loopback addresses, with real UDP broadcast, HTTP, WebSocket and files | The CS2 server (same stand-in) and Steam |
| `tests/integration/test_real_cs2.py` | The genuine CS2 dedicated server: start, readiness, configuration read back over RCON, no bots, stop, cleanup | Nothing, but no player joins |

The stand-in is only a script that answers the same queries. Nobody can play on it, and it is not part of the application.

## Results on 2026-12-26

Windows 11 Pro (26300), Python 3.13.17, CS2 1.42.0.2 (build 27459479), one PC.

| Suite | Result |
| --- | --- |
| Unit | 168 passed |
| Two app instances | 29 passed |
| Real CS2 server | 1 passed |

Checked by hand on the same PC:

- Two instances found each other by UDP broadcast on the real Wi-Fi adapter, with VPN, Hyper-V and VMware adapters present.
- Created a game with the genuine server in the dashboard. The second instance saw it only after it was ready, a wrong
  password was refused, and joining showed a connection command that was verified by a query.
- Sent a 300 MB file through the real Windows file dialog, with approval, at about 298 MB/s on one PC. Both copies had the
  same SHA-256 in an independent check. The sender used 112 MB of memory at most.
- Killed a hub while its CS2 server ran: Windows ended the server, and the next start removed the leftover cfg file.
- Packaged executable: two copies without Python connected, exchanged a message, hosted the genuine server, asked before closing
  while it ran, and exited cleanly. This ran on loopback.
- `install.ps1`, `start.bat`, `test.ps1` and `build.ps1` ran from start to end. `setup_firewall.ps1` ran only with `-WhatIf`.
  `install_cs2_server.ps1` was not run.

## Acceptance criteria

| Criterion | Status |
| --- | --- |
| Two PCs on the same Wi-Fi discover each other | Passed with two instances on one PC over the real Wi-Fi adapter. **Needs two PCs** |
| No manual IP entry | Passed, same limit. Also with all UDP blocked, through the TCP search |
| Exchange application messages | Passed between instances. **Needs two PCs** |
| One device hosts a session | Passed with the genuine server |
| The other device joins the application session | Passed between instances with the genuine server. **Needs two PCs** |
| Files with integrity verification | Passed between instances. **Needs two PCs** |
| Host starts a genuine CS2 Dedicated Server | **Passed** |
| Joining a Practice room from another PC | **Not tested.** Announcing, listing and leaving passed |
| Client connects to that server | Only a server query was answered. **Needs a real CS2 client** |
| Both players in the same match | **Not tested. Needs two PCs, two Steam accounts and two players** |
| "Player in game" status | Tested with the mock only. **Needs a real player** |
| Starting CS2 through Steam | Only the command is tested. **Needs a real run** |
| No cloud infrastructure | Passed. The hub itself contacts only LAN addresses |

## Procedure with two real PCs

Needs two Windows PCs, two Steam accounts with CS2, and a shared network. PC A hosts. Note the result of every step.

**Preparation, both PCs**

1. Unzip the application (or clone it and run `start.bat`), run `setup_firewall.bat`, and read its warnings.
2. Disconnect VPNs. Start Steam and sign in. Enable the developer console in the CS2 game settings.
3. Start `Hearth.exe`.

**Discovery and messages**

4. Within about 10 seconds the Connect page says that someone else is online. No address was typed.
5. Announce a room on A and close it again. It appears and disappears under Connect on B. (Messages exist in the API only.)
6. Unplug the network of PC B for 20 seconds. PC A removes it. Reconnect: it returns by itself.
7. Disconnect the router from the internet and repeat step 5. It must still work.

**Files**

8. Send a file of 1 GB or more from A to B. B declines, A sees Declined. Send again, B accepts, both see Verified.
9. Compare the checksums on both PCs:

```powershell
Get-FileHash "$HOME\Downloads\Hearth\yourfile.bin"
```

10. Send a large file again and turn off Wi-Fi on B for 10 seconds in the middle. The state changes to Interrupted, then continues.

**Practice room (do this first, it is the main flow)**

11. On A, make a room in CS2 under Play > Practice and enter the map. In the app, open Host and announce it.
12. B sees the name under Connect. Press Join. Note whether CS2 connects by itself, by the pasted command, or not at all.
13. If B cannot enter, close the room on A and continue with the dedicated server below.

**Dedicated server**

14. On A, create a game with a session password and a game password. While it says Server starting, B must not see it.
15. When A says Server ready, B sees the session. Join with a wrong password (refused), then with the right one.
16. B must show "Server answers". If not, the firewall on A blocks UDP.
17. See whether CS2 opens on B and connects by itself. If it does not, paste the copied connection command into the console.
18. On A, click "Play on this PC".
19. Both dashboards must show 2 players in game, and both members "In game". Play one round against each other.
20. Leave the match on B. The state returns to "In session" within about 10 seconds.
21. Close the session on A. It disappears on B, and no `cs2.exe` with `-dedicated` remains in Task Manager on A.

If step 19 shows the right number of players but not "In game", copy the output of the `status` command from the server and
report it: the format of that line could not be checked without a real player.
