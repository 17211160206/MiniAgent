"""Windows 窗口图标和标题栏，旧系统不支持的样式自动跳过。"""
from __future__ import annotations

import os
import sys
from typing import Any, Optional

from . import ui_theme


def _window_icon_path() -> Optional[str]:
    here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    candidates = [
        os.path.join(here, "miniagent", "assets", "miniagent.ico"),
        os.path.join(here, "miniagent.ico"),
        os.path.join(here, "packaging", "assets", "miniagent.ico"),
    ]
    if hasattr(sys, "_MEIPASS"):
        candidates.insert(0, os.path.join(getattr(sys, "_MEIPASS"), "miniagent", "assets", "miniagent.ico"))
    for path in candidates:
        if os.path.isfile(path):
            return path
    return None


_WIN_ICON_HANDLES = {}
_APP_ID_SET = False


def _apply_window_icon(win: Any, caption_dark: Optional[bool] = None) -> None:
    global _APP_ID_SET
    if caption_dark is None:
        caption_dark = ui_theme.current_mode() == ui_theme.MODE_DARK
    path = _window_icon_path()
    if path:
        try:
            win.iconbitmap(default=path)
        except Exception:
            pass
        if os.name == "nt":
            try:
                import ctypes
                from ctypes import wintypes
                user32 = ctypes.windll.user32
                if not _APP_ID_SET:
                    try:
                        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("MiniAgent.Desktop")
                    except Exception:
                        pass
                    _APP_ID_SET = True
                user32.LoadImageW.argtypes = [wintypes.HINSTANCE, wintypes.LPCWSTR, wintypes.UINT,
                                              ctypes.c_int, ctypes.c_int, wintypes.UINT]
                user32.LoadImageW.restype = wintypes.HANDLE
                user32.SendMessageW.argtypes = [wintypes.HWND, wintypes.UINT,
                                               wintypes.WPARAM, wintypes.LPARAM]
                hwnd = user32.GetAncestor(win.winfo_id(), 2) or win.winfo_id()
                # 分别提供 16 和 32 的原生图标，避免任务栏把 16 像素小图标硬拉大。
                for slot, size in enumerate((16, 32)):
                    icon = _WIN_ICON_HANDLES.get(size)
                    if not icon:
                        icon = user32.LoadImageW(None, path, 1, size, size, 0x0010)
                    if icon:
                        _WIN_ICON_HANDLES[size] = icon
                        user32.SendMessageW(hwnd, 0x0080, slot, icon)  # WM_SETICON
            except Exception:
                pass
    _schedule_caption_style(win, bool(caption_dark))


def _release_icons():
    if _WIN_ICON_HANDLES:
        import ctypes
        for handle in _WIN_ICON_HANDLES.values():
            ctypes.windll.user32.DestroyIcon(ctypes.c_void_p(handle))
        _WIN_ICON_HANDLES.clear()


def _colorref(hex_color: str) -> int:
    h = hex_color.lstrip("#")
    r, g, b = int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)
    return r | (g << 8) | (b << 16)


def _apply_caption_style(win: Any, dark: bool = True) -> None:
    """用 DWM 属性定制系统标题栏配色；Win7 或不支持该属性的版本自动忽略。"""
    if not sys.platform.startswith("win"):
        return
    try:
        import ctypes
        hwnd = ctypes.windll.user32.GetAncestor(win.winfo_id(), 2)
        if not hwnd:
            return
        dwm = ctypes.windll.dwmapi

        def set_attr(attr: int, val: int) -> int:
            cval = ctypes.c_int(val)
            return int(dwm.DwmSetWindowAttribute(
                ctypes.c_void_p(hwnd), ctypes.c_uint(attr),
                ctypes.byref(cval), ctypes.sizeof(cval)))

        if set_attr(20, 1 if dark else 0) != 0:
            set_attr(19, 1 if dark else 0)
        # Win11 22000+：精确指定标题栏底色、文字色与窗口边框色（不支持时返回错误码忽略）
        set_attr(35, _colorref(ui_theme.BG))
        set_attr(36, _colorref(ui_theme.INK))
        set_attr(34, _colorref(ui_theme.LINE))
    except Exception:
        pass


def _schedule_caption_style(win: Any, dark: bool = True) -> None:
    _apply_caption_style(win, dark)
    # Python 3.7 的 Tkinter 会复用已销毁控件的命令名，不能把旧定时器留给新按钮。
    timers = getattr(win, "_caption_timers", None)
    if timers is None:
        timers = win._caption_timers = []

        def cancel_caption(event):
            if event.widget is win:
                for timer in timers:
                    win.after_cancel(timer)
                timers.clear()

        win.bind("<Destroy>", cancel_caption, add="+")
    for timer in timers:
        win.after_cancel(timer)
    timers[:] = [win.after(delay, _apply_caption_style, win, dark) for delay in (80, 300)]
