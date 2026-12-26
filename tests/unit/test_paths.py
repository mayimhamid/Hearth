"""File name sanitising and path traversal protection."""

from pathlib import Path

import pytest

from backend.security.paths import (
    MAX_COMPONENT,
    UnsafePathError,
    resolve_inside,
    sanitize_component,
    sanitize_relative_path,
    unique_path,
)


@pytest.mark.parametrize(
    "raw",
    [
        "../evil.exe",
        "..\\evil.exe",
        "a/../../evil.exe",
        "a/./b",
        "/etc/passwd",
        "\\Windows\\x",
        "\\\\server\\share\\x",
        "C:\\Windows\\x",
        "C:x",
        "a//b",
        "",
        ".. /x",
        "/".join(["d"] * 30),
    ],
)
def test_traversal_and_absolute_paths_are_refused(raw):
    with pytest.raises(UnsafePathError):
        sanitize_relative_path(raw)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("report.pdf", "report.pdf"),
        ("CON", "_CON"),
        ("nul.txt", "_nul.txt"),
        ("COM1.tar.gz", "_COM1.tar.gz"),
        ("file.txt:hidden", "file.txt_hidden"),
        ("trailing. . ", "trailing"),
        ('a<b>c|d?e*f"g', "a_b_c_d_e_f_g"),
        ("line\nbreak\x00.txt", "linebreak.txt"),
        ("photo\u202egpj.exe", "photogpj.exe"),
        ("...", "unnamed"),
        ("سلام دنیا.txt", "سلام دنیا.txt"),
    ],
)
def test_names_are_made_safe_for_windows(raw, expected):
    assert sanitize_component(raw) == expected


def test_long_names_keep_their_extension():
    name = sanitize_component("x" * 400 + ".mp4")
    assert len(name) <= MAX_COMPONENT and name.endswith(".mp4")


def test_folders_are_preserved():
    assert sanitize_relative_path("maps\\custom/a.vpk") == Path("maps", "custom", "a.vpk")


def test_containment_check(tmp_path):
    assert resolve_inside(tmp_path, Path("a/b.txt")).is_relative_to(tmp_path.resolve())
    for escape in (Path(".."), Path("a/../../b"), Path(".")):
        with pytest.raises(UnsafePathError):
            resolve_inside(tmp_path, escape)


def test_links_out_of_the_folder_are_refused(tmp_path):
    import _winapi

    inside, outside = tmp_path / "in", tmp_path / "out"
    inside.mkdir()
    outside.mkdir()
    _winapi.CreateJunction(str(outside), str(inside / "link"))
    with pytest.raises(UnsafePathError):
        resolve_inside(inside, Path("link/file.txt"))


def test_existing_files_are_never_overwritten(tmp_path):
    (tmp_path / "a.txt").write_text("1")
    (tmp_path / "a (2).txt").write_text("2")
    assert unique_path(tmp_path / "a.txt").name == "a (3).txt"
