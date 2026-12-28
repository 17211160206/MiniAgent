# -*- coding: utf-8 -*-
"""会话图片与文档附件：存副本 + 缩略图 + 发给模型用的 data URL + 消息标记。

图片保存在 ~/.miniagent/sessions/<会话ID>/images/ 下；消息正文里的
[[img:文件名]] 标记告诉界面在哪个位置显示图片。
文档通过 DeepSeek Files API 上传，正文里的 [[file:文件编号|文件名]] 标记
用来把 file_id 带回对话请求。
"""
from __future__ import annotations

import base64
import os
import re
import shutil
import tempfile
import time
import uuid
from typing import Any, Dict, List, Tuple

IMAGE_EXTS = (".png", ".jpg", ".jpeg", ".gif", ".bmp", ".webp")
MAX_IMAGE_BYTES = 8 * 1024 * 1024
MAX_IMAGES = 4
THUMB_SIDE = 168
_MIME = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
         ".gif": "image/gif", ".bmp": "image/bmp", ".webp": "image/webp"}
_MARKER_RE = re.compile(r"\[\[img:([^\]\r\n]+)\]\]")
_DOC_RE = re.compile(r"\[\[file:([^\]|\r\n]+)\|([^\]\r\n]*)\]\]")


def _home() -> str:
    # 每次取当前用户目录，测试里替换 USERPROFILE 时也能隔离。
    return os.path.join(os.path.expanduser("~"), ".miniagent")


def session_images_dir(sid: str) -> str:
    return os.path.join(_home(), "sessions", str(sid), "images")


def image_path(sid: str, name: str) -> str:
    return os.path.join(session_images_dir(sid), os.path.basename(name))


def save_image(sid: str, source: str, label: str = "") -> Dict[str, str]:
    """把用户选的图片复制进会话目录，尽量生成 PNG 缩略图。"""
    ext = os.path.splitext(source)[1].lower()
    if ext not in IMAGE_EXTS:
        raise ValueError("不支持这种图片格式：" + ext)
    if not os.path.isfile(source):
        raise ValueError("图片文件不存在")
    size = os.path.getsize(source)
    if size <= 0:
        raise ValueError("图片文件是空的")
    if size > MAX_IMAGE_BYTES:
        raise ValueError("图片超过 8MB，请压缩后再添加")
    with open(source, "rb") as fh:
        raw = fh.read()
    return save_image_bytes(sid, raw, ext, label or os.path.basename(source))


def save_image_bytes(sid: str, raw: bytes, ext: str, label: str = "图片") -> Dict[str, str]:
    """把内存里的图片数据（例如剪贴板粘贴的 BMP）存进会话目录。"""
    ext = ext.lower()
    if ext not in IMAGE_EXTS:
        raise ValueError("不支持这种图片格式：" + ext)
    if not raw:
        raise ValueError("图片数据是空的")
    if len(raw) > MAX_IMAGE_BYTES:
        raise ValueError("图片超过 8MB，请压缩后再添加")
    folder = session_images_dir(sid)
    if not os.path.isdir(folder):
        os.makedirs(folder)
    stem = "%s_%s" % (time.strftime("%Y%m%d%H%M%S"), uuid.uuid4().hex[:8])
    name = stem + ext
    target = os.path.join(folder, name)
    with open(target, "wb") as fh:
        fh.write(raw)
    thumb = ""
    try:
        from . import winimage
        png = os.path.join(folder, stem + ".thumb.png")
        if winimage.render_png(target, png, THUMB_SIDE):
            thumb = os.path.basename(png)
    except Exception:
        thumb = ""
    return {"name": name, "path": target, "thumb": thumb, "size": len(raw),
            "label": label}


def save_bmp_bytes(sid: str, raw: bytes, label: str = "剪贴板图片") -> Dict[str, str]:
    """剪贴板 BMP 先尽量转成 PNG（截图更小、模型都支持），失败再原样存 BMP。"""
    try:
        from . import winimage
        tmp = tempfile.mkdtemp(prefix="miniagent_paste_")
        try:
            src = os.path.join(tmp, "clip.bmp")
            dst = os.path.join(tmp, "clip.png")
            with open(src, "wb") as fh:
                fh.write(raw)
            if winimage.render_png(src, dst, 2048):
                with open(dst, "rb") as fh:
                    png = fh.read()
                if png:
                    return save_image_bytes(sid, png, ".png", label)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
    except Exception:
        pass
    return save_image_bytes(sid, raw, ".bmp", label)


def _thumb_of(sid: str, name: str) -> str:
    folder = session_images_dir(sid)
    thumb = os.path.join(folder, os.path.splitext(name)[0] + ".thumb.png")
    return thumb if os.path.isfile(thumb) else ""


def display_image(sid: str, name: str) -> str:
    """界面显示用：优先缩略图；没有缩略图时只有 PNG/GIF 能被 Tk 直接加载。"""
    original = image_path(sid, name)
    if not os.path.isfile(original):
        return ""
    thumb = _thumb_of(sid, name)
    if thumb:
        return thumb
    if os.path.splitext(name)[1].lower() in (".png", ".gif"):
        return original
    return ""


def image_data_url(path: str) -> str:
    """把图片转成 OpenAI 兼容多模态格式里的 data URL。"""
    ext = os.path.splitext(path)[1].lower()
    mime = _MIME.get(ext)
    if mime is None:
        raise ValueError("不支持的图片格式")
    target, use_mime = path, mime
    if ext == ".bmp":
        # 多数视觉模型不收 bmp，能转就检查成 PNG 再发。
        try:
            from . import winimage
            png = os.path.splitext(path)[0] + ".send.png"
            if winimage.render_png(path, png, 2048):
                target, use_mime = png, "image/png"
        except Exception:
            pass
    with open(target, "rb") as fh:
        raw = fh.read()
    return "data:%s;base64,%s" % (use_mime, base64.b64encode(raw).decode("ascii"))


def add_markers(text: str, names: List[str]) -> str:
    clean = strip_markers(text)
    lines = [clean] if clean else []
    lines.extend("[[img:%s]]" % name for name in names)
    return "\n".join(lines)


def strip_markers(text: str) -> str:
    return _MARKER_RE.sub("", text or "").strip()


def split_markers(text: str) -> Tuple[str, List[str]]:
    names = _MARKER_RE.findall(text or "")
    clean = _MARKER_RE.sub("", text or "")
    clean = re.sub(r"\n{2,}", "\n", clean).strip()
    return clean, names


def doc_marker(file_id: str, name: str = "文档") -> str:
    clean = re.sub(r"[\]|\r\n]+", " ", str(name or "文档")).strip() or "文档"
    return "[[file:%s|%s]]" % (str(file_id).strip(), clean[:120])


def add_doc_markers(text: str, docs: List[Dict[str, Any]]) -> str:
    """把文档编号以隐藏标记附在消息正文后面。"""
    base = str(text or "").rstrip()
    lines = [base] if base else []
    for item in docs or []:
        fid = str(item.get("file_id") or item.get("id") or "").strip()
        if fid:
            lines.append(doc_marker(fid, item.get("name") or item.get("label") or "文档"))
    return "\n".join(lines)


def split_doc_markers(text: str) -> Tuple[str, List[Tuple[str, str]]]:
    docs = _DOC_RE.findall(text or "")
    clean = _DOC_RE.sub("", text or "")
    clean = re.sub(r"\n{2,}", "\n", clean).strip()
    return clean, [(fid, name or "文档") for fid, name in docs]


def strip_doc_markers(text: str) -> str:
    return _DOC_RE.sub("", text or "").strip()
