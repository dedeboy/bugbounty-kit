#!/usr/bin/env python3
"""Generate the bbkit app icon (pure stdlib PNG writer)."""
import struct
import sys
import zlib
from pathlib import Path


def png(width: int, height: int, pixel_fn) -> bytes:
    raw = bytearray()
    for y in range(height):
        raw.append(0)
        for x in range(width):
            raw.extend(pixel_fn(x, y, width, height))

    def chunk(tag: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", zlib.compress(bytes(raw), 9)) + chunk(b"IEND", b"")


def icon_pixel(x, y, w, h):
    # dark background, rounded teal terminal window, ">_" prompt bars
    cx, cy = x - w / 2, y - h / 2
    if abs(cx) > w * 0.38 or abs(cy) > h * 0.30:
        return (11, 15, 20)
    # terminal window body
    if abs(cx) > w * 0.35 or abs(cy) > h * 0.27:
        return (30, 138, 130)
    # prompt chevron ">" in the left half
    bar = h * 0.035
    if x < w * 0.47:
        # two diagonal strokes forming '>'
        for sign in (-1, 1):
            line = (y - h * 0.50) - sign * (x - w * 0.36)
            if abs(line) < bar and w * 0.28 < x < w * 0.42:
                return (199, 255, 248)
    # underscore "_" bottom-right
    if w * 0.47 < x < w * 0.66 and abs(y - h * 0.62) < bar:
        return (199, 255, 248)
    return (12, 26, 32)


def main():
    out = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).resolve().parents[1] / "android" / "data" / "icon.png"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(png(432, 432, icon_pixel))
    print(f"wrote {out}")


if __name__ == "__main__":
    main()
