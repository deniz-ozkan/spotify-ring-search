"""Generates assets/icon.ico and assets/icon.png: a green magnifier on a transparent background.

Pure standard library: shapes are rasterized with analytic anti-aliasing and
written as PNG frames inside a multi-size ICO.
    py tools/make_icon.py
"""
import math
import os
import struct
import zlib

GREEN = (0x1E, 0xD7, 0x60)
SIZES = [16, 20, 24, 32, 40, 48, 64, 128, 256]
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT_DIR = os.path.join(ROOT, "assets")


def seg_dist(px, py, ax, ay, bx, by):
    dx, dy = bx - ax, by - ay
    t = max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / (dx * dx + dy * dy)))
    return math.hypot(px - (ax + t * dx), py - (ay + t * dy))


def render(n):
    # Geometry in unit space, scaled to n pixels.
    # Small sizes get relatively thicker strokes so the icon stays readable.
    boost = 1.0 + max(0.0, (32 - n) / 32) * 0.35
    cx, cy, r = 0.41, 0.41, 0.27  # lens
    ring_w = 0.10 * boost  # lens stroke width
    handle_w = 0.15 * boost  # handle width
    ang = math.radians(45)
    hx0, hy0 = cx + (r + ring_w * 0.3) * math.cos(ang), cy + (r + ring_w * 0.3) * math.sin(ang)
    hx1, hy1 = 0.86, 0.86

    rows = []
    for y in range(n):
        row = bytearray()
        for x in range(n):
            px, py = (x + 0.5) / n, (y + 0.5) / n
            d_ring = abs(math.hypot(px - cx, py - cy) - r) - ring_w / 2
            d_handle = seg_dist(px, py, hx0, hy0, hx1, hy1) - handle_w / 2
            d = min(d_ring, d_handle) * n  # signed distance in pixels
            a = max(0.0, min(1.0, 0.5 - d))
            row += bytes((*GREEN, int(a * 255 + 0.5)))
        rows.append(bytes(row))
    return rows


def png(n, rows):
    def chunk(tag, data):
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data))

    raw = b"".join(b"\x00" + r for r in rows)
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", n, n, 8, 6, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(raw, 9))
        + chunk(b"IEND", b"")
    )


def dib(n, rows):
    """Classic 32-bit BMP frame (bottom-up BGRA + empty AND mask) for maximum compatibility."""
    header = struct.pack("<IiiHHIIiiII", 40, n, n * 2, 1, 32, 0, 0, 0, 0, 0, 0)
    pixels = bytearray()
    for r in reversed(rows):
        for i in range(0, len(r), 4):
            pixels += bytes((r[i + 2], r[i + 1], r[i], r[i + 3]))
    mask_row = ((n + 31) // 32) * 4
    return header + bytes(pixels) + bytes(mask_row * n)


def main():
    os.makedirs(OUT_DIR, exist_ok=True)
    rendered = {n: render(n) for n in SIZES}
    # PNG for 256 px (standard), BMP for smaller sizes (read by every Windows component)
    frames = [(n, png(n, rendered[n]) if n >= 256 else dib(n, rendered[n])) for n in SIZES]
    preview = png(128, rendered[128])
    header = struct.pack("<HHH", 0, 1, len(frames))
    offset = 6 + 16 * len(frames)
    entries, blobs = b"", b""
    for n, data in frames:
        dim = 0 if n >= 256 else n
        entries += struct.pack("<BBBBHHII", dim, dim, 0, 0, 1, 32, len(data), offset)
        blobs += data
        offset += len(data)
    with open(os.path.join(OUT_DIR, "icon.ico"), "wb") as f:
        f.write(header + entries + blobs)
    with open(os.path.join(OUT_DIR, "icon.png"), "wb") as f:
        f.write(preview)
    print("wrote assets/icon.ico and assets/icon.png")


if __name__ == "__main__":
    main()
