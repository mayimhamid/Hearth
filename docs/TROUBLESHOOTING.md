# Troubleshooting

The Logs page shows what the app is doing. The same text is in `%LOCALAPPDATA%\Hearth\logs\hub.log`.

## The other PC does not appear

1. Is the app open on both PCs, and is the discovery port the same in both Settings pages?
2. Press "Allow in Windows Firewall" under Help on both PCs, or run `setup_firewall.bat`. It also warns about blocking rules.
3. Press "Search again". It also searches over TCP, for networks that drop broadcasts.
4. Compare the addresses on both dashboards. `192.168.1.20` and `192.168.1.31` are in the same network. `192.168.1.20` and
   `192.168.50.7` usually are not.
5. Check the router for "AP isolation", "client isolation" or a guest network, or connect both PCs by cable.
6. A VPN can block local traffic. Allow LAN access in the VPN app or disconnect it.

## The device is "Not reachable"

Discovery works, but TCP port 8765 is blocked on that PC. Run `setup_firewall.bat` there.

**A block rule wins over every allow rule.** Windows creates one when its own firewall prompt is dismissed. Open `wf.msc`,
choose Inbound Rules, and delete the entries for `Hearth.exe` or `cs2.exe` with a red symbol. When running from source,
the entry is named `python.exe`.

## The game server does not start

| Message | Solution |
| --- | --- |
| No CS2 server installation was found | Install CS2 through Steam, or see the steps on the CS2 Server page |
| Port 27015 is used by cs2.exe | Only information. The game itself uses that port and the server takes the next one |
| All game ports are in use | Close old servers, or change the first game port in Settings |
| The server process ended unexpectedly | Read the server output on the CS2 Server page. Then verify the game files in Steam |
| The server did not become ready | Slow disk: raise the startup limit in Settings |

The server needs about 1 GB of memory in addition to the game.

## "Not reachable from this PC" after joining

The app session works, but UDP to the game server is blocked. Run `setup_firewall.bat` on the host and click "Check again".

## "Server is not signed in to Steam"

The dedicated server has to sign in to Steam by itself, separately from your Steam app. Until then it answers queries but refuses
every player: `Failed to accept connection ... Unable to determine local identity, and auth required. Not logged in?`

- Disconnect VPNs on the host. A VPN that is on but has no connection swallows the server's traffic, while Steam itself may still work.
- Check that the host has internet. Then close the room and start the server again.

## CS2 opens but does not connect

- Use "Copy connection command" and paste it into the CS2 console (~ key, enabled in the game settings).
- Both sides need the same CS2 version. Update the game in Steam, and a separate server with `install_cs2_server.ps1`.
- Steam must be running and signed in.

## The game stutters while hosting

The server and the game need memory at the same time. With less than about 2 GB free, close browsers and other large programs.

## A file transfer stops

It resumes by itself for up to two minutes. After that, "Send again" starts over. A file that was changed after selection has
to be selected again.

## The app does not start

- "Already running": look for the window in the taskbar, or end Hearth.exe in Task Manager.
- No window, but the browser opens: the WebView2 Runtime is missing. Windows 11 includes it. On Windows 10, install it from
  Microsoft. The browser works just as well.
- Broken settings are replaced by defaults, and the old file is kept as `config.invalid.json`.

# Known issues

- **Practice rooms may not accept players from other PCs.** That is up to CS2 and was not tested. Use the dedicated server then.

- **Not tested with two physical PCs or a human player.** [TESTING.md](TESTING.md) lists what was tested and how to do the rest.
- Starting CS2 through Steam is a request. The app cannot see whether Steam or CS2 carried it out.
- "In game" matches players by address. Two players behind one address cannot be told apart.
- One hosted session per PC at a time.
- A transfer cannot resume after the receiving app was restarted.
- Chat is kept only while the app is open.
- IPv4 only.
- The executable is not signed, so SmartScreen warns on first start.
- Tested on Windows 11 only. Windows 10 should work, but was not tested.
- The server prints a line about console input 64 times per second when it runs without a console window. The hub hides it.
