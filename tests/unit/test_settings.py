"""Settings persistence and validation."""

import json

import pytest
from pydantic import ValidationError

from backend.config.settings import AppSettings, SettingsStore, SettingsUpdate, validate_directory_setting


def test_identity_is_stable_across_restarts(tmp_path):
    first = SettingsStore(tmp_path).current.device.id
    assert SettingsStore(tmp_path).current.device.id == first


def test_invalid_file_is_kept_and_defaults_are_used(tmp_path):
    (tmp_path / "config.json").write_text('{"network": {"http_port": 99999}}', encoding="utf-8")
    store = SettingsStore(tmp_path)
    assert store.current.network.http_port == 8765
    assert "99999" in (tmp_path / "config.invalid.json").read_text(encoding="utf-8")


def test_partial_update_reports_what_changed(tmp_path):
    store = SettingsStore(tmp_path)
    changed = store.apply(SettingsUpdate(device_name="  Living   room ", http_port=store.current.network.http_port))
    assert changed == {"device_name"}
    assert json.loads(store.path.read_text(encoding="utf-8"))["device"]["name"] == "Living room"


def test_port_range_follows_the_cs2_port(tmp_path):
    store = SettingsStore(tmp_path)
    store.apply(SettingsUpdate(cs2_port=28000))
    assert store.current.cs2.port_range_end == 28015


@pytest.mark.parametrize("bad", [{"http_port": 80}, {"unknown": 1}, {"device_name": "\n\t"}, {"download_dir": ""}])
def test_bad_updates_are_rejected(bad):
    with pytest.raises(ValidationError):
        SettingsUpdate(**bad)


def test_timeout_must_exceed_interval():
    with pytest.raises(ValidationError):
        AppSettings(discovery={"interval_seconds": 10, "timeout_seconds": 5})


@pytest.mark.parametrize("bad", ["relative\\dir", "\\\\server\\share", "C:\\", "C:", ""])
def test_unsafe_directories_are_rejected(bad):
    with pytest.raises(ValueError):
        validate_directory_setting(bad)
