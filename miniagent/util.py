# -*- coding: utf-8 -*-
"""通用工具函数：编码、日志、路径安全、文本截断。"""

from __future__ import annotations

import copy
import io
import logging
import os
import re
import sys
import time
import urllib.parse
import urllib.request
from typing import Any, Optional

LOG = logging.getLogger("miniagent")


def setup_console() -> None:
    """Windows 7 中文控制台默认是 GBK，强制切成 UTF-8，避免中文乱码。"""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[attr-defined]
        except Exception:
            try:
                if hasattr(stream, "buffer"):
                    setattr(stream, "_miniagent_wrapped", True)
            except Exception:
                pass
    os.environ.setdefault("PYTHONIOENCODING", "utf-8")


def setup_logging(level: str = "INFO", log_file: Optional[str] = None) -> None:
    fmt = "%(asctime)s %(levelname)-7s %(name)s | %(message)s"
    logging.basicConfig(level=getattr(logging, str(level).upper(), logging.INFO), format=fmt)
    if log_file:
        try:
            ensure_parent(log_file)
            fh = logging.FileHandler(log_file, encoding="utf-8")
            fh.setFormatter(logging.Formatter(fmt))
            logging.getLogger().addHandler(fh)
        except Exception as exc:  # 日志失败不能影响主流程
            LOG.debug("无法写日志文件 %s: %s", log_file, exc)


def ensure_parent(path: str) -> None:
    d = os.path.dirname(os.path.abspath(path))
    if d and not os.path.isdir(d):
        os.makedirs(d, exist_ok=True)


def read_text(path: str, encoding: str = "utf-8") -> str:
    with io.open(path, "r", encoding=encoding, errors="replace") as fh:
        return fh.read()


def write_text(path: str, content: str, encoding: str = "utf-8") -> None:
    ensure_parent(path)
    with io.open(path, "w", encoding=encoding, errors="replace") as fh:
        fh.write(content)


def safe_join(workspace: str, path: str) -> str:
    """把相对路径解析到 workspace 内；绝对路径原样返回（由工具层再判白名单）。"""
    if os.path.isabs(path):
        return os.path.normpath(path)
    return os.path.normpath(os.path.join(os.path.abspath(workspace), path))


def is_within(workspace: str, path: str) -> bool:
    try:
        root = os.path.abspath(workspace)
        full = os.path.abspath(path)
        return os.path.commonpath([root, full]) == root
    except Exception:
        return False


def truncate(text: Any, limit: int = 8000, head: bool = True) -> str:
    s = text if isinstance(text, str) else repr(text)
    if limit and len(s) > limit:
        note = "\n...[已截断 %d 字符]" % (len(s) - limit)
        return (s[:limit] + note) if head else (note + s[-limit:])
    return s


def now_str() -> str:
    return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime())


def short(value: Any, limit: int = 160) -> str:
    return truncate(value, limit).replace("\n", " ")


def api_request(url, headers, data=None, method=None):
    """所有请求头都不随重定向转发（自定义 api-key 等凭据头也不能跨域泄露）。"""
    request = urllib.request.Request(url, data=data, method=method)
    # 部分网关会拦截 Python 默认标识，供应商自定义请求头仍可覆盖。
    request.add_unredirected_header("User-Agent", "MiniAgent/1.0")
    for name, value in headers.items():
        request.add_unredirected_header(name, value)
    return request



def deep_merge(base: Any, override: Any) -> Any:
    """字典递归合并：override 优先，嵌套字典保留未冲突的键，返回新对象。"""
    if not isinstance(base, dict) or not isinstance(override, dict):
        return copy.deepcopy(override)
    out = copy.deepcopy(base)
    for k, v in override.items():
        if k in out and isinstance(out[k], dict) and isinstance(v, dict):
            out[k] = deep_merge(out[k], v)
        else:
            out[k] = copy.deepcopy(v)
    return out


def api_endpoint(base: str, endpoint: str) -> str:
    """把接口路径放在查询参数之前，保留网关原有的参数编码。"""
    parts = urllib.parse.urlsplit(base)
    path, _, query = endpoint.partition("?")
    return parts._replace(path=parts.path.rstrip("/") + "/" + path.lstrip("/"),
                          query="&".join(filter(None, (parts.query, query))), fragment="").geturl()


def normalize_base_url(base: Any, default_base: str = "", anthropic: bool = False) -> str:
    """清理服务地址并补齐协议版本前缀，供拼 /chat/completions、/messages、/models 使用。

    Anthropic：路径段无 v1（含 v1beta 等 v1 前缀版本段）时补 /v1。
    OpenAI 兼容：路径中已有 v1、v4、v1beta 等版本段保留原样，否则补 /v1。
    只修改 URL 的 path 部分，避免带 query 时把版本号拼到问号后面。
    """
    url = str(base or "").strip()
    if not url:
        url = str(default_base or "").strip().rstrip("/")
    if not url:
        return ""
    try:
        parts = urllib.parse.urlsplit(url)
        path = (parts.path or "").rstrip("/")
        segs = [s.lower() for s in path.split("/") if s]
        if anthropic:
            has_ver = any(s.startswith("v1") for s in segs)
        else:
            has_ver = any(re.match(r"^v\d", s) for s in segs)
        new_path = path if has_ver else path + "/v1"
        return urllib.parse.urlunsplit((parts.scheme, parts.netloc, new_path, parts.query, ""))
    except Exception:
        return url
