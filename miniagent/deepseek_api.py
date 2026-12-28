# -*- coding: utf-8 -*-
"""DeepSeek 官方辅助接口：Files API 文件上传/删除、账户余额查询。

只用标准库，Win7 / Python 3.7 兼容。
"""
from __future__ import annotations

import http.client
import json
import mimetypes
import os
import urllib.error
import urllib.parse
import urllib.request
import uuid
from typing import Any, Dict, Optional, Tuple

# 文档解析：PDF / Word 只取文字，PPT 保留图文排版
_DOC_PURPOSES = {
    ".pdf": "text_recognition",
    ".doc": "text_recognition",
    ".docx": "text_recognition",
    ".ppt": "rich_layout_recognition",
    ".pptx": "rich_layout_recognition",
    ".png": "text_recognition",
    ".jpg": "text_recognition",
    ".jpeg": "text_recognition",
    ".webp": "text_recognition",
    ".gif": "text_recognition",
    ".bmp": "text_recognition",
    ".tiff": "text_recognition",
    ".tif": "text_recognition",
}
# 纯文本、表格、电子书：上传免费，转成文本/ Markdown 给模型
_DATA_EXTS = {
    ".txt", ".md", ".markdown", ".csv", ".tsv", ".json", ".jsonl", ".xml",
    ".html", ".htm", ".log", ".py", ".js", ".ts", ".java", ".c", ".cpp",
    ".h", ".hpp", ".cs", ".go", ".rs", ".sql", ".sh", ".bat", ".cmd",
    ".ini", ".cfg", ".yaml", ".yml", ".toml", ".xlsx", ".xls", ".epub", ".mobi",
}
SUPPORTED_DOC_EXTS = tuple(sorted(set(_DOC_PURPOSES) | _DATA_EXTS))
MAX_DOC_BYTES = 100 * 1024 * 1024
MAX_DATA_BYTES = 32 * 1024 * 1024
MAX_DOCS_PER_MESSAGE = 5


class DeepSeekError(Exception):
    """可以直接展示给用户的错误。"""


def deepseek_root(cfg) -> Optional[Tuple[str, str]]:
    """配置的是 DeepSeek 官方地址且填了 Key 时返回 (根地址, Key)，否则返回 None。"""
    provider = str(cfg.get("provider", "") or "").strip().lower()
    if provider not in ("", "openai_compat", "deepseek", "cloud"):
        return None
    base = str(cfg.get("api_base", "") or "").strip().rstrip("/")
    if not base:
        return None
    try:
        host = (urllib.parse.urlsplit(base).hostname or "").lower()
    except Exception:
        return None
    if host != "deepseek.com" and not host.endswith(".deepseek.com"):
        return None
    key = str(cfg.get("api_key", "") or os.environ.get("OPENAI_API_KEY", "") or "").strip()
    if not key:
        return None
    root = base[:-3] if base.endswith("/v1") else base
    return root, key


def purpose_for(path: str) -> str:
    ext = os.path.splitext(str(path or ""))[1].lower()
    if ext in _DOC_PURPOSES:
        return _DOC_PURPOSES[ext]
    if ext in _DATA_EXTS:
        return "user_data"
    raise DeepSeekError("暂不支持这种文件：%s" % (ext or "无后缀"))


def _open(cfg, req: urllib.request.Request, timeout: int):
    # DeepSeek 直连，不走系统代理
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    return opener.open(req, timeout=timeout)


def _error_detail(exc: urllib.error.HTTPError) -> str:
    body = ""
    try:
        body = exc.read().decode("utf-8", "replace")
    except Exception:
        pass
    try:
        err = json.loads(body).get("error") or {}
        if isinstance(err, dict):
            return str(err.get("message") or "")
        return str(err or "")
    except Exception:
        return (body or "").strip()[:200]


def _friendly_http_error(code: int, detail: str, uploading: bool = True) -> str:
    if code == 401:
        base = "DeepSeek API Key 无效（HTTP 401）"
    elif code == 402:
        base = "DeepSeek 账户余额不足（HTTP 402），请充值后再试"
    elif code == 400:
        base = "文件无法解析、格式不支持或设置了打开密码" if uploading else "请求参数不正确"
    elif code == 408:
        base = "上传超时，请检查网络后重试"
    elif code == 413:
        base = "文件太大（文档最多 100MB）"
    elif code == 429:
        base = "同时上传/识别的文件太多，请稍后再试"
    elif code in (503, 504):
        base = "官方服务繁忙或解析超时，请稍后再试"
    else:
        base = "官方接口报错（HTTP %s）" % code
    return base + (("：" + detail) if detail else "")


def upload_file(cfg, path: str, purpose: Optional[str] = None) -> Dict[str, Any]:
    """上传并解析一个文件（Files API POST /files），返回文件信息（含 file_id）。"""
    conf = deepseek_root(cfg)
    if not conf:
        raise DeepSeekError("添加文档需要先配置 DeepSeek API Key")
    root, key = conf
    path = os.path.abspath(path)
    if not os.path.isfile(path):
        raise DeepSeekError("文件不存在：%s" % path)
    if not purpose:
        purpose = purpose_for(path)
    size = os.path.getsize(path)
    if size <= 0:
        raise DeepSeekError("文件是空的")
    limit = MAX_DATA_BYTES if purpose == "user_data" else MAX_DOC_BYTES
    if size > limit:
        raise DeepSeekError("文件太大（最多 %dMB）" % (limit // (1024 * 1024)))
    filename = os.path.basename(path)
    if len(filename.encode("utf-8")) > 512:
        raise DeepSeekError("文件名太长（最多 512 字节）")
    with open(path, "rb") as fh:
        raw = fh.read()

    boundary = "----MiniAgentForm" + uuid.uuid4().hex
    body = bytearray()

    def add_line(text: str) -> None:
        body.extend(text.encode("utf-8"))

    # purpose 必须放在 file 字段之前
    add_line("--%s\r\n" % boundary)
    add_line('Content-Disposition: form-data; name="purpose"\r\n\r\n')
    add_line(purpose + "\r\n")
    # 意外退出或离线时，云端也会自动回收附件。
    for key, value in (("anchor", "created_at"), ("seconds", "86400")):
        add_line("--%s\r\n" % boundary)
        add_line('Content-Disposition: form-data; name="expires_after[%s]"\r\n\r\n%s\r\n' % (key, value))
    add_line("--%s\r\n" % boundary)
    ascii_name = filename.encode("ascii", "replace").decode("ascii").replace('"', "_")
    encoded_name = urllib.parse.quote(filename, safe="")
    add_line('Content-Disposition: form-data; name="file"; filename="%s"; '
             "filename*=UTF-8''%s\r\n" % (ascii_name or "file", encoded_name))
    ctype = mimetypes.guess_type(filename)[0] or "application/octet-stream"
    add_line("Content-Type: %s\r\n\r\n" % ctype)
    body.extend(raw)
    add_line("\r\n--%s--\r\n" % boundary)

    req = urllib.request.Request(
        root + "/files", data=bytes(body), method="POST",
        headers={"Authorization": "Bearer " + key,
                 "Content-Type": "multipart/form-data; boundary=" + boundary})
    try:
        with _open(cfg, req, timeout=300) as resp:
            text = resp.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as exc:
        raise DeepSeekError(_friendly_http_error(exc.code, _error_detail(exc), uploading=True))
    except (urllib.error.URLError, http.client.HTTPException, OSError) as exc:
        reason = getattr(exc, "reason", exc)
        raise DeepSeekError("上传或解析超时/网络错误：%s" % reason)
    try:
        data = json.loads(text)
    except ValueError:
        raise DeepSeekError("官方接口返回的数据格式异常")
    if not isinstance(data, dict) or not data.get("id"):
        raise DeepSeekError("官方接口没有返回文件编号")
    return data


def delete_file(cfg, file_id: str) -> bool:
    conf = deepseek_root(cfg)
    if not conf:
        raise DeepSeekError("未配置 DeepSeek API Key")
    root, key = conf
    req = urllib.request.Request(
        root + "/files/" + urllib.parse.quote(str(file_id), safe=""),
        headers={"Authorization": "Bearer " + key}, method="DELETE")
    try:
        with _open(cfg, req, timeout=20) as resp:
            data = json.loads(resp.read().decode("utf-8", "replace"))
        return bool(data.get("deleted"))
    except urllib.error.HTTPError as exc:
        raise DeepSeekError(_friendly_http_error(exc.code, _error_detail(exc), uploading=False))
    except Exception as exc:
        raise DeepSeekError("删除文件失败：%s" % exc)


def get_balance(cfg) -> Dict[str, Any]:
    """查询 DeepSeek 账户余额（GET /user/balance）。"""
    conf = deepseek_root(cfg)
    if not conf:
        raise DeepSeekError("未配置 DeepSeek API Key")
    root, key = conf
    req = urllib.request.Request(
        root + "/user/balance", headers={"Authorization": "Bearer " + key}, method="GET")
    try:
        with _open(cfg, req, timeout=15) as resp:
            text = resp.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as exc:
        raise DeepSeekError(_friendly_http_error(exc.code, _error_detail(exc), uploading=False))
    except (urllib.error.URLError, http.client.HTTPException, OSError) as exc:
        reason = getattr(exc, "reason", exc)
        raise DeepSeekError("查询余额失败：%s" % reason)
    try:
        body = json.loads(text)
    except ValueError:
        raise DeepSeekError("余额数据格式异常")
    infos = body.get("balance_infos") or []
    pick = None
    for item in infos:
        if isinstance(item, dict) and item.get("currency") == "CNY":
            pick = item
            break
    if pick is None and infos and isinstance(infos[0], dict):
        pick = infos[0]
    pick = pick or {}
    return {
        "is_available": bool(body.get("is_available")),
        "currency": str(pick.get("currency") or "CNY"),
        "total": str(pick.get("total_balance") or "0"),
        "granted": str(pick.get("granted_balance") or "0"),
        "topped_up": str(pick.get("topped_up_balance") or "0"),
    }
