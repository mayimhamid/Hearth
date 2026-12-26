"""Finds Steam, SteamCMD, the CS2 client and a CS2 dedicated server installation.

CS2 ships one package (app 730) for both the game and the dedicated server, so an ordinary Steam
installation of the game can host. A separate SteamCMD installation works the same way.
"""

from __future__ import annotations

import logging
import os
import re
import shutil
import sys
from dataclasses import dataclass
from pathlib import Path

import psutil

from backend.config.settings import CS2Settings
from backend.cs2.vdf import parse_vdf
from backend.models.cs2 import InstallationStatus, InstallStep

log = logging.getLogger(__name__)

APP_ID = "730"
INSTALL_DIR_NAME = "Counter-Strike Global Offensive"
EXECUTABLE = Path("game", "bin", "win64", "cs2.exe")
_PLAYABLE_MAP = re.compile(r"^(?:de|cs|ar)_[a-z0-9_]+$")
STEAMCMD_DOCS = "https://developer.valvesoftware.com/wiki/SteamCMD"
SERVER_DOCS = "https://developer.valvesoftware.com/wiki/Counter-Strike_2/Dedicated_Servers"


@dataclass(frozen=True)
class ServerInstallation:
    root: Path
    source: str
    build_id: str | None = None
    #: Replaced in tests, where a stand-in script plays the role of cs2.exe.
    command: tuple[str, ...] | None = None

    @property
    def executable(self) -> Path:
        return self.root / EXECUTABLE

    @property
    def launch_command(self) -> list[str]:
        return list(self.command) if self.command else [str(self.executable)]

    @property
    def cfg_dir(self) -> Path:
        return self.root / "game" / "csgo" / "cfg"

    def maps(self) -> list[str]:
        """Playable maps that are really present in this installation."""
        names = (path.stem for path in (self.root / "game" / "csgo" / "maps").glob("*.vpk"))
        return sorted(name for name in names if _PLAYABLE_MAP.match(name) and not name.endswith("_vanity"))


@dataclass(frozen=True)
class SteamInstallation:
    root: Path
    cs2_root: Path | None
    cs2_build_id: str | None

    @property
    def executable(self) -> Path:
        return self.root / "steam.exe"


def _registry_value(hive: int, key: str, name: str) -> str | None:
    import winreg

    try:
        with winreg.OpenKey(hive, key) as handle:
            value, _kind = winreg.QueryValueEx(handle, name)
            return str(value) or None
    except OSError:
        return None


def _steam_root() -> Path | None:
    if sys.platform != "win32":
        return None
    import winreg

    candidates = (
        _registry_value(winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam", "SteamPath"),
        _registry_value(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Valve\Steam", "InstallPath"),
    )
    for candidate in candidates:
        if candidate and (Path(candidate) / "steam.exe").is_file():
            return Path(candidate)
    return None


def _read_vdf(path: Path) -> dict:
    try:
        return parse_vdf(path.read_text(encoding="utf-8", errors="replace"))
    except (OSError, ValueError) as exc:
        log.debug("Could not read %s: %s", path, exc)
        return {}


def _app_in_library(library: Path) -> tuple[Path, str | None] | None:
    """Return the CS2 folder and build of a Steam library when it is completely installed."""
    state = _read_vdf(library / "steamapps" / f"appmanifest_{APP_ID}.acf").get("AppState", {})
    if not isinstance(state, dict) or not state:
        return None
    root = library / "steamapps" / "common" / str(state.get("installdir") or INSTALL_DIR_NAME)
    if not (root / EXECUTABLE).is_file():
        return None
    return root, state.get("buildid")


def find_steam() -> SteamInstallation | None:
    root = _steam_root()
    if root is None:
        return None
    folders = _read_vdf(root / "steamapps" / "libraryfolders.vdf").get("libraryfolders", {})
    libraries = [root]
    if isinstance(folders, dict):
        libraries += [Path(entry["path"]) for entry in folders.values() if isinstance(entry, dict) and "path" in entry]
    for library in dict.fromkeys(libraries):
        found = _app_in_library(library)
        if found:
            return SteamInstallation(root, *found)
    return SteamInstallation(root, None, None)


def find_steamcmd(settings: CS2Settings) -> Path | None:
    candidates = [Path(settings.steamcmd_path)] if settings.steamcmd_path else []
    on_path = shutil.which("steamcmd")
    if on_path:
        candidates.append(Path(on_path))
    drive = os.environ.get("SystemDrive", "C:")
    candidates += [Path(f"{drive}\\steamcmd\\steamcmd.exe"), Path(f"{drive}\\SteamCMD\\steamcmd.exe")]
    return next((path for path in candidates if path.is_file()), None)


def _normalise_root(path: Path) -> Path | None:
    """Accept the install root, its ``game`` folder or the path of cs2.exe itself."""
    for candidate in (path, *path.parents[:4]):
        if (candidate / EXECUTABLE).is_file():
            return candidate
    return None


def find_server(settings: CS2Settings, steam: SteamInstallation | None = None) -> ServerInstallation | None:
    """Locate a server: the configured folder first, then SteamCMD folders, then the Steam game."""
    if settings.server_dir:
        root = _normalise_root(Path(settings.server_dir))
        return ServerInstallation(root, "configured folder") if root else None
    steamcmd = find_steamcmd(settings)
    if steamcmd:
        found = _app_in_library(steamcmd.parent)
        if found:
            return ServerInstallation(found[0], "SteamCMD", found[1])
    dedicated = Path(os.environ.get("SystemDrive", "C:") + "\\cs2-ds")
    if (dedicated / EXECUTABLE).is_file():
        return ServerInstallation(dedicated, "SteamCMD")
    steam = steam or find_steam()
    if steam and steam.cs2_root:
        return ServerInstallation(steam.cs2_root, "Steam library", steam.cs2_build_id)
    return None


def client_game_port(first: int = 27015, last: int = 27050) -> int | None:
    """UDP port used by the running CS2 game, or None if the game is not running.

    The game holds such a port in its main menu too, so this does not prove that a room is open.
    """
    running = False
    for process in psutil.process_iter(["name"]):
        if (process.info["name"] or "").lower() != "cs2.exe":
            continue
        try:
            if "-dedicated" in process.cmdline():
                continue
            running = True
            ports = {c.laddr.port for c in process.net_connections(kind="udp") if c.laddr}
        except psutil.Error:
            continue
        in_range = sorted(port for port in ports if first <= port <= last)
        if in_range:
            return in_range[0]
    return first if running else None


def is_client_running() -> bool:
    """True when the CS2 game (not a dedicated server) is running."""
    for process in psutil.process_iter(["name"]):
        if (process.info["name"] or "").lower() != "cs2.exe":
            continue
        try:
            if "-dedicated" not in process.cmdline():
                return True
        except (psutil.AccessDenied, psutil.NoSuchProcess):
            continue
    return False


def inspect_installation(settings: CS2Settings) -> InstallationStatus:
    steam = find_steam()
    server = find_server(settings, steam)
    steamcmd = find_steamcmd(settings)
    maps = server.maps() if server else []
    problems = []
    if settings.server_dir and server is None:
        problems.append("The configured CS2 server folder does not contain game\\bin\\win64\\cs2.exe.")
    elif server is None:
        problems.append("No CS2 installation was found, so this PC cannot host a game server yet.")
    elif not maps:
        problems.append("The CS2 installation has no playable maps. Verify the game files.")
    if steam is None:
        problems.append("Steam was not found. Joining a game needs Steam and CS2.")
    elif steam.cs2_root is None:
        problems.append("Steam is installed, but CS2 is not. Joining a game needs CS2.")
    return InstallationStatus(
        server_found=server is not None,
        server_path=str(server.root) if server else None,
        server_source=server.source if server else None,
        build_id=server.build_id if server else None,
        maps=maps,
        steamcmd_found=steamcmd is not None,
        steamcmd_path=str(steamcmd) if steamcmd else None,
        steam_found=steam is not None,
        client_installed=bool(steam and steam.cs2_root),
        client_running=is_client_running(),
        problems=problems,
    )


def install_steps() -> list[InstallStep]:
    return [
        InstallStep(
            title="Use the game you already have",
            detail="CS2 and its dedicated server are the same Steam package (app 730). If CS2 is installed through "
            "Steam on this PC, nothing else is needed.",
        ),
        InstallStep(
            title="Or download SteamCMD",
            detail="For a separate server installation, download SteamCMD for Windows from Valve's page and extract "
            "steamcmd.exe to C:\\steamcmd.",
            url=STEAMCMD_DOCS,
        ),
        InstallStep(
            title="Install the server files",
            detail="This needs internet access and roughly 70 GB of free space. Run the same command again to update.",
            command="C:\\steamcmd\\steamcmd.exe +force_install_dir C:\\cs2-ds +login anonymous "
            "+app_update 730 validate +quit",
        ),
        InstallStep(
            title="Point Hearth at it",
            detail="C:\\cs2-ds is detected automatically. For any other folder, set it under Settings.",
            url=SERVER_DOCS,
        ),
    ]
