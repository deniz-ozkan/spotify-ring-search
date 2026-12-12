"""Generates assets/icon.ico and assets/icon.png.

Design: a round tile with a green diagonal gradient and a soft top highlight,
holding a white magnifier. Large sizes add equalizer bars inside the lens.
Sizes up to 36 px use a bolder magnifier without bars: Logi Options+ takes the
32 px icon and scales it up in the Actions Ring, where fine detail turns to mush.
The round shape fits the ring's round slots.

Pure standard library: every shape is a signed distance field with analytic
anti-aliasing, written as PNG/BMP frames inside a multi-size ICO.
    py tools/make_icon.py
"""
import math
import os
import struct
import zlib

# Every size Windows and Logi Options+ commonly ask for; a missing size gets rescaled
SIZES = [16, 20, 24, 30, 32, 36, 40, 44, 48, 60, 64, 72, 80, 88, 96, 128, 256]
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


def make_glyph(n, small):
    """Magnifier SDF for size n (unit space). Small sizes: bold, no bars."""
    if small:
        cx = cy = 0.44
        r, ring_w, handle_w, tip = 0.17, 0.10, 0.125, 0.70
    else:
        cx = cy = 0.445
        r, ring_w, handle_w, tip = 0.185, 0.068, 0.088, 0.70
    a = math.radians(45)
    hx0 = cx + (r + ring_w / 2 - 0.01) * math.cos(a)
    hy0 = cy + (r + ring_w / 2 - 0.01) * math.sin(a)
    bars = []
    if not small:
        bw = max(1, round(0.032 * n))
        for dx, h in ((-0.058, 0.08), (0.0, 0.14), (0.058, 0.10)):
            x0 = round((cx + dx) * n - bw / 2)  # bar edges on pixel boundaries
            hh = max(2, round(h * n))
            y0 = round(cy * n - hh / 2)
            bars.append((x0 / n, y0 / n, (x0 + bw) / n, (y0 + hh) / n, min(bw, hh) / 2 / n))

    def sdf(px, py):
        d = abs(math.hypot(px - cx, py - cy) - r) - ring_w / 2
        d = min(d, sd_segment(px, py, hx0, hy0, tip, tip, handle_w))
        for x0, y0, x1, y1, br in bars:
            d = min(d, sd_round_rect(px, py, x0, y0, x1, y1, br))
        return d

    return sdf


def render(n):
    small = n <= 36
    # Round tile; small sizes fill the whole canvas (every pixel counts)
    m = 0.0 if small else 0.04
    tr = 0.5 - m
    px1 = 1.0 / n  # one pixel in unit space
    glyph_sdf = make_glyph(n, small)
    rows = []
    for y in range(n):
        row = bytearray()
        for x in range(n):
            px, py = (x + 0.5) / n, (y + 0.5) / n
            tile = clamp01(0.5 - (math.hypot(px - 0.5, py - 0.5) - tr) / px1)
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
                sd = glyph_sdf(px - 0.012, py - 0.022)
                sh = clamp01(1 - max(sd, 0) / 0.045) * 0.22
                col = [c * (1 - sh) for c in col]
            g = clamp01(0.5 - glyph_sdf(px, py) / px1)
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
