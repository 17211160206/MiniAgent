# -*- coding: utf-8 -*-
"""读取 Windows 剪贴板里的图片（DIB → BMP），纯 ctypes，不依赖第三方库。"""
from __future__ import annotations

import ctypes
import os
import struct
import time
from typing import Optional

_CF_DIB = 8
_CF_DIBV5 = 17


def dib_to_bmp(dib: bytes) -> bytes:
    """给剪贴板里的 DIB 数据补上 14 字节 BMP 文件头，方便直接保存成 .bmp。"""
    if len(dib) < 40:
        raise ValueError("剪贴板图片数据不完整")
    header_size = struct.unpack_from("<I", dib, 0)[0]
    if header_size < 40 or len(dib) < header_size:
        raise ValueError("不支持的剪贴板图片格式")
    bit_count = struct.unpack_from("<H", dib, 14)[0]
    compression = struct.unpack_from("<I", dib, 16)[0]
    clr_used = struct.unpack_from("<I", dib, 32)[0]
    colors = (clr_used or (1 << bit_count)) if bit_count <= 8 else clr_used
    extra = 12 if (compression == 3 and header_size == 40) else 0
    offset = 14 + header_size + extra + colors * 4
    size = 14 + len(dib)
    return b"BM" + struct.pack("<IHHI", size, 0, 0, offset) + dib


def clipboard_image_bmp() -> Optional[bytes]:
    """剪贴板里有图片就返回 BMP 字节；没有图片或读取失败返回 None。"""
    if os.name != "nt":
        return None
    try:
        user32 = ctypes.WinDLL("user32")
        kernel32 = ctypes.WinDLL("kernel32")
        user32.OpenClipboard.argtypes = [ctypes.c_void_p]
        user32.OpenClipboard.restype = ctypes.c_int
        user32.CloseClipboard.restype = ctypes.c_int
        user32.IsClipboardFormatAvailable.argtypes = [ctypes.c_uint]
        user32.IsClipboardFormatAvailable.restype = ctypes.c_int
        user32.GetClipboardData.argtypes = [ctypes.c_uint]
        user32.GetClipboardData.restype = ctypes.c_void_p
        kernel32.GlobalSize.argtypes = [ctypes.c_void_p]
        kernel32.GlobalSize.restype = ctypes.c_size_t
        kernel32.GlobalLock.argtypes = [ctypes.c_void_p]
        kernel32.GlobalLock.restype = ctypes.c_void_p
        kernel32.GlobalUnlock.argtypes = [ctypes.c_void_p]
        kernel32.GlobalUnlock.restype = ctypes.c_int
    except Exception:
        return None
    opened = False
    for _ in range(5):
        if user32.OpenClipboard(None):
            opened = True
            break
        time.sleep(0.05)
    if not opened:
        return None
    try:
        fmt = 0
        for candidate in (_CF_DIB, _CF_DIBV5):
            if user32.IsClipboardFormatAvailable(candidate):
                fmt = candidate
                break
        if not fmt:
            return None
        handle = user32.GetClipboardData(fmt)
        if not handle:
            return None
        size = int(kernel32.GlobalSize(handle))
        if size < 40:
            return None
        ptr = kernel32.GlobalLock(handle)
        if not ptr:
            return None
        try:
            data = ctypes.string_at(ptr, size)
        finally:
            kernel32.GlobalUnlock(handle)
        return dib_to_bmp(data)
    except Exception:
        return None
    finally:
        try:
            user32.CloseClipboard()
        except Exception:
            pass
