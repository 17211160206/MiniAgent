# -*- coding: utf-8 -*-
"""AGENTS.md 自定义规则：全局 + 当前项目双层加载，按文件变化热更新。"""

from __future__ import annotations

import os
from typing import Dict, Tuple

from .util import read_text

# Kimi Code 标准文件名优先，同时兼容单数 AGENT.md 写法。
FILENAMES = ("AGENTS.md", "AGENT.md")
RULES_BEGIN = "<!-- MINIAGENT_AGENTS_MD_BEGIN -->"
RULES_END = "<!-- MINIAGENT_AGENTS_MD_END -->"
MAX_RULE_CHARS = 32000

# 按 (修改时间, 大小) 缓存内容：文件没变就不重复读盘，变了立即读到新内容。
_CACHE: Dict[str, Tuple[Tuple[int, int], str]] = {}


def rules_file(directory: str) -> str:
    """返回目录下生效的规则文件路径；都不存在时返回默认新建路径 AGENTS.md。"""
    base = os.path.abspath(str(directory or "."))
    for name in FILENAMES:
        path = os.path.join(base, name)
        if os.path.isfile(path):
            return path
    return os.path.join(base, FILENAMES[0])


def _cache_key(path: str) -> str:
    return os.path.normcase(os.path.abspath(path))


def invalidate_cache(path: str = "") -> None:
    if not path:
        _CACHE.clear()
        return
    _CACHE.pop(_cache_key(path), None)


def read_rules_file(path: str) -> str:
    key = _cache_key(path)
    try:
        st = os.stat(path)
        sig = (int(getattr(st, "st_mtime_ns", int(st.st_mtime * 1000000000))), int(st.st_size))
        cached = _CACHE.get(key)
        if cached and cached[0] == sig:
            return cached[1]
        text = read_text(path) or ""
        if len(_CACHE) > 256:
            _CACHE.clear()
        _CACHE[key] = (sig, text)
        return text
    except OSError:
        _CACHE.pop(key, None)
        return ""


def wrap_block(body: str) -> str:
    body = (body or "").strip()
    return "%s\n%s\n%s" % (RULES_BEGIN, body, RULES_END)


def render_agents_block(home: str, workspace: str) -> str:
    """拼接全局规则与项目规则正文（不含包裹标记）；home 与项目目录相同时不重复读取。"""
    sections = []
    seen = set()
    for label, directory in (("用户全局规则", home), ("当前项目规则", workspace)):
        if not directory:
            continue
        path = rules_file(directory)
        key = os.path.normcase(os.path.abspath(path))
        if key in seen:
            continue
        seen.add(key)
        content = read_rules_file(path).strip()
        if not content:
            continue
        truncated = ""
        if len(content) > MAX_RULE_CHARS:
            content = content[:MAX_RULE_CHARS]
            truncated = "\n\n（规则文件过长，仅载入前 %d 字）" % MAX_RULE_CHARS
        sections.append("## %s（%s）\n<!-- From: %s -->\n\n%s%s"
                        % (label, os.path.basename(path), os.path.abspath(path), content, truncated))
    if not sections:
        return ""
    return ("# AGENTS.md 自定义规则\n以下是用户通过 AGENTS.md 配置的自定义要求，"
            "请在遵守系统安全与工具约束的前提下执行：\n\n" + "\n\n".join(sections))


def replace_block(text: str, body: str) -> str:
    """只替换系统提示词中标记区块内的规则正文，其余段落原样保留。"""
    block = wrap_block(body)
    start = text.find(RULES_BEGIN)
    end = text.find(RULES_END, start + len(RULES_BEGIN)) if start >= 0 else -1
    if 0 <= start < end:
        after = end + len(RULES_END)
        return text[:start] + block + text[after:]
    # 标记残缺时清掉残留标记再整体追加一次，保证幂等不堆积。
    clean = text.replace(RULES_BEGIN, "").replace(RULES_END, "").rstrip()
    sep = "\n\n" if clean else ""
    return clean + sep + block
