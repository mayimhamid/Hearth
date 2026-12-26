"""Entry point: starts the hub in a background thread and shows the desktop window."""

from __future__ import annotations

import argparse
import asyncio
import ctypes
import ipaddress
import logging
import os
import sys
import threading
import webbrowser
from pathlib import Path

from backend import APP_NAME, __version__
from backend.app import create_app
from backend.config.settings import SettingsStore, default_data_dir
from backend.models.cs2 import ServerState
from backend.networking.interfaces import Interface, list_interfaces
from backend.runtime import HubRuntime
from backend.services.logs import LogTail, configure_logging

log = logging.getLogger(__name__)


def _handle_loop_error(loop: asyncio.AbstractEventLoop, context: dict) -> None:
    """Windows reports a client that vanished as an error in asyncio's own cleanup. That is normal."""
    if isinstance(context.get("exception"), ConnectionResetError):
        log.debug("A connection was reset: %s", context.get("message"))
        return
    loop.default_exception_handler(context)


class HubThread:
    """Runs the hub's event loop away from the main thread, which the window needs."""

    def __init__(self, data_dir: Path, store: SettingsStore, log_tail: LogTail, loopback: str | None = None) -> None:
        self._data_dir, self._store, self._log_tail = data_dir, store, log_tail
        self._loopback = loopback
        self._loop: asyncio.AbstractEventLoop | None = None
        self._stop: asyncio.Event | None = None
        self._started = threading.Event()
        self._thread = threading.Thread(target=self._run, name="hub", daemon=True)
        self.runtime: HubRuntime | None = None
        self.error: str = ""

    def start(self) -> None:
        self._thread.start()
        self._started.wait()
        if self.error:
            raise RuntimeError(self.error)

    def stop(self) -> None:
        if self._loop is not None and self._stop is not None and self._thread.is_alive():
            self._loop.call_soon_threadsafe(self._stop.set)
        self._thread.join(timeout=45)

    @property
    def alive(self) -> bool:
        return self._thread.is_alive()

    def _run(self) -> None:
        try:
            asyncio.run(self._main())
        except Exception as exc:
            log.exception("The hub stopped because of an error")
            self.error = str(exc)
        finally:
            self._started.set()

    async def _main(self) -> None:
        self._loop = asyncio.get_running_loop()
        self._loop.set_exception_handler(_handle_loop_error)
        self._stop = asyncio.Event()
        only = [Interface("Loopback (development)", self._loopback, 8)] if self._loopback else None
        runtime = HubRuntime(
            self._data_dir,
            store=self._store,
            interfaces=(lambda: only) if only else list_interfaces,
            log_tail=self._log_tail,
        )
        app = create_app(runtime)
        try:
            await runtime.start(app)
            self.runtime = runtime
            self._started.set()
            await self._stop.wait()
        finally:
            await runtime.stop()


class InstanceLock:
    """Prevents two hubs from using the same data folder."""

    def __init__(self, data_dir: Path) -> None:
        self._path = data_dir / "hub.lock"
        self._handle = None

    def acquire(self) -> bool:
        if sys.platform != "win32":
            return True
        import msvcrt

        self._handle = open(self._path, "a+b")
        try:
            self._handle.seek(0)
            msvcrt.locking(self._handle.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError:
            self._handle.close()
            self._handle = None
            return False
        return True

    def release(self) -> None:
        if self._handle is not None:
            self._handle.close()
            self._handle = None


def _message_box(text: str, flags: int = 0x40) -> int:
    """Show a native message. Returns the ID of the pressed button."""
    if sys.platform != "win32":
        print(text)
        return 0
    return ctypes.windll.user32.MessageBoxW(None, text, APP_NAME, flags | 0x10000)


def _report(text: str, windowed: bool) -> None:
    log.error("%s", text)
    if windowed:
        _message_box(text, 0x10)
    else:
        print(text, file=sys.stderr)


def _run_window(hub: HubThread, url: str) -> bool:
    """Show the dashboard in a desktop window. Returns False if no window can be created."""
    try:
        import webview
    except ImportError:
        log.warning("pywebview is not installed, the browser is used instead")
        return False

    webview.settings["ALLOW_DOWNLOADS"] = True
    webview.settings["OPEN_EXTERNAL_LINKS_IN_BROWSER"] = True
    window = webview.create_window(
        APP_NAME, url, width=1280, height=840, min_size=(760, 560), background_color="#151617", text_select=True
    )

    def confirm_close() -> bool:
        server = hub.runtime.game_server.status if hub.runtime else None
        if server is None or server.state not in (ServerState.STARTING, ServerState.READY):
            return True
        text = "The CS2 server is still running. Closing the app stops it and ends the match.\n\nClose anyway?"
        return _message_box(text, 0x4 | 0x30 | 0x100) == 6  # Yes/No, warning icon, No as default.

    window.events.closing += confirm_close
    try:
        webview.start(gui="edgechromium")
    except Exception:
        log.exception("The desktop window could not be opened")
        return False
    return True


def _wait_in_console(hub: HubThread) -> None:
    try:
        while hub.alive:
            threading.Event().wait(0.5)
    except KeyboardInterrupt:
        print("Stopping")


def _loopback_address(value: str) -> str:
    if not ipaddress.IPv4Address(value).is_loopback:
        raise argparse.ArgumentTypeError("must be an address such as 127.0.0.2")
    return value


def parse_arguments(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="hearth", description=f"{APP_NAME} {__version__}")
    parser.add_argument("--data-dir", type=Path, help="folder for settings and logs")
    parser.add_argument("--browser", action="store_true", help="use the default browser instead of a window")
    parser.add_argument("--headless", action="store_true", help="run without any window, stop with Ctrl+C")
    parser.add_argument("--verbose", action="store_true", help="write debug details to the log")
    parser.add_argument("--version", action="version", version=__version__)
    development = parser.add_argument_group("running a second copy on one PC (development only)")
    development.add_argument("--device-name", help="override the saved device name")
    development.add_argument("--http-port", type=int, help="override the saved app port")
    development.add_argument("--discovery-port", type=int, help="override the saved discovery port")
    development.add_argument("--shared-discovery-port", action="store_true", help="allow copies to share the UDP port")
    development.add_argument(
        "--loopback", metavar="127.0.0.N", type=_loopback_address, help="stay on this PC and never use the network"
    )
    return parser.parse_args(argv)


def _load_settings(data_dir: Path, arguments: argparse.Namespace) -> SettingsStore:
    store = SettingsStore(data_dir)
    if arguments.device_name:
        store.current.device.name = arguments.device_name
    if arguments.http_port:
        store.current.network.http_port = arguments.http_port
    if arguments.discovery_port:
        store.current.discovery.port = arguments.discovery_port
    if arguments.shared_discovery_port:
        store.current.discovery.shared_port = True
    return store


def main(argv: list[str] | None = None) -> int:
    arguments = parse_arguments(argv)
    windowed = not (arguments.browser or arguments.headless)
    data_dir = (arguments.data_dir or default_data_dir()).resolve()
    data_dir.mkdir(parents=True, exist_ok=True)
    lock = InstanceLock(data_dir)
    if not lock.acquire():
        _report(f"{APP_NAME} is already running on this PC.", windowed)
        return 1
    log_tail = configure_logging(data_dir / "logs", arguments.verbose)
    try:
        hub = HubThread(data_dir, _load_settings(data_dir, arguments), log_tail, arguments.loopback)
        try:
            hub.start()
        except RuntimeError as exc:
            _report(f"{APP_NAME} could not start.\n\n{exc}\n\nDetails: {data_dir / 'logs' / 'hub.log'}", windowed)
            return 1
        assert hub.runtime is not None
        url = f"http://127.0.0.1:{hub.runtime.http_port}/"
        try:
            if not windowed or not _run_window(hub, url):
                if not arguments.headless:
                    webbrowser.open(url)
                print(f"{APP_NAME} is running at {url}  Press Ctrl+C to stop.")
                _wait_in_console(hub)
        finally:
            hub.stop()
        return 0
    finally:
        lock.release()


if __name__ == "__main__":
    # A windowed executable has no streams, and some libraries write to them without checking.
    if sys.stdout is None:
        sys.stdout = open(os.devnull, "w", encoding="utf-8")
    if sys.stderr is None:
        sys.stderr = open(os.devnull, "w", encoding="utf-8")
    sys.exit(main())
