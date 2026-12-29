"""One temporary Windows host route per explicitly approved Wi-Fi peer."""

from __future__ import annotations

import ctypes
import os
import secrets
import subprocess
import sys
from collections.abc import Callable

from backend.errors import HubError
from backend.networking.interfaces import is_private_lan_address
from backend.services.firewall import setup_script


def open_wifi_path(local: str, peer: str, http: int, discovery: int, first: int, last: int) -> Callable[[], None]:
    """Run off the event loop. Only return once Windows has verified the selected route."""
    script = setup_script().with_name("direct_wifi.ps1")
    if sys.platform != "win32" or not script.is_file():
        raise HubError("Direct Wi-Fi needs Windows and scripts/direct_wifi.ps1.", status_code=409)
    if not all(map(is_private_lan_address, (local, peer))) or local == peer or not 0 <= last - first <= 15:
        raise HubError("Use a private peer IP and a CS2 range of at most 16 ports.", status_code=422)

    import _winapi

    key = "Hearth" + secrets.token_hex(16)
    ready, stop = [_winapi.CreateEventW(0, True, False, key + suffix) for suffix in ("Ready", "Stop")]

    def close() -> None:
        _winapi.SetEvent(stop)
        _winapi.CloseHandle(stop)

    try:
        args = ["-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script),
                local, peer, http, discovery, first, last, os.getpid(), key]
        shell = ctypes.WinDLL("shell32").ShellExecuteW
        shell.restype = ctypes.c_void_p
        exe = os.path.join(os.environ["SystemRoot"], "System32", "WindowsPowerShell", "v1.0", "powershell.exe")
        result = shell(None, "runas", exe, subprocess.list2cmdline(list(map(str, args))), None, 0)
        if not result or result <= 32:
            raise HubError("Administrator permission was declined.", code="firewall_refused", status_code=409)
        if _winapi.WaitForMultipleObjects([ready, stop], False, 30000) != 0:
            raise HubError("Windows could not set up this peer. Check the Wi-Fi gateway, routes and firewall.",
                           code="wifi_setup_failed", status_code=409)
        return close
    except BaseException:
        close()
        raise
    finally:
        _winapi.CloseHandle(ready)
