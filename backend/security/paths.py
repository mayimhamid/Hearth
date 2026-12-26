"""Filename sanitising and containment checks for received files."""

from __future__ import annotations

import re
import unicodedata
from pathlib import Path

MAX_COMPONENT = 150
MAX_DEPTH = 16
_RESERVED = re.compile(r"^(?:con|prn|aux|nul|conin\$|conout\$|com[0-9¹²³]|lpt[0-9¹²³])$", re.IGNORECASE)
_ILLEGAL = re.compile(r'[<>:"/\\|?*]')


class UnsafePathError(ValueError):
    """The path could not be placed safely inside the destination folder."""


def sanitize_component(name: str) -> str:
    """Turn one untrusted name into a file name that is valid and harmless on Windows."""
    text = unicodedata.normalize("NFC", name)
    # Drop control and formatting characters, including the ones that reverse how a name is displayed.
    text = "".join(ch for ch in text if unicodedata.category(ch)[0] != "C")
    text = _ILLEGAL.sub("_", text).strip().rstrip(". ")
    if not text or not text.strip("._ "):
        return "unnamed"
    stem, dot, suffix = text.rpartition(".")
    if _RESERVED.match(text.split(".")[0].rstrip()):
        return f"_{text}"[:MAX_COMPONENT]
    if len(text) > MAX_COMPONENT:
        if dot and len(suffix) <= 16:
            return stem[: MAX_COMPONENT - len(suffix) - 1].rstrip(". ") + "." + suffix
        return text[:MAX_COMPONENT].rstrip(". ")
    return text


def sanitize_relative_path(raw: str) -> Path:
    """Sanitise a relative path sent by a peer. Absolute and parent references are refused."""
    parts = re.split(r"[\\/]", raw)
    if not raw or len(parts) > MAX_DEPTH:
        raise UnsafePathError("The file path is empty or too deep")
    if raw[0] in "\\/" or re.match(r"^[A-Za-z]:", raw):
        raise UnsafePathError("Absolute paths are not accepted")
    if any(part.strip() in ("", ".", "..") for part in parts):
        raise UnsafePathError("The file path contains a reserved segment")
    return Path(*(sanitize_component(part) for part in parts))


def resolve_inside(root: Path, relative: Path) -> Path:
    """Resolve ``relative`` under ``root``, following links, and refuse anything that escapes."""
    base = root.resolve()
    target = (base / relative).resolve()
    if target == base or not target.is_relative_to(base):
        raise UnsafePathError("The file path leaves the destination folder")
    return target


def unique_path(path: Path) -> Path:
    """Return ``path``, or ``name (2).ext`` and so on if it already exists."""
    if not path.exists():
        return path
    for number in range(2, 10_000):
        candidate = path.with_name(f"{path.stem} ({number}){path.suffix}")
        if not candidate.exists():
            return candidate
    raise UnsafePathError("Too many files with the same name")
