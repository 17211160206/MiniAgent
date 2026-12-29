# -*- coding: utf-8 -*-
"""MiniAgent 桌面端视觉主题与自绘组件（纯标准库，兼容 Python 3.7 / Win7）。

包含：品牌色板、内嵌星芒 LOGO、矢量抗锯齿小图标、现代胶囊下拉选择器、
悬浮菜单和细边框输入框。运行时不依赖 PIL 或任何第三方库。
"""
import math
import struct
import zlib
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

import tkinter as tk

FONT_NAME = "Microsoft YaHei UI"
MONO_NAME = "Consolas"

FONT = (FONT_NAME, 10)
FONT_BOLD = (FONT_NAME, 10, "bold")
FONT_SMALL = (FONT_NAME, 9)
FONT_SMALL_BOLD = (FONT_NAME, 9, "bold")
FONT_TITLE = (FONT_NAME, 14, "bold")
FONT_SECTION = (FONT_NAME, 11, "bold")
SETTINGS_TITLE = (FONT_NAME, 12, "bold")
NAV_BG = "#EEF3F1"
NAV_ACTIVE = "#D8ECE7"

SIDE_W = 256
SIDE_BG = "#12211F"
SIDE_CARD = "#192E2B"
SIDE_HOVER = "#1E3835"
SIDE_ACTIVE = "#234842"
SIDE_INK = "#EEF8F6"
SIDE_DIM = "#9DBBB5"
SIDE_FAINT = "#66857F"
SIDE_LINE = "#1F3734"
SIDE_ACCENT = "#2DD4BF"
SIDE_ACCENT_SOFT = "#5EEAD4"

BG = "#F5F8F7"
CARD = "#FFFFFF"
INK = "#132826"
MUTED = "#5B7370"
FAINT = "#8BA29E"
BLUE = "#0F766E"
BLUE_HOVER = "#0B5D57"
BLUE_SOFT_HOVER = "#075E58"
BLUE_BG = "#E4F5F1"
ME_BUBBLE = "#D8F0EA"
ME_INK = "#0E3B34"
RED = "#D64541"
RED_BG = "#FDECEA"
LINE = "#DCE7E4"
LINE_SOFT = "#E8F0EE"
FIELD_BG = "#F2F6F5"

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
    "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"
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


def logo_image(size: int = 32) -> Any:
    def make() -> Any:
        base = tk.PhotoImage(data=_LOGO_32 if size <= 32 else _LOGO_64)
        if size == 16:
            return base.subsample(2, 2)
        if size not in (32, 64):
            factor = max(1, base.width() // size)
            return base.subsample(factor, factor)
        return base
    return _cached("logo_%d" % size, make)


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


def icon_image(kind: str, color: str, size: int = 16) -> Any:
    def make() -> Any:
        ras = _Raster(size * 4)
        col = _hex_rgb(color)
        _draw_icon(ras, kind)
        for i in range(0, len(ras.buf), 4):
            if ras.buf[i + 3] > 0:
                ras.buf[i], ras.buf[i + 1], ras.buf[i + 2] = col[0], col[1], col[2]
        return tk.PhotoImage(data=_b64(ras.to_png_bytes()))
    return _cached("icon_%s_%s_%d" % (kind, color, size), make)


def _b64(data: bytes) -> str:
    import base64
    return base64.b64encode(data).decode("ascii")


class FlatButton(tk.Frame):
    """外层 1px 实线边框 + 内层扁平 Button，规避 Windows 虚线焦点框。"""

    def __init__(self, parent: Any, text: str, command: Callable[[], Any],
                 bg: str = CARD, fg: Any = INK, hover_bg: Any = FIELD_BG,
                 border: Optional[str] = None, hover_border: Optional[str] = None,
                 font: Any = FONT_SMALL, padx: int = 10, pady: int = 4,
                 active_fg: Optional[str] = None, icon: Optional[Any] = None):
        has_border = bool(border)
        tk.Frame.__init__(self, parent, bg=border or bg,
                         padx=1 if has_border else 0, pady=1 if has_border else 0,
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
            highlightthickness=0, takefocus=0)
        if icon is not None:
            self._btn.configure(image=icon, compound="left")
        self._btn.pack(fill="both", expand=True)
        for w in (self, self._btn):
            w.bind("<Enter>", self._enter)
            w.bind("<Leave>", self._leave)
        self.bind("<Button-1>", lambda e: self._btn.invoke())

    def _enter(self, event: Any = None) -> None:
        if str(self._btn.cget("state")) != "disabled":
            tk.Frame.configure(self, bg=self._hover_border or self._hover_bg or self._border or self._hover_bg)
            self._btn.configure(bg=self._hover_bg)

    def _leave(self, event: Any = None) -> None:
        tk.Frame.configure(self, bg=self._border or self._bg)
        self._btn.configure(bg=self._bg)

    def configure(self, cnf: Any = None, **kw: Any) -> Any:
        return self._btn.configure(cnf, **kw)

    config = configure

    def cget(self, key: str) -> Any:
        return self._btn.cget(key)

    def invoke(self) -> Any:
        return self._btn.invoke()

    def focus_set(self) -> None:
        self._btn.focus_set()


def flat_button(parent: Any, text: str, command: Callable[[], Any],
                bg: str = CARD, fg: Any = INK, hover_bg: Any = FIELD_BG,
                border: Optional[str] = None, hover_border: Optional[str] = None,
                font: Any = FONT_SMALL, padx: int = 10, pady: int = 4,
                active_fg: Optional[str] = None, icon: Optional[Any] = None) -> Any:
    return FlatButton(parent, text, command, bg=bg, fg=fg, hover_bg=hover_bg,
                      border=border, hover_border=hover_border, font=font,
                      padx=padx, pady=pady, active_fg=active_fg, icon=icon)


def settings_button(parent, text, command, primary=False):
    return flat_button(parent, text, command, bg=BLUE if primary else CARD,
                       fg=CARD if primary else INK, border=BLUE if primary else LINE,
                       hover_bg=BLUE_HOVER if primary else FIELD_BG, padx=13, pady=4)


def settings_switch(parent, enabled, command):
    def make():
        raster = _Raster(36 * 4)
        raster.line(40, 72, 104, 72, 76, _hex_rgb(BLUE if enabled else "#A8BAB8"))
        raster.circle(104 if enabled else 40, 72, 28, None, (255, 255, 255))
        return tk.PhotoImage(data=_b64(raster.to_png_bytes()))
    image = _cached("switch_" + str(enabled), make)
    return tk.Button(parent, image=image, text="已启用" if enabled else "已停用",
                     command=command, relief="flat", bd=0, highlightthickness=0,
                     bg=CARD, activebackground=CARD, cursor="hand2")


class BorderedField(object):
    """细边框输入框容器，聚焦时外框变品牌色。"""

    def __init__(self, parent: Any, textvariable: Any, width: int = 20, show: str = "",
                 font: Any = FONT, bg: str = CARD):
        self.frame = tk.Frame(parent, bg=bg, highlightthickness=1,
                              highlightbackground=LINE, highlightcolor=LINE)
        self.entry = tk.Entry(self.frame, textvariable=textvariable, width=width,
                              show=show, font=font, bg=bg, fg=INK, relief="flat",
                              bd=0, highlightthickness=0, insertbackground=BLUE)
        self.entry.pack(fill="x", expand=True, padx=10, pady=6)
        self.entry.bind("<FocusIn>", lambda e: self.frame.configure(highlightbackground=BLUE, highlightcolor=BLUE))
        self.entry.bind("<FocusOut>", lambda e: self.frame.configure(highlightbackground=LINE, highlightcolor=LINE))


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
                 icon_kind: Optional[str] = None, bg: str = FIELD_BG,
                 hover_bg: str = "#E4EFEB", border: str = FIELD_BG, fg: Any = INK,
                 font: Any = FONT_SMALL):
        self.combobox = combobox
        self.label_fn = label_fn
        self.item_fn = item_fn
        self.on_change = on_change
        self.bg = bg
        self.hover_bg = hover_bg
        self.border = border
        self.fg = fg
        self.pop: Optional[Any] = None
        self._root = parent.winfo_toplevel()
        self._icon = icon_image(icon_kind, fg, 15) if icon_kind else None
        self.wrap = tk.Frame(parent, bg=border, padx=1, pady=1, cursor="hand2",
                             highlightthickness=0, bd=0)
        self.btn = tk.Button(self.wrap, text="", font=font, bg=bg, fg=fg,
                             activebackground=hover_bg, activeforeground=fg,
                             relief="flat", bd=0, cursor="hand2", padx=10, pady=4,
                             highlightthickness=0, anchor="w", command=self.toggle)
        self.btn.pack(fill="both", expand=True)
        self._hover_border = border
        if self._icon is not None:
            self.btn.configure(image=self._icon, compound="left")
        for w in (self.wrap, self.btn):
            w.bind("<Enter>", self._enter)
            w.bind("<Leave>", self._leave)
        self.wrap.bind("<Button-1>", lambda e: self.toggle())

    def _enter(self, event: Any = None) -> None:
        if str(self.combobox.cget("state")) != "disabled":
            self.wrap.configure(bg="#B5DCD2")
            self.btn.configure(bg=self.hover_bg)

    def _leave(self, event: Any = None) -> None:
        self.wrap.configure(bg=self.border)
        self.btn.configure(bg=self.bg)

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
        pop.configure(bg=CARD, highlightthickness=1, highlightbackground="#C8D9D5")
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
                    w.configure(bg="#EEF7F5")

            def leave(event: Any = None, ws=widgets) -> None:
                for w in ws:
                    w.configure(bg=row_bg)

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
    """白色悬浮操作菜单；items 为 [(icon_kind_or_None, text, hint, command)] 或 'sep'。"""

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

    def open(self, x: int, y: int, min_width: int = 190) -> None:
        pop = tk.Toplevel(self.root)
        self.pop = pop
        pop.overrideredirect(True)
        try:
            pop.attributes("-topmost", True)
        except Exception:
            pass
        pop.configure(bg=CARD, highlightthickness=1, highlightbackground="#C8D9D5")
        inner = tk.Frame(pop, bg=CARD, padx=5, pady=5)
        inner.pack(fill="both", expand=True)
        for entry in self.items:
            if entry == "sep":
                tk.Frame(inner, bg=LINE_SOFT, height=1).pack(fill="x", padx=6, pady=4)
                continue
            icon_kind, text, hint, cmd = entry
            row = tk.Frame(inner, bg=CARD, cursor="hand2")
            row.pack(fill="x")
            widgets = [row]
            if icon_kind:
                img = icon_image(icon_kind, MUTED, 15)
                self._imgs.append(img)
                ic = tk.Label(row, image=img, bg=CARD)
                ic.pack(side="left", padx=(6, 8), pady=7)
                widgets.append(ic)
            else:
                tk.Frame(row, bg=CARD, width=8).pack(side="left")
            lbl = tk.Label(row, text=text, font=FONT_SMALL, bg=CARD, fg=INK, anchor="w")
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

            def enter(event: Any = None, ws=widgets) -> None:
                for w in ws:
                    w.configure(bg="#EEF7F5")

            def leave(event: Any = None, ws=widgets) -> None:
                for w in ws:
                    w.configure(bg=CARD)

            for w in widgets:
                w.bind("<Button-1>", run)
                w.bind("<Enter>", enter)
                w.bind("<Leave>", leave)

        pop.update_idletasks()
        pw = max(min_width, pop.winfo_reqwidth())
        ph = pop.winfo_reqheight()
        sw, sh = pop.winfo_screenwidth(), pop.winfo_screenheight()
        if x + pw > sw - 8:
            x = max(4, sw - pw - 8)
        if y + ph > sh - 12:
            y = max(4, y - ph)
        pop.geometry("%dx%d+%d+%d" % (pw, ph, max(4, x), max(4, y)))
        _watch_popup(self.root, self)
        pop.bind("<Escape>", lambda e: self.close())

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
