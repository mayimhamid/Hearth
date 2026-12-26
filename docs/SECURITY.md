# Security and its limits

Made for a home or LAN-party network where you trust the people, but not blindly.

## What protects you

| Risk | Protection |
| --- | --- |
| Access from the internet | Listens only on loopback and chosen private addresses. Requests from outside the local subnets are refused. The firewall rules are limited to the local subnet, on every network type including public. |
| Another PC controlling this one | Starting servers, approving files, settings and logs only work from this PC with a token that changes at every start. A test tries every route from the LAN. |
| Websites calling the local API | `Host` and `Origin` checks, a SameSite=Strict HttpOnly cookie, and no CORS headers |
| Unwanted files | Nothing is written before approval. The prompt shows the sender's name and address and the names that will really be used. |
| Path traversal | Absolute paths, `..` and links are refused. Names are cleaned for Windows, including reserved names and hidden direction marks. Existing files are never replaced. |
| Damaged data | A file gets its final name only after its SHA-256 matches |
| Reading files remotely | There is no such endpoint. Hubs can only push offers. |
| Command injection | Programs start with argument lists, never through a shell. Server names, maps and passwords have strict formats. |
| Password guessing | Five wrong session passwords per minute and address |
| Leaking secrets | Session, game and RCON passwords are kept in memory only, apart from the server's cfg file while it runs. They are never in announcements or logs. Steam passwords are never requested. |

## What does not protect you

- **No encryption.** Traffic between hubs is plain HTTP. Someone who can capture packets on your network can read chat,
  files, and session and game passwords. Use passwords you use nowhere else.
- **No proof of identity.** Device names and IDs are not signed. A malicious PC on the same network can pretend to be another
  one, for example in chat or in a file offer. Check the address, or ask the person.
- **SHA-256 detects damage, not malice.** The checksum comes from the sender. Received files are not scanned by the hub.
- **CS2 listens on all adapters.** The `-ip` option of the server does not limit its game port, so the firewall rule has to.
- **RCON is reachable on the LAN** if a firewall rule for `cs2.exe` allows TCP. It is protected by a random 32-character
  password for each start. Our own rules do not open it.
- **Programs running on the same PC** can use the local API, and programs with your rights can read the server's cfg file.
- **A flood of packets** from a hostile device can slow the app down. Limits exist, but this is not a hardened service.

The firewall rules also apply on networks Windows marks as public, because company Wi-Fi often is. Everyone in the same subnet can then reach
the app's LAN endpoints. Close Hearth, or run `scripts\setup_firewall.ps1 -Remove` as administrator, before using untrusted Wi-Fi.

Do not forward these ports on your router, and do not run the hub on public Wi-Fi.
