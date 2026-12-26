"""This application's Windows Firewall rules: a read-only check, and the start of the setup script.

The hub never changes the firewall by itself. ``scripts/setup_firewall.ps1`` does, when the user presses the
button and confirms the Windows administrator prompt.
"""

from __future__ import annotations

import ctypes
import subprocess
import sys
from pathlib import Path

from backend.errors import HubError

RULE_NAMES = ("Hearth (TCP)", "Hearth (Discovery)", "Hearth (CS2)")


def rules_present() -> bool | None:
    """True if every rule exists, False if one is missing, None if this cannot be determined."""
    if sys.platform != "win32":
        return None
    for name in RULE_NAMES:
        try:
            # The output is localised, so only the exit code is used.
            result = subprocess.run(
                ["netsh", "advfirewall", "firewall", "show", "rule", f"name={name}"],
                capture_output=True,
                timeout=10,
                creationflags=subprocess.CREATE_NO_WINDOW,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired):
            return None
        if result.returncode != 0:
            return False
    return True


def setup_script() -> Path:
    """The script next to the executable, or in the source folder."""
    frozen = getattr(sys, "frozen", False)
    root = Path(sys.executable).parent if frozen else Path(__file__).resolve().parents[2]
    return root / "scripts" / "setup_firewall.ps1"


def start_setup() -> None:
    """Blocking until the administrator prompt is answered. Windows asks, the hub cannot skip it."""
    script = setup_script()
    if sys.platform != "win32" or not script.is_file():
        raise HubError("setup_firewall.ps1 is missing from the app folder.", code="script_missing", status_code=404)
    arguments = f'-NoProfile -ExecutionPolicy Bypass -File "{script}"'
    result = ctypes.windll.shell32.ShellExecuteW(None, "runas", "powershell.exe", arguments, None, 1)
    if result <= 32:
        raise HubError("Windows did not get permission, so nothing was changed.", code="firewall_refused", status_code=409)
