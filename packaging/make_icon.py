"""Draws packaging/icon.ico with the standard library, so building needs no image package."""

from __future__ import annotations

import math
import struct
import zlib
from pathlib import Path

SIZES = (16, 32, 48, 256)
SAMPLES = 4


def _in_flame(x: float, y: float, tip: float, centre: float, radius: float) -> bool:
    """A drop with its tip at the top and a round base."""
    if y >= centre:
        return math.hypot(x - 32, y - centre) <= radius
    return y >= tip and abs(x - 32) <= radius * ((y - tip) / (centre - tip)) ** 1.25


def _colour(x: float, y: float) -> tuple[int, int, int, int]:
    """Colour of a point in the 64x64 design space. Same shape as frontend/assets/icon.svg."""
    corner = math.hypot(max(15 - x, 0, x - 49), max(15 - y, 0, y - 49))
    if corner > 15:
        return 0, 0, 0, 0
    if _in_flame(x, y, 38, 47, 5):
        return 255, 255, 255, 255
    if _in_flame(x, y, 21, 43, 11):
        return 245, 167, 26, 255
    arch = abs(math.hypot((x - 32) / 20, (y - 30) / 18) - 1) * 19 if y < 30 else abs(abs(x - 32) - 20)
    if arch <= 3 and y <= 54:
        return 58, 95, 200, 255
    return 30, 31, 33, 255


def _png(size: int) -> bytes:
    rows = bytearray()
    scale = 64 / size
    for row in range(size):
        rows.append(0)
        for column in range(size):
            points = [
                _colour((column + (i + 0.5) / SAMPLES) * scale, (row + (j + 0.5) / SAMPLES) * scale)
                for i in range(SAMPLES)
                for j in range(SAMPLES)
            ]
            alpha = sum(point[3] for point in points)
            rows += bytes(sum(p[c] * p[3] for p in points) // alpha if alpha else 0 for c in range(3))
            rows.append(alpha // len(points))

    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))

    header = struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + chunk(b"IDAT", zlib.compress(bytes(rows), 9)) + chunk(b"IEND", b"")


def main() -> None:
    images = [_png(size) for size in SIZES]
    offset = 6 + 16 * len(images)
    directory = struct.pack("<HHH", 0, 1, len(images))
    for size, image in zip(SIZES, images, strict=True):
        directory += struct.pack("<BBBBHHII", size % 256, size % 256, 0, 0, 1, 32, len(image), offset)
        offset += len(image)
    Path(__file__).with_name("icon.ico").write_bytes(directory + b"".join(images))


if __name__ == "__main__":
    main()
