"""Read-only check for this application's Windows Firewall rules.

The hub never changes the firewall. ``scripts/setup_firewall.ps1`` does that when the user runs it.
"""

from __future__ import annotations

import subprocess
import sys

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
