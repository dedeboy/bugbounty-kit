#!/usr/bin/env python3
"""Generate the bbkit app icon (pure stdlib PNG writer).

Graphical shield + radar sweep icon on a deep-navy gradient tile.
"""
import math
import struct
import sys
import zlib
from pathlib import Path

OUT = 432
SS = 2  # supersampling for anti-aliased edges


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


def mix(a, b, t):
    t = max(0.0, min(1.0, t))
    return (a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t, a[2] + (b[2] - a[2]) * t)


def smoothstep(e0, e1, x):
    if e0 == e1:
        return 1.0 if x >= e1 else 0.0
    t = max(0.0, min(1.0, (x - e0) / (e1 - e0)))
    return t * t * (3 - 2 * t)


BG_TOP = (0.043, 0.071, 0.125)
BG_BOT = (0.027, 0.043, 0.063)
TEAL = (0.176, 0.831, 0.749)
TEAL_HI = (0.40, 0.95, 0.88)
TEAL_DK = (0.047, 0.34, 0.32)
ORANGE = (0.98, 0.57, 0.24)
WHITE = (0.92, 1.0, 0.98)


def sample(u, v):
    """Return RGB for a normalized coordinate in [-1, 1]."""
    # outer rounded-square tile
    r_tile = 0.42
    qx = abs(u) - (1.0 - r_tile)
    qy = abs(v) - (1.0 - r_tile)
    d_tile = math.hypot(max(qx, 0.0), max(qy, 0.0)) + min(max(qx, qy), 0.0) - r_tile
    if d_tile > 0.02:
        return BG_BOT

    # background gradient + teal glow behind shield
    col = mix(BG_TOP, BG_BOT, smoothstep(-1.0, 1.0, v))
    glow = max(0.0, 1.0 - math.hypot(u, v + 0.02) / 0.85)
    col = mix(col, (0.05, 0.24, 0.24), glow * 0.55)

    # shield silhouette: rounded top, tapered point at bottom
    su = abs(u)
    sv = v
    top = -0.62
    shoulder = -0.10
    bottom = 0.66
    if sv < top or sv > bottom:
        return col
    # rounded top corners
    if sv < top + 0.16:
        cx = 0.44 - 0.16
        cy = top + 0.16
        dx = max(su - cx, 0.0)
        dy = max(cy - sv, 0.0)
        edge = cx + 0.16 - math.hypot(dx, dy) if dx > 0 or dy > 0 else 0.60
        half = min(0.60, 0.44 + (0.16 - math.hypot(max(su - 0.44, 0.0), max(cy - sv, 0.0))))
        half = 0.44 if sv >= top + 0.16 else max(0.0, 0.44 - (math.hypot(max(su - 0.44, 0.0), max(cy - sv, 0.0)) - 0.0))
        # simpler: rounded rect top with half width 0.44, corner radius 0.16
        if su > 0.44:
            # inside corner circle?
            d = math.hypot(su - 0.44 + 0.16, sv - (top + 0.16)) if sv < top + 0.16 else 99
            inside = su <= 0.44 + 0.16 and sv >= top and d <= 0.16
            if not inside:
                return col
    else:
        t = (sv - shoulder) / (bottom - shoulder)
        if t > 0:
            half = 0.44 * (1.0 - t ** 1.7)
        else:
            half = 0.44
        if su > half:
            return col

    # shield fill gradient (vertical) with border
    shield_t = (sv - top) / (bottom - top)
    fill = mix(TEAL, TEAL_DK, 0.25 + shield_t * 0.7)
    rim = 0.028
    # border detection near silhouette edge
    if sv >= shoulder:
        t2 = (sv - shoulder) / (bottom - shoulder)
        half2 = 0.44 * (1.0 - t2 ** 1.7) if t2 > 0 else 0.44
        edge_dist = half2 - su
    else:
        edge_dist = 0.44 - su
    if edge_dist < rim:
        fill = mix(TEAL_HI, fill, edge_dist / rim)
    col = mix(col, fill, 0.97)

    # shield inner dark disc for radar
    rcx, rcy = 0.0, -0.06
    du, dv = u - rcx, v - rcy
    dist = math.hypot(du, dv)
    if dist < 0.34:
        col = mix(col, (0.03, 0.09, 0.11), 0.86)
        # radar range rings
        for ring_r in (0.30, 0.20, 0.10):
            if abs(dist - ring_r) < 0.016:
                col = mix(col, TEAL_HI, 0.55 if ring_r > 0.12 else 0.35)
        # sweep wedge
        ang = math.atan2(dv, du)
        a0 = math.radians(-150)
        sweep = (ang - a0) % (2 * math.pi)
        if sweep < math.radians(62):
            strength = (1.0 - sweep / math.radians(62)) * 0.55
            col = mix(col, TEAL_HI, strength * (0.35 + 0.65 * (1 - dist / 0.34)))
        # crosshair
        if abs(du) < 0.008 or abs(dv) < 0.008:
            col = mix(col, TEAL, 0.28)
        # target blip
        blip = 0.075
        if math.hypot(du - 0.12, dv + 0.09) < blip:
            col = mix(col, ORANGE, 0.98)
        elif math.hypot(du - 0.12, dv + 0.09) < blip + 0.03:
            col = mix(col, WHITE, 0.35)
        # center dot
        if dist < 0.035:
            col = mix(col, WHITE, 0.9)

    return col


def render(size: int) -> bytes:
    def pixel(x, y, w, h):
        acc = [0.0, 0.0, 0.0]
        for sy in range(SS):
            for sx in range(SS):
                u = ((x + (sx + 0.5) / SS) / w) * 2.0 - 1.0
                v = ((y + (sy + 0.5) / SS) / h) * 2.0 - 1.0
                r, g, b = sample(u, v)
                acc[0] += r
                acc[1] += g
                acc[2] += b
        n = SS * SS
        # vignette corners to transparent-looking bg
        return (int(255 * acc[0] / n), int(255 * acc[1] / n), int(255 * acc[2] / n))

    # precompute rows
    cache = {}
    raw_pixels = []

    def cached_pixel(x, y, w, h):
        # full supersample each pixel; straightforward
        return pixel(x, y, w, h)

    return png(size, size, cached_pixel)


def main():
    out = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).resolve().parents[1] / "android" / "data" / "icon.png"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(render(OUT))
    print(f"wrote {out}")


if __name__ == "__main__":
    main()
