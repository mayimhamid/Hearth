"""Command line, single-instance lock and hub thread."""

from __future__ import annotations

import httpx
import pytest

from backend.config.settings import SettingsStore
from backend.main import HubThread, InstanceLock, _load_settings, parse_arguments
from backend.services.logs import LogTail
from tests.support.helpers import free_port


def test_only_one_copy_per_data_folder(tmp_path):
    first, second = InstanceLock(tmp_path), InstanceLock(tmp_path)
    assert first.acquire() and not second.acquire()
    first.release()
    assert second.acquire()
    second.release()


@pytest.mark.parametrize("bad", ["192.168.1.5", "8.8.8.8", "nonsense"])
def test_loopback_option_only_accepts_loopback(bad):
    with pytest.raises(SystemExit):
        parse_arguments(["--loopback", bad])


def test_command_line_overrides_are_not_saved(tmp_path):
    store = _load_settings(tmp_path, parse_arguments(["--device-name", "Temp", "--http-port", "9001"]))
    assert (store.current.device.name, store.current.network.http_port) == ("Temp", 9001)
    assert SettingsStore(tmp_path).current.device.name != "Temp"


def test_hub_starts_serves_and_stops(tmp_path):
    store = SettingsStore(tmp_path)
    store.current.network.http_port, store.current.discovery.port = free_port(), free_port()
    hub = HubThread(tmp_path, store, LogTail(), loopback="127.0.0.2")
    hub.start()
    try:
        page = httpx.get(f"http://127.0.0.1:{hub.runtime.http_port}/", trust_env=False)
        assert page.status_code == 200 and "Hearth" in page.text
        assert "script-src 'self'" in page.headers["content-security-policy"]
    finally:
        hub.stop()
    assert not hub.alive


def test_occupied_ports_give_a_clear_error(tmp_path):
    import socket

    with socket.socket() as blocker:
        blocker.bind(("127.0.0.1", 0))
        blocker.listen()
        store = SettingsStore(tmp_path)
        store.current.network.http_port = blocker.getsockname()[1]
        store.current.network.http_port_attempts = 1
        with pytest.raises(RuntimeError, match="in use"):
            HubThread(tmp_path, store, LogTail(), loopback="127.0.0.2").start()
