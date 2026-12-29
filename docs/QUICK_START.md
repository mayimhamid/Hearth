# Hearth: quick start

## Once on every PC

1. Put the folder in a permanent place, for example C:\Hearth.
2. Run setup_firewall.bat and confirm the Windows prompt. The same button is in the app under Help.
3. Open Hearth.exe and enter your name. Everyone has to be on the same router or switch.

## Direct Wi-Fi on a /32 network

1. On both PCs, open Connect. Check the Wi-Fi IP shown there. If necessary, choose Wi-Fi in Settings.
2. On each PC, press Add by IP, enter the other PC's private IPv4 address and press Allow and connect.
   Approve the Windows administrator prompt on each PC. Repeat for each host and guest pair.
3. Host a dedicated server. Guests can press Join or paste the host's connection command into CS2.

Windows routes all traffic to that one IP through the Wi-Fi gateway and allows the Hearth and game ports
from that IP until Hearth exits. Use trusted addresses only. Other destinations keep their usual routes.
If the access point blocks traffic between clients, direct play cannot work.

## Admin (host)

1. In CS2, open Play > Practice, make a room and enter the map.
2. In the app, open Host, name the room and press "Announce room".

## Everyone else

1. Open Connect. The admin's room is listed there.
2. Press Join. If CS2 does not connect by itself, press Copy and paste the command into the CS2 console (~ key).
   The console has to be enabled in CS2 under Settings > Game > Enable Developer Console.

## If nobody can enter the Practice room

Joining a Practice room from another PC is up to CS2 and was not tested. On the Host page, open
"More reliable: dedicated server" and start one. It runs the official CS2 server on the admin's PC.

## The boxes at the top

API, CS2 and Network show whether the app, the game and the network are ready, and your IP address.
If one is amber or red, press Help. It explains the reason and what to do.
