# -*- coding: utf-8 -*-
"""内置工具集：文件 / 命令 / 网络 / Python 沙箱 / 记忆 / 时间。"""

from __future__ import annotations

from collections import deque
import fnmatch
import glob
import io
import json
import os
import re
import shutil
import stat
import subprocess
import locale
import sys
import tempfile
import time
import urllib.parse
import urllib.request
from typing import Any, Dict, List, Optional

from . import scratch, web_tools
from .tools import ToolError, tool
from .util import LOG, is_within, safe_join, truncate

BLOCKED_COMMAND_PATTERNS = [
    r"\bformat\s+[a-z]:",
    r"\bdel\s+/[fs]",
    r"\brm\s+-rf\s+/",
    r"\bshutdown\b",
    r"\btaskkill\s+/f\s+/im\s+system",
]

def _decode_command(data):
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        encoding = locale.getpreferredencoding(False)
        if os.name == "nt":
            import ctypes
            encoding = "cp%d" % (ctypes.windll.kernel32.GetConsoleOutputCP() or ctypes.windll.kernel32.GetOEMCP())
        return data.decode(encoding, "replace")


_UA = ("Mozilla/5.0 (Windows NT 6.1; Win64; x64) MiniAgent/0.1 "
       "(compatible; MSIE 9.0; Windows NT 6.1)")


def _format_search_results(results: List[Any], limit: int) -> str:
    items: List[str] = []
    for r in results[:limit]:
        if not isinstance(r, dict):
            continue
        title = re.sub(r"\s+", " ", str(r.get("title") or "")).strip() or "（无标题）"
        url = str(r.get("url") or "").strip()
        summary = re.sub(r"\s+", " ", str(r.get("summary") or "")).strip() or \
            re.sub(r"\s+", " ", str(r.get("snippet") or "")).strip()
        site = str(r.get("site_name") or "").strip()
        date = str(r.get("date") or "").strip()
        meta = " · ".join(x for x in (site, date[:10] if date else "") if x)
        lines = ["- " + title, "  " + url]
        if meta:
            lines.append("  来源：" + meta)
        if summary:
            lines.append("  摘要：" + summary)
        items.append("\n".join(lines))
    return "\n".join(items)


def _text_lines(path: str, snapshot=None):
    """按行处理，先用小样本判断编码，超长单行也限制内存。"""
    import codecs
    with (open(path, "rb") if snapshot is None else io.BytesIO(snapshot)) as raw:
        sample = raw.read(32768)
        if sample.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
            encoding = "utf-16"
        else:
            try:
                codecs.getincrementaldecoder("utf-8")(errors="strict").decode(sample, final=False)
                encoding = "utf-8-sig"
            except UnicodeDecodeError:
                encoding = "gbk"
        raw.seek(0)
        with io.TextIOWrapper(raw, encoding=encoding, errors="replace") as stream:
            while True:
                line = stream.readline(65537)
                if not line:
                    return
                if len(line) > 65536 and not line.endswith("\n"):
                    yield line[:65536] + "…[长行已截断]"
                    while line and not line.endswith("\n"):
                        line = stream.readline(65536)
                else:
                    yield line.rstrip("\n")


def _search_targets(folder, workspace, respect_ignore, use_rg):
    """rg 只枚举路径，匹配仍使用同一解码器，避免漏掉 GBK、UTF-16 文件。"""
    if respect_ignore and use_rg:
        # 只从绝对 PATH 目录找程序，不执行工作区里的同名脚本。
        for entry in os.get_exec_path():
            if not os.path.isabs(entry) or is_within(workspace, entry):
                continue
            exe = os.path.join(entry, "rg.exe" if os.name == "nt" else "rg")
            if os.path.isfile(exe) and os.access(exe, os.X_OK):
                try:
                    args = [exe, "--no-config", "--files", "--null", "--no-require-git",
                            "--no-ignore-global"]
                    for name in ("node_modules", "__pycache__", "dist", "build", "target"):
                        args.extend(["-g", "!**/%s/**" % name])
                    result = subprocess.run(args + ["--", folder], cwd=workspace, timeout=10,
                                            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
                    if result.returncode in (0, 1):
                        for path in result.stdout.split(b"\0"):
                            if path:
                                yield os.path.normpath(path.decode("utf8", "surrogateescape"))
                        return
                except (OSError, subprocess.TimeoutExpired):
                    pass
                break

    # 无外部依赖时按目录继承常见 .gitignore 规则，后面的 ! 规则可重新包含文件。
    rules = {}

    def ignored(path, directory):
        if not respect_ignore:
            return os.path.basename(path) == ".git"
        name = os.path.basename(path)
        skip = name.startswith(".") or directory and name in (
            "node_modules", "__pycache__", "dist", "build", "target")
        parent = os.path.dirname(path)
        while is_within(workspace, parent):
            if parent not in rules:
                try:
                    with open(os.path.join(parent, ".gitignore"), encoding="utf-8-sig", errors="replace") as f:
                        rules[parent] = [line.strip() for line in f if line.strip() and not line.startswith("#")]
                except OSError:
                    rules[parent] = []
            for rule in reversed(rules[parent]):
                if rule.endswith("/") and not directory:
                    continue
                pattern = rule.lstrip("!").rstrip("/")
                value = _posix(os.path.relpath(path, parent)) if "/" in pattern else name
                if fnmatch.fnmatch(value, pattern.lstrip("/")):
                    return not rule.startswith("!")
            if parent == workspace or parent == os.path.dirname(parent):
                break
            parent = os.path.dirname(parent)
        return skip

    for root, dirs, files in os.walk(folder):
        dirs[:] = [d for d in dirs if not ignored(os.path.join(root, d), True)]
        for name in files:
            path = os.path.join(root, name)
            if not ignored(path, False) and not os.path.islink(path):
                yield path


def register_builtins(registry, ctx) -> List[str]:
    """把内置工具注册进 registry。ctx: AgentContext（提供 cfg / memory / emit）。"""
    def workspace() -> str:
        return os.path.abspath(ctx.cfg.get("workspace", "."))
    memory = ctx.memory

    def _path(p: str) -> str:
        return safe_join(workspace(), p)

    def _guard(p: str, skill_read=False) -> str:
        ws = workspace()
        full = _path(p)
        if not is_within(ws, full):
            skills = getattr(getattr(ctx, "agent", None), "skills", None)
            if skill_read and skills and skills.resource(full):
                return full
            raise ToolError("拒绝访问工作目录之外的路径: %s（工作目录: %s）" % (full, ws))
        return full

    # 按会话保存最近读取的版本，只存摘要，不缓存文件正文。
    from . import changes
    versions = {}

    def version_key(path):
        return getattr(memory, "file_session", None), os.path.normcase(path)

    def remember_version(key, digest):
        if len(versions) >= 1024 and key not in versions:
            versions.pop(next(iter(versions)))
        versions[key] = digest

    # ── 文件 ──────────────────────────────────────────────
    @tool(description="列出 Python 类、方法、函数的行号与完整名称，供 read_file 的 symbol 使用")
    def get_symbols(path: str, query: str = "", max_results: int = 100) -> str:
        """查看 Python 文件结构。
        :param path: 工作区 Python 文件路径
        :param query: 按完整名称做不区分大小写的子串筛选
        :param max_results: 默认 100，最多 500
        """
        from . import symbols
        full = _guard(path)
        lines, entries, _ = symbols.parse(full)
        needle = query.casefold()
        found = [e for e in entries if needle in e.name.casefold()]
        limit = min(500, max(1, int(max_results)))
        header = "%s | %d 行 | %d 个匹配" % (_posix(os.path.relpath(full, workspace())), len(lines), len(found))
        if len(found) > limit:
            header += " [已截断，请用 query 筛选]"
        return "\n".join([header] + [e.label() for e in found[:limit]])

    @tool(description="读取文本、Word .docx 正文、Excel .xlsx 可见表的单元格原始值")
    def read_file(path: str, offset: int = 0, limit: int = 800,
                  line_numbers: bool = False, start_line: int = 0, hashline: bool = False,
                  include_info: bool = False, symbol: str = "") -> str:
        """读取文本文件内容。
        :param path: 文件路径，相对路径基于工作目录
        :param symbol: 用 get_symbols 的 Python 完整名称（如 Client.send）读取整个定义，含装饰器，自动返回区间锚点，不与行范围混用
        :param offset: 跳过的行数，默认 0
        :param limit: 最多读多少行，默认 800，0 表示全部
        :param start_line: 从第几行开始，直接使用 grep_text 的行号（从 1 开始），不要与 offset 同用
        :param hashline: 返回行锚点及整个读取范围的 range_anchor，用 start_line 和 limit 选定区间
        :param include_info: 附加读取范围、总行数和剩余行数，行号或锚点模式自动附加
        :param line_numbers: true 显示原始行号，编辑时去掉行号和竖线
        """
        full = _guard(path, skill_read=not symbol)
        if os.path.isdir(full):
            raise ToolError("路径是目录，请用 list_dir 查看: %s" % full)
        if not os.path.isfile(full):
            raise ToolError("文件不存在: %s" % full)
        start, count = max(0, int(offset)), max(0, int(limit))
        if start_line:
            if start_line < 1 or offset:
                raise ToolError("start_line 从 1 开始，不能与 offset 同用")
            start = start_line - 1
        remaining = 65536
        describe = include_info or hashline or line_numbers
        clipped = False
        body = []
        lines = []
        ext = os.path.splitext(full)[1].lower()
        track = ext not in (".docx", ".xlsx") and is_within(workspace(), full)
        if track:
            before = os.stat(full)
        with_range = hashline
        if symbol:
            from . import symbols
            if offset or start_line or limit not in (0, 800):
                raise ToolError("symbol 读取完整定义，不能同时指定行范围")
            code, entries, editable = symbols.parse(full)
            entry = symbols.resolve(entries, symbol)
            start, count = entry.first - 1, entry.last - entry.first + 1
            source = (line.rstrip("\n") for line in code)
            describe = line_numbers = True
            with_range = editable
            hashline = hashline and editable
        elif ext in (".docx", ".xlsx"):
            from .office import office_lines
            source = office_lines(full)
        elif ext in (".doc", ".xls", ".docm", ".xlsm", ".pdf", ".pptx", ".zip", ".exe"):
            raise ToolError("暂不支持 %s，请转换为 docx、xlsx 或纯文本。" % ext)
        else:
            source = _text_lines(full)
        source = iter(source)
        total = 0
        for i, line in enumerate(source):
            total = i + 1
            if i < start:
                continue
            if line.endswith("…[长行已截断]"):
                clipped = True
            if with_range:
                body.append(line)
            if hashline:
                line = "%s|%s" % (changes.line_anchor(i + 1, line), line)
            elif line_numbers:
                line = "%d|%s" % (i + 1, line)
            if len(line) >= remaining:
                clipped = True
                lines.append(line[:remaining] + "…[已达读取上限]")
                break
            lines.append(line)
            remaining -= len(line) + 1
            if count and len(lines) >= count:
                break
        if describe:
            total += sum(1 for _ in source)
            last = start + len(lines)
            span = "%d-%d" % (start + 1, last) if lines else "无内容"
            state = "剩余 %d 行" % (total - last) if last < total else "已到文件末尾"
            if clipped:
                state += "，内容已截断"
            label = _posix(os.path.relpath(full, workspace())) if track else path
            info = "[%s | %s/%d 行 | %s" % (label, span, total, state)
            if with_range and body and not clipped and track:
                info += " | range_anchor=" + changes.range_anchor(start + 1, last, "\n".join(body))
            lines.append(info + "]")
        if track and before.st_size <= changes.LIMIT:
            import hashlib
            digest = hashlib.sha256()
            with open(full, "rb") as raw:
                for chunk in iter(lambda: raw.read(131072), b""):
                    digest.update(chunk)
            after = os.stat(full)
            if (before.st_ino, before.st_size, before.st_mtime_ns) != (after.st_ino, after.st_size, after.st_mtime_ns):
                raise ToolError("读取期间文件已变化，请重试")
            remember_version(version_key(full), digest.hexdigest())
        return "\n".join(lines)

    @tool(risky=True, description="新建 Word 或 Excel 文件，不覆盖已有文件")
    def create_document(path: str, content: str) -> str:
        """生成文档。
        :param path: 工作目录内的 .docx 或 .xlsx 新文件名
        :param content: Word 用分段文本，支持 # 标题和 **粗体**；Excel 用制表符分列、换行分行，第一行是表头
        """
        from .office import create_office
        full = _guard(path)
        create_office(full, content)
        return "已新建 " + _posix(os.path.relpath(full, workspace()))

    @tool(risky=True, description="精确修改已有 UTF-8 文件。多处请一次传 edits，全部基于同一原文，必须唯一且不重叠，任一失败全部不写")
    def edit_file(path: str, old_string: Optional[str] = None, new_string: Optional[str] = None,
                  edits: Optional[List[Dict[str, str]]] = None, show_diff: bool = False) -> str:
        """局部修改现有文件。
        :param path: 工作区相对路径，建议先 read_file 核对
        :param old_string: 单处原文，保留缩进，不含行号
        :param new_string: 单处替换文本，空字符串删除片段
        :param edits: 1 到 100 项，不与单处参数混用。anchor 替换单行，insert_before 或 insert_after 传行锚点，在该行前或后插入 new_string，自动补换行。range_anchor 原样回传 hashline 读取结果中的区间标识，空串删除整段
        :param show_diff: true 附加修改差异，默认只返回原文件中的修改行号
        """
        full = _guard(path)
        if edits is None:
            edits = [{"old_string": old_string, "new_string": new_string}]
        elif old_string is not None or new_string is not None:
            raise ToolError("请单独传 edits，不能混用单处参数")
        key = version_key(full)
        try:
            locations, digest, preview = changes.edit_text(full, edits, versions.get(key), show_diff)
        except (ValueError, OSError) as exc:
            raise ToolError(str(exc))
        remember_version(key, digest)
        summary = "已修改 %s:%s（%d 处，原行号）" % (
            _posix(os.path.relpath(full, workspace())), "、".join(locations), len(edits))
        return summary + ("\n" + preview if preview else "")

    @tool(risky=True, description="写入文件（覆盖或追加）")
    def write_file(path: str, content: str, append: bool = False) -> str:
        """把文本写入文件，父目录自动创建。
        :param path: 目标文件路径
        :param content: 要写入的内容
        :param append: true 为追加，false 为覆盖
        """
        full = _guard(path)
        if full.lower().endswith((".doc", ".docx", ".xls", ".xlsx", ".xlsm", ".docm", ".pdf", ".pptx")):
            raise ToolError("文本工具不能写入 Office 或 PDF 文件，请另存为 .txt 或 .csv。")
        d = os.path.dirname(full)
        if d and not os.path.isdir(d):
            os.makedirs(d, exist_ok=True)
        mode = "a" if append else "w"
        with io.open(full, mode, encoding="utf-8") as fh:
            fh.write(content)
        versions.pop(version_key(full), None)
        return "已写入 %s（%d 字符）" % (_posix(os.path.relpath(full, workspace())), len(content))

    @tool(description="清理本轮任务产生的临时文件（仅限本轮专属临时目录内）")
    def delete_temp_files(paths: List[str]) -> str:
        """删除本轮临时目录里的文件或子目录，自动放行。用户原有文件和工作区其他路径会被拒绝。
        :param paths: 要删除的临时文件或目录路径列表，如 ["%MINIAGENT_TMP%/data.json"]；传 ["%MINIAGENT_TMP%"] 清空本轮全部临时文件
        """
        cur = scratch.current()
        if not cur:
            raise ToolError("当前没有进行中的任务临时目录，无法清理")
        if not cur.path:
            return "本轮尚未创建临时文件，无需清理。"
        if not paths or not isinstance(paths, list):
            raise ToolError("paths 必须是非空路径列表")
        cur.verify()
        base = os.path.normcase(cur.path)
        targets = []
        for raw in paths:
            text = str(raw or "").strip()
            if not text:
                raise ToolError("存在空路径，已拒绝执行")
            m = re.match(r"^%MINIAGENT_TMP%([/\\]|$)", text, re.I)
            if m:
                rel = text[len("%MINIAGENT_TMP%"):].lstrip("/\\")
                full = os.path.abspath(os.path.join(cur.path, rel)) if rel else os.path.abspath(cur.path)
            else:
                full = os.path.abspath(os.path.join(workspace(), text))
            norm = os.path.normcase(full)
            if norm != base and not norm.startswith(base + os.sep):
                raise ToolError("只能删除本轮临时目录（%s）内的临时文件，已拒绝：%s" % (cur.path, text))
            # 逐级检查真实存在的路径段，拒绝符号链接和目录联接，防止穿透删到外部。
            part = full
            while True:
                if os.path.lexists(part):
                    info = os.lstat(part)
                    if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & 1024:
                        raise ToolError("临时路径包含链接，已拒绝删除：%s" % part)
                if os.path.normcase(part) == base:
                    break
                part = os.path.dirname(part)
            if full not in targets:
                targets.append(full)

        def _force(func, path, _exc):
            os.chmod(path, stat.S_IWRITE)
            func(path)

        removed, missing, failed = [], [], []
        for full in sorted(targets, key=len, reverse=True):
            label = "%MINIAGENT_TMP%" if os.path.normcase(full) == base else (
                "%MINIAGENT_TMP%/" + _posix(os.path.relpath(full, cur.path)))
            if not os.path.lexists(full):
                missing.append(label)
                continue
            try:
                if os.path.isdir(full) and not os.path.islink(full):
                    shutil.rmtree(full, onerror=_force)
                else:
                    os.chmod(full, stat.S_IWRITE)
                    os.remove(full)
                removed.append(label)
            except OSError as exc:
                failed.append("%s（%s）" % (label, exc.strerror or exc))
        if failed and not removed:
            raise ToolError("临时文件清理失败，文件可能被占用：" + "；".join(failed))
        parts = []
        if removed:
            parts.append("已清理 %d 项临时文件：%s" % (len(removed), "、".join(removed[:10])))
        if missing:
            parts.append("%d 项本就不存在已跳过" % len(missing))
        if failed:
            parts.append("%d 项未能删除（可能被占用）：%s" % (len(failed), "；".join(failed)))
        return "；".join(parts) or "没有需要清理的临时文件。"

    def check_path(full, directory=True):
        try:
            mode = os.stat(full).st_mode
        except FileNotFoundError:
            raise ToolError("路径不存在: %s" % full)
        except NotADirectoryError:
            raise ToolError("上级路径不是目录: %s" % full)
        except PermissionError:
            raise ToolError("无权访问: %s" % full)
        if directory and not stat.S_ISDIR(mode):
            raise ToolError("路径是文件，不是目录: %s" % full)

    def truncated_rows(rows, limit, total=None):
        # 流式搜索只多取一条，避免为了统计总数扫描整个工作区。
        count = "共 %d 条，剩余 %d 条" % (total, total - limit) if total else "至少还有 1 条，未统计总数"
        return "[已截断，显示前 %d 条，%s，请缩小范围或提高上限]\n%s" % (
            limit, count, "\n".join(rows[:limit]))

    @tool(description="列出工作区相对路径，目录以 / 结尾，超限标明已截断")
    def list_dir(path: str = ".", recursive: bool = False, max_entries: int = 300,
                 detailed: bool = False) -> str:
        """列出目录里的文件和子目录。
        :param path: 目录路径
        :param recursive: 是否递归
        :param max_entries: 最多返回多少条
        :param detailed: 附加文件大小（字节）和本地修改时间
        """
        full = _guard(path, skill_read=True)
        check_path(full)
        limit = max(1, int(max_entries))
        package = not is_within(workspace(), full)
        def describe(rel):
            target = os.path.join(full, rel)
            label = _posix(rel if package else os.path.relpath(target, workspace())) + ("/" if os.path.isdir(target) else "")
            if not detailed:
                return label
            try:
                info = os.lstat(target)
                size = "%d B" % info.st_size if stat.S_ISREG(info.st_mode) else "-"
                return "%s\t%s\t%s" % (label, size, time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(info.st_mtime)))
            except OSError:
                return label + "\t（元信息不可用）"

        items: List[str] = []
        if recursive:
            for root, dirs, files in os.walk(full):
                dirs[:] = [d for d in dirs if not d.startswith(".") and
                           (not package or ctx.agent.skills.resource(os.path.join(root, d)))]
                for name in dirs + files:
                    if len(items) >= limit:
                        return truncated_rows(items, limit)
                    items.append(describe(os.path.relpath(os.path.join(root, name), full)))
        else:
            names = sorted(os.listdir(full))
            items = [describe(name) for name in names[:limit]]
            if len(names) > limit:
                return truncated_rows(items, limit, len(names))
        return "\n".join(items) or "（空目录）"

    @tool(description="按通配符查找文件，返回工作区相对路径。最多 1000 条，超限标明已截断")
    def search_files(pattern: str, root: str = ".", max_results: int = 100) -> str:
        """用 glob 通配符搜索文件路径。
        :param pattern: 通配符，例如 **/*.py 或 *.txt
        :param root: 搜索根目录
        :param max_results: 最多返回多少条
        """
        base = _guard(root)
        check_path(base)
        if os.path.isabs(pattern) or os.path.splitdrive(pattern)[0] or ".." in pattern.replace("\\", "/").split("/"):
            raise ToolError("搜索模式必须在指定目录内")
        hits = glob.iglob(os.path.join(glob.escape(base), pattern), recursive=True)
        rel = []
        limit = min(1000, max(1, int(max_results)))
        for hit in hits:
            if len(rel) >= limit:
                return truncated_rows(sorted(rel), limit)
            rel.append(_posix(os.path.relpath(_guard(hit), workspace())))
        return "\n".join(sorted(rel)) or "（无匹配）"

    @tool(description="搜索文本，返回工作区路径:行号:原文。准备编辑时传 hashline=true，命中行锚点可直接用于 edit_file")
    def grep_text(pattern: str, path: str = ".", file_glob: str = "*",
                  max_results: int = 50, context: int = 0, literal: bool = False,
                  mode: str = "content", respect_ignore: bool = True, case_sensitive: bool = False,
                  hashline: bool = False) -> str:
        """按关键词检索文件内容。
        :param hashline: 准备编辑时设为 true，content 模式完整 UTF-8 命中行返回 路径:行号#摘要:正文，可直接传行号#摘要给 edit_file 的 anchor、insert_before 或 insert_after
        :param pattern: 关键词或正则表达式
        :param path: 文件或目录路径
        :param file_glob: 只匹配这些文件名，如 *.py
        :param max_results: 命中数上限，默认 50，最多 1000
        :param literal: true 按普通文本匹配，默认正则
        :param case_sensitive: true 区分大小写，默认忽略
        :param mode: content 返回匹配行，files 仅路径，count 每文件匹配行数；后两种按文件数限量
        :param respect_ignore: 默认遵循忽略规则并跳过依赖和构建目录，false 包含这些文件
        :param context: 每个命中前后各显示几行（0 到 10），上下文行号后用竖线
        """
        radius = min(10, max(0, int(context)))
        full = _guard(path)
        check_path(full, directory=False)
        limit = min(1000, max(1, int(max_results)))
        try:
            rx = re.compile(re.escape(pattern) if literal else pattern, 0 if case_sensitive else re.I)
        except Exception as exc:
            raise ToolError("正则有误: %s" % exc)
        if mode not in ("content", "files", "count"):
            raise ToolError("mode 仅支持 content、files、count")
        if os.path.isfile(full):
            targets = [full]
        else:
            targets = (p for p in _search_targets(full, workspace(), respect_ignore,
                                                  ctx.cfg.get("use_ripgrep", False))
                       if fnmatch.fnmatch(os.path.basename(p), file_glob))
        out: List[str] = []
        matches = 0
        for target in targets:
            rel = _posix(os.path.relpath(target, workspace()))
            before = deque(maxlen=radius)
            through = count = 0
            try:
                target = _guard(target)
                snapshot = digest = None
                if hashline and mode == "content":
                    # 仅为命中文件取快照，锚点和版本必须来自同一份内容。
                    if not any(rx.search(row) for row in _text_lines(target)):
                        continue
                    try:
                        snapshot = changes._read(target)
                        if snapshot is not None:
                            if b"\0" in snapshot or b"\r" in snapshot.replace(b"\r\n", b""):
                                snapshot = None
                            else:
                                snapshot.decode("utf-8-sig")
                    except ValueError:
                        snapshot = None
                for i, line in enumerate(_text_lines(target, snapshot), 1):
                    hit = rx.search(line)
                    if hit:
                        if matches >= limit and (mode == "content" or not count):
                            return "[已截断，显示前 %d 条，请缩小范围或提高上限]\n%s" % (limit, "\n".join(out))
                        count += 1
                        if mode == "files":
                            break
                        if mode == "count":
                            continue
                        matches += 1
                        out.extend(before)
                        before.clear()
                        through = i + radius
                    if mode == "content" and (radius or hit):
                        label = str(i)
                        if hit and snapshot is not None and len(line) <= 200:
                            if digest is None:
                                digest = changes._hash(snapshot)
                                remember_version(version_key(target), digest)
                            label = changes.line_anchor(i, line)
                        row = "%s:%s%s%s" % (rel, label, ":" if hit else "|", truncate(line, 200))
                        if i <= through:
                            out.append(row)
                        else:
                            before.append(row)
                if count and mode != "content":
                    matches += 1
                    out.append(rel if mode == "files" else "%s:%d" % (rel, count))
            except OSError:
                continue
        return "\n".join(out) or "（无匹配）"

    # ── 命令 ──────────────────────────────────────────────
    shell = os.path.basename(os.environ.get("COMSPEC") or "cmd.exe") if os.name == "nt" else "/bin/sh"

    @tool(risky=True, description="使用 %s 语法执行命令，返回退出码、stdout 和 stderr" % shell)
    def run_command(command: str, cwd: str = "", timeout: int = 60) -> str:
        """执行一条 shell 命令并返回输出。
        :param command: 命令字符串，例如 dir 或 python --version
        :param cwd: 工作目录，留空用默认工作目录
        :param timeout: 超时秒数
        """
        low = command.lower()
        for pat in BLOCKED_COMMAND_PATTERNS:
            if re.search(pat, low):
                raise ToolError("已拦截高危命令（命中规则 %s）" % pat)
        workdir = _guard(cwd) if cwd else workspace()
        check_path(workdir)
        try:
            proc = subprocess.Popen(command, shell=True, cwd=workdir, env=scratch.child_env(),
                                    stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            try:
                output, errors = proc.communicate(timeout=max(1, int(timeout)))
            except subprocess.TimeoutExpired:
                # 先结束命令树，单独关掉 cmd 会留下它启动的程序。
                if os.name == "nt" and proc.poll() is None:
                    taskkill = os.path.join(os.environ["SystemRoot"], "System32", "taskkill.exe")
                    try:
                        subprocess.run([taskkill, "/PID", str(proc.pid), "/T", "/F"],
                                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=5)
                    except (OSError, subprocess.TimeoutExpired):
                        pass
                if proc.poll() is None:
                    proc.kill()
                proc.wait()
                raise
        except subprocess.TimeoutExpired:
            return "命令超时（%s 秒）" % timeout
        except Exception as exc:
            return "执行失败: %s: %s" % (type(exc).__name__, exc)
        head = "[退出码 %d] [shell: %s]" % (proc.returncode, shell)
        out, err = _decode_command(output), _decode_command(errors)
        budget = max(3000, 6000 - len(err))
        return "%s\n[stdout]\n%s\n[stderr]\n%s" % (
            head, truncate(out, budget) or "（空）", truncate(err, max(3000, 6000 - len(out))) or "（空）")

    # ── 网络 ──────────────────────────────────────────────

    @tool(description="抓取网页正文（供应商接口返回 Markdown；不可用时退回下载 HTML 去标签）")
    def fetch_url(url: str, max_chars: int = 6000) -> str:
        """抓取网页并返回正文。
        :param url: 以 http/https 开头的网址
        :param max_chars: 正文最多保留多少字符
        """
        url = str(url or "").strip()
        if not url.lower().startswith(("http://", "https://")):
            raise ToolError("URL 必须以 http:// 或 https:// 开头")
        if len(url) > 8192:
            raise ToolError("URL 太长（最多 8192 个字符）")
        parts = urllib.parse.urlsplit(url)
        if parts.username or parts.password:
            raise ToolError("URL 不能携带用户名或密码")
        provider_err = ""
        body = web_tools.post(ctx.cfg, "fetch", {"url": url})
        if body is not None:
            if "_error" not in body:
                content = str(body.get("content") or "").strip()
                title = str(body.get("title") or "").strip()
                if content:
                    text = ("# " + title + "\n\n" + content) if title else content
                    return truncate(text, max_chars)
                provider_err = "供应商接口没有取到正文"
            else:
                provider_err = body.get("_error") or "供应商接口失败"
            LOG.warning("供应商 Fetch 接口失败，改用直接抓取: %s", provider_err)
        req = urllib.request.Request(url, headers={"User-Agent": _UA})
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                raw = resp.read(2 * 1024 * 1024)
                ctype = resp.headers.get("Content-Type", "")
        except Exception as exc:
            msg = "抓取失败: %s: %s" % (type(exc).__name__, exc)
            if provider_err:
                msg += "（供应商接口：%s）" % provider_err
            return msg
        enc = "utf-8"
        m = re.search(r"charset=([\w\-]+)", ctype, re.I)
        if m:
            enc = m.group(1)
        else:
            m2 = re.search(rb'charset=["\']?([\w\-]+)', raw[:2048], re.I)
            if m2:
                enc = m2.group(1).decode("ascii", "replace")
        try:
            text = raw.decode(enc, "replace")
        except Exception:
            text = raw.decode("utf-8", "replace")
        if "<html" in text[:2000].lower() or "<body" in text[:2000].lower():
            text = re.sub(r"(?is)<(script|style|noscript).*?</\1>", " ", text)
            text = re.sub(r"(?s)<[^>]+>", "\n", text)
            text = re.sub(r"\n{3,}", "\n\n", text)
            text = re.sub(r"[ \t]{2,}", " ", text)
        result = truncate(text.strip(), max_chars)
        if provider_err:
            result = "（供应商接口没成功：%s，已改用备用抓取）\n%s" % (provider_err, result)
        return result

    @tool(description="联网搜索，优先使用供应商接口，不可用时切换到内置搜索。返回标题、链接和摘要。")
    def web_search(query: str, max_results: int = 5) -> str:
        """搜索网页。
        :param query: 搜索关键词，可用 site:github.com、lang:zh、after:2025-01-01 等语法
        :param max_results: 返回条数（1～50）
        """
        query = str(query or "").strip()
        if not query:
            raise ToolError("搜索关键词不能为空")
        if len(query) > 10000:
            raise ToolError("搜索关键词太长（最多 10000 个字符）")
        try:
            limit = int(max_results)
        except Exception:
            limit = 5
        limit = max(1, min(50, limit))

        body = web_tools.post(ctx.cfg, "search", {"query": query, "count": limit})
        if body and body.get("results"):
            results = _format_search_results(body["results"], limit)
            if body.get("overview"):
                results += "\n百炼模型概述（非原文）：\n" + str(body["overview"])[:1200]
            return results
        reason = (body or {}).get("_error")
        if reason:
            LOG.warning("供应商搜索失败，改用内置搜索: %s", reason)
        rows = web_tools.fallback_search(query, limit, _UA)
        notice = "（供应商搜索：%s，已切换到内置搜索）\n" % reason if reason else ""
        if not rows:
            return notice + "未获取到可靠的相关结果。请换关键词，或用 fetch_url 阅读已知来源。"
        return notice + _format_search_results(rows, limit)

    # ── Python 沙箱 ────────────────────────────────────────
    @tool(risky=True, description="在独立子进程里执行 Python 代码片段")
    def python_eval(code: str, timeout: int = 30) -> str:
        """执行 Python 代码并返回 stdout（子进程隔离，可超时终止）。
        :param code: Python 代码，需要输出请 print
        :param timeout: 超时秒数
        """
        tmp = ""
        try:
            fd, tmp = tempfile.mkstemp(prefix="miniagent_", suffix=".py", dir=scratch.directory())
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(code)
            proc = subprocess.run(
                [sys.executable, "-X", "utf8", tmp],
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                timeout=max(1, int(timeout)), cwd=workspace(), env=scratch.child_env(),
            )
        except subprocess.TimeoutExpired:
            return "执行超时（%s 秒）" % timeout
        except Exception as exc:
            return "执行失败: %s: %s" % (type(exc).__name__, exc)
        finally:
            if tmp and os.path.isfile(tmp):
                try:
                    os.remove(tmp)
                except Exception:
                    pass
        out = proc.stdout.decode("utf-8", "replace")
        return "[退出码 %d]\n%s" % (proc.returncode, truncate(out, 6000))

    # ── 记忆 / 环境 ────────────────────────────────────────
    @tool(description="写入长期记忆（跨会话保留）")
    def remember(text: str, tag: str = "note") -> str:
        """把重要信息写入长期记忆文件。
        :param text: 要记住的内容
        :param tag: 分类标签
        """
        return memory.remember(text, tag)

    @tool(description="检索长期记忆")
    def recall(keyword: str = "") -> str:
        """按关键词检索长期记忆，留空返回最近内容。
        :param keyword: 关键词
        """
        return memory.recall(keyword)

    @tool(description="获取当前日期时间")
    def get_time() -> str:
        """返回当前系统时间和星期。"""
        return time.strftime("%Y-%m-%d %H:%M:%S %A", time.localtime())

    # ── 结构化提问（参考 Kimi Code AskUserQuestion 设计）──
    def ask_user_question(questions: list, background: bool = False) -> str:
        """向用户弹出结构化选择题，收集偏好或澄清歧义。
        :param questions: 1 到 4 个问题，每个问题含 question、header、options(2~4 个 label/description)、multi_select
        """
        if str(ctx.cfg.get("permission_mode", "ask") or "ask") == "never":
            return "当前为完全自动模式，提问工具已禁用，请根据上下文自行判断并继续，不要反复提问。"
        handler = getattr(ctx, "ask_user_handler", None)
        if not callable(handler):
            return "当前环境不支持弹窗提问，请直接在文字回复中向用户提问，不要再调用本工具。"
        if not isinstance(questions, list) or not (1 <= len(questions) <= 4):
            raise ToolError("questions 需要是 1 到 4 个问题的列表")
        seen_q = set()
        norm = []
        for item in questions:
            if not isinstance(item, dict):
                raise ToolError("每个问题必须是 JSON 对象")
            q = str(item.get("question", "") or "").strip()
            opts = item.get("options")
            if not q or q in seen_q:
                raise ToolError("问题内容不能为空且不能重复：%r" % q)
            seen_q.add(q)
            if not isinstance(opts, list) or not (2 <= len(opts) <= 4):
                raise ToolError("问题「%s」需要 2 到 4 个选项" % q)
            seen_l = set()
            clean_opts = []
            for o in opts:
                if isinstance(o, str):
                    label, desc = o.strip(), ""
                elif isinstance(o, dict):
                    label = str(o.get("label", "") or "").strip()
                    desc = str(o.get("description", "") or "").strip()
                else:
                    label, desc = "", ""
                if not label or label in seen_l:
                    raise ToolError("问题「%s」的选项名称不能为空且不能重复：%r" % (q, label))
                seen_l.add(label)
                clean_opts.append({"label": label, "description": desc})
            norm.append({
                "question": q,
                "header": str(item.get("header", "") or "").strip()[:12],
                "options": clean_opts,
                "multi_select": bool(item.get("multi_select", False)),
            })
        try:
            result = handler(norm)
        except Exception as exc:
            LOG.warning("提问回调异常: %s", exc)
            return "提问窗口出现异常，用户未能作答。请根据上下文自行判断继续，不要重复提问。"
        if not isinstance(result, dict):
            result = {"answers": {}}
        if not result.get("answers"):
            result = {"answers": {}, "note": result.get("note") or
                      "用户没有作答并关闭了问题，请根据上下文自行判断继续，不要重复提问。"}
        return json.dumps(result, ensure_ascii=False)

    # ── 自身配置查看与安全更新（供 updateConfig 技能调用）──
    def update_config(action: str = "apply", reasoning_effort: Optional[str] = None,
                      ui_theme_mode: Optional[str] = None, temperature: Optional[float] = None,
                      max_tokens: Optional[int] = None, system_prompt: Optional[str] = None,
                      active_model: Optional[str] = None, provider: Optional[dict] = None,
                      model: Optional[dict] = None, activate_new_model: bool = False) -> str:
        """查看或修改 MiniAgent 白名单内的模型与界面配置（自动备份并热重载，不回显 API Key）。"""
        rt = getattr(ctx, "runtime", None)
        if rt is None or not hasattr(rt, "models"):
            return "当前运行环境不支持通过工具更新运行时配置，请引导用户在设置页手动修改。"

        from .models import effort_codes

        def masked_providers():
            out = []
            for p in rt.models.providers():
                out.append({"id": p["id"], "name": p["name"], "type": p["type"],
                            "api_base": p["api_base"], "enabled": p["enabled"],
                            "has_key": bool(p.get("api_key"))})
            return out

        def snapshot():
            keys = ("provider", "model", "api_base", "api_key", "reasoning_effort",
                    "temperature", "max_tokens", "system_prompt", "ui_theme_mode", "active_model")
            return ({k: rt.cfg.get(k) for k in keys},
                    [dict(x) for x in rt.models.providers()],
                    [dict(x) for x in rt.models.entries()])

        def restore(snap):
            keys, provs, models = snap
            for k, v in keys.items():
                rt.cfg.set(k, v)
            rt.cfg.set("providers", provs)
            rt.cfg.set("models", models)
            rt.models.refresh()
            rt.cfg.save(rt.config_path)
            rt.rebuild_llm()

        has_changes = (any(x is not None for x in (reasoning_effort, ui_theme_mode, temperature,
                                                   max_tokens, system_prompt, active_model))
                       or bool(provider or model))
        if str(action or "").strip().lower() in ("get", "read", "status") or not has_changes:
            models = rt.models.list_models()
            for item in models:
                # 保留 false 和 0，省去未设置的可选字段。
                for key in list(item):
                    if item[key] in (None, "", [], {}):
                        del item[key]
            cfg_dict = {
                "config_path": rt.config_path,
                "active_model_id": rt.models.active_id(),
                "available_efforts": effort_codes(rt.models.active()),
                "has_key": bool(rt.cfg.get("api_key")),
                "reasoning_effort": rt.cfg.get("reasoning_effort", ""),
                "ui_theme_mode": rt.cfg.get("ui_theme_mode", "dark"),
                "temperature": rt.cfg.get("temperature", 0.3),
                "max_tokens": rt.cfg.get("max_tokens", 0),
                "permission_mode": rt.cfg.get("permission_mode", "ask"),
                "providers": masked_providers(),
                "models": models,
            }
            if not cfg_dict["active_model_id"]:
                cfg_dict.update({k: rt.cfg.get(k, "") for k in ("provider", "model", "api_base")})
            return json.dumps(cfg_dict, ensure_ascii=False, separators=(",", ":"))

        # ── 预检全部参数（先校验后写盘）──
        eff = "" if reasoning_effort is None else str(reasoning_effort).strip().lower()
        if eff == "off":
            eff = "none"
        if ui_theme_mode is not None and str(ui_theme_mode).strip().lower() not in ("dark", "light"):
            raise ToolError("ui_theme_mode 只能是 dark 或 light")
        if temperature is not None and not (0.0 <= float(temperature) <= 2.0):
            raise ToolError("temperature 必须在 0 到 2 之间")
        if max_tokens not in (None, 0) and not (256 <= int(max_tokens) <= 32768):
            raise ToolError("max_tokens 必须为 0（自动）或在 256 到 32768 之间")
        if provider is not None:
            if not isinstance(provider, dict) or not str(provider.get("name", "") or "").strip():
                raise ToolError("provider 必须包含非空 name")
            if provider.get("api_key"):
                raise ToolError("请在设置 → 模型服务中填写 API Key，勿通过对话发送密钥。")
            ptype = str(provider.get("type", "openai") or "openai").lower()
            if ptype not in ("openai", "openai_compat", "anthropic"):
                raise ToolError("provider.type 只支持 openai 或 anthropic")
        if model is not None:
            if not isinstance(model, dict) or not str(model.get("provider_id", "") or "").strip() \
                    or not str(model.get("model", "") or "").strip():
                raise ToolError("model 必须包含 provider_id（所属供应商 id）和 model（模型名称）")

        snap = snapshot()
        backup_path = ""
        try:
            import shutil
            if os.path.isfile(rt.config_path):
                bdir = os.path.join(rt.home, "backups")
                if not os.path.isdir(bdir):
                    os.makedirs(bdir)
                stamp = time.strftime("%Y%m%d-%H%M%S")
                backup_path = os.path.join(bdir, "config-%s.bak" % stamp)
                if os.path.exists(backup_path):
                    backup_path = os.path.join(bdir, "config-%s-%d.bak" % (stamp, int(time.time() * 1000) % 1000))
                shutil.copy2(rt.config_path, backup_path)
        except Exception as exc:
            raise ToolError("备份原配置失败，为安全起见本次未做任何修改：%s" % exc)
        changed = []
        new_model_id = ""
        try:
            if provider:
                item = dict(provider)
                item["type"] = "anthropic" if str(item.get("type", "")).lower() == "anthropic" else "openai"
                r = rt.models.upsert_provider(item)
                if not r.get("ok"):
                    raise ToolError(str(r.get("message", "保存供应商失败")))
                changed.append("供应商「%s」" % item.get("name"))
            if model:
                if not rt.models.get_provider(model["provider_id"]):
                    raise ToolError("找不到模型所属的供应商")
                item = dict(model)
                if not item.get("id"):
                    import re as _re
                    import uuid as _uuid
                    slug = _re.sub(r"[^A-Za-z0-9._-]", "-", str(item["model"]))[:20].strip("-") or "m"
                    mid = (str(item["provider_id"]) + "-" + slug)[:46]
                    ids = {e["id"] for e in rt.models.entries()}
                    while mid in ids:
                        mid = mid[:40] + "-" + _uuid.uuid4().hex[:5]
                    item["id"] = mid
                r = rt.models.upsert(item)
                if not r.get("ok"):
                    raise ToolError(str(r.get("message", "保存模型失败")))
                new_model_id = item["id"]
                changed.append("模型「%s」" % (item.get("label") or item["model"]))
                if activate_new_model:
                    result = rt.models.set_active(new_model_id)
                    if not result["ok"]:
                        raise ToolError(result["message"])
                    changed.append("切换当前模型")
            if active_model and str(active_model).strip():
                want = str(active_model).strip()
                candidates = [e for e in rt.models.entries() if e.get("enabled", True)]
                hit = next((e for e in candidates if e["id"] == want), None)
                if hit is None:
                    hits = [e for e in candidates if e.get("model") == want]
                    if len(hits) == 1:
                        hit = hits[0]
                if hit is None:
                    avail = ", ".join("%s(%s)" % (e["label"], e["id"]) for e in candidates[:15])
                    raise ToolError("找不到模型「%s」，可用模型：%s" % (want, avail))
                rt.models.set_active(hit["id"])
                changed.append("切换当前模型到「%s」" % hit["label"])
            if reasoning_effort is not None:
                allowed = effort_codes(rt.models.active())
                if eff and eff not in allowed:
                    raise ToolError("当前模型不支持思考档位 %s，可用：%s。传空字符串恢复默认。" %
                                    (eff, " / ".join(allowed) or "无"))
                # 同步当前模型的思考记忆，否则 ModelConfigView 会用旧模型记忆压过这里的新值。
                r_eff = rt.models.set_effort(rt.models.active_id(), eff)
                if not r_eff.get("ok"):
                    rt.cfg.set("reasoning_effort", eff)
                changed.append("思考强度=%s" % (eff or "默认"))
            if ui_theme_mode is not None:
                ui_mode = str(ui_theme_mode).strip().lower()
                rt.cfg.set("ui_theme_mode", ui_mode)
                changed.append("主题=%s" % ui_mode)
            if temperature is not None:
                rt.cfg.set("temperature", float(temperature))
                changed.append("temperature=%s" % float(temperature))
            if max_tokens is not None:
                rt.cfg.set("max_tokens", int(max_tokens))
                rt.models.set_max_output(rt.models.active_id(), int(max_tokens))
                changed.append("max_tokens=%d" % int(max_tokens))
            if system_prompt:
                rt.cfg.set("system_prompt", str(system_prompt).strip())
                changed.append("系统提示词")

            rt.cfg.save(rt.config_path)
            rt.rebuild_llm()
            if system_prompt:
                rt.kernel.section("persona", str(system_prompt).strip(), order=0)
        except ToolError:
            restore(snap)
            raise
        except Exception as exc:
            restore(snap)
            raise ToolError("更新配置失败，已回滚到原配置：%s" % exc)

        cb = getattr(ctx, "config_changed_handler", None)
        if callable(cb):
            try:
                cb({"ui_theme_mode": str(ui_theme_mode).strip().lower() if ui_theme_mode else "",
                    "active_model": rt.models.active_id()})
            except Exception:
                pass
        active = rt.models.active() or {}
        return json.dumps({
            "ok": True, "changed": changed,
            "active_model_id": rt.models.active_id(),
            "model": rt.cfg.get("model", ""),
            "provider": rt.cfg.get("provider", ""),
            "active_label": active.get("label", ""),
            "config_path": rt.config_path, "backup": backup_path,
            "note": "配置已保存到用户目录并立即热生效（无需重启），旧配置已自动备份。API Key 已隐藏不回显。",
        }, ensure_ascii=False)

    registered: List[str] = []
    for fn in (read_file, get_symbols, edit_file, write_file, create_document, delete_temp_files, list_dir, search_files, grep_text,
               run_command, fetch_url, web_search, python_eval,
               remember, recall, get_time):
        t = registry.register_func(fn, source="builtin")
        if fn is edit_file:
            props = t.parameters["properties"]
            props["edits"].update(type="array", items={
                "type": "object", "required": ["new_string"],
                "properties": {k: {"type": "string"} for k in ("old_string", "anchor", "insert_before", "insert_after", "range_anchor", "new_string")}})
            props["old_string"]["type"] = props["new_string"]["type"] = "string"
        registered.append(t.name)
    t_ask = registry.register_func(ask_user_question, source="builtin")
    t_ask.description = (
        "执行中需要用户拍板时弹出选项卡向用户提问（1~4 个问题，每题 2~4 个选项，可单选或多选，用户也可自由输入）。"
        "适用：收集偏好、消除需求歧义、在多种方案间让用户选择。能根据上下文合理判断或无关紧要的小决定不要滥用。"
        "推荐选项放第一个。返回 JSON：answers 以问题原文为键、所选 label 为值（多选用逗号连接，自由输入则返回用户原文）；"
        "若 answers 为空且带 note，表示用户跳过或关闭未作答，不要把它当成选了推荐项，请自行决定且不要重复追问。\n"
        "注意：调用时请传 questions 数组，每项字段为 question(问题文本)、header(不超过12字分类短标签，可空)、"
        'options(数组，每项为 {"label": 简短名称, "description": 利弊说明})、multi_select(布尔值，默认 false)。'
    )
    t_ask.parameters = {
        "type": "object",
        "properties": {
            "questions": {
                "type": "array",
                "minItems": 1,
                "maxItems": 4,
                "description": "要向用户提问的问题列表（1~4 个）",
                "items": {
                    "type": "object",
                    "properties": {
                        "question": {"type": "string", "description": "具体明确的问题文本"},
                        "header": {"type": "string", "description": "简短分类标签（最多 12 个字，可留空）"},
                        "options": {
                            "type": "array",
                            "minItems": 2,
                            "maxItems": 4,
                            "description": "2~4 个互不相同、有实际意义的选项，不要把其它/Other 写进选项，界面会自动提供自由输入",
                            "items": {
                                "type": "object",
                                "properties": {
                                    "label": {"type": "string", "description": "简短选项名称（1~8 个字）"},
                                    "description": {"type": "string", "description": "简短说明这个选项的影响或利弊，可留空"},
                                },
                                "required": ["label"],
                            },
                        },
                        "multi_select": {"type": "boolean", "description": "是否允许多选，默认 false"},
                    },
                    "required": ["question", "options"],
                },
            }
        },
        "required": ["questions"],
    }
    registered.append(t_ask.name)

    t_cfg = registry.register_func(update_config, name="update_config", source="builtin", risky=True)
    t_cfg.description = (
        "查看或修改 MiniAgent 自身配置（供 updateConfig 技能调用，修改前经用户权限确认、自动时间戳备份、写后立即热重载）。"
        "可改：供应商 provider（新增/更新，密钥只在设置页填写）、供应商下的模型 model、切换当前模型 active_model 或 activate_new_model、"
        "思考强度 reasoning_effort、界面主题 ui_theme_mode(dark/light)、temperature、max_tokens、system_prompt。"
        "不可修改：permission_mode 权限模式（请让用户在设置页手动改）、其它任意配置键。返回 JSON 不回显 API Key。"
    )
    t_cfg.parameters = {
        "type": "object",
        "properties": {
            "action": {"type": "string", "description": "get 表示只读查看当前脱敏配置；apply（默认）表示应用下面的修改项"},
            "reasoning_effort": {"type": "string", "description": "按 get 的 available_efforts 原值填写。切换时按目标模型校验，max 与 xhigh 不互换，空字符串恢复默认"},
            "ui_theme_mode": {"type": "string", "description": "界面颜色模式：dark（深色模式）或 light（浅色模式）"},
            "temperature": {"type": "number", "description": "采样温度 0~2，不传表示不修改"},
            "max_tokens": {"type": "integer", "description": "最大输出 token 数，0 自动或 256~32768，不传表示不修改"},
            "system_prompt": {"type": "string", "description": "系统提示词，不传表示不修改"},
            "active_model": {"type": "string", "description": "要切换到的模型 id（或唯一的模型名），不传表示不切换"},
            "activate_new_model": {"type": "boolean", "description": "新增或更新 model 后是否立即设为当前模型，默认 false"},
            "provider": {
                "type": "object",
                "description": "要新增或更新的供应商：{id(编辑时必填，新增可省), name, type(openai/anthropic), api_base}",
                "properties": {
                    "id": {"type": "string"}, "name": {"type": "string"},
                    "type": {"type": "string"}, "api_base": {"type": "string"},
                },
            },
            "model": {
                "type": "object",
                "description": "要新增或编辑的模型：{provider_id(所属供应商id), model(模型ID), label(可选显示名), id(编辑时填原id)}",
                "properties": {
                    "provider_id": {"type": "string"}, "model": {"type": "string"},
                    "label": {"type": "string"}, "id": {"type": "string"},
                },
            },
        },
        "required": [],
    }
    registered.append(t_cfg.name)
    LOG.debug("内置工具注册完成: %s", registered)
    return registered


def _posix(p: str) -> str:
    """Windows 路径统一成 / 分隔，模型更好理解。"""
    return p.replace("\\", "/")
