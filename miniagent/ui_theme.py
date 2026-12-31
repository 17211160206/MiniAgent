# -*- coding: utf-8 -*-
"""MiniAgent 桌面端视觉主题与自绘组件（纯标准库，兼容 Python 3.7 / Win7）。

包含：品牌色板、内嵌星芒 LOGO、矢量抗锯齿小图标、现代胶囊下拉选择器、
悬浮菜单和细边框输入框。运行时不依赖 PIL 或任何第三方库。
"""
import math
import re
import struct
import zlib
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

import tkinter as tk
from tkinter import ttk

FONT_NAME = "Microsoft YaHei UI"
MONO_NAME = "Consolas"

FONT = (FONT_NAME, 10)
FONT_BOLD = (FONT_NAME, 10, "bold")
FONT_SMALL = (FONT_NAME, 9)
FONT_SMALL_BOLD = (FONT_NAME, 9, "bold")
FONT_TITLE = (FONT_NAME, 15, "bold")
FONT_SECTION = (FONT_NAME, 11, "bold")
SETTINGS_TITLE = (FONT_NAME, 15, "bold")

MODE_DARK = "dark"
MODE_LIGHT = "light"
_MODE = MODE_DARK

PALETTES = {
    MODE_DARK: {
        "SIDE_W": 252, "SIDE_BG": "#0D111A", "SIDE_CARD": "#151C2B",
        "SIDE_HOVER": "#192233", "SIDE_ACTIVE": "#1E2640", "SIDE_INK": "#EEF2FA",
        "SIDE_DIM": "#909CB3", "SIDE_FAINT": "#637089", "SIDE_LINE": "#1D2637",
        "SIDE_ACCENT": "#8B7CFF", "SIDE_ACCENT_SOFT": "#22D3EE",
        "BG": "#0B0E15", "CARD": "#141A26", "CARD_RAISED": "#192131",
        "INK": "#EEF2FA", "MUTED": "#909CB3", "FAINT": "#637089",
        "BLUE": "#8B7CFF", "BLUE_HOVER": "#9D91FF", "BLUE_SOFT_HOVER": "#7A68F5",
        "BLUE_BG": "#24203F", "CYAN": "#22D3EE", "CYAN_BG": "#132D38",
        "ME_BUBBLE": "#29254A", "ME_INK": "#F3F1FF",
        "RED": "#FB7185", "RED_BG": "#351923", "AMBER": "#FBBF24", "AMBER_BG": "#2D2414",
        "GREEN": "#34D399", "GREEN_BG": "#123128",
        "LINE": "#232D40", "LINE_SOFT": "#1A2232", "FIELD_BG": "#182133",
        "CODE_BG": "#0D121C", "CODE_HEADER": "#151D2C", "CODE_FG": "#DCE4F5",
        "NAV_BG": "#0D111A", "NAV_ACTIVE": "#24203F",
        "SCROLL": "#2B364D", "SCROLL_HOVER": "#435070",
        "SELECT_BG": "#3B3470", "SELECT_FG": "#FFFFFF",
    },
    MODE_LIGHT: {
        "SIDE_W": 252, "SIDE_BG": "#F8FAFE", "SIDE_CARD": "#FFFFFF",
        "SIDE_HOVER": "#F0F3FA", "SIDE_ACTIVE": "#ECE7FE", "SIDE_INK": "#162033",
        "SIDE_DIM": "#5E6B84", "SIDE_FAINT": "#8A96AD", "SIDE_LINE": "#E2E8F3",
        "SIDE_ACCENT": "#7657F6", "SIDE_ACCENT_SOFT": "#0891B2",
        "BG": "#F5F7FC", "CARD": "#FFFFFF", "CARD_RAISED": "#FFFFFF",
        "INK": "#162033", "MUTED": "#5E6B84", "FAINT": "#8A96AD",
        "BLUE": "#7657F6", "BLUE_HOVER": "#6442E8", "BLUE_SOFT_HOVER": "#5635D6",
        "BLUE_BG": "#EEEAFE", "CYAN": "#0891B2", "CYAN_BG": "#E3F7FB",
        "ME_BUBBLE": "#ECE7FF", "ME_INK": "#2B2560",
        "RED": "#E5484D", "RED_BG": "#FDECEC", "AMBER": "#D97706", "AMBER_BG": "#FFF5E0",
        "GREEN": "#16A34A", "GREEN_BG": "#E8F8EF",
        "LINE": "#E2E7F2", "LINE_SOFT": "#EDF1F8", "FIELD_BG": "#F0F4FC",
        "CODE_BG": "#101622", "CODE_HEADER": "#1A2334", "CODE_FG": "#E5EBF7",
        "NAV_BG": "#F8FAFE", "NAV_ACTIVE": "#ECE7FE",
        "SCROLL": "#CBD5E5", "SCROLL_HOVER": "#A9B7CE",
        "SELECT_BG": "#D7CEFF", "SELECT_FG": "#21194F",
    },
}

LEGACY_PALETTE = {
    "SIDE_W": 256, "SIDE_BG": "#12211F", "SIDE_CARD": "#192E2B",
    "SIDE_HOVER": "#1E3835", "SIDE_ACTIVE": "#234842", "SIDE_INK": "#EEF8F6",
    "SIDE_DIM": "#9DBBB5", "SIDE_FAINT": "#66857F", "SIDE_LINE": "#1F3734",
    "SIDE_ACCENT": "#2DD4BF", "SIDE_ACCENT_SOFT": "#5EEAD4",
    "BG": "#F5F8F7", "CARD": "#FFFFFF", "CARD_RAISED": "#FFFFFF",
    "INK": "#132826", "MUTED": "#5B7370", "FAINT": "#8BA29E",
    "BLUE": "#0F766E", "BLUE_HOVER": "#0B5D57", "BLUE_SOFT_HOVER": "#075E58",
    "BLUE_BG": "#E4F5F1", "CYAN": "#0F766E", "CYAN_BG": "#E4F5F1",
    "ME_BUBBLE": "#D8F0EA", "ME_INK": "#0E3B34",
    "RED": "#D64541", "RED_BG": "#FDECEA", "AMBER": "#D97706", "AMBER_BG": "#FFF7E8",
    "GREEN": "#16A34A", "GREEN_BG": "#E8F8EF",
    "LINE": "#DCE7E4", "LINE_SOFT": "#E8F0EE", "FIELD_BG": "#F2F6F5",
    "CODE_BG": "#182B29", "CODE_HEADER": "#203A36", "CODE_FG": "#E6F4F1",
    "NAV_BG": "#EEF3F1", "NAV_ACTIVE": "#D8ECE7",
    "SCROLL": "#B5CCC6", "SCROLL_HOVER": "#8FB3AB",
    "SELECT_BG": "#A7E8DA", "SELECT_FG": "#0B2E29",
}

globals().update(PALETTES[MODE_DARK])

_LOGO_32 = (
    "iVBORw0KGgoAAAANSUhEUgAAACAAAAAgCAYAAABzenr0AAADcElEQVR42r2XSUxTURiFnzFscME8U2ZkSNRIjEOCCwORDXHj"
    "RkxMSNToQo0TYW3AmBhFHECZxzLTAqWljLaUAkUoqCgBJIBiQSQGpSDKcLy3QgNSqK8P+id3+fKdf3r3HoZZExauTlaud27H"
    "BsgFqqCuWm1QpxSBr2oQ2CFBgEqMgPZq7G0jp1UEf2UV/Fsq4aeogF+zEL5yAXxlAvi8LIdPUxm8G0vh3VACr/pieNUVaXnl"
    "GSq7W5djdzvaWzGGwvrUyfDg7jpNsLoOBI5thMOzlhxpITxqCuAh4Wv2hB8PNwSfNwMcPHE+eNV585ZhKyJo2c2U+Soc7qJc"
    "uFflanTtoD3fKbgXgUcqpYbgcKvMgfW1C7HMysDtSOah8irE9XUZhLtVZMM5P0nFbPO0ryv71W4lqjWjBuGuwiy4CjK1zHbD"
    "/WqLcUmtQMvUOJaWl0FjaOY74t514oC0eC0cLuUZYEyF75MJjQ7czZ5W1IyPwkO0IXMd3KUsnQgwAX5EIUJUl8zotIc2CRFP"
    "Mt8M7lxKBJhS9vM9Lbg70GN01Xik55Fy8aZw55I0IsCEnicO9aKKlNbInm+ZOYU7FaeCMWXgGiY/Y2R2hjPcqSiFCDBh2r/M"
    "z+kmfH9DGSe4Y+ELMGzhR+WVWI2zqkZOcMeC50QAyz2/qG7WC7jX180J7sBPBmMM7ktOmFKCG2/akDnSj8GZab0Azdws+KMD"
    "iCH7HiETwYuIYAN3yKcCDMBPdzYhjcDav03ix8Jv/G/8XFyAmnyTPfQeUQop3MoytoTb5yWB2SzzEFkFzpGfzf2B16iZ+Iix"
    "OS2WV36t/8ZXMpSN45+QQFoS3VqPg+JCo5lTuH3uMyKAxX0eQqY++UOvHiwaG8bh2lK4sSz7Ktwu5ykYto+JSIVEL+B6l4J1"
    "z9fC7bKfEAEsXzJ+1Xz8WlrUCTjRIOQEt816DIblM0q3am+np6Alw8kTZnOC22YmEgEs4XTP+cP9UE1NcIbbZBABbOG05zFq"
    "JVIHeznDbdIfEQHENLC91SIaK3GlQ8YZbp2WoGWoY2F7q3kKshAqLeUKh1VivIqhdonrlWoK3Dr1ISyjz8Qy1BxQu2RuuFXK"
    "A80uO5u/PpF6NWqXzAiftzh2aL0/pF6N2iVzZL4Bvhq0HdQuUcdCTcM2wrV04GjP9WVfiT+w58kvhtlL/AAAAABJRU5ErkJg"
    "gg=="
)
_LOGO_64 = (
    "iVBORw0KGgoAAAANSUhEUgAAAEAAAABACAYAAACqaXHeAAAG40lEQVR42uWbaUxUVxTHX9uQWI2WHdkUHJUlNaTWWjW2abqY"
    "9oOmtk2riWmsdolp+qEWk1ZrU9NqbYr7ClRg2GaAGZaBAZyRHWQVFJW1gMjmrmhZXJh/75kZpuiAMDjzZgZO8o8Evvj733vP"
    "Pee9dzhuDDH9rWUCtx2BgXNEx2T+Z042+5052edXkaligl95BnxJZaR0+Jamw6dUDp8SUhp8itMwn3Q6VaMiGeaRClM0KkjB"
    "3IJkzM0nJWFuXhIEeYkQ5GqVI8UcUrZEo6wEeJNOkeLhrYyHlzJO5aWI6/NSiJvdju6WOfywKfDFpYsE3LOG7coVy+fJo5T+"
    "lQoVExg8/EgEbjnwYPBMYnidFGM2KVNEUrlHHFBOe/fN5QaD27i5zPAKDRL6VzHoSq2sCx6zM2Ixi5QeA+fd24QvODvOGBP8"
    "FB+BwDc/qXGiwKslj4F7XEijjfcswVjg2ycavKc8Gp5p0XAXB7ePaAJt+4m48oPwnmlR8EyNgpvoeOOwx2EinfmR4D1SI+Eh"
    "i4TTzp+Eetl+ssCrlSLE1LeX/387aK86q4RfUZhuMLw7k0tIkFJX5FjpPQ9vppDmWoPh3ZMjSKopry8UcFThWeu2fyc/Dee7"
    "b44HHu5J4bD9bmMgpy1vrfLMf3+uGPcHHmFepthgeDcmpz07ZJy2trfKhBdxqR4UqwozDIZ3SySFNXPaxsbq4GnVq27fUBuw"
    "s6YSs8gAw+DhJg3r4yysqxsWXsD+fb8oA1uqSxB9uRHVd26in239oXHrfj9yr3XgYEM1Npbl4DVFwmjwcJWeUHHWsPILTkmw"
    "tjQLf9RVQd7Virbef6FSqR4zgHLBeWZM9KUGbDl7GityZJidEvk0eLhKToCz1iLnFaUENd231PD766shYL8f47bXwbtK/gbH"
    "N/wbRXKjVXhR2iS4miXB8cC7JpABPMIvLpBha22F0crbQLbVHw4MYL48dlzwMzUG8LftN5wtgLij2Wi1/Xu5qahlx2C88DPj"
    "Q5kBPJ75vU0XcPHubaM1Nl7s5zBWCo8XXm0AnwlPya6pB2zL+mZJjNbVfZCbNm74mXEhzAAes/2V/l510vqwVGkU+GdZeYJ3"
    "0RjAD/ySfJnuzt5eU2ER8C7iYGYAT/f8l1UFOgMS2pstAl5tAF9FzgGWAAej/t4di4B3EZEBPFV42SwBDgbd3X7KBLPDO4uO"
    "aw3goby91t/3WO3+cbHC7PDOsWQAD/DL8mR4Mn5lidDc8M6xx8Dx0dh8MyQBDoaUJUJzwzvHkAE8dHWHmy7qGfDPvW6zwzvF"
    "HNUaYOKWNu96p54Bj1g/758ZZ1Z4p2gywETw/uzvn5QosaP2DLof3MdwEd5Shy/KsvGqQmIWeLUBxoCn2n41K29/Ya1uAuv2"
    "6J6nq86Q6OztQWbXZfxVW4V1xUoEpItNDu8UdYQZYCC8T7YUqxjsNgYbxxJZDevuHhgIO5agR15tPfeQ1tGCXRcqsKYgE/6p"
    "0UaFd9QYMDq8gOnTihwkd7Wi99FDmCsGmCml16/g29IczEmMeGZ4x8jDzAADt/2CnER8Vp6N3+urkNx5CS09d9X/MVPEddY9"
    "Zne1YR87FutPK7FQLjLayhO82gBjJLwFWVKsLcvCrroqpHa2opVtXZWBptBj7fyrHThUfw5flWRjcWa8+twb+8wPhXcUHmIG"
    "mOjpbYBSgnWlWfiTmXJ3hFtA1NqATeV5WKaQwoNlfFMnvCfhHXQGmPj9fMEwdQAdGz95LC9X3UjwDhFkAA8fJxxpvKBnQBOr"
    "BM0N7xBxEBwfX2Z8XZ6rZ0BiW5PZ4R3CyQAePktZopTqd4PVZWaHtw8/oDXA1N/kyIS48cTzgI/y080Obx9GBvDwQRLV9tlX"
    "24c0QgOYL4s2O7x92H5wfMBTsttfd05nQAMrny0B3v4EGcADPGlDSZbOgPjWRouAt9MYYHp4yvaLWO8/GD+fLbYIeLu/9zED"
    "eIAfzPZX+3rUBqzMSbUIeLUB2mEDk8PTmVd0Xla3zoJkoUXA24XuVXHaSQte3tUF1VSi5s5NS4GHbejePo7GTPh6Ufl5kQKi"
    "lnpLgYdtyJ5mjmZs+HpRGZAWix8rCy0FHtO3b5ZxNGDE54vKJelxFgFPmrp+TSBH01U0YGQJLyr5hLcN3qOyCXhZMz1C01WT"
    "DB7Td25V6uYFaLRsMsG/FBwEm6WLHh+no9GyyQI/bfMmod7MEA0S0WjZRIefse+3xucc7IafIaSRMhotm8Dw7c97uD19dpBM"
    "oNGyibjyo8IPPQ40WjaRzvyI2/5pQaNlNF1FA0bWeM/TVaeX7ccTNF1FA0Y0Y0NjJjRpQcMGFgSvosaGansqb6nC0xU5o8R/"
    "e30UbKXpRGwAAAAASUVORK5CYII="
)

def _cached(key: str, factory: Callable[[], Any]) -> Any:
    root = getattr(tk, "_default_root", None)
    if root is None:
        return factory()
    # 在 Tk 解释器关闭前释放图片，避免 Python 3.7 退出时才析构。
    if not hasattr(root, "_theme_images"):
        root._theme_images = {}
        def release(event):
            if event.widget is root:
                root._theme_images.clear()
        root.bind("<Destroy>", release, add="+")
    if key not in root._theme_images:
        root._theme_images[key] = factory()
    return root._theme_images[key]


def _inside_polygon(x: float, y: float, pts: Sequence[Tuple[float, float]]) -> bool:
    inside = False
    j = len(pts) - 1
    for i in range(len(pts)):
        xi, yi = pts[i]
        xj, yj = pts[j]
        if (yi > y) != (yj > y) and x < (xj - xi) * (y - yi) / (yj - yi + 1e-12) + xi:
            inside = not inside
        j = i
    return inside


def _brand_logo_png(size: int) -> bytes:
    # 紫青渐变圆角方块 + 白色星芒，纯标准库超采样，保持 Win7 零依赖。
    ss = 4
    n = size * ss
    rad = n * 0.23
    def star_points(outer, inner):
        return [(outer * math.cos(-math.pi / 2 + i * math.pi / 4),
                 outer * math.sin(-math.pi / 2 + i * math.pi / 4)) if i % 2 == 0 else
                (inner * math.cos(-math.pi / 2 + i * math.pi / 4),
                 inner * math.sin(-math.pi / 2 + i * math.pi / 4)) for i in range(8)]
    star_big = star_points(0.315, 0.115)
    star_small = star_points(0.12, 0.048)
    rows = []
    for py in range(n):
        row = []
        ny = (py + 0.5) / n
        for px in range(n):
            nx = (px + 0.5) / n
            # 到圆角方块的归一化距离
            cx = min(max(nx, rad / n), 1.0 - rad / n)
            cy = min(max(ny, rad / n), 1.0 - rad / n)
            dist = math.hypot(nx - cx, ny - cy) - rad / n
            if dist > 0.5 / n:
                row.append((0, 0, 0, 0))
                continue
            t = min(1.0, max(0.0, (nx + ny - 0.25) / 1.5))
            r = int(139 + (34 - 139) * t)
            g = int(124 + (211 - 124) * t)
            b = int(255 + (238 - 255) * t)
            sx, sy = nx - 0.44, ny - 0.55
            white = _inside_polygon(sx, sy, star_big)
            if _inside_polygon(nx - 0.765, ny - 0.23, star_small):
                white = True
            if white:
                row.append((255, 255, 255, 255))
            else:
                row.append((r, g, b, 255))
        rows.append(row)
    raw = bytearray()
    for y in range(size):
        raw.append(0)
        for x in range(size):
            block = [rows[y * ss + dy][x * ss + dx] for dy in range(ss) for dx in range(ss)]
            for c in range(4):
                raw.append(sum(p[c] for p in block) // len(block))

    def chunk(tag: bytes, data: bytes) -> bytes:
        return (struct.pack(">I", len(data)) + tag + data
                + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF))
    ihdr = struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr)
            + chunk(b"IDAT", zlib.compress(bytes(raw), 9)) + chunk(b"IEND", b""))


def logo_image(size: int = 32) -> Any:
    def make() -> Any:
        return tk.PhotoImage(data=_b64(_brand_logo_png(size)))
    return _cached("brand_logo_%d" % size, make)


class _Raster(object):
    """小尺寸 RGBA 像素画布，4 倍超采样抗锯齿，仅用于绘制 16~24px 线性图标。"""

    def __init__(self, size: int):
        self.size = size
        self.buf = [0.0] * (size * size * 4)

    def _blend(self, x: int, y: int, a: float, color: Tuple[int, int, int]) -> None:
        if a <= 0.0 or x < 0 or y < 0 or x >= self.size or y >= self.size:
            return
        i = (y * self.size + x) * 4
        dst_a = self.buf[i + 3] / 255.0
        out_a = a + dst_a * (1.0 - a)
        if out_a <= 0:
            return
        for c in range(3):
            src_v = color[c] * a
            dst_v = self.buf[i + c] / 255.0 * dst_a
            self.buf[i + c] = (src_v + dst_v * (1.0 - a)) / out_a
        self.buf[i + 3] = out_a * 255.0

    @staticmethod
    def _seg_dist(px: float, py: float, x1: float, y1: float, x2: float, y2: float) -> float:
        dx, dy = x2 - x1, y2 - y1
        if dx == 0 and dy == 0:
            return math.hypot(px - x1, py - y1)
        t = max(0.0, min(1.0, ((px - x1) * dx + (py - y1) * dy) / (dx * dx + dy * dy)))
        return math.hypot(px - (x1 + t * dx), py - (y1 + t * dy))

    def line(self, x1: float, y1: float, x2: float, y2: float, width: float, color: Tuple[int, int, int]) -> None:
        hw = width / 2.0
        x0 = int(max(0, math.floor(min(x1, x2) - hw - 1)))
        x3 = int(min(self.size - 1, math.ceil(max(x1, x2) + hw + 1)))
        y0 = int(max(0, math.floor(min(y1, y2) - hw - 1)))
        y3 = int(min(self.size - 1, math.ceil(max(y1, y2) + hw + 1)))
        for y in range(y0, y3 + 1):
            for x in range(x0, x3 + 1):
                d = self._seg_dist(x + 0.5, y + 0.5, x1, y1, x2, y2)
                cov = min(1.0, max(0.0, hw + 0.5 - d))
                if cov > 0:
                    self._blend(x, y, cov, color)

    def polyline(self, pts: Sequence[Tuple[float, float]], width: float, color: Tuple[int, int, int], closed: bool = False) -> None:
        seq = list(pts) + ([pts[0]] if closed else [])
        for i in range(len(seq) - 1):
            self.line(seq[i][0], seq[i][1], seq[i + 1][0], seq[i + 1][1], width, color)

    def circle(self, cx: float, cy: float, r: float, width: Optional[float], color: Tuple[int, int, int]) -> None:
        pad = (width / 2.0 if width else 0.0) + 1.0
        x0 = int(max(0, math.floor(cx - r - pad)))
        x3 = int(min(self.size - 1, math.ceil(cx + r + pad)))
        y0 = int(max(0, math.floor(cy - r - pad)))
        y3 = int(min(self.size - 1, math.ceil(cy + r + pad)))
        for y in range(y0, y3 + 1):
            for x in range(x0, x3 + 1):
                d = math.hypot(x + 0.5 - cx, y + 0.5 - cy)
                if width is None:
                    cov = min(1.0, max(0.0, r + 0.5 - d))
                else:
                    hw = width / 2.0
                    cov = min(1.0, max(0.0, hw + 0.5 - abs(d - r)))
                if cov > 0:
                    self._blend(x, y, cov, color)

    def polygon(self, pts: Sequence[Tuple[float, float]], color: Tuple[int, int, int]) -> None:
        n = len(pts)
        xs = [p[0] for p in pts]
        ys = [p[1] for p in pts]
        x0, x3 = int(max(0, math.floor(min(xs) - 1))), int(min(self.size - 1, math.ceil(max(xs) + 1)))
        y0, y3 = int(max(0, math.floor(min(ys) - 1))), int(min(self.size - 1, math.ceil(max(ys) + 1)))
        for y in range(y0, y3 + 1):
            for x in range(x0, x3 + 1):
                px, py = x + 0.5, y + 0.5
                inside = False
                dmin = 1e9
                j = n - 1
                for i in range(n):
                    xi, yi = pts[i]
                    xj, yj = pts[j]
                    if (yi > py) != (yj > py) and px < (xj - xi) * (py - yi) / (yj - yi) + xi:
                        inside = not inside
                    dmin = min(dmin, self._seg_dist(px, py, xi, yi, xj, yj))
                    j = i
                cov = min(1.0, max(0.0, 0.5 + dmin if inside else 0.5 - dmin))
                if cov > 0:
                    self._blend(x, y, cov, color)

    def to_png_bytes(self) -> bytes:
        ss = 4
        small = self.size // ss
        raw = bytearray()
        for y in range(small):
            raw.append(0)
            for x in range(small):
                for c in range(4):
                    total = 0.0
                    for sy in range(ss):
                        row = (y * ss + sy) * self.size
                        for sx in range(ss):
                            total += self.buf[(row + x * ss + sx) * 4 + c]
                    raw.append(int(round(total / (ss * ss))))

        def chunk(tag: bytes, data: bytes) -> bytes:
            return (struct.pack(">I", len(data)) + tag + data
                    + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF))

        ihdr = struct.pack(">IIBBBBB", small, small, 8, 6, 0, 0, 0)
        return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr)
                + chunk(b"IDAT", zlib.compress(bytes(raw), 9))
                + chunk(b"IEND", b""))


def _hex_rgb(value: str) -> Tuple[int, int, int]:
    v = value.lstrip("#")
    return int(v[0:2], 16), int(v[2:4], 16), int(v[4:6], 16)


def _draw_icon(ras: _Raster, kind: str) -> None:
    k = ras.size / 24.0

    def pt(x: float, y: float) -> Tuple[float, float]:
        return (x * k, y * k)

    def w(v: float) -> float:
        return v * k

    col = (255, 255, 255)
    if kind == "plus":
        ras.line(*pt(12, 5.5), *pt(12, 18.5), w(2.2), col)
        ras.line(*pt(5.5, 12), *pt(18.5, 12), w(2.2), col)
    elif kind == "search":
        ras.circle(*pt(10.5, 10.5), w(6.3), w(2.1), col)
        ras.line(*pt(15.5, 15.5), *pt(20, 20), w(2.3), col)
    elif kind == "gear":
        ras.circle(*pt(12, 12), w(5.4), w(1.9), col)
        ras.circle(*pt(12, 12), w(2.1), w(1.8), col)
        for i in range(8):
            a = i * math.pi / 4.0
            ras.line(*pt(12 + 6.6 * math.cos(a), 12 + 6.6 * math.sin(a)),
                     *pt(12 + 9.0 * math.cos(a), 12 + 9.0 * math.sin(a)), w(2.4), col)
    elif kind == "chip":
        for a in (5, 19):
            ras.line(*pt(a, 5), *pt(a, 19), w(1.7), col)
            ras.line(*pt(5, a), *pt(19, a), w(1.7), col)
            for b in (8, 12, 16):
                end = 2 if a == 5 else 22
                ras.line(*pt(a, b), *pt(end, b), w(1.5), col)
                ras.line(*pt(b, a), *pt(b, end), w(1.5), col)
        ras.circle(*pt(12, 12), w(3), w(1.7), col)
    elif kind == "dots":
        for x in (5.5, 12.0, 18.5):
            ras.circle(*pt(x, 12), w(1.6), None, col)
    elif kind == "chevron_down":
        ras.polyline([pt(6.5, 9.5), pt(12, 15), pt(17.5, 9.5)], w(2.1), col)
    elif kind == "chevron_right":
        ras.polyline([pt(9.5, 6.5), pt(15, 12), pt(9.5, 17.5)], w(2.1), col)
    elif kind == "folder":
        ras.polyline([pt(3, 6.5), pt(9.5, 6.5), pt(11.5, 9), pt(21, 9), pt(21, 19), pt(3, 19)],
                     w(1.9), col, closed=True)
    elif kind == "send":
        ras.line(*pt(12, 19.5), *pt(12, 5), w(2.4), col)
        ras.polyline([pt(6, 11), pt(12, 5), pt(18, 11)], w(2.4), col)
    elif kind == "file":
        ras.polyline([pt(6, 3.5), pt(14, 3.5), pt(19, 8.5), pt(19, 20.5), pt(6, 20.5)],
                     w(1.8), col, closed=True)
        ras.polyline([pt(14, 3.5), pt(14, 8.5), pt(19, 8.5)], w(1.6), col)
    elif kind == "image":
        ras.polyline([pt(3.5, 4.5), pt(20.5, 4.5), pt(20.5, 19.5), pt(3.5, 19.5)],
                     w(1.8), col, closed=True)
        ras.circle(*pt(8.5, 9), w(1.4), None, col)
        ras.polyline([pt(4, 18), pt(10, 12), pt(14, 16), pt(17, 13), pt(20, 16)], w(1.7), col)
    elif kind == "context":
        ras.polyline([pt(12, 3.5), pt(20.5, 8), pt(12, 12.5), pt(3.5, 8)], w(1.8), col, closed=True)
        ras.polyline([pt(3.5, 12.5), pt(12, 17), pt(20.5, 12.5)], w(1.8), col)
        ras.polyline([pt(3.5, 16.5), pt(12, 21), pt(20.5, 16.5)], w(1.8), col)
    elif kind == "export":
        ras.polyline([pt(4.5, 14), pt(4.5, 20), pt(19.5, 20), pt(19.5, 14)], w(1.9), col)
        ras.line(*pt(12, 3.5), *pt(12, 14.5), w(2.0), col)
        ras.polyline([pt(7.5, 10.5), pt(12, 15), pt(16.5, 10.5)], w(2.0), col)
    elif kind == "shield":
        ras.polyline([pt(12, 3), pt(19.5, 5.8), pt(19.5, 11.5), pt(16.5, 16.8), pt(12, 21),
                      pt(7.5, 16.8), pt(4.5, 11.5), pt(4.5, 5.8)], w(1.8), col, closed=True)
    elif kind == "check":
        ras.polyline([pt(5, 12.5), pt(10, 17.5), pt(19, 6.5)], w(2.2), col)
    elif kind == "close":
        ras.line(*pt(6, 6), *pt(18, 18), w(2.0), col)
        ras.line(*pt(18, 6), *pt(6, 18), w(2.0), col)
    elif kind == "sparkle":
        ras.polygon([pt(12, 2.5), pt(14.1, 9.9), pt(21.5, 12), pt(14.1, 14.1),
                     pt(12, 21.5), pt(9.9, 14.1), pt(2.5, 12), pt(9.9, 9.9)], col)
    elif kind == "list":
        ras.line(*pt(4, 6.5), *pt(20, 6.5), w(1.9), col)
        ras.line(*pt(4, 12), *pt(20, 12), w(1.9), col)
        ras.line(*pt(4, 17.5), *pt(20, 17.5), w(1.9), col)
    elif kind == "sun":
        ras.circle(*pt(12, 12), w(4), w(1.9), col)
        for i in range(8):
            a = i * math.pi / 4.0
            ras.line(*pt(12 + 6.5 * math.cos(a), 12 + 6.5 * math.sin(a)),
                     *pt(12 + 8.8 * math.cos(a), 12 + 8.8 * math.sin(a)), w(1.8), col)
    elif kind == "moon":
        pts = [(17.5, 5), (13, 4.6), (9, 6.3), (6.4, 9.5), (5.8, 13.5), (7.6, 17.2),
               (11, 19.6), (15, 19.8), (18, 17.8), (14, 17.5), (10.8, 15), (10, 11.2), (12, 7.5)]
        ras.polygon([pt(x, y) for x, y in pts], col)
    elif kind == "clock":
        ras.circle(*pt(12, 12), w(8), w(1.9), col)
        ras.line(*pt(12, 7), *pt(12, 12.5), w(1.9), col)
        ras.line(*pt(12, 12.5), *pt(15.5, 14.5), w(1.8), col)
    elif kind == "cpu":
        for a, b, c, d in ((9, 2, 9, 5), (15, 2, 15, 5), (9, 19, 9, 22), (15, 19, 15, 22),
                           (2, 9, 5, 9), (2, 15, 5, 15), (19, 9, 22, 9), (19, 15, 22, 15)):
            ras.line(*pt(a, b), *pt(c, d), w(1.8), col)
        ras.polyline([pt(5, 5), pt(19, 5), pt(19, 19), pt(5, 19)], w(1.9), col, closed=True)
        ras.polyline([pt(9, 9), pt(15, 9), pt(15, 15), pt(9, 15)], w(1.5), col, closed=True)


_ICON_META: Dict[str, Tuple[str, str, int]] = {}


def icon_image(kind: str, color: str, size: int = 16) -> Any:
    def make() -> Any:
        ras = _Raster(size * 4)
        col = _hex_rgb(color)
        _draw_icon(ras, kind)
        for i in range(0, len(ras.buf), 4):
            if ras.buf[i + 3] > 0:
                ras.buf[i], ras.buf[i + 1], ras.buf[i + 2] = col[0], col[1], col[2]
        img = tk.PhotoImage(data=_b64(ras.to_png_bytes()))
        _ICON_META[str(img)] = (kind, color, size)
        return img
    return _cached("icon_%s_%s_%d" % (kind, color, size), make)


def gradient_bar(parent: Any, height: int = 2) -> Any:
    """紫到青的品牌渐变细条，换主题时自动重绘。"""
    cv = tk.Canvas(parent, height=height, bg=parent.cget("bg"), highlightthickness=0, bd=0)

    def draw(event: Any = None) -> None:
        w = max(2, cv.winfo_width())
        cv.delete("all")
        c1, c2 = (BLUE, CYAN) if _MODE == MODE_DARK else ("#7657F6", "#06B6D4")
        r1, g1, b1 = _hex_rgb(c1)
        r2, g2, b2 = _hex_rgb(c2)
        steps = min(w, 180)
        for i in range(steps):
            t = i / max(1, steps - 1)
            color = "#%02x%02x%02x" % (int(r1 + (r2 - r1) * t),
                                      int(g1 + (g2 - g1) * t), int(b1 + (b2 - b1) * t))
            x0 = int(w * i / steps)
            x1 = int(w * (i + 1) / steps) + 1
            cv.create_rectangle(x0, 0, x1, height, fill=color, outline="")
        cv.create_rectangle(0, 0, w, height, outline="", stipple="gray75")

    cv._gradient_redraw = draw
    cv.bind("<Configure>", draw)
    cv.after_idle(draw)
    return cv


def _b64(data: bytes) -> str:
    import base64
    return base64.b64encode(data).decode("ascii")


_ROUND_KEEP = object()
_ROUND_CFG_KEYS = frozenset((
    "bg", "background", "highlightbackground", "bd", "borderwidth",
    "highlightthickness", "padx", "pady",
))


def _corner_photo(radius: int, fill: str, outer_bg: str, outline: Optional[str], corner: int) -> Any:
    """生成实色抗锯齿圆角贴角：圆外填 outer_bg，圆弧描 outline，圆内填控件底色 fill。

    Win32 兄弟子窗口之间无法用 PNG 透明互相透视，所以角贴图必须全不透明，
    抗锯齿靠 4x4 子像素的 RGB 颜色平均实现。
    """
    def make():
        ss = 4
        size = max(2, radius) * ss
        ras = _Raster(size)
        fill_rgb = _hex_rgb(fill)
        outer_rgb = _hex_rgb(outer_bg)
        line_rgb = _hex_rgb(outline) if outline and str(outline).startswith("#") else None
        r = size / ss
        for y in range(size):
            dy = r - (y + 0.5) / ss
            py = y if corner in (0, 1) else size - 1 - y
            for x in range(size):
                dx = r - (x + 0.5) / ss
                dist = math.hypot(dx, dy)
                px = x if corner in (0, 3) else size - 1 - x
                if dist > r:
                    col = outer_rgb
                elif line_rgb is not None and dist >= r - 1:
                    col = line_rgb
                else:
                    col = fill_rgb
                idx = (py * size + px) * 4
                ras.buf[idx] = col[0]
                ras.buf[idx + 1] = col[1]
                ras.buf[idx + 2] = col[2]
                ras.buf[idx + 3] = 255.0
        return tk.PhotoImage(data=_b64(ras.to_png_bytes()))
    return _cached("rc2_%d_%s_%s_%s_%d" % (radius, fill, outer_bg, outline or "", corner), make)


def _parent_bg(w: Any) -> str:
    parent = getattr(w, "master", None)
    if parent is not None:
        try:
            # 用基类 cget 绕过复合控件（如 FlatButton）自定义的 cget 转发。
            value = str(tk.Widget.cget(parent, "bg") or "")
            if value.startswith("#"):
                return value
        except Exception:
            pass
    try:
        return str(w.cget("bg") or CARD)
    except Exception:
        return CARD


def _int_opt(w: Any, opt: str, default: int = 0) -> int:
    """安全读取像素型配置：Tkinter 有时返回 _tkinter.Tcl_Obj，直接 int() 会抛 TypeError。"""
    try:
        return int(w.tk.getint(w.tk.call("winfo", "pixels", w._w, str(w.cget(opt)))))
    except Exception:
        return default


def _round_apply(w: Any) -> None:
    info = getattr(w, "_round_cfg", None)
    if not info:
        return
    outer = info.get("outer_bg") or _parent_bg(w)
    try:
        outline = str(w.cget("highlightbackground") or "") if info.get("sync_highlight") else info.get("outline")
    except Exception:
        outline = info.get("outline")
    if outline and not str(outline).startswith("#"):
        outline = None
    info["_cur_outline"] = outline or None
    try:
        fill = str(w.cget("bg") or CARD)
    except Exception:
        fill = CARD
    padx, pady = _int_opt(w, "padx"), _int_opt(w, "pady")
    h = w.winfo_height() or w.winfo_reqheight() or 28
    r_cfg = info.get("radius", 10)
    r = max(2, (h // 2) if r_cfg == "pill" else min(int(r_cfg), max(2, h // 2)))
    if padx > 0 and not isinstance(w, tk.Button):
        r = max(2, min(r, padx))
    bd, hl = _int_opt(w, "bd"), _int_opt(w, "highlightthickness")
    is_btn = isinstance(w, tk.Button)
    # Tk place 相对内部内容区原点定位：Frame 扣 bd+hl+padx/pady，Button 扣 bd+hl+1。补偿后贴住外框像素。
    sx = bd + hl + (1 if is_btn else padx)
    sy = bd + hl + (1 if is_btn else pady)
    if outline and len(info["edges"]) < 4:
        for _i in range(4 - len(info["edges"])):
            e = tk.Frame(w, bd=0, highlightthickness=0, takefocus=0)
            e._is_round_part = True
            info["edges"].append(e)
    if (info.get("r") != r or info.get("outer") != outer or info.get("line") != outline
            or info.get("fill") != fill or info.get("sx") != sx or info.get("sy") != sy
            or not info.get("placed")):
        info.update(r=r, outer=outer, line=outline, fill=fill, sx=sx, sy=sy, placed=True)
        places = [
            dict(x=0 - sx, y=0 - sy, width=r, height=r),
            dict(relx=1.0, x=-r + sx, y=0 - sy, width=r, height=r),
            dict(relx=1.0, x=-r + sx, rely=1.0, y=-r + sy, width=r, height=r),
            dict(x=0 - sx, rely=1.0, y=-r + sy, width=r, height=r),
        ]
        edge_places = [
            dict(x=r - sx, y=0 - sy, relwidth=1.0, width=-2 * r + 2 * sx, height=1),
            dict(x=r - sx, rely=1.0, y=-1 + sy, relwidth=1.0, width=-2 * r + 2 * sx, height=1),
            dict(x=0 - sx, y=r - sy, width=1, relheight=1.0, height=-2 * r + 2 * sy),
            dict(relx=1.0, x=-1 + sx, y=r - sy, width=1, relheight=1.0, height=-2 * r + 2 * sy),
        ]
        for i, corner in enumerate(info["corners"]):
            try:
                corner._img = _corner_photo(r, fill, outer, outline, i)
                tk.Label.configure(corner, bg=outer, image=corner._img)
                corner.place(**places[i])
            except Exception:
                pass
        for i, edge in enumerate(info["edges"]):
            try:
                if outline and i < len(edge_places):
                    tk.Frame.configure(edge, bg=outline)
                    edge.place(**edge_places[i])
                else:
                    edge.place_forget()
            except Exception:
                pass
        # 位置与图片刚更新过才置顶；无变化时避免每帧 16 次 Tcl 调用。
        for part in info["corners"] + info["edges"]:
            try:
                if part.winfo_manager():
                    part.tk.call("raise", part._w)
            except Exception:
                pass


def _round_event(w: Any) -> None:
    try:
        _round_apply(w)
    except Exception:
        pass


def roundify(w: Any, radius: Any = _ROUND_KEEP, outline: Any = _ROUND_KEEP,
             outer_bg: Any = _ROUND_KEEP, sync_highlight: Any = _ROUND_KEEP) -> Any:
    """给现有 Tk 控件套上抗锯齿圆角外观（四角贴实色圆角图，不改子控件排版与控件类型）。"""
    info = getattr(w, "_round_cfg", None)
    keys = ("radius", "outline", "outer_bg", "sync_highlight")
    vals = (radius, outline, outer_bg, sync_highlight)
    if info is None:
        try:
            has_hl = _int_opt(w, "highlightthickness") > 0
        except Exception:
            has_hl = False
        info = {"radius": 10, "outline": None, "outer_bg": None, "sync_highlight": has_hl}
        for key, val in zip(keys, vals):
            if val is not _ROUND_KEEP:
                info[key] = val
        w._round_cfg = info
        if isinstance(w, tk.Button) and info["radius"] != "pill":
            try:
                need_pad = int(info["radius"]) + 1
                if _int_opt(w, "padx") < need_pad:
                    w.configure(padx=need_pad)
            except Exception:
                pass
        corners, edges = [], []
        for _i in range(4):
            c = tk.Label(w, bd=0, highlightthickness=0, takefocus=0, cursor="arrow")
            c._is_round_part = True
            corners.append(c)
            # 只有描边才需要四条边，无边框控件少建 4 个子控件，侧栏刷新更快。
            if info.get("outline"):
                e = tk.Frame(w, bd=0, highlightthickness=0, takefocus=0)
                e._is_round_part = True
                edges.append(e)
        info["corners"], info["edges"] = corners, edges
        try:
            tk.Widget.configure(w, highlightthickness=0, bd=0)
        except Exception:
            pass
        orig_configure = w.configure

        def configure(cnf: Any = None, **kw: Any) -> Any:
            res = orig_configure(cnf, **kw)
            merged = dict(cnf or {}) if isinstance(cnf, dict) else {}
            merged.update(kw)
            if "highlightthickness" in merged:
                try:
                    w.tk.call(w._w, "configure", "-highlightthickness", 0)
                except Exception:
                    pass
            # 改文字颜色、命令等不影响圆角参数；尺寸变化由 <Configure> 事件处理。
            if any(k in merged for k in _ROUND_CFG_KEYS):
                _round_apply(w)
            return res

        w.configure = configure  # type: ignore[assignment]
        w.config = configure  # type: ignore[assignment]

        def _round_cb(event: Any) -> None:
            _round_event(w)

        def _round_idle() -> None:
            _round_event(w)

        # 鼠标进出时悬停逻辑会改 bg 走上面的 configure，无需重复绑定重绘。
        for seq in ("<Configure>", "<Map>"):
            w.bind(seq, _round_cb, add="+")
        w.after_idle(_round_idle)
    else:
        for key, val in zip(keys, vals):
            if val is not _ROUND_KEEP:
                info[key] = val
    _round_apply(w)
    return w


def set_round_outline(w: Any, color: Optional[str]) -> None:
    """手动更新圆角描边颜色（替代 highlightbackground 改色）。"""
    info = getattr(w, "_round_cfg", None)
    if info is None:
        return
    info["sync_highlight"] = False
    info["outline"] = color or None
    _round_apply(w)


def round_part(w: Any) -> bool:
    return bool(getattr(w, "_is_round_part", False))


def auto_round(root: Any) -> None:
    """把容器内尚未圆角化的直角按钮、带 highlight 边框的卡片/输入框统一变圆角。幂等。"""
    def visit(w: Any) -> None:
        if round_part(w) or getattr(w, "_round_internal", False) or getattr(w, "_capsule_owner", None) is not None:
            return
        if isinstance(w, (tk.Button, tk.Frame, tk.Label, tk.Entry)):
            try:
                if isinstance(w, tk.Button):
                    if not hasattr(w, "_switch_enabled"):
                        if getattr(w, "_round_cfg", None) is None:
                            roundify(w, radius=9)
                        else:
                            _round_apply(w)
                elif _int_opt(w, "highlightthickness") > 0 or getattr(w, "_round_cfg", None) is not None:
                    if getattr(w, "_round_cfg", None) is None:
                        roundify(w, radius=11, sync_highlight=True)
                    else:
                        _round_apply(w)
            except Exception:
                pass
        try:
            children = w.winfo_children()
        except Exception:
            return
        for child in children:
            visit(child)
    visit(root)


def skill_pill(parent, label, remove=None, manage=None):
    """用两个圆头包住文字，保留原生按钮的点击和键盘行为。"""
    chip = tk.Frame(parent, bg=BLUE_BG)
    for side in ("left", "right"):
        cap = tk.Canvas(chip, width=10, height=26, borderwidth=0, highlightthickness=0,
                        bg=CARD if remove else BG)
        cap.pack(side=side, fill="y")
        def draw(event=None, c=cap, left=side == "left"):
            h = c.winfo_height()
            c.delete("all")
            x = 0 if left else 10 - h
            c.create_oval(x, 0, x + h, h, outline="", fill=BLUE_BG)
        cap.bind("<Configure>", draw)
        cap._pill_redraw = draw
    if remove:
        tk.Button(chip, text="×", command=remove, font=FONT, relief="flat", bd=0,
                  bg=BLUE_BG, activebackground=BLUE_BG, activeforeground=INK,
                  fg=BLUE, takefocus=False, padx=4, pady=0, cursor="hand2").pack(side="right")
    text = tk.Label(chip, text="技能 · " + label, bg=BLUE_BG, fg=BLUE, font=FONT_SMALL, bd=0,
                    padx=3, wraplength=0 if remove else 320)
    text.pack(side="left")
    if manage:
        text.configure(cursor="hand2")
        text.bind("<Button-1>", lambda e: manage())
    return chip


class FlatButton(tk.Frame):
    """圆角按钮，外层与父背景融为一体，避免 Windows 默认虚线焦点框。"""

    def __init__(self, parent: Any, text: str, command: Callable[[], Any],
                 bg: Optional[str] = None, fg: Any = None, hover_bg: Optional[str] = None,
                 border: Optional[str] = None, hover_border: Optional[str] = None,
                 font: Any = FONT_SMALL, padx: int = 10, pady: int = 4,
                 active_fg: Optional[str] = None, icon: Optional[Any] = None,
                 radius: Any = 9, anchor: str = "center"):
        bg = bg or CARD
        fg = fg or INK
        hover_bg = hover_bg or FIELD_BG
        outer = _parent_bg(parent)
        self._radius = radius
        tk.Frame.__init__(self, parent, bg=outer, padx=0, pady=0,
                         cursor="hand2", highlightthickness=0, bd=0)
        self._bg = bg
        self._hover_bg = hover_bg
        self._border = border
        self._hover_border = hover_border
        label = ("  " + text) if (icon is not None and text) else text
        self._btn = tk.Button(
            self, text=label, command=command, font=font, bg=bg, fg=fg,
            activebackground=hover_bg, activeforeground=active_fg or fg,
            relief="flat", bd=0, cursor="hand2", padx=padx, pady=pady,
            highlightthickness=0, takefocus=0, anchor=anchor)
        if icon is not None:
            self._btn.configure(image=icon, compound="left")
        self._btn.pack(fill="both", expand=True)
        self._round_internal = True
        roundify(self._btn, radius=radius, outline=border)
        for w in (self, self._btn):
            w.bind("<Enter>", self._enter)
            w.bind("<Leave>", self._leave)
        self.bind("<Button-1>", lambda e: self._btn.invoke())

    def _enter(self, event: Any = None) -> None:
        if str(self._btn.cget("state")) != "disabled":
            self._btn.configure(bg=self._hover_bg)
            set_round_outline(self._btn, self._hover_border or self._border)

    def _leave(self, event: Any = None) -> None:
        self._btn.configure(bg=self._bg)
        set_round_outline(self._btn, self._border)

    def configure(self, cnf: Any = None, **kw: Any) -> Any:
        merged = dict(cnf or {}) if isinstance(cnf, dict) else {}
        merged.update(kw)
        if "border" in merged and merged["border"] is not None:
            self._border = merged.pop("border")
            set_round_outline(self._btn, self._border)
        res = self._btn.configure(merged) if merged else None
        _round_apply(self._btn)
        return res

    config = configure

    def cget(self, key: str) -> Any:
        return self._btn.cget(key)

    def invoke(self) -> Any:
        return self._btn.invoke()

    def focus_set(self) -> None:
        self._btn.focus_set()


def flat_button(parent: Any, text: str, command: Callable[[], Any],
                bg: Optional[str] = None, fg: Any = None, hover_bg: Optional[str] = None,
                border: Optional[str] = None, hover_border: Optional[str] = None,
                font: Any = FONT_SMALL, padx: int = 10, pady: int = 4,
                active_fg: Optional[str] = None, icon: Optional[Any] = None,
                anchor: str = "center") -> Any:
    return FlatButton(parent, text, command, bg=bg, fg=fg, hover_bg=hover_bg,
                      border=border, hover_border=hover_border, font=font,
                      padx=padx, pady=pady, active_fg=active_fg, icon=icon,
                      anchor=anchor)


def settings_button(parent, text, command, primary=False):
    return flat_button(parent, text, command, bg=BLUE if primary else CARD,
                       fg="#FFFFFF" if primary else INK, border=BLUE if primary else LINE,
                       hover_bg=BLUE_HOVER if primary else FIELD_BG, padx=14, pady=6)


_SEND_SVG = (
    "M16.5364 10.1636C16.8879 10.5151 16.8879 11.0849 16.5364 11.4364"
    "C16.1849 11.7879 15.6151 11.7879 15.2636 11.4364L12.9 9.07281V17.1"
    "C12.9 17.597 12.4971 18 12 18C11.503 18 11.1 17.597 11.1 17.1V9.07281"
    "L8.73641 11.4364C8.38494 11.7879 7.81509 11.7879 7.46362 11.4364"
    "C7.11214 11.0849 7.11214 10.5151 7.46362 10.1636L11.3636 6.2636"
    "C11.7151 5.91211 12.2849 5.91211 12.6364 6.2636L16.5364 10.1636Z"
)
_STOP_SVG = (
    "M7.78027 8.90405C7.5 9.45411 7.5 10.1742 7.5 11.6144V12.3856"
    "C7.5 13.8258 7.5 14.5459 7.78027 15.096C8.02681 15.5798 8.42019 15.9732 8.90405 16.2197"
    "C9.45411 16.5 10.1742 16.5 11.6144 16.5H12.3856C13.8258 16.5 14.5459 16.5 15.096 16.2197"
    "C15.5798 15.9732 15.9732 15.5798 16.2197 15.096C16.5 14.5459 16.5 13.8258 16.5 12.3856V11.6144"
    "C16.5 10.1742 16.5 9.45411 16.2197 8.90405C15.9732 8.42019 15.5798 8.02681 15.096 7.78027"
    "C14.5459 7.5 13.8258 7.5 12.3856 7.5H11.6144C10.1742 7.5 9.45411 7.5 8.90405 7.78027"
    "C8.42019 8.02681 8.02681 8.42019 7.78027 8.90405Z"
)


def _svg_points(d: str, scale: float, ox: float, oy: float) -> List[Tuple[float, float]]:
    """把源码 SVG path（M/L/H/V/C/Z 绝对命令）转成多边形顶点并映射到画布坐标。"""
    tokens = re.findall(r"[MLHVCZmlhvcz]|-?\d+(?:\.\d+)?", d)
    pts: List[Tuple[float, float]] = []
    i = 0
    x = y = sx = sy = 0.0
    cmd = ""
    while i < len(tokens):
        t = tokens[i]
        if t.isalpha():
            cmd = t
            i += 1
            if cmd in ("Z", "z"):
                continue
        if cmd == "M":
            x, y = float(tokens[i]), float(tokens[i + 1])
            i += 2
            sx, sy = x, y
            pts.append((ox + x * scale, oy + y * scale))
            cmd = "L"
        elif cmd == "L":
            x, y = float(tokens[i]), float(tokens[i + 1])
            i += 2
            pts.append((ox + x * scale, oy + y * scale))
        elif cmd == "V":
            y = float(tokens[i])
            i += 1
            pts.append((ox + x * scale, oy + y * scale))
        elif cmd == "H":
            x = float(tokens[i])
            i += 1
            pts.append((ox + x * scale, oy + y * scale))
        elif cmd == "C":
            x1, y1, x2, y2, ex, ey = (float(tokens[i + k]) for k in range(6))
            i += 6
            bx, by = x, y
            for step in range(1, 11):
                u = step / 10.0
                mu = 1.0 - u
                px = mu ** 3 * bx + 3 * mu ** 2 * u * x1 + 3 * mu * u ** 2 * x2 + u ** 3 * ex
                py = mu ** 3 * by + 3 * mu ** 2 * u * y1 + 3 * mu * u ** 2 * y2 + u ** 3 * ey
                pts.append((ox + px * scale, oy + py * scale))
            x, y = ex, ey
        else:
            i += 1
    return pts


def _mix_rgb(bg_hex: str, fg_rgb: Tuple[int, int, int], alpha: float) -> Tuple[int, int, int]:
    br, bg_c, bb = _hex_rgb(bg_hex)
    return tuple(int(round(br + (fg - br) * alpha)) for br, fg in zip((br, bg_c, bb), fg_rgb))


def _composer_btn_image(kind: str, disabled: bool, hover: bool, pressed: bool,
                        armed: bool, card_bg: str) -> Any:
    """生成 Kimi Code 同款 32px 圆形按钮 PNG：源码色值 + scale(.92) 按压反馈。"""
    mode = current_mode()
    rgb_of = _hex_rgb
    if kind == "stop":
        danger_hex = "#f85149" if mode == MODE_DARK else "#c0392b"
        if armed and not disabled:
            bg_hex = ("#%02x%02x%02x" % _mix_rgb(card_bg, rgb_of(danger_hex), 0.14)
                      if mode == MODE_DARK else "#fbeaea")
            key = "round_btn_stop_armed_%s_%s" % (bg_hex, "p" if pressed else "n")

            def make_armed():
                ras = _Raster(32 * 4)
                rad = 15.5 * 4 * (0.92 if pressed else 1.0)
                ras.circle(64, 64, rad, None, rgb_of(bg_hex))
                return tk.PhotoImage(data=_b64(ras.to_png_bytes()))
            return _cached(key, make_armed)
        # 正常圆底 subtle（5%），悬停变红底白方块。
        normal_bg = _mix_rgb(card_bg, (255, 255, 255) if mode == MODE_DARK else (0, 0, 0), 0.05)
        icon_rgb = _mix_rgb("#%02x%02x%02x" % normal_bg, rgb_of(danger_hex), 0.72)
        if disabled:
            bg_rgb = normal_bg
            icon_rgb = _mix_rgb(card_bg, rgb_of(danger_hex), 0.38)
        elif hover or pressed:
            bg_rgb = rgb_of(danger_hex)
            icon_rgb = (255, 255, 255)
        else:
            bg_rgb = normal_bg
        svg, scale = _STOP_SVG, 28.0 / 24.0
        key_bg, key_icon = "#%02x%02x%02x" % bg_rgb, "#%02x%02x%02x" % icon_rgb
    else:
        if mode == MODE_DARK:
            normal_bg = _mix_rgb(card_bg, (255, 255, 255), 0.84)
            hover_bg = _mix_rgb(card_bg, (255, 255, 255), 0.848)
            normal_icon = rgb_of("#1f1f1f")
            dis_bg = _mix_rgb(card_bg, (255, 255, 255), 0.10)
            dis_icon = _mix_rgb(card_bg, (255, 255, 255), 0.28)
        else:
            normal_bg, hover_bg = rgb_of("#262626"), rgb_of("#252525")
            normal_icon = (255, 255, 255)
            dis_bg = _mix_rgb(card_bg, (0, 0, 0), 0.05)
            dis_icon = _mix_rgb(card_bg, (0, 0, 0), 0.27)
        bg_rgb = dis_bg if disabled else (hover_bg if hover else normal_bg)
        icon_rgb = dis_icon if disabled else normal_icon
        svg, scale = _SEND_SVG, 28.0 / 24.0
        key_bg, key_icon = "#%02x%02x%02x" % bg_rgb, "#%02x%02x%02x" % icon_rgb

    factor = 0.92 if (pressed and not disabled) else 1.0
    key = "composer_btn_%s_%s_%s_%.2f" % (kind, key_bg, key_icon, factor)

    def make():
        ras = _Raster(32 * 4)
        rad = 15.5 * 4 * factor
        ras.circle(64, 64, rad, None, rgb_of(key_bg))
        # SVG 映射到 28x28 图标区（居中偏移 2px），再整体应用缩放系数。
        sc = scale * 4 * factor
        origin = 64 - 12.0 * sc  # viewBox 24x24 的中心(12,12)对齐画布中心(64,64)
        pts = _svg_points(svg, sc, origin, origin)
        ras.polygon(pts, rgb_of(key_icon))
        return tk.PhotoImage(data=_b64(ras.to_png_bytes()))
    return _cached(key, make)


class RoundActionButton(tk.Button):
    """Kimi Code 源码风格的圆形发送/停止按钮（纯图标，悬停/按压缩小/禁用/ESC确认态）。"""

    def __init__(self, parent: Any, kind: str = "send", command: Optional[Callable[[], Any]] = None):
        self._kind = kind
        self._armed = False
        self._hover = False
        self._pressed = False
        self._round_internal = True  # 避免 auto_round 再给圆形按钮贴方角贴图
        bg = _parent_bg(parent)
        tk.Button.__init__(self, parent, text="", width=32, height=32,
                           relief="flat", bd=0, highlightthickness=0, cursor="hand2",
                           bg=bg, activebackground=bg, padx=0, pady=0, command=command)
        for seq, cb in (("<Enter>", self._on_enter), ("<Leave>", self._on_leave),
                        ("<ButtonPress-1>", self._on_press), ("<ButtonRelease-1>", self._on_release)):
            self.bind(seq, cb, add="+")
        self._update_visual()

    def _on_enter(self, event: Any = None) -> None:
        self._hover = True
        self._update_visual()

    def _on_leave(self, event: Any = None) -> None:
        self._hover = False
        self._pressed = False
        self._update_visual()

    def _on_press(self, event: Any = None) -> None:
        if str(tk.Button.cget(self, "state")) != "disabled":
            self._pressed = True
            self._update_visual()

    def _on_release(self, event: Any = None) -> None:
        self._pressed = False
        self._update_visual()

    def set_armed(self, armed: bool) -> None:
        if self._armed != bool(armed):
            self._armed = bool(armed)
            self._update_visual()

    def configure(self, cnf: Any = None, **kw: Any) -> Any:
        res = tk.Button.configure(self, cnf, **kw) if (cnf or kw) else tk.Button.configure(self)
        self._update_visual()
        return res

    config = configure

    def _update_visual(self) -> None:
        disabled = str(tk.Button.cget(self, "state")) == "disabled"
        card_bg = _parent_bg(self)
        if tk.Widget.cget(self, "bg").lower() != card_bg.lower():
            tk.Button.configure(self, bg=card_bg, activebackground=card_bg)
        armed = bool(getattr(self, "_armed", False))
        img = _composer_btn_image(self._kind, disabled, self._hover, self._pressed, armed, card_bg)
        kw: Dict[str, Any] = {"image": img, "cursor": ("arrow" if disabled else "hand2")}
        if self._kind == "stop" and armed and not disabled:
            danger = "#f85149" if current_mode() == MODE_DARK else "#c0392b"
            kw.update(text="ESC", compound="center", fg=danger, font=(FONT_NAME, 8, "bold"))
        else:
            kw.update(text="")
        tk.Button.configure(self, **kw)


def settings_check(parent, text, variable, command, bold=False):
    # Windows 原生勾号会继承文字颜色，深色主题下白框白勾看不清。
    def mark(state):
        def make():
            raster = _Raster(72)
            color = _hex_rgb(BLUE if state else MUTED)
            box = [(18, 18), (54, 18), (54, 54), (18, 54)]
            raster.polyline(box, 28, color, closed=True)
            raster.polygon(box, color if state else _hex_rgb(CARD))
            if state:
                points = [(18, 36), (31, 49), (54, 23)] if state == 1 else [(19, 36), (53, 36)]
                raster.polyline(points, 8, (255, 255, 255))
            else:
                raster.polyline(box, 16, _hex_rgb(CARD), closed=True)
            return tk.PhotoImage(data=_b64(raster.to_png_bytes()))
        return _cached("settings_check_%s_%s" % (_MODE, state), make)

    return tk.Checkbutton(parent, text=text, variable=variable, command=command,
                          indicatoron=False, image=mark(0), selectimage=mark(1),
                          tristateimage=mark(2), tristatevalue=2, compound="left",
                          anchor="w", justify="left", font=FONT_SMALL_BOLD if bold else FONT_SMALL,
                          bg=CARD, selectcolor=CARD, fg=INK, activeforeground=INK,
                          activebackground=FIELD_BG, disabledforeground=MUTED,
                          bd=0, relief="flat", offrelief="flat", cursor="hand2",
                          highlightthickness=1, highlightbackground=CARD, highlightcolor=BLUE,
                          padx=7, pady=4)


def _switch_image(enabled: bool) -> Any:
    def make():
        raster = _Raster(36 * 4)
        raster.line(44, 72, 100, 72, 72, _hex_rgb(BLUE if enabled else FAINT))
        raster.circle(100 if enabled else 44, 72, 27, None, (255, 255, 255))
        return tk.PhotoImage(data=_b64(raster.to_png_bytes()))
    return _cached("switch_%s_%s" % (_MODE, str(enabled)), make)


def settings_switch(parent, enabled, command):
    btn = tk.Button(parent, image=_switch_image(bool(enabled)), text="",
                    command=command, relief="flat", bd=0, highlightthickness=0,
                    bg=CARD, activebackground=CARD, cursor="hand2", padx=2, pady=0)
    btn._switch_enabled = bool(enabled)
    return btn


class BorderedField(object):
    """细边框输入框容器，聚焦时外框变品牌色。"""

    def __init__(self, parent: Any, textvariable: Any, width: int = 20, show: str = "",
                 font: Any = FONT, bg: Optional[str] = None):
        bg = bg or CARD
        self.frame = tk.Frame(parent, bg=bg, highlightthickness=1,
                              highlightbackground=LINE, highlightcolor=BLUE)
        self.frame._bordered_field = self
        self.entry = tk.Entry(self.frame, textvariable=textvariable, width=width,
                              show=show, font=font, bg=bg, fg=INK, relief="flat",
                              bd=0, highlightthickness=0, insertbackground=BLUE)
        self.entry.pack(fill="x", expand=True, padx=10, pady=7)
        roundify(self.frame, radius=10, outline=LINE, outer_bg=_parent_bg(self.frame), sync_highlight=False)
        self.entry.bind("<FocusIn>", lambda e: set_round_outline(self.frame, BLUE))
        self.entry.bind("<FocusOut>", lambda e: set_round_outline(self.frame, LINE))


def _watch_popup(root, popup):
    # Python 3.7 按 ID 解绑也会删掉同类事件。每个窗口只注册一个分发器。
    if not hasattr(root, "_active_popup"):
        def outside(event):
            active = root._active_popup
            if active is not None:
                active._outside(event)
        root.bind("<ButtonPress-1>", outside, add="+")
    elif root._active_popup is not None and root._active_popup is not popup:
        root._active_popup.close()
    root._active_popup = popup


class CapsulePicker(object):
    """替代 ttk.Combobox 外观的现代下拉胶囊；底层 Combobox 仍保留用于状态与测试。"""

    def __init__(self, parent: Any, combobox: Any, label_fn: Callable[[str], str],
                 item_fn: Optional[Callable[[], Sequence[Tuple[str, int]]]] = None,
                 on_change: Optional[Callable[[int], Any]] = None,
                 icon_kind: Optional[str] = None, bg: Optional[str] = None,
                 hover_bg: Optional[str] = None, border: Optional[str] = None, fg: Any = None,
                 font: Any = FONT_SMALL):
        bg = bg or FIELD_BG
        hover_bg = hover_bg or FIELD_BG
        border = border or LINE
        fg = fg or INK
        self.combobox = combobox
        self.label_fn = label_fn
        self.item_fn = item_fn
        self.on_change = on_change
        self.bg = bg
        self.hover_bg = hover_bg
        self.border = border
        self.fg = fg
        self.pop: Optional[Any] = None
        self._icon_kind = icon_kind
        self._root = parent.winfo_toplevel()
        self._icon = icon_image(icon_kind, fg, 15) if icon_kind else None
        outer = _parent_bg(parent)
        self.wrap = tk.Frame(parent, bg=outer, padx=0, pady=0, cursor="hand2",
                             highlightthickness=0, bd=0)
        self.wrap._capsule_owner = self
        self.wrap._round_internal = True
        self.btn = tk.Button(self.wrap, text="", font=font, bg=bg, fg=fg,
                             activebackground=hover_bg, activeforeground=fg,
                             relief="flat", bd=0, cursor="hand2", padx=11, pady=5,
                             highlightthickness=0, anchor="w", command=self.toggle)
        self.btn.pack(fill="both", expand=True)
        self._hover_border = border
        if self._icon is not None:
            self.btn.configure(image=self._icon, compound="left")
        roundify(self.btn, radius="pill", outline=border)
        for w in (self.wrap, self.btn):
            w.bind("<Enter>", self._enter)
            w.bind("<Leave>", self._leave)
        self.wrap.bind("<Button-1>", lambda e: self.toggle())

    def _enter(self, event: Any = None) -> None:
        if str(self.combobox.cget("state")) != "disabled":
            self.btn.configure(bg=self.hover_bg)
            set_round_outline(self.btn, BLUE)

    def _leave(self, event: Any = None) -> None:
        self.btn.configure(bg=self.bg)
        set_round_outline(self.btn, self.border)

    def sync(self, text: Optional[str] = None) -> None:
        try:
            label = text if text is not None else self.label_fn(str(self.combobox.get()))
            self.btn.configure(text=("  " if self._icon else "") + label + "  ▾")
        except Exception:
            pass

    def toggle(self) -> None:
        if self.pop is not None:
            self.close()
        else:
            self.open()

    def open(self) -> None:
        if str(self.combobox.cget("state")) == "disabled":
            return
        self.close()
        values = list(self.combobox.cget("values") or [])
        if self.item_fn is not None:
            pairs = list(self.item_fn())
        else:
            pairs = [(str(v), i) for i, v in enumerate(values)]
        if not pairs:
            return
        cur_idx = self.combobox.current()
        pop = tk.Toplevel(self.btn.winfo_toplevel())
        self.pop = pop
        pop.overrideredirect(True)
        try:
            pop.attributes("-topmost", True)
        except Exception:
            pass
        pop.configure(bg=CARD, highlightthickness=1, highlightbackground=LINE)
        inner = tk.Frame(pop, bg=CARD, padx=4, pady=4)
        inner.pack(fill="both", expand=True)
        for label, idx in pairs:
            selected = idx == cur_idx
            row_bg = CARD
            row = tk.Frame(inner, bg=row_bg, cursor="hand2")
            row.pack(fill="x")
            mark = tk.Label(row, text="✓" if selected else "", font=FONT_SMALL_BOLD,
                            bg=row_bg, fg=BLUE, width=2)
            mark.pack(side="left")
            text_lbl = tk.Label(row, text=label, font=FONT_SMALL_BOLD if selected else FONT_SMALL,
                                bg=row_bg, fg=BLUE if selected else INK, anchor="w",
                                justify="left", pady=6)
            text_lbl.pack(side="left", fill="x", expand=True, padx=(0, 14))
            widgets = (row, mark, text_lbl)

            def choose(event: Any = None, i=idx) -> None:
                self._choose(i)
                return "break"

            def enter(event: Any = None, ws=widgets) -> None:
                for w in ws:
                    w.configure(bg=FIELD_BG)

            def leave(event: Any = None, ws=widgets) -> None:
                for w in ws:
                    w.configure(bg=row_bg)

            roundify(row, radius=7)
            for w in widgets:
                w.bind("<Button-1>", choose)
                w.bind("<Enter>", enter)
                w.bind("<Leave>", leave)

        pop.update_idletasks()
        btn_w = self.btn.winfo_width()
        pw = max(btn_w, pop.winfo_reqwidth())
        ph = pop.winfo_reqheight()
        x = self.btn.winfo_rootx()
        y = self.btn.winfo_rooty() + self.btn.winfo_height() + 5
        screen_h = pop.winfo_screenheight()
        screen_w = pop.winfo_screenwidth()
        if y + ph > screen_h - 12:
            y = max(4, self.btn.winfo_rooty() - ph - 5)
        if x + pw > screen_w - 8:
            x = max(4, screen_w - pw - 8)
        pop.geometry("%dx%d+%d+%d" % (pw, ph, max(4, x), y))

        _watch_popup(self._root, self)
        pop.bind("<Escape>", lambda e: self.close())

    def _outside(self, event: Any) -> None:
        pop = self.pop
        if pop is None:
            return
        w = str(event.widget)
        if w in (str(self.btn), str(self.wrap)) or w == str(pop) or w.startswith(str(pop) + "."):
            return
        self.close()

    def _choose(self, idx: int) -> None:
        self.close()
        try:
            self.combobox.current(idx)
        except Exception:
            pass
        self.sync()
        if self.on_change is not None:
            self.on_change(idx)

    def close(self) -> None:
        pop = self.pop
        self.pop = None
        if getattr(self._root, "_active_popup", None) is self:
            self._root._active_popup = None
        if pop is not None:
            try:
                pop.destroy()
            except Exception:
                pass


class ActionMenu(object):
    """跟随主题的悬浮操作菜单；items 为 [(icon_kind_or_None, text, hint, command)] 或 'sep'。"""

    def __init__(self, owner: Any, items: Sequence[Any]):
        self.owner = owner
        self.root = owner.winfo_toplevel()
        self.items = items
        self.pop: Optional[Any] = None
        self._imgs: List[Any] = []
        self._close_other()

    def _close_other(self) -> None:
        existing = getattr(self.root, "_action_menu", None)
        if existing is not None and existing is not self:
            try:
                existing.close()
            except Exception:
                pass
        self.root._action_menu = self

    def open(self, x: int, y: int, min_width: int = 190, align_right: bool = False) -> None:
        pop = tk.Toplevel(self.root)
        self.pop = pop
        pop.overrideredirect(True)
        try:
            pop.attributes("-topmost", True)
        except Exception:
            pass
        pop.configure(bg=CARD, highlightthickness=1, highlightbackground=LINE)
        inner = tk.Frame(pop, bg=CARD, padx=5, pady=5)
        inner.pack(fill="both", expand=True)
        enabled_rows = []
        selected = [None]

        def highlight(row):
            for target, _, widgets in enabled_rows:
                if target is row or target is selected[0]:
                    for widget in widgets:
                        widget.configure(bg=FIELD_BG if target is row else CARD)
            selected[0] = row

        def move(step):
            if enabled_rows:
                index = next((i for i, entry in enumerate(enabled_rows) if entry[0] is selected[0]),
                             -1 if step > 0 else 0)
                highlight(enabled_rows[(index + step) % len(enabled_rows)][0])
            return "break"

        def activate(event):
            for target, run_action, _ in enabled_rows:
                if target is selected[0]:
                    return run_action()
            return "break"

        with_icons = any(item != "sep" and item[0] for item in self.items)
        for entry in self.items:
            if entry == "sep":
                tk.Frame(inner, bg=LINE_SOFT, height=1).pack(fill="x", padx=6, pady=4)
                continue
            icon_kind, text, hint, cmd = entry
            row = tk.Frame(inner, bg=CARD, cursor="hand2" if cmd else "")
            row.pack(fill="x")
            widgets = [row]
            if icon_kind:
                img = icon_image(icon_kind, MUTED, 15)
                self._imgs.append(img)
                ic = tk.Label(row, image=img, bg=CARD)
                ic.pack(side="left", padx=(6, 8), pady=7)
                widgets.append(ic)
            else:
                spacer = tk.Frame(row, bg=CARD, width=31 if with_icons else 8)
                spacer.pack(side="left", fill="y")
                widgets.append(spacer)
            color = RED if text.startswith(("删除", "从列表移除", "退出 MiniAgent")) else INK
            if cmd is None:
                color = FAINT
            lbl = tk.Label(row, text=text, font=FONT_SMALL, bg=CARD, fg=color, anchor="w")
            lbl.pack(side="left", fill="x", expand=True, pady=7)
            widgets.append(lbl)
            if hint:
                hl = tk.Label(row, text=hint, font=FONT_SMALL, bg=CARD, fg=FAINT)
                hl.pack(side="right", pady=7, padx=(12, 8))
                widgets.append(hl)

            def run(event: Any = None, action=cmd) -> str:
                self.close()
                if action:
                    self.root.after(10, action)
                return "break"

            roundify(row, radius=7)
            if cmd is not None:
                enabled_rows.append((row, run, widgets))
                for w in widgets:
                    w.bind("<Button-1>", run)
                    w.bind("<Enter>", lambda event, target=row: highlight(target))
                    w.bind("<Leave>", lambda event: highlight(None))

        pop.bind("<Down>", lambda event: move(1))
        pop.bind("<Up>", lambda event: move(-1))
        pop.bind("<Return>", activate)
        pop.bind("<space>", activate)
        pop.update_idletasks()
        pw = max(min_width, pop.winfo_reqwidth())
        ph = pop.winfo_reqheight()
        sw, sh = pop.winfo_screenwidth(), pop.winfo_screenheight()
        if align_right:
            x += self.owner.winfo_width() - pw
            below = y + self.owner.winfo_height() + 6
            y = below if below + ph <= sh - 12 else y - ph - 6
        if x + pw > sw - 8:
            x = max(4, sw - pw - 8)
        if y + ph > sh - 12:
            y = max(4, y - ph)
        pop.geometry("%dx%d+%d+%d" % (pw, ph, max(4, x), max(4, y)))
        _watch_popup(self.root, self)
        pop.bind("<Escape>", lambda e: self.close())
        pop.bind("<FocusOut>", lambda e: self.close() if e.widget is pop else None)
        pop.focus_set()

    def _outside(self, event: Any) -> None:
        pop = self.pop
        if pop is None:
            return
        w = str(event.widget)
        if w == str(pop) or w.startswith(str(pop) + "."):
            return
        self.close()

    def close(self) -> None:
        pop = self.pop
        self.pop = None
        if getattr(self.root, "_active_popup", None) is self:
            self.root._active_popup = None
        if pop is not None:
            try:
                pop.destroy()
            except Exception:
                pass
        if getattr(self.root, "_action_menu", None) is self:
            self.root._action_menu = None



_BG_KEYS = ("SIDE_BG", "SIDE_CARD", "SIDE_HOVER", "SIDE_ACTIVE", "BG", "CARD", "CARD_RAISED",
            "BLUE", "BLUE_HOVER", "BLUE_BG", "CYAN", "CYAN_BG", "ME_BUBBLE",
            "RED", "RED_BG", "AMBER", "AMBER_BG", "GREEN", "GREEN_BG", "FIELD_BG",
            "LINE", "LINE_SOFT", "SIDE_LINE", "SIDE_ACCENT_SOFT",
            "NAV_BG", "NAV_ACTIVE", "CODE_BG", "CODE_HEADER",
            "SCROLL", "SCROLL_HOVER", "SELECT_BG", "SIDE_ACCENT")
_FG_KEYS = ("SIDE_INK", "SIDE_DIM", "SIDE_FAINT", "INK", "MUTED", "FAINT", "BLUE", "BLUE_HOVER",
            "CYAN", "ME_INK", "RED", "AMBER", "GREEN", "SIDE_ACCENT", "SIDE_ACCENT_SOFT")
_BORDER_KEYS = ("LINE", "LINE_SOFT", "SIDE_LINE", "BLUE", "BLUE_BG", "SIDE_ACCENT")


def _build_color_maps(mode: str) -> Tuple[Dict[str, str], Dict[str, str], Dict[str, str], Dict[str, str]]:
    target = PALETTES[MODE_LIGHT if mode == MODE_LIGHT else MODE_DARK]
    bg_map: Dict[str, str] = {}
    fg_map: Dict[str, str] = {}
    border_map: Dict[str, str] = {}
    for pal in (LEGACY_PALETTE, PALETTES[MODE_DARK], PALETTES[MODE_LIGHT]):
        for key in _BG_KEYS:
            bg_map[pal[key].lower()] = target[key]
        for key in _FG_KEYS:
            fg_map[pal[key].lower()] = target[key]
        for key in _BORDER_KEYS:
            border_map[pal[key].lower()] = target[key]

    extra_bg = {
        "#172B28": "CARD", "#1F3734": "LINE", "#2A4D47": "LINE", "#284742": "LINE",
        "#F0F9F6": "BLUE_BG", "#F7FAF9": "FIELD_BG", "#F2F8F6": "BLUE_BG",
        "#E4EFEB": "FIELD_BG", "#F0F8F5": "BLUE_BG", "#EEF7F5": "BLUE_BG",
        "#EAF2F0": "FIELD_BG", "#DDF3EE": "BLUE_BG", "#E1F3EF": "BLUE_BG",
        "#EAF2F0": "FIELD_BG", "#262626": "CARD", "#383838": "FIELD_BG", "#505050": "LINE",
        "#FFF7E8": "AMBER_BG", "#FFFBEB": "AMBER_BG", "#F7E2BC": "AMBER_BG", "#FDE68A": "AMBER_BG",
        "#E2F2EE": "BLUE_BG", "#D2E0DD": "LINE", "#CBE6DF": "LINE", "#C9DAD8": "LINE",
        "#F9FAFB": "BLUE_BG", "#B5CCC6": "SCROLL", "#8FB3AB": "SCROLL_HOVER",
    }
    for old, key in extra_bg.items():
        bg_map[old.lower()] = target[key]
    bg_map["#ffffff"] = target["CARD"]
    extra_fg = {
        "#0C2824": "INK", "#10332E": "INK", "#16433D": "INK", "#1D544C": "MUTED", "#2B5E57": "MUTED",
        "#476560": "MUTED", "#5B7672": "MUTED", "#45615F": "MUTED", "#213744": "INK", "#1F3330": "INK",
        "#B6CFCA": "SIDE_DIM", "#A9C4BF": "SIDE_DIM", "#D3E6E2": "SIDE_INK",
        "#DFF5F0": "INK", "#006F69": "BLUE", "#075E58": "BLUE", "#115E59": "BLUE",
        "#92400E": "AMBER", "#A56A18": "AMBER", "#B45309": "AMBER",
        "#EFEFEF": "INK", "#C6C6C6": "MUTED", "#B9B9B9": "MUTED", "#AAAAAA": "FAINT",
        "#A9322C": "RED",
    }
    for old, key in extra_fg.items():
        fg_map[old.lower()] = target[key]
    for extra in ("#B5DCD2", "#C8D9D5"):
        border_map[extra.lower()] = target["LINE"]
    # 普通前景色不动纯白（紫色主按钮上的白字），选中文字单独映射。
    fg_map.pop("#ffffff", None)
    select_fg_map = dict(fg_map)
    select_fg_map["#ffffff"] = target["SELECT_FG"]
    select_fg_map["#0b2e29"] = target["SELECT_FG"]
    return bg_map, fg_map, border_map, select_fg_map


def set_mode(mode: str) -> str:
    """只更新 ui_theme 模块色板，返回规范化后的模式名。"""
    global _MODE
    _MODE = MODE_LIGHT if mode == MODE_LIGHT else MODE_DARK
    globals().update(PALETTES[_MODE])
    return _MODE


def current_mode() -> str:
    return _MODE


def retheme_widgets(root: Any, mode: str) -> None:
    """把已存在的 Tk 控件与 Text 标签映射到新色板，不重建业务控件。"""
    mode = MODE_LIGHT if mode == MODE_LIGHT else MODE_DARK
    bg_map, fg_map, border_map, select_fg_map = _build_color_maps(mode)
    set_mode(mode)

    def mapped(value: Any, mapping: Dict[str, str]) -> Optional[str]:
        if value is None:
            return None
        return mapping.get(str(value).lower())

    def visit(w: Any) -> None:
        try:
            keys = set(w.keys())
            if isinstance(w, FlatButton):
                for attr in ("_bg", "_hover_bg"):
                    new_v = mapped(getattr(w, attr, None), bg_map)
                    if new_v:
                        setattr(w, attr, new_v)
                for attr in ("_border", "_hover_border"):
                    old_val = getattr(w, attr, None)
                    new_v = mapped(old_val, border_map) or mapped(old_val, bg_map)
                    if new_v:
                        setattr(w, attr, new_v)
            owner = getattr(w, "_capsule_owner", None)
            if owner is not None:
                for attr in ("bg", "hover_bg"):
                    new_v = mapped(getattr(owner, attr, None), bg_map)
                    if new_v:
                        setattr(owner, attr, new_v)
                for attr in ("border", "_hover_border"):
                    old_val = getattr(owner, attr, None)
                    new_v = mapped(old_val, border_map) or mapped(old_val, bg_map)
                    if new_v:
                        setattr(owner, attr, new_v)
                owner.fg = fg_map.get(str(owner.fg).lower(), owner.fg)
                if owner._icon_kind:
                    owner._icon = icon_image(owner._icon_kind, owner.fg, 15)
                    owner.btn.configure(image=owner._icon, compound="left")
                set_round_outline(owner.btn, owner.border)
                owner.sync()
            if getattr(w, "_bordered_field", None) is not None:
                w.configure(bg=CARD, highlightbackground=LINE, highlightcolor=BLUE)
                set_round_outline(w, LINE)

            for opt in ("background", "activebackground", "troughcolor", "selectbackground", "fieldbackground"):
                if opt in keys and not (opt == "background" and getattr(w, "_static_theme_preview", False)):
                    nv = mapped(w.cget(opt), bg_map)
                    if nv:
                        w.configure(**{opt: nv})
            for opt in ("fg", "foreground", "activeforeground"):
                if opt in keys:
                    nv = mapped(w.cget(opt), fg_map)
                    if nv:
                        w.configure(**{opt: nv})
            if "selectforeground" in keys:
                nv = mapped(w.cget("selectforeground"), select_fg_map)
                if nv:
                    w.configure(selectforeground=nv)
            if "insertbackground" in keys:
                w.configure(insertbackground=BLUE)
            for opt in ("highlightbackground", "highlightcolor"):
                if opt in keys:
                    nv = mapped(w.cget(opt), border_map)
                    if nv:
                        w.configure(**{opt: nv})
            if "image" in keys:
                if hasattr(w, "_switch_enabled"):
                    w.configure(image=_switch_image(bool(w._switch_enabled)), bg=CARD, activebackground=CARD)
                else:
                    meta = _ICON_META.get(str(w.cget("image") or ""))
                    if meta:
                        kind, old_color, size = meta
                        nc = fg_map.get(old_color.lower(), old_color)
                        w.configure(image=icon_image(kind, nc, size))
            if isinstance(w, ttk.Treeview) and w.cget("style") == "Report.Treeview":
                w.tag_configure("stripe", background=FIELD_BG)
            if isinstance(w, tk.Text):
                for tag in w.tag_names():
                    try:
                        tbg = w.tag_cget(tag, "background")
                        tfg = w.tag_cget(tag, "foreground")
                        opts = {}
                        nv = mapped(tbg, bg_map) if tbg else None
                        fv = mapped(tfg, fg_map) if tfg else None
                        if nv:
                            opts["background"] = nv
                        if fv:
                            opts["foreground"] = fv
                        if opts:
                            w.tag_configure(tag, **opts)
                    except tk.TclError:
                        pass
            redraw = getattr(w, "_gradient_redraw", None) or getattr(w, "_pill_redraw", None)
            if callable(redraw):
                redraw()
        except (tk.TclError, ValueError):
            pass
        try:
            children = w.winfo_children()
        except tk.TclError:
            return
        for child in children:
            visit(child)
        try:
            if isinstance(w, FlatButton):
                # 外层衬底 Frame 始终与父容器背景一致（绕过 FlatButton 自定义的 configure/cget）。
                tk.Frame.configure(w, bg=tk.Widget.cget(w.master, "bg"))
                set_round_outline(w._btn, w._border)
            elif getattr(w, "_round_cfg", None) is not None:
                _round_apply(w)
        except Exception:
            pass

    visit(root)
