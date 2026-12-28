# -*- coding: utf-8 -*-
"""用 Windows 自带的 GDI+ 把图片转成 PNG 缩略图（不依赖 Pillow）。

只在 os.name == "nt" 下可用；任何失败都返回 False，由调用方降级处理。
Win7 自带 gdiplus.dll，32 位 Python 也能调。
"""
from __future__ import annotations

import ctypes
import os
import threading

_LOCK = threading.Lock()
_LIB = None
_LOADED = False


class _StartupInput(ctypes.Structure):
    _fields_ = [("GdiplusVersion", ctypes.c_uint32),
                ("DebugEventCallback", ctypes.c_void_p),
                ("SuppressBackgroundThread", ctypes.c_int),
                ("SuppressExternalCodecs", ctypes.c_int)]


class _Guid(ctypes.Structure):
    _fields_ = [("Data1", ctypes.c_uint32), ("Data2", ctypes.c_uint16),
                ("Data3", ctypes.c_uint16), ("Data4", ctypes.c_ubyte * 8)]


_PNG = _Guid(0x557cf406, 0x1a04, 0x11d3,
             (ctypes.c_ubyte * 8)(0x9a, 0x73, 0x00, 0x00, 0xf8, 0x1e, 0xf3, 0x2e))


def _library():
    global _LIB, _LOADED
    if _LOADED:
        return _LIB
    with _LOCK:
        if _LOADED:
            return _LIB
        _LOADED = True
        if os.name != "nt":
            return None
        try:
            lib = ctypes.WinDLL("gdiplus")
            lib.GdiplusStartup.argtypes = [ctypes.POINTER(ctypes.c_size_t),
                                           ctypes.POINTER(_StartupInput), ctypes.c_void_p]
            lib.GdiplusStartup.restype = ctypes.c_int
            lib.GdipLoadImageFromFile.argtypes = [ctypes.c_wchar_p, ctypes.POINTER(ctypes.c_void_p)]
            lib.GdipLoadImageFromFile.restype = ctypes.c_int
            lib.GdipGetImageWidth.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint)]
            lib.GdipGetImageHeight.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint)]
            lib.GdipGetImageThumbnail.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_uint,
                                                  ctypes.POINTER(ctypes.c_void_p),
                                                  ctypes.c_void_p, ctypes.c_void_p]
            lib.GdipGetImageThumbnail.restype = ctypes.c_int
            lib.GdipSaveImageToFile.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p,
                                                ctypes.POINTER(_Guid), ctypes.c_void_p]
            lib.GdipSaveImageToFile.restype = ctypes.c_int
            lib.GdipDisposeImage.argtypes = [ctypes.c_void_p]
            lib.GdipDisposeImage.restype = ctypes.c_int
            token = ctypes.c_size_t()
            data = _StartupInput(1, None, 0, 0)
            if lib.GdiplusStartup(ctypes.byref(token), ctypes.byref(data), None) != 0:
                return None
            _LIB = lib
        except Exception:
            _LIB = None
    return _LIB


def render_png(src: str, dst: str, max_side: int = 0) -> bool:
    """把 src 转成 PNG 存到 dst；max_side>0 时等比缩放到最长边不超过它。"""
    lib = _library()
    if lib is None:
        return False
    image = ctypes.c_void_p()
    thumb = ctypes.c_void_p()
    try:
        if lib.GdipLoadImageFromFile(str(src), ctypes.byref(image)) != 0 or not image:
            return False
        w, h = ctypes.c_uint(), ctypes.c_uint()
        if lib.GdipGetImageWidth(image, ctypes.byref(w)) != 0:
            return False
        if lib.GdipGetImageHeight(image, ctypes.byref(h)) != 0:
            return False
        width, height = int(w.value), int(h.value)
        if width <= 0 or height <= 0:
            return False
        if not max_side or max(width, height) <= max_side:
            if os.path.exists(dst):
                os.remove(dst)
            return lib.GdipSaveImageToFile(image, str(dst), ctypes.byref(_PNG), None) == 0
        scale = max_side / float(max(width, height))
        tw, th = max(1, int(width * scale)), max(1, int(height * scale))
        if lib.GdipGetImageThumbnail(image, tw, th, ctypes.byref(thumb), None, None) != 0 or not thumb:
            return False
        if os.path.exists(dst):
            os.remove(dst)
        return lib.GdipSaveImageToFile(thumb, str(dst), ctypes.byref(_PNG), None) == 0
    except Exception:
        return False
    finally:
        try:
            if thumb:
                lib.GdipDisposeImage(thumb)
            if image:
                lib.GdipDisposeImage(image)
        except Exception:
            pass
