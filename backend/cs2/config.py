"""Builds the server's cfg file and command line.

Every option here was checked against the CS2 build named in docs/CS2_SERVER.md. Passwords go into
the cfg file rather than the command line, because other programs can read command lines.
"""

from __future__ import annotations

import logging
import os
import re
from pathlib import Path

import psutil

from backend.models.cs2 import GameServerConfig

log = logging.getLogger(__name__)

#: Contains the process ID of the hub that owns it, so a second hub never deletes a file in use.
CFG_NAME = f"hearth_{os.getpid()}.cfg"
_CFG_PATTERN = re.compile(r"^hearth_(\d{1,9})\.cfg$")
_CFG_HEADER = "// Written by Hearth. Removed again when the server stops."


def render_cfg(config: GameServerConfig, rcon_password: str) -> str:
    # Bots are not set here: CS2 runs its game mode cfg later, which would overwrite the value.
    lines = [
        _CFG_HEADER,
        "sv_lan 1",
        f'hostname "{config.server_name}"',
        f'sv_password "{config.game_password or ""}"',
        f'rcon_password "{rcon_password}"',
        "sv_rcon_log 0",
    ]
    return "\n".join(lines) + "\n"


def write_cfg(cfg_dir: Path, config: GameServerConfig, rcon_password: str) -> Path:
    path = cfg_dir / CFG_NAME
    path.write_text(render_cfg(config, rcon_password), encoding="utf-8")
    return path


def remove_cfg(cfg_dir: Path) -> None:
    """Delete the cfg file of this hub."""
    _remove_if_ours(cfg_dir / CFG_NAME)


def remove_stale_cfgs(cfg_dir: Path) -> None:
    """Delete cfg files, with their passwords, left behind by hubs that crashed."""
    for path in cfg_dir.glob("hearth_*.cfg"):
        match = _CFG_PATTERN.match(path.name)
        if match and (int(match[1]) == os.getpid() or not psutil.pid_exists(int(match[1]))):
            _remove_if_ours(path)


def _remove_if_ours(path: Path) -> None:
    try:
        if path.is_file() and path.read_text(encoding="utf-8", errors="replace").startswith(_CFG_HEADER):
            path.unlink()
    except OSError as exc:
        log.warning("Could not remove %s: %s", path, exc)


def launch_arguments(config: GameServerConfig, ip: str, port: int) -> list[str]:
    return [
        "-dedicated",
        "-ip", ip,
        "-port", str(port),
        "-maxplayers", str(config.max_players),
        "+servercfgfile", CFG_NAME,
        "+exec", CFG_NAME,
        "+game_alias", config.mode.value,
        "+map", config.map,
    ]  # fmt: skip
