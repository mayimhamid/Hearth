"""Typed settings persisted as JSON in the per-user data directory.

No secrets are stored here: session, game and RCON passwords only ever live in memory
(the game password is also written to the server's own cfg file while it is running).
"""

from __future__ import annotations

import json
import logging
import os
import platform
import re
import threading
import uuid
from pathlib import Path
from typing import Annotated, Literal

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, ValidationError, model_validator

log = logging.getLogger(__name__)

Port = Annotated[int, Field(ge=1024, le=65535)]


def clean_display_name(value: str) -> str:
    """Collapse whitespace and drop control characters from a human-entered name."""
    text = " ".join("".join(ch if ch.isprintable() else " " for ch in value).split())
    if not text:
        raise ValueError("must contain visible characters")
    return text


DisplayName = Annotated[str, Field(min_length=1, max_length=40), AfterValidator(clean_display_name)]


def default_data_dir() -> Path:
    override = os.environ.get("LGH_DATA_DIR")
    if override:
        return Path(override)
    base = os.environ.get("LOCALAPPDATA")
    return Path(base) / "Hearth" if base else Path.home() / ".hearth"


def default_download_dir() -> str:
    return str(Path.home() / "Downloads" / "Hearth")


def default_device_name() -> str:
    try:
        return clean_display_name(platform.node())[:40]
    except ValueError:
        return "Windows PC"


class _Section(BaseModel):
    model_config = ConfigDict(extra="ignore", validate_assignment=True)


class DeviceSettings(_Section):
    id: str = Field(default_factory=lambda: uuid.uuid4().hex, pattern=r"^[0-9a-f]{32}$")
    name: DisplayName = Field(default_factory=default_device_name)


class NetworkSettings(_Section):
    http_port: Port = 8765
    #: How many consecutive ports to try when ``http_port`` is taken.
    http_port_attempts: int = Field(default=6, ge=1, le=20)
    #: ``auto`` uses every active private adapter that does not look virtual.
    interface_mode: Literal["auto", "selected"] = "auto"
    selected_interfaces: list[str] = Field(default_factory=list, max_length=32)


class DiscoverySettings(_Section):
    port: Port = 8766
    interval_seconds: float = Field(default=3.0, ge=0.2, le=60)
    timeout_seconds: float = Field(default=12.0, ge=0.5, le=600)
    #: Addresses contacted directly when broadcasts are blocked. Discovery never needs these.
    static_peers: list[str] = Field(default_factory=list, max_length=32)
    #: Lets several hubs on one PC share the UDP port. Development and testing only.
    shared_port: bool = False

    @model_validator(mode="after")
    def _timeout_exceeds_interval(self) -> DiscoverySettings:
        if self.timeout_seconds <= self.interval_seconds:
            raise ValueError("timeout_seconds must be greater than interval_seconds")
        return self


class FileSettings(_Section):
    download_dir: str = Field(default_factory=default_download_dir, min_length=1, max_length=240)
    max_transfer_gb: float = Field(default=200.0, gt=0, le=10_000)
    approval_timeout_seconds: int = Field(default=180, ge=10, le=3600)
    #: How long an interrupted incoming transfer waits for the sender to resume.
    resume_window_seconds: int = Field(default=120, ge=5, le=3600)


class CS2Settings(_Section):
    #: Folder containing ``game/bin/win64/cs2.exe``. Empty means detect automatically.
    server_dir: str = Field(default="", max_length=240)
    #: Full path to ``steamcmd.exe``. Empty means detect automatically.
    steamcmd_path: str = Field(default="", max_length=240)
    port: Port = 27015
    port_range_end: Port = 27030
    ready_timeout_seconds: int = Field(default=180, ge=5, le=1800)
    launch_client_on_join: bool = True

    @model_validator(mode="after")
    def _range_is_ordered(self) -> CS2Settings:
        if self.port_range_end < self.port:
            raise ValueError("port_range_end must not be lower than port")
        return self


class AppSettings(_Section):
    first_run_completed: bool = False
    device: DeviceSettings = Field(default_factory=DeviceSettings)
    network: NetworkSettings = Field(default_factory=NetworkSettings)
    discovery: DiscoverySettings = Field(default_factory=DiscoverySettings)
    files: FileSettings = Field(default_factory=FileSettings)
    cs2: CS2Settings = Field(default_factory=CS2Settings)


class SettingsUpdate(BaseModel):
    """A partial update from the local UI. Omitted fields keep their current value."""

    model_config = ConfigDict(extra="forbid")

    first_run_completed: bool | None = None
    device_name: DisplayName | None = None
    http_port: Port | None = None
    interface_mode: Literal["auto", "selected"] | None = None
    selected_interfaces: list[str] | None = Field(default=None, max_length=32)
    discovery_port: Port | None = None
    discovery_interval_seconds: float | None = Field(default=None, ge=1, le=60)
    discovery_timeout_seconds: float | None = Field(default=None, ge=3, le=600)
    download_dir: str | None = Field(default=None, min_length=1, max_length=240)
    max_transfer_gb: float | None = Field(default=None, gt=0, le=10_000)
    cs2_server_dir: str | None = Field(default=None, max_length=240)
    steamcmd_path: str | None = Field(default=None, max_length=240)
    cs2_port: Port | None = None
    cs2_ready_timeout_seconds: int | None = Field(default=None, ge=30, le=1800)
    launch_client_on_join: bool | None = None


#: Update field -> (section, field) in :class:`AppSettings`.
_FIELD_MAP: dict[str, tuple[str, str]] = {
    "device_name": ("device", "name"),
    "http_port": ("network", "http_port"),
    "interface_mode": ("network", "interface_mode"),
    "selected_interfaces": ("network", "selected_interfaces"),
    "discovery_port": ("discovery", "port"),
    "discovery_interval_seconds": ("discovery", "interval_seconds"),
    "discovery_timeout_seconds": ("discovery", "timeout_seconds"),
    "download_dir": ("files", "download_dir"),
    "max_transfer_gb": ("files", "max_transfer_gb"),
    "cs2_server_dir": ("cs2", "server_dir"),
    "steamcmd_path": ("cs2", "steamcmd_path"),
    "cs2_port": ("cs2", "port"),
    "cs2_ready_timeout_seconds": ("cs2", "ready_timeout_seconds"),
    "launch_client_on_join": ("cs2", "launch_client_on_join"),
}

#: Settings that only take effect after the application restarts.
RESTART_FIELDS = frozenset({"http_port", "discovery_port"})


class SettingsStore:
    """Loads, validates and atomically saves :class:`AppSettings`."""

    def __init__(self, data_dir: Path, settings: AppSettings | None = None) -> None:
        self.data_dir = data_dir
        self.path = data_dir / "config.json"
        self._lock = threading.Lock()
        data_dir.mkdir(parents=True, exist_ok=True)
        self.current = settings or self._load()
        self.save()

    def _load(self) -> AppSettings:
        if not self.path.exists():
            return AppSettings()
        try:
            return AppSettings.model_validate_json(self.path.read_text(encoding="utf-8-sig"))
        except (OSError, ValidationError, ValueError) as exc:
            backup = self.path.with_suffix(".invalid.json")
            log.error("Settings file is invalid, starting with defaults. Old file kept as %s: %s", backup.name, exc)
            try:
                os.replace(self.path, backup)
            except OSError:
                log.exception("Could not keep a copy of the invalid settings file")
            return AppSettings()

    def save(self) -> None:
        with self._lock:
            temp = self.path.with_suffix(".tmp")
            temp.write_text(json.dumps(self.current.model_dump(), indent=2), encoding="utf-8")
            os.replace(temp, self.path)

    def apply(self, update: SettingsUpdate) -> set[str]:
        """Apply an update and return the names of the fields that changed."""
        changes = update.model_dump(exclude_none=True)
        data = self.current.model_dump()
        changed: set[str] = set()
        for name, value in changes.items():
            section, field = _FIELD_MAP.get(name, ("", name))
            target = data[section] if section else data
            if target[field] != value:
                target[field] = value
                changed.add(name)
        if "cs2_port" in changed:
            data["cs2"]["port_range_end"] = min(65535, data["cs2"]["port"] + 15)
        if changed:
            self.current = AppSettings.model_validate(data)
            self.save()
        return changed


_DRIVE_ABSOLUTE = re.compile(r"^[A-Za-z]:[\\/]")


def validate_directory_setting(raw: str) -> Path:
    """Validate a user-chosen local directory. Network shares and relative paths are refused."""
    text = raw.strip()
    if os.name == "nt" and not _DRIVE_ABSOLUTE.match(text):
        raise ValueError("Choose a full path on a local drive, for example D:\\Downloads")
    path = Path(text)
    if not path.is_absolute():
        raise ValueError("Choose a full path")
    if path == Path(path.anchor):
        raise ValueError("Choose a folder, not the root of a drive")
    return path
