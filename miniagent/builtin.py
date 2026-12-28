# -*- coding: utf-8 -*-
"""内置工具集：文件 / 命令 / 网络 / Python 沙箱 / 记忆 / 时间。"""

from __future__ import annotations

import fnmatch
import glob
import io
import json
import os
import re
import subprocess
import locale
import sys
import http.client
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Dict, List, Optional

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


def _deepseek_root(cfg) -> Optional[Any]:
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


def _deepseek_tool_post(cfg, path: str, payload: Dict[str, Any], timeout: int = 30) -> Optional[Dict[str, Any]]:
    """调用 DeepSeek 官方工具接口（tools/search 或 tools/fetch）。

    未配置 DeepSeek 时返回 None；请求失败返回 {"_error": "原因"}。
    """
    conf = _deepseek_root(cfg)
    if not conf:
        return None
    root, key = conf
    url = root + "/v1/tools/" + path
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    headers = {"Content-Type": "application/json", "Authorization": "Bearer " + key}
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    attempts = 3
    for attempt in range(attempts):
        req = urllib.request.Request(url, data=data, headers=headers, method="POST")
        try:
            with opener.open(req, timeout=timeout) as resp:
                raw = resp.read().decode("utf-8", "replace")
            try:
                body = json.loads(raw)
            except ValueError:
                return {"_error": "官方接口返回的数据格式异常"}
            if not isinstance(body, dict):
                return {"_error": "官方接口返回的数据格式异常"}
            return body
        except urllib.error.HTTPError as exc:
            detail = ""
            try:
                detail = exc.read().decode("utf-8", "replace")
            except Exception:
                pass
            msg = ""
            try:
                err_obj = json.loads(detail).get("error") or {}
                if isinstance(err_obj, dict):
                    msg = str(err_obj.get("message") or "")
                elif err_obj:
                    msg = str(err_obj)
            except Exception:
                msg = detail[:200]
            if exc.code == 402:
                return {"_error": "DeepSeek 账户余额不足（HTTP 402），请充值后再试"}
            if exc.code == 401:
                return {"_error": "DeepSeek API Key 无效（HTTP 401）"}
            if exc.code == 408 or exc.code == 429 or 500 <= exc.code < 600:
                if attempt < attempts - 1:
                    time.sleep(0.8 * (attempt + 1))
                    continue
            return {"_error": "HTTP %s%s" % (exc.code, ("：" + msg) if msg else "")}
        except (urllib.error.URLError, http.client.HTTPException, OSError) as exc:
            reason = getattr(exc, "reason", exc)
            if attempt < attempts - 1:
                time.sleep(0.8 * (attempt + 1))
                continue
            return {"_error": "连接失败：%s" % reason}
    return {"_error": "连接失败"}


def _format_deepseek_results(results: List[Any], limit: int) -> str:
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


def _text_lines(path: str):
    """按行处理，先用小样本判断编码，超长单行也限制内存。"""
    import codecs
    with open(path, "rb") as raw:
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


def register_builtins(registry, ctx) -> List[str]:
    """把内置工具注册进 registry。ctx: AgentContext（提供 cfg / memory / emit）。"""
    def workspace() -> str:
        return os.path.abspath(ctx.cfg.get("workspace", "."))
    memory = ctx.memory

    def _path(p: str) -> str:
        return safe_join(workspace(), p)

    def _guard(p: str) -> str:
        ws = workspace()
        full = _path(p)
        if not is_within(ws, full):
            raise ToolError("拒绝访问工作目录之外的路径: %s（工作目录: %s）" % (full, ws))
        return full

    # ── 文件 ──────────────────────────────────────────────
    @tool(description="读取文本、Word .docx 正文、Excel .xlsx 可见表的单元格原始值")
    def read_file(path: str, offset: int = 0, limit: int = 800) -> str:
        """读取文本文件内容。
        :param path: 文件路径，相对路径基于工作目录
        :param offset: 从第几行开始（0 为开头）
        :param limit: 最多读多少行，0 表示全部
        """
        full = _guard(path)
        if not os.path.isfile(full):
            raise ToolError("文件不存在: %s" % full)
        start, count = max(0, int(offset)), max(0, int(limit))
        remaining = 65536
        lines = []
        ext = os.path.splitext(full)[1].lower()
        if ext in (".docx", ".xlsx"):
            from .office import office_lines
            source = office_lines(full)
        elif ext in (".doc", ".xls", ".docm", ".xlsm", ".pdf", ".pptx", ".zip", ".exe"):
            raise ToolError("暂不支持 %s，请转换为 docx、xlsx 或纯文本。" % ext)
        else:
            source = _text_lines(full)
        for i, line in enumerate(source):
            if i < start:
                continue
            if len(line) >= remaining:
                lines.append(line[:remaining] + "…[已达读取上限]")
                break
            lines.append(line)
            remaining -= len(line) + 1
            if count and len(lines) >= count:
                break
        return "\n".join(lines)

    @tool(risky=True, description="新建 Word 或 Excel 文件，不覆盖已有文件")
    def create_document(path: str, content: str) -> str:
        """生成文档。
        :param path: 工作目录内的 .docx 或 .xlsx 新文件名
        :param content: Word 用分段文本，支持 # 标题和 **粗体**；Excel 用制表符分列、换行分行，第一行是表头
        """
        from .office import create_office
        return create_office(_guard(path), content)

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
        return "已写入 %s（%d 字符）" % (full, len(content))

    @tool(description="列出目录内容")
    def list_dir(path: str = ".", recursive: bool = False, max_entries: int = 300) -> str:
        """列出目录里的文件和子目录。
        :param path: 目录路径
        :param recursive: 是否递归
        :param max_entries: 最多返回多少条
        """
        full = _guard(path)
        if not os.path.isdir(full):
            raise ToolError("不是目录: %s" % full)
        items: List[str] = []
        if recursive:
            for root, dirs, files in os.walk(full):
                dirs[:] = [d for d in dirs if not d.startswith(".")]
                for name in dirs + files:
                    items.append(_posix(os.path.relpath(os.path.join(root, name), full)))
                    if len(items) >= max_entries:
                        break
                if len(items) >= max_entries:
                    break
        else:
            for name in sorted(os.listdir(full)):
                mark = "/" if os.path.isdir(os.path.join(full, name)) else ""
                items.append(name + mark)
        return "\n".join(items[:max_entries])

    @tool(description="按通配符查找文件，如 **/*.py")
    def search_files(pattern: str, root: str = ".", max_results: int = 100) -> str:
        """用 glob 通配符搜索文件路径。
        :param pattern: 通配符，例如 **/*.py 或 *.txt
        :param root: 搜索根目录
        :param max_results: 最多返回多少条
        """
        base = _guard(root)
        if os.path.isabs(pattern) or os.path.splitdrive(pattern)[0] or ".." in pattern.replace("\\", "/").split("/"):
            raise ToolError("搜索模式必须在指定目录内")
        hits = glob.iglob(os.path.join(glob.escape(base), pattern), recursive=True)
        rel = []
        for hit in hits:
            rel.append(_posix(os.path.relpath(_guard(hit), base)))
            if len(rel) >= min(1000, max(1, int(max_results))):
                break
        return "\n".join(sorted(rel)) or "（无匹配）"

    @tool(description="在文件里搜索文本（类 grep）")
    def grep_text(pattern: str, path: str = ".", file_glob: str = "*.*",
                  max_results: int = 50) -> str:
        """按关键词检索文件内容。
        :param pattern: 关键词或正则表达式
        :param path: 文件或目录路径
        :param file_glob: 只匹配这些文件名，如 *.py
        :param max_results: 最多返回多少条
        """
        full = _guard(path)
        try:
            rx = re.compile(pattern, re.I)
        except Exception as exc:
            raise ToolError("正则有误: %s" % exc)
        def targets():
            if os.path.isfile(full):
                yield full
                return
            for root, dirs, files in os.walk(full):
                dirs[:] = [d for d in dirs if not d.startswith(".")]
                for f in files:
                    if fnmatch.fnmatch(f, file_glob):
                        yield os.path.join(root, f)

        out: List[str] = []
        for target in targets():
            try:
                for i, line in enumerate(_text_lines(_guard(target)), 1):
                    if rx.search(line):
                        rel = os.path.relpath(target, full if os.path.isdir(full) else workspace())
                        out.append("%s:%d:%s" % (_posix(rel), i, line.strip()[:200]))
                        if len(out) >= min(1000, max(1, int(max_results))):
                            return "\n".join(out)
            except OSError:
                continue
        return "\n".join(out) or "（无匹配）"

    # ── 命令 ──────────────────────────────────────────────
    @tool(risky=True, description="执行系统命令（cmd/PowerShell 语法由系统决定）")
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
        try:
            proc = subprocess.Popen(command, shell=True, cwd=workdir,
                                    stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
            try:
                output, _ = proc.communicate(timeout=max(1, int(timeout)))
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
        out = _decode_command(output)
        head = "[退出码 %d]\n" % proc.returncode
        return head + truncate(out, 6000)

    # ── 网络 ──────────────────────────────────────────────
    def _current_question() -> str:
        """取用户本轮问题作为搜索的 ori_question，帮助官方搜索理解意图。"""
        try:
            for m in reversed(ctx.agent.memory.history()):
                if m.get("role") == "user" and (m.get("content") or "").strip():
                    return str(m["content"]).strip()[:10000]
        except Exception:
            pass
        return ""

    @tool(description="抓取网页正文（DeepSeek 官方接口返回 Markdown；不可用时退回下载 HTML 去标签）")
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
        official_err = ""
        body = _deepseek_tool_post(ctx.cfg, "fetch", {"url": url}, timeout=30)
        if body is not None:
            if "_error" not in body:
                content = str(body.get("content") or "").strip()
                title = str(body.get("title") or "").strip()
                if content:
                    text = ("# " + title + "\n\n" + content) if title else content
                    return truncate(text, max_chars)
                official_err = "官方接口没有取到正文"
            else:
                official_err = body.get("_error") or "官方接口失败"
            LOG.warning("DeepSeek Fetch 接口失败，改用直接抓取: %s", official_err)
        req = urllib.request.Request(url, headers={"User-Agent": _UA})
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                raw = resp.read(2 * 1024 * 1024)
                ctype = resp.headers.get("Content-Type", "")
        except Exception as exc:
            msg = "抓取失败: %s: %s" % (type(exc).__name__, exc)
            if official_err:
                msg += "（官方接口：%s）" % official_err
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
        if official_err:
            result = "（官方接口没成功：%s，已改用备用抓取）\n%s" % (official_err, result)
        return result

    @tool(description=("联网搜索（DeepSeek 官方搜索优先，返回标题+链接+来源/日期+长摘要；"
                       "支持 site: / -site: / \"精确短语\" / -词 / lang: / after: / before: 语法）"))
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

        official_err = ""
        payload: Dict[str, Any] = {"query": query, "count": limit}
        ori = _current_question()
        if ori and ori != query:
            payload["ori_question"] = ori
        body = _deepseek_tool_post(ctx.cfg, "search", payload, timeout=25)
        if body is not None:
            if "_error" not in body:
                results = body.get("results") or []
                if not results:
                    return "没有搜到相关结果。可以换个关键词，或调整 site:/after:/lang: 等搜索语法再试。"
                return _format_deepseek_results(results, limit)
            official_err = body.get("_error") or "官方接口失败"
            LOG.warning("DeepSeek Search 接口失败，改用备用搜索: %s", official_err)

        q = urllib.parse.quote(query)
        endpoints = [
            ("bing", "https://www.bing.com/search?q=%s&setlang=zh-CN" % q),
            ("duckduckgo", "https://html.duckduckgo.com/html/?q=%s" % q),
        ]
        last_err = ""
        for tag, url in endpoints:
            try:
                req = urllib.request.Request(url, headers={"User-Agent": _UA})
                with urllib.request.urlopen(req, timeout=25) as resp:
                    html = resp.read(1024 * 1024).decode("utf-8", "replace")
            except Exception as exc:
                last_err = "%s: %s" % (tag, exc)
                continue
            items: List[str] = []
            if tag == "bing":
                blocks = re.findall(r"(?is)<li class=\"b_algo\".*?</li>", html)
                for b in blocks:
                    t = re.search(r"(?is)<h2>.*?>(.*?)</a>", b)
                    link = re.search(r'href="(http[^"]+)"', b)
                    snip = re.search(r"(?is)<p[^>]*>(.*?)</p>", b)
                    if t:
                        items.append("- %s\n  %s\n  %s" % (
                            _strip_tags(t.group(1)),
                            link.group(1) if link else "",
                            _strip_tags(snip.group(1)) if snip else "",
                        ))
            else:
                blocks = re.findall(r"(?is)<div class=\"result[^\"]*\".*?</div>\s*</div>", html)
                for b in blocks[:20]:
                    t = re.search(r"(?is)<a[^>]*class=\"result__a\"[^>]*>(.*?)</a>", b)
                    link = re.search(r'class="result__a"[^>]*href="([^"]+)"', b)
                    snip = re.search(r"(?is)class=\"result__snippet\"[^>]*>(.*?)</a>", b)
                    if t:
                        items.append("- %s\n  %s\n  %s" % (
                            _strip_tags(t.group(1)),
                            urllib.parse.unquote(link.group(1)) if link else "",
                            _strip_tags(snip.group(1)) if snip else "",
                        ))
            if items:
                result = "\n".join(items[:limit])
                if official_err:
                    result = "（官方接口没成功：%s，已改用备用搜索）\n%s" % (official_err, result)
                return result
        errs = [x for x in (("官方接口：" + official_err) if official_err else "", last_err) if x]
        return "搜索失败（%s）。可改用 fetch_url 直接抓指定页面。" % ("；".join(errs) or "无可用源")

    # ── Python 沙箱 ────────────────────────────────────────
    @tool(risky=True, description="在独立子进程里执行 Python 代码片段")
    def python_eval(code: str, timeout: int = 30) -> str:
        """执行 Python 代码并返回 stdout（子进程隔离，可超时终止）。
        :param code: Python 代码，需要输出请 print
        :param timeout: 超时秒数
        """
        tmp = ""
        try:
            fd, tmp = tempfile.mkstemp(prefix="miniagent_", suffix=".py")
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(code)
            proc = subprocess.run(
                [sys.executable, "-X", "utf8", tmp],
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                timeout=max(1, int(timeout)), cwd=workspace(),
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

    registered: List[str] = []
    for fn in (read_file, write_file, create_document, list_dir, search_files, grep_text,
               run_command, fetch_url, web_search, python_eval,
               remember, recall, get_time):
        t = registry.register_func(fn, source="builtin")
        registered.append(t.name)
    LOG.debug("内置工具注册完成: %s", registered)
    return registered


def _posix(p: str) -> str:
    """Windows 路径统一成 / 分隔，模型更好理解。"""
    return p.replace("\\", "/")


def _strip_tags(s: str) -> str:
    s = re.sub(r"(?s)<[^>]+>", "", s or "")
    return (s.replace("&amp;", "&").replace("&quot;", '"')
             .replace("&#39;", "'").replace("&nbsp;", " ").strip())
