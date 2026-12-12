"""Generates assets/icon.ico and assets/icon.png.

Design: a rounded-square tile with a green diagonal gradient, a soft top highlight,
and a white magnifier with equalizer bars inside the lens. Small sizes drop
the bars and use thicker strokes so the icon stays readable at 16 px.

Pure standard library: every shape is a signed distance field with analytic
anti-aliasing, written as PNG/BMP frames inside a multi-size ICO.
    py tools/make_icon.py
"""
import math
import os
import struct
import zlib

SIZES = [16, 20, 24, 32, 40, 48, 64, 128, 256]
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT_DIR = os.path.join(ROOT, "assets")

TOP = (0x3B, 0xE4, 0x77)  # gradient start (top-left)
BOTTOM = (0x0E, 0x9F, 0x47)  # gradient end (bottom-right)
GLYPH = (0xFF, 0xFF, 0xFF)


def clamp01(v):
    return 0.0 if v < 0.0 else 1.0 if v > 1.0 else v


def sd_round_rect(px, py, x0, y0, x1, y1, r):
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    hx, hy = (x1 - x0) / 2 - r, (y1 - y0) / 2 - r
    qx, qy = abs(px - cx) - hx, abs(py - cy) - hy
    out = math.hypot(max(qx, 0.0), max(qy, 0.0))
    return out + min(max(qx, qy), 0.0) - r


def sd_segment(px, py, ax, ay, bx, by, w):
    dx, dy = bx - ax, by - ay
    t = clamp01(((px - ax) * dx + (py - ay) * dy) / (dx * dx + dy * dy))
    return math.hypot(px - (ax + t * dx), py - (ay + t * dy)) - w / 2


def glyph_sdf(px, py, small):
    """Magnifier (+ equalizer bars on larger sizes). Returns signed distance in unit space."""
    cx, cy, r = 0.445, 0.445, 0.195
    ring_w = 0.085 if small else 0.068
    handle_w = 0.11 if small else 0.088
    d = abs(math.hypot(px - cx, py - cy) - r) - ring_w / 2
    a = math.radians(45)
    hx0 = cx + (r + ring_w / 2 - 0.01) * math.cos(a)
    hy0 = cy + (r + ring_w / 2 - 0.01) * math.sin(a)
    d = min(d, sd_segment(px, py, hx0, hy0, 0.725, 0.725, handle_w))
    if not small:
        bw = 0.034
        for dx, h in ((-0.062, 0.085), (0.0, 0.15), (0.062, 0.11)):
            x = cx + dx
            d = min(d, sd_segment(px, py, x, cy - h / 2, x, cy + h / 2, bw))
    return d


def render(n):
    small = n <= 24
    # Tile fills more of the canvas on tiny sizes (every pixel counts)
    m = 0.02 if small else 0.055
    rad = 0.24 if small else 0.225
    px1 = 1.0 / n  # one pixel in unit space
    rows = []
    for y in range(n):
        row = bytearray()
        for x in range(n):
            px, py = (x + 0.5) / n, (y + 0.5) / n
            tile = clamp01(0.5 - sd_round_rect(px, py, m, m, 1 - m, 1 - m, rad) / px1)
            if tile <= 0:
                row += b"\x00\x00\x00\x00"
                continue
            # Diagonal gradient
            t = clamp01((px * 0.45 + py * 0.55 - m) / (1 - 2 * m))
            col = [TOP[i] + (BOTTOM[i] - TOP[i]) * t for i in range(3)]
            # Soft highlight on the upper part of the tile
            hl = clamp01((0.42 - py) / 0.42) * 0.10
            col = [c + (255 - c) * hl for c in col]
            if not small:
                # Soft drop shadow under the glyph
                sd = glyph_sdf(px - 0.012, py - 0.022, small)
                sh = clamp01(1 - max(sd, 0) / 0.045) * 0.22
                col = [c * (1 - sh) for c in col]
            g = clamp01(0.5 - glyph_sdf(px, py, small) / px1)
            col = [c + (GLYPH[i] - c) * g for i, c in enumerate(col)]
            row += bytes((int(col[0] + 0.5), int(col[1] + 0.5), int(col[2] + 0.5),
                          int(tile * 255 + 0.5)))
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
        f.write(png(256, rendered[256]))
    print("wrote assets/icon.ico and assets/icon.png")


if __name__ == "__main__":
    main()
