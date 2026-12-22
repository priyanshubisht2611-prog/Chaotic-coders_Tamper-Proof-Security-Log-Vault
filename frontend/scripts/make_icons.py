"""Rasterise the shield from public/favicon.svg into PNG/ICO files.

Why: browsers use favicon.svg, but notifications (Notification API, the
service worker) and old browsers need bitmap icons. Standard library only,
so no image package is required.

Usage (from frontend/):  python scripts/make_icons.py
Writes public/icon-192.png and public/favicon.ico (32x32 PNG inside an ICO).
"""
import struct
import zlib

BACKGROUND = (7, 11, 20, 255)
SHIELD = (47, 107, 255, 255)
CHECK = (255, 255, 255, 255)
CLEAR = (0, 0, 0, 0)


def inside_polygon(x, y, points):
    """Even-odd rule point-in-polygon test."""
    inside = False
    j = len(points) - 1
    for i, (xi, yi) in enumerate(points):
        xj, yj = points[j]
        if (yi > y) != (yj > y) and x < (xj - xi) * (y - yi) / (yj - yi) + xi:
            inside = not inside
        j = i
    return inside


def near_segment(x, y, a, b, width):
    (ax, ay), (bx, by) = a, b
    dx, dy = bx - ax, by - ay
    t = max(0.0, min(1.0, ((x - ax) * dx + (y - ay) * dy) / (dx * dx + dy * dy)))
    px, py = ax + t * dx, ay + t * dy
    return (x - px) ** 2 + (y - py) ** 2 <= (width / 2) ** 2


def shield_points():
    """The SVG path in 64x64 units, with the curved bottom approximated by a polyline."""
    pts = [(32, 8), (52, 16), (52, 32)]
    for k in range(1, 9):  # right side curve down to the tip
        t = k / 8
        pts.append((52 - 20 * t * t, 32 + 24 * t))
    for k in range(1, 9):  # left side curve back up
        t = k / 8
        pts.append((32 - 20 * t, 56 - 24 * t * t))
    pts.append((12, 16))
    return pts


def pixel(x, y):
    """Colour at (x, y) in 64x64 design units."""
    corner = 14
    cx = min(max(x, corner), 64 - corner)
    cy = min(max(y, corner), 64 - corner)
    if (x - cx) ** 2 + (y - cy) ** 2 > corner ** 2:
        return CLEAR
    if near_segment(x, y, (23, 32), (29, 38), 5) or near_segment(x, y, (29, 38), (42, 25), 5):
        return CHECK
    if inside_polygon(x, y, shield_points()):
        return SHIELD
    return BACKGROUND


def png_bytes(size):
    rows = []
    scale = 64 / size
    for py in range(size):
        row = bytearray([0])  # filter type 0
        for px in range(size):
            row.extend(pixel((px + 0.5) * scale, (py + 0.5) * scale))
        rows.append(bytes(row))
    raw = zlib.compress(b"".join(rows), 9)

    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)

    header = struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0)  # 8-bit RGBA
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + chunk(b"IDAT", raw) + chunk(b"IEND", b"")


def ico_bytes(png, size):
    entry = struct.pack("<BBBBHHII", size, size, 0, 0, 1, 32, len(png), 6 + 16)
    return struct.pack("<HHH", 0, 1, 1) + entry + png


def main():
    with open("public/icon-192.png", "wb") as f:
        f.write(png_bytes(192))
    with open("public/favicon.ico", "wb") as f:
        f.write(ico_bytes(png_bytes(32), 32))


if __name__ == "__main__":
    main()
