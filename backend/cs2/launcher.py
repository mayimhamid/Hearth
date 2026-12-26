"""Connection commands and starting the CS2 client through Steam.

Steam handles login, licensing and anti-cheat. This module only asks it to start the game.
"""

from __future__ import annotations

import ipaddress
import logging
import os
import subprocess
from dataclasses import dataclass

from backend.cs2.detect import SteamInstallation, find_steam, is_client_running
from backend.errors import ConflictError
from backend.models.cs2 import ConnectionInfo

log = logging.getLogger(__name__)


def console_command(connection: ConnectionInfo) -> str:
    """The command a player can paste into the CS2 developer console."""
    ipaddress.IPv4Address(connection.ip)
    connect = f"connect {connection.address}"
    return f"password {connection.game_password}; {connect}" if connection.game_password else connect


def steam_url(connection: ConnectionInfo) -> str:
    ipaddress.IPv4Address(connection.ip)
    suffix = f"/{connection.game_password}" if connection.game_password else ""
    return f"steam://connect/{connection.address}{suffix}"


def launch_command(steam: SteamInstallation, connection: ConnectionInfo) -> list[str]:
    ipaddress.IPv4Address(connection.ip)
    command = [str(steam.executable), "-applaunch", "730"]
    if connection.game_password:
        command += ["+password", connection.game_password]
    return [*command, "+connect", connection.address]


@dataclass(frozen=True)
class LaunchResult:
    method: str
    message: str


def launch_client(connection: ConnectionInfo) -> LaunchResult:
    """Ask Steam to open CS2 on the server. Success here does not mean the player is connected."""
    steam = find_steam()
    if steam is None or steam.cs2_root is None:
        raise ConflictError(
            "CS2 is not installed through Steam on this PC. Install it, or connect from another PC.",
            code="cs2_client_missing",
        )
    if is_client_running():
        os.startfile(steam_url(connection))  # noqa: S606 - a validated steam:// address
        log.info("Asked Steam to connect the running game to %s", connection.address)
        return LaunchResult(
            "steam_url",
            "CS2 is already running, so Steam was asked to connect it. If nothing happens, paste the "
            "connection command into the CS2 console.",
        )
    subprocess.Popen(launch_command(steam, connection), close_fds=True)
    log.info("Asked Steam to start CS2 and connect to %s", connection.address)
    return LaunchResult(
        "applaunch",
        "Steam is starting CS2. If it opens without connecting, paste the connection command into the CS2 console.",
    )
