"""A2S, RCON output, KeyValues parsing, configuration and command building. No game needed."""

from __future__ import annotations

import os
import struct
from pathlib import Path

import pytest
from pydantic import ValidationError

from backend.config.settings import CS2Settings
from backend.cs2 import config, detect, launcher
from backend.cs2.a2s import QueryError, parse_info
from backend.cs2.rcon import parse_players
from backend.cs2.vdf import parse_vdf
from backend.models.cs2 import ConnectionInfo, GameMode, GameServerConfig

#: Captured from the genuine CS2 1.42.0.2 dedicated server on 2026-12-26.
REAL_REPLY = (
    b"\xff\xff\xff\xffI\x11LGH probe\x00de_dust2\x00csgo\x00Counter-Strike 2\x00\xda\x02\x00\x06\x00dw\x00\x00"
    b"1.42.0.2\x00\xb1\xebi\x00\x00\x00\x00\x00\x00@\x01empty,insecure\x00\xda\x02\x00\x00\x00\x00\x00\x00"
)
REAL_STATUS_TABLE = """players  : 0 humans, 2 bots (0 max) (hibernating) (unreserved)
---------players--------
  id     time ping loss      state   rate adr name
   0      BOT    0    0     active      0 'Squad'
   1      BOT    0    0     active      0 'Sox'
#end
"""


def test_parses_a_reply_captured_from_the_real_server():
    info = parse_info(REAL_REPLY)
    assert (info.name, info.map, info.app_id) == ("LGH probe", "de_dust2", 730)
    assert (info.players, info.max_players, info.bots) == (0, 6, 0)
    assert (info.version, info.port) == ("1.42.0.2", 27115)


@pytest.mark.parametrize("cut", [0, 4, 5, 10, 25, 50, 58])
def test_truncated_replies_are_rejected(cut):
    with pytest.raises(QueryError):
        parse_info(REAL_REPLY[:cut])


def test_wrong_reply_type_is_rejected():
    with pytest.raises(QueryError):
        parse_info(b"\xff\xff\xff\xffA" + struct.pack("<i", 5) + b"\x00" * 20)


def test_bots_from_the_real_server_are_not_counted_as_players():
    assert parse_players(REAL_STATUS_TABLE) == ([], 2)


def test_human_players_are_read_with_their_address():
    # Written to match the layout above; not captured from a live match with a human player.
    table = """---------players--------
  id     time ping loss      state   rate adr name
65535 [NoChan]    0    0 challenging      0unknown ''
    2    04:05   23    0     active 786432 192.168.1.20:50412 'It's 'me''
    3    00:09    5    0     active 786432 loopback 'Host'
#end"""
    humans, bots = parse_players(table)
    assert bots == 0
    assert [(p.name, p.address, p.ping_ms) for p in humans] == [("It's 'me'", "192.168.1.20", 23), ("Host", None, 5)]


def test_vdf_parsing():
    text = '"libraryfolders"\n{\n "0" { "path" "C:\\\\Program Files (x86)\\\\Steam" // note\n "apps" { "730" "1" } }\n}'
    assert parse_vdf(text) == {"libraryfolders": {"0": {"path": "C:\\Program Files (x86)\\Steam", "apps": {"730": "1"}}}}


@pytest.mark.parametrize("bad", ['"a" {', "}", "{", '"a" { "b" }'])
def test_broken_vdf_is_rejected(bad):
    with pytest.raises(ValueError):
        parse_vdf(bad)


@pytest.mark.parametrize(
    "field",
    [
        {"server_name": 'x"; quit; "'},
        {"server_name": "a\nrcon_password hacked"},
        {"server_name": "back\\slash"},
        {"server_name": "   "},
        {"map": "de_dust2; quit"},
        {"map": "../../secret"},
        {"mode": "competitive +exec evil"},
        {"game_password": 'a"b'},
        {"game_password": "has space"},
        {"game_password": ""},
        {"max_players": 1},
        {"max_players": 65},
        {"rcon_password": "x"},
    ],
)
def test_unsafe_server_configuration_is_rejected(field):
    with pytest.raises(ValidationError):
        GameServerConfig(**field)


def test_passwords_are_in_the_cfg_file_and_not_on_the_command_line():
    settings = GameServerConfig(server_name="Friday LAN", game_password="s3cret", mode=GameMode.WINGMAN, max_players=4)
    arguments = config.launch_arguments(settings, "192.168.1.5", 27016)
    text = config.render_cfg(settings, "rcon-secret")
    assert "s3cret" not in " ".join(arguments) and "rcon-secret" not in " ".join(arguments)
    assert 'sv_password "s3cret"' in text and 'rcon_password "rcon-secret"' in text and "sv_lan 1" in text
    assert arguments[:7] == ["-dedicated", "-ip", "192.168.1.5", "-port", "27016", "-maxplayers", "4"]
    assert arguments[-4:] == ["+game_alias", "wingman", "+map", "de_dust2"]


def test_only_our_own_cfg_file_is_removed(tmp_path):
    path = tmp_path / config.CFG_NAME
    path.write_text("hostname mine", encoding="utf-8")
    config.remove_cfg(tmp_path)
    assert path.exists(), "a file written by the user must survive"
    config.write_cfg(tmp_path, GameServerConfig(), "x")
    config.remove_cfg(tmp_path)
    assert not path.exists()


def test_stale_cfg_cleanup_spares_other_running_hubs(tmp_path):
    header = config._CFG_HEADER
    running = tmp_path / f"hearth_{os.getppid()}.cfg"
    crashed = tmp_path / "hearth_999999998.cfg"
    foreign = tmp_path / "hearth_notes.cfg"
    for path in (running, crashed, foreign):
        path.write_text(header, encoding="utf-8")
    config.remove_stale_cfgs(tmp_path)
    assert running.exists() and foreign.exists() and not crashed.exists()


def test_connection_commands():
    plain = ConnectionInfo(ip="192.168.1.105", port=27015)
    locked = ConnectionInfo(ip="192.168.1.105", port=27015, game_password="abc")
    assert launcher.console_command(plain) == "connect 192.168.1.105:27015"
    assert launcher.console_command(locked) == "password abc; connect 192.168.1.105:27015"
    assert launcher.steam_url(plain) == "steam://connect/192.168.1.105:27015"
    steam = detect.SteamInstallation(Path("C:/Steam"), None, None)
    assert launcher.launch_command(steam, plain)[1:] == ["-applaunch", "730", "+connect", "192.168.1.105:27015"]


def test_command_builders_refuse_anything_but_an_ip_address():
    with pytest.raises(ValueError):
        launcher.console_command(ConnectionInfo(ip="evil.example; quit", port=27015))


def _steam_library(root: Path) -> Path:
    game = root / "steamapps" / "common" / detect.INSTALL_DIR_NAME
    (game / detect.EXECUTABLE).parent.mkdir(parents=True)
    (game / detect.EXECUTABLE).write_bytes(b"")
    manifest = f'"AppState" {{ "appid" "730" "buildid" "42" "installdir" "{detect.INSTALL_DIR_NAME}" }}'
    (root / "steamapps" / "appmanifest_730.acf").write_text(manifest, encoding="utf-8")
    return game


def test_finds_the_game_in_a_second_steam_library(tmp_path, monkeypatch):
    steam, library = tmp_path / "Steam", tmp_path / "Games"
    (steam / "steamapps").mkdir(parents=True)
    game = _steam_library(library)
    escaped = str(library).replace("\\", "\\\\")
    (steam / "steamapps" / "libraryfolders.vdf").write_text(
        f'"libraryfolders" {{ "0" {{ "path" "{escaped}" }} }}', encoding="utf-8"
    )
    monkeypatch.setattr(detect, "_steam_root", lambda: steam)
    monkeypatch.setattr(detect, "find_steamcmd", lambda settings: None)
    monkeypatch.setenv("SystemDrive", str(tmp_path / "none"))
    found = detect.find_server(CS2Settings())
    assert (found.root, found.source, found.build_id) == (game, "Steam library", "42")


def test_missing_installation_is_explained(monkeypatch, tmp_path):
    monkeypatch.setattr(detect, "_steam_root", lambda: None)
    monkeypatch.setattr(detect, "find_steamcmd", lambda settings: None)
    monkeypatch.setenv("SystemDrive", str(tmp_path / "none"))
    status = detect.inspect_installation(CS2Settings())
    assert not status.server_found and not status.steam_found and not status.client_installed
    assert len(status.problems) == 2


def test_configured_folder_accepts_the_executable_path(tmp_path, monkeypatch):
    monkeypatch.setattr(detect, "find_steam", lambda: None)
    game = _steam_library(tmp_path)
    settings = CS2Settings(server_dir=str(game / detect.EXECUTABLE))
    assert detect.find_server(settings).root == game
