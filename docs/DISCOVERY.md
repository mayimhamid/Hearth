# LAN discovery

## How it works

1. The hub lists the active IPv4 adapters with private or link-local addresses. VPN, Hyper-V, VMware, VirtualBox, WSL
   and Bluetooth adapters are skipped in automatic mode. Settings can restrict the hub to chosen adapters.
2. For each adapter it opens a UDP socket on that address, port 8766, and sends to that subnet's broadcast address. This
   keeps discovery on the LAN even when a VPN owns the default route.
3. At startup it broadcasts a `query`, then an `announce` every 3 seconds.
4. A hub that receives a `query`, or an `announce` from an unknown device, answers directly. Both sides therefore
   see each other even if broadcasts only pass in one direction.
5. The hub then introduces itself over HTTP and opens a WebSocket. Only then is the device "Connected".
6. A device that is silent for 12 seconds is removed. An open connection also counts as a sign of life, because Wi-Fi often
   drops broadcasts. Closing the app sends a `goodbye`, which removes the device at once.

## Routed Wi-Fi

On /32 Wi-Fi, Hearth skips broadcast and neighbour search. Both players use Add by IP.
After Windows approval, the helper verifies the Wi-Fi route for the specified peer and limits
inbound rules to that remote IP and the local Wi-Fi IP. The address is allowed for this run only.
Hearth sends direct discovery packets and also tries HTTP on the configured port.
The Windows helper removes its own rules and route when Hearth closes or the address changes.
An existing conflicting host route is left untouched.

## When broadcasts are dropped

Many company access points filter broadcasts but let PCs talk to each other over TCP. If no hub was found after 6 seconds, Hearth
tries TCP port 8765 of its neighbours: at most 254 addresses around this PC, each once. It repeats every minute while the
list is empty, and at once with "Search again". It stops as soon as one hub is known. Other PCs see at most one short connection attempt,
but a strict company network may log it.

The search uses the app port from Settings, so that port should be the same on all PCs. Other subnets and VLANs are not searched.

## Packet

One JSON object per datagram, at most 1400 bytes:

```json
{
  "magic": "LGH1", "type": "announce",
  "device_id": "0f3c...32 hex digits", "name": "Living room PC", "version": "1.0.0",
  "http_port": 8765, "capabilities": ["files", "messages", "sessions", "cs2"], "ip": "192.168.1.20"
}
```

`type` is `query`, `announce` or `goodbye`. The `ip` field is informational. The hub uses the address the packet really came
from. Packets that are malformed, too large, or from outside the local subnets are ignored.

The device ID is random, created on first start, and keeps a PC as one entry when it has several adapters. Do not copy the
settings folder to another PC: the app reports it when two PCs share an ID.

## States

| State | Meaning |
| --- | --- |
| Discovered | UDP packets arrive, the application connection is being opened |
| Connected | The WebSocket between the two hubs is open. Ping is measured on it |
| Not reachable | UDP works, but the application port does not answer. Almost always a firewall |

## When discovery cannot work

- **Client isolation:** guest networks and some routers block traffic between Wi-Fi devices. Nothing on the PC can fix that.
  Turn it off in the router, use another network, or connect a cable.
- **Different subnets:** broadcasts do not cross routers or VLANs. "Add by address" contacts a PC directly if routing allows it.
  The `LocalSubnet` firewall rules must then be widened by hand.
- **Direct cable:** two PCs connected by one cable can work without a router. Windows assigns 169.254.x.x addresses after a while.

Interval, timeout and port can be changed in Settings. The port must match on all PCs.
