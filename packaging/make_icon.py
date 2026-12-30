# -*- coding: utf-8 -*-
"""生成 MiniAgent 品牌图标（纯标准库，无第三方依赖）。

设计：紫青对角渐变圆角方块 + 一大一小白色四角星芒，与桌面主题一致。
输出：packaging/assets/miniagent.ico，以及运行时同步副本 miniagent/assets/miniagent.ico。
"""
import math
import os
import struct
import zlib

TOP_COLOR = (139, 124, 255)    # #8B7CFF 电光紫
BOTTOM_COLOR = (34, 211, 238)  # #22D3EE 冰川青
WHITE = (255, 255, 255)
SIZES = (16, 20, 24, 32, 40, 48, 64, 128, 256)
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


def _poly_aa(px, py, pts):
    # 星芒内部直接实心，抗锯齿交给 4 倍超采样下采样，避免小尺寸下尖角被二次模糊抹平。
    return 1.0 if _point_in_poly(px, py, pts) else 0.0


def _rounded_cover(px, py, size, radius):
    r = radius
    cx = min(max(px, r), size - r)
    cy = min(max(py, r), size - r)
    d = math.hypot(px - cx, py - cy)
    return min(1.0, max(0.0, (radius + 0.5 - d))) if (px < r or px > size - r) and (py < r or py > size - r) else 1.0


def render_rgba(size):
    big = size * SS
    radius = big * 0.225
    main_star = _star_polygon(big * 0.44, big * 0.55, big * 0.315, big * 0.115)
    sub_star = _star_polygon(big * 0.765, big * 0.23, big * 0.12, big * 0.048)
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
            if big * 0.1 <= x <= big * 0.8 and big * 0.2 <= y <= big * 0.9:
                alpha = _poly_aa(x + 0.5, y + 0.5, main_star)
            if big * 0.62 <= x <= big * 0.91 and big * 0.09 <= y <= big * 0.37:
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


def encode_bmp_icon(rgba, size):
    """传统 32 位 BGRA 位图（含 AND 掩码），兼容性最好，任务栏各 API 都能精确按尺寸取用。"""
    header = struct.pack("<IiiHHIIiiII", 40, size, size * 2, 1, 32, 0, size * size * 4, 0, 0, 0, 0)
    mask_row = ((size + 31) // 32) * 4
    and_mask = bytes(mask_row * size)
    pixels = bytearray()
    for y in range(size - 1, -1, -1):
        row = rgba[y * size * 4:(y + 1) * size * 4]
        for x in range(size):
            r, g, b, a = row[x * 4:x * 4 + 4]
            pixels.extend((b, g, r, a))
    return header + bytes(pixels) + and_mask


def build_ico(sizes=SIZES):
    images = []
    for size in sizes:
        rgba = render_rgba(size)
        data = encode_png(rgba, size) if size >= 128 else encode_bmp_icon(rgba, size)
        images.append((size, data))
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
