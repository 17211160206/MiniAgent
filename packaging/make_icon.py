# -*- coding: utf-8 -*-
"""生成 MiniAgent 品牌图标（纯标准库，无第三方依赖）。

设计：极光青对角渐变圆角方块 + 一大一小白色四角星芒（AI 灵感与对话）。
输出：packaging/assets/miniagent.ico（多尺寸 PNG 内嵌），以及仓库根 assets 同步副本。
"""
import math
import os
import struct
import zlib

TOP_COLOR = (45, 212, 191)     # #2DD4BF
BOTTOM_COLOR = (13, 148, 136)  # #0D9488
WHITE = (255, 255, 255)
SIZES = (16, 24, 32, 48, 64, 128, 256)
SS = 4  # 超采样倍数


def _lerp(a, b, t):
    return tuple(int(round(a[i] + (b[i] - a[i]) * t)) for i in range(3))


def _star_polygon(cx, cy, outer, inner):
    pts = []
    for i in range(8):
        angle = -math.pi / 2.0 + i * math.pi / 4.0
        r = outer if i % 2 == 0 else inner
        pts.append((cx + r * math.cos(angle), cy + r * math.sin(angle)))
    return pts


def _point_in_poly(x, y, pts):
    inside = False
    n = len(pts)
    j = n - 1
    for i in range(n):
        xi, yi = pts[i]
        xj, yj = pts[j]
        if (yi > y) != (yj > y):
            if x < (xj - xi) * (y - yi) / (yj - yi) + xi:
                inside = not inside
        j = i
    return inside


def _dist_to_segment(px, py, x1, y1, x2, y2):
    dx, dy = x2 - x1, y2 - y1
    if dx == 0 and dy == 0:
        return math.hypot(px - x1, py - y1)
    t = max(0.0, min(1.0, ((px - x1) * dx + (py - y1) * dy) / (dx * dx + dy * dy)))
    return math.hypot(px - (x1 + t * dx), py - (y1 + t * dy))


def _poly_aa(px, py, pts):
    """点在多边形内为 1，边缘按距离做约 1 像素宽的平滑过渡。"""
    dmin = min(_dist_to_segment(px, py, pts[i][0], pts[i][1],
                                pts[(i + 1) % len(pts)][0], pts[(i + 1) % len(pts)][1])
               for i in range(len(pts)))
    edge = 0.55
    if _point_in_poly(px, py, pts):
        return min(1.0, max(0.0, (dmin + edge) / (2.0 * edge)))
    return min(1.0, max(0.0, (edge - dmin) / (2.0 * edge)))


def _rounded_cover(px, py, size, radius):
    r = radius
    cx = min(max(px, r), size - r)
    cy = min(max(py, r), size - r)
    d = math.hypot(px - cx, py - cy)
    return min(1.0, max(0.0, (radius + 0.5 - d))) if (px < r or px > size - r) and (py < r or py > size - r) else 1.0


def render_rgba(size):
    big = size * SS
    radius = big * 0.225
    main_star = _star_polygon(big * 0.44, big * 0.555, big * 0.285, big * 0.068)
    sub_star = _star_polygon(big * 0.755, big * 0.235, big * 0.108, big * 0.026)
    raw = bytearray(big * big * 4)
    idx = 0
    for y in range(big):
        for x in range(big):
            cov = _rounded_cover(x + 0.5, y + 0.5, big, radius)
            if cov <= 0:
                idx += 4
                continue
            t = (x + y) / (2.0 * big)
            color = _lerp(TOP_COLOR, BOTTOM_COLOR, t)
            alpha = 0.0
            if big * 0.15 <= x <= big * 0.735 and big * 0.265 <= y <= big * 0.845:
                alpha = _poly_aa(x + 0.5, y + 0.5, main_star)
            if big * 0.64 <= x <= big * 0.87 and big * 0.12 <= y <= big * 0.35:
                alpha = max(alpha, _poly_aa(x + 0.5, y + 0.5, sub_star))
            r = int(round(color[0] + (WHITE[0] - color[0]) * alpha))
            g = int(round(color[1] + (WHITE[1] - color[1]) * alpha))
            b = int(round(color[2] + (WHITE[2] - color[2]) * alpha))
            a = int(round(cov * 255))
            raw[idx:idx + 4] = bytes((r, g, b, a))
            idx += 4

    out = bytearray(size * size * 4)
    for y in range(size):
        for x in range(size):
            acc = [0, 0, 0, 0]
            for sy in range(SS):
                base = ((y * SS + sy) * big + x * SS) * 4
                for sx in range(SS):
                    p = base + sx * 4
                    acc[0] += raw[p]
                    acc[1] += raw[p + 1]
                    acc[2] += raw[p + 2]
                    acc[3] += raw[p + 3]
            o = (y * size + x) * 4
            n = SS * SS
            out[o:o + 4] = bytes(v // n for v in acc)
    return bytes(out)


def encode_png(rgba, size):
    raw = bytearray()
    stride = size * 4
    for y in range(size):
        raw.append(0)
        raw.extend(rgba[y * stride:(y + 1) * stride])

    def chunk(tag, data):
        return (struct.pack(">I", len(data)) + tag + data
                + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF))

    ihdr = struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr)
            + chunk(b"IDAT", zlib.compress(bytes(raw), 9))
            + chunk(b"IEND", b""))


def build_ico(sizes=SIZES):
    images = [(size, encode_png(render_rgba(size), size)) for size in sizes]
    header = struct.pack("<HHH", 0, 1, len(images))
    offset = 6 + 16 * len(images)
    entries = []
    blobs = []
    for size, png in images:
        b = 0 if size >= 256 else size
        entries.append(struct.pack("<BBBBHHII", b, b, 0, 0, 1, 32, len(png), offset))
        blobs.append(png)
        offset += len(png)
    return header + b"".join(entries) + b"".join(blobs)


def write_ico(path):
    data = build_ico()
    with open(path, "wb") as fh:
        fh.write(data)
    print("已生成图标: %s (%d bytes)" % (path, len(data)))


if __name__ == "__main__":
    here = os.path.dirname(os.path.abspath(__file__))
    out = os.path.join(here, "assets", "miniagent.ico")
    write_ico(os.path.abspath(out))
    bundle_out = os.path.join(os.path.dirname(here), "miniagent", "assets", "miniagent.ico")
    write_ico(os.path.abspath(bundle_out))
