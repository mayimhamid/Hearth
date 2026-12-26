"""Parsing of the native dialog result."""

from pathlib import Path

from backend.services.native_dialog import parse_multi_select


def test_multi_select_results():
    assert parse_multi_select("C:\\a\\one.txt\0\0junk") == [Path("C:/a/one.txt")]
    assert parse_multi_select("C:\\a\0one.txt\0two.txt\0\0") == [Path("C:/a/one.txt"), Path("C:/a/two.txt")]
    assert parse_multi_select("\0\0") == []
