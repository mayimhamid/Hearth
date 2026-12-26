"""Minimal reader for Valve's text KeyValues files (libraryfolders.vdf, appmanifest_*.acf)."""

from __future__ import annotations

import re
from typing import Any

_TOKEN = re.compile(r'"((?:[^"\\]|\\.)*)"|([{}])|//[^\n]*')


def parse_vdf(text: str) -> dict[str, Any]:
    root: dict[str, Any] = {}
    stack = [root]
    key: str | None = None
    for match in _TOKEN.finditer(text):
        string, brace = match.groups()
        if string is not None:
            value = re.sub(r"\\(.)", r"\1", string)
            if key is None:
                key = value
            else:
                stack[-1][key] = value
                key = None
        elif brace == "{":
            if key is None:
                raise ValueError("Unexpected '{' in KeyValues data")
            child: dict[str, Any] = {}
            stack[-1][key] = child
            stack.append(child)
            key = None
        elif brace == "}":
            if len(stack) == 1 or key is not None:
                raise ValueError("Unexpected '}' in KeyValues data")
            stack.pop()
    if len(stack) != 1:
        raise ValueError("KeyValues data ends inside a block")
    return root
