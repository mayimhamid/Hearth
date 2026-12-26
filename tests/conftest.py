"""Fixtures shared by all tests. Everything runs on loopback addresses only."""

from __future__ import annotations

import pytest


def pytest_addoption(parser):
    parser.addoption("--real-cs2", action="store_true", help="also start the real CS2 dedicated server on this PC")


def pytest_collection_modifyitems(config, items):
    if config.getoption("--real-cs2"):
        return
    skip = pytest.mark.skip(reason="needs --real-cs2 and an installed copy of CS2")
    for item in items:
        if "real_cs2" in item.keywords:
            item.add_marker(skip)


@pytest.fixture(autouse=True)
def isolated_environment(tmp_path, monkeypatch):
    """Keep tests away from the user's settings, downloads and installed games."""
    monkeypatch.setenv("LGH_DATA_DIR", str(tmp_path / "default-data"))
