# -*- coding: utf-8 -*-
"""轻量 Markdown 解析器：块级结构 + 行内片段 + 简单代码高亮。

只覆盖聊天回复里常见的写法，供桌面渲染（desktop.py）和浏览器预览
（mdpreview.py）共用。不依赖任何第三方库，兼容 Python 3.7。
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Tuple

_FENCE_RE = re.compile(r"^\s{0,3}(`{3,}|~{3,})\s*([^\s`~]+)?\s*$")
_HEADING_RE = re.compile(r"^\s{0,3}(#{1,6})\s+(.*?)\s*#*\s*$")
_HR_RE = re.compile(r"^\s{0,3}([-*_])(?:\s*\1){2,}\s*$")
_LIST_RE = re.compile(r"^(\s*)([-*+]|\d{1,9}[.)])\s+(.*)$")
_QUOTE_RE = re.compile(r"^\s{0,3}>\s?(.*)$")
_FOOT_RE = re.compile(r"^\s{0,3}\[\^([^\]\s]+)\]:\s*(.*)$")
_TASK_RE = re.compile(r"^\[([ xX])\]\s+(.*)$")


def _split_row(line: str) -> List[str]:
    line = line.strip()
    if line.startswith("|"):
        line = line[1:]
    if line.endswith("|") and not line.endswith("\\|"):
        line = line[:-1]
    return [cell.strip().replace("\\|", "|") for cell in re.split(r"(?<!\\)\|", line)]


def _table_aligns(cells: List[str]) -> Optional[List[Optional[str]]]:
    aligns: List[Optional[str]] = []
    for cell in cells:
        c = cell.strip()
        if not re.fullmatch(r":?-{2,}:?", c):
            return None
        if c.startswith(":") and c.endswith(":"):
            aligns.append("center")
        elif c.endswith(":"):
            aligns.append("right")
        elif c.startswith(":"):
            aligns.append("left")
        else:
            aligns.append(None)
    return aligns


class MarkdownStream:
    """只扫描新到的完整行，跨行结构结束后再交给正式解析器。"""

    def __init__(self):
        self.partial = []
        self.lines = []
        self.marker = ""
        self.group = ""
        self.reflow = False

    def feed(self, chunk):
        ready = []
        parts = chunk.split("\n")
        self.partial.append(parts[0])
        if len(parts) == 1:
            return ""
        parts[0] = "".join(self.partial)
        self.partial = [parts.pop()]
        for line in parts:
            stripped = line.strip()
            if self.marker:
                self.lines.append(line + "\n")
                if self.marker == "$$":
                    if stripped != "$$":
                        continue
                elif not (stripped.startswith(self.marker) and set(stripped) == {self.marker[0]}):
                    continue
                self.marker = ""
            else:
                # 表格可能还在追加行，列表和脚注可能还有缩进续行。
                if self.group and stripped:
                    if ((self.group == "table" and "|" in line) or
                            (self.group != "table" and line.startswith((" ", "\t"))
                             and not _LIST_RE.match(line))):
                        self.lines.append(line + "\n")
                        continue
                self.group = ""
                ready.extend(self.lines)
                self.lines.clear()
                self.lines.append(line + "\n")
                fence = _FENCE_RE.match(line)
                if fence:
                    self.marker = fence.group(1)
                    continue
                if stripped.startswith("$$"):
                    inner = stripped[2:]
                    if not (inner.endswith("$$") and inner[:-2].strip()):
                        self.marker = "$$"
                        continue
                elif _FOOT_RE.match(line):
                    self.group = "foot"
                    continue
                elif "|" in line:
                    self.group = "table"
                    continue
                elif _LIST_RE.match(line):
                    self.group = "list"
                    continue
            ready.extend(self.lines)
            self.lines.clear()
        return "".join(ready)


def parse_markdown(text: str) -> List[Dict[str, Any]]:
    """把 Markdown 文本拆成块列表，每个块是带 type 字段的字典。"""
    lines = (text or "").replace("\r\n", "\n").replace("\r", "\n").split("\n")
    blocks: List[Dict[str, Any]] = []
    footnotes: List[Tuple[str, str]] = []
    para: List[str] = []
    i, n = 0, len(lines)

    def flush_paragraph() -> None:
        if para:
            blocks.append({"type": "paragraph", "text": "\n".join(para).strip("\n")})
            del para[:]

    while i < n:
        line = lines[i]
        stripped = line.strip()

        if not stripped:
            flush_paragraph()
            i += 1
            continue

        fence = _FENCE_RE.match(line)
        if fence:
            flush_paragraph()
            marker = fence.group(1)
            lang = (fence.group(2) or "").strip().lower()
            code_lines: List[str] = []
            i += 1
            while i < n:
                close = lines[i].strip()
                if close.startswith(marker[0] * len(marker)) and set(close) <= {marker[0]}:
                    i += 1
                    break
                code_lines.append(lines[i])
                i += 1
            blocks.append({"type": "code", "lang": lang, "text": "\n".join(code_lines)})
            continue

        if stripped.startswith("$$"):
            flush_paragraph()
            inner = stripped[2:]
            if inner.endswith("$$") and inner[:-2].strip():
                blocks.append({"type": "math", "text": inner[:-2].strip()})
                i += 1
                continue
            math_lines = [inner.strip()] if inner.strip() else []
            i += 1
            while i < n and lines[i].strip() != "$$":
                math_lines.append(lines[i])
                i += 1
            if i < n:
                i += 1
            blocks.append({"type": "math", "text": "\n".join(math_lines).strip()})
            continue

        heading = _HEADING_RE.match(line)
        if heading:
            flush_paragraph()
            blocks.append({"type": "heading", "level": min(6, len(heading.group(1))),
                           "text": heading.group(2).strip()})
            i += 1
            continue

        if _HR_RE.match(line):
            flush_paragraph()
            blocks.append({"type": "hr"})
            i += 1
            continue

        foot = _FOOT_RE.match(line)
        if foot:
            flush_paragraph()
            label, content = foot.group(1), foot.group(2).strip()
            i += 1
            extra: List[str] = []
            while i < n and lines[i].strip() and lines[i][:1] in (" ", "\t"):
                extra.append(lines[i].strip())
                i += 1
            if extra:
                content = (content + " " + " ".join(extra)).strip()
            footnotes.append((label, content))
            continue

        if "|" in line and i + 1 < n:
            head = _split_row(line)
            aligns = _table_aligns(_split_row(lines[i + 1]))
            if aligns and len(aligns) == len(head) and len(head) >= 2:
                flush_paragraph()
                rows: List[List[str]] = []
                j = i + 2
                while j < n and "|" in lines[j] and lines[j].strip():
                    cells = _split_row(lines[j])
                    if len(cells) != len(head):
                        cells = (cells + [""] * len(head))[:len(head)]
                    rows.append(cells)
                    j += 1
                blocks.append({"type": "table", "aligns": aligns,
                               "header": head, "rows": rows})
                i = j
                continue

        quote = _QUOTE_RE.match(line)
        if quote:
            flush_paragraph()
            qlines: List[Dict[str, Any]] = []
            while i < n:
                m = _QUOTE_RE.match(lines[i])
                if not m:
                    break
                rest = m.group(1)
                depth = 1
                while rest.lstrip().startswith(">"):
                    rest = rest.lstrip()[1:]
                    if rest.startswith(" "):
                        rest = rest[1:]
                    depth += 1
                qlines.append({"depth": depth, "text": rest.rstrip()})
                i += 1
            blocks.append({"type": "quote", "lines": qlines})
            continue

        item = _LIST_RE.match(line)
        if item:
            flush_paragraph()
            items: List[Dict[str, Any]] = []
            while i < n:
                m = _LIST_RE.match(lines[i])
                if m:
                    indent = m.group(1).replace("\t", "    ")
                    level = min(5, len(indent) // 2)
                    marker = m.group(2)
                    content = m.group(3).strip()
                    task: Optional[bool] = None
                    t = _TASK_RE.match(content)
                    if t:
                        task = t.group(1).lower() == "x"
                        content = t.group(2).strip()
                    ordered = marker[0].isdigit()
                    number = int(marker[:-1]) if ordered else None
                    items.append({"level": level, "ordered": ordered, "number": number,
                                  "task": task, "text": content})
                    i += 1
                    continue
                if lines[i].strip() and lines[i][:1] in (" ", "\t") and items:
                    items[-1]["text"] += " " + lines[i].strip()
                    i += 1
                    continue
                if not lines[i].strip():
                    j = i + 1
                    while j < n and not lines[j].strip():
                        j += 1
                    if j < n and _LIST_RE.match(lines[j]):
                        i = j
                        continue
                break
            blocks.append({"type": "list", "items": items})
            continue

        para.append(line.rstrip())
        i += 1

    flush_paragraph()
    if footnotes:
        blocks.append({"type": "footnotes",
                       "items": [{"label": k, "text": v} for k, v in footnotes]})
    return blocks


_ESCAPE_RE = re.compile(r"\\([\\`*_{}\[\]()#+\-.!~|$<>])")
_INLINE_RULES = [
    ("code", re.compile(r"(`+)(.+?)\1", re.S)),
    ("image", re.compile(r"!\[([^\]]*)\]\(([^)\s]+)(?:\s+\"[^\"]*\")?\)")),
    ("link", re.compile(r"\[([^\]]+)\]\(([^)\s]+)(?:\s+\"[^\"]*\")?\)")),
    ("footnote", re.compile(r"\[\^([^\]\s]+)\]")),
    ("autolink", re.compile(r"<((?:https?://|mailto:)[^>\s]+)>")),
    ("strong_em", re.compile(r"\*\*\*([^*]+?)\*\*\*|___([^_]+?)___")),
    ("strong", re.compile(r"\*\*([^*]+?)\*\*|__([^_]+?)__")),
    ("strike", re.compile(r"~~([^~]+?)~~")),
    ("em", re.compile(r"\*(?!\s)([^*]+?)(?<!\s)\*|(?<![A-Za-z0-9_])_(?!\s)([^_]+?)(?<!\s)_(?![A-Za-z0-9_])")),
    ("math", re.compile(r"\$\$(.+?)\$\$|\$(?!\s)((?:[^$\\]|\\.)+?)(?<!\s)\$")),
]


def parse_inline(text: str) -> List[Tuple[Any, ...]]:
    """把一行文字拆成行内片段，如 ('strong', '粗体')、('link', '文字', 'url')。"""
    out: List[Tuple[Any, ...]] = []
    buf: List[str] = []
    i, n = 0, len(text or "")

    def flush() -> None:
        if buf:
            out.append(("text", "".join(buf)))
            del buf[:]

    while i < n:
        ch = text[i]
        if ch == "\\":
            esc = _ESCAPE_RE.match(text, i)
            if esc:
                buf.append(esc.group(1))
                i = esc.end()
                continue
        matched = False
        if ch in "`![<*_~$":
            for kind, rx in _INLINE_RULES:
                m = rx.match(text, i)
                if not m:
                    continue
                if kind == "code":
                    flush()
                    body = m.group(2)
                    if len(body) > 1 and body.startswith(" ") and body.endswith(" ") and body.strip():
                        body = body.strip()
                    out.append(("code", body))
                elif kind in ("image", "link"):
                    flush()
                    out.append((kind, m.group(1), m.group(2)))
                elif kind == "footnote":
                    flush()
                    out.append(("footnote", m.group(1)))
                elif kind == "autolink":
                    flush()
                    out.append(("autolink", m.group(1)))
                elif kind == "math":
                    flush()
                    body = m.group(1) if m.group(1) is not None else m.group(2)
                    out.append(("math", body.strip()))
                else:
                    flush()
                    body = next(g for g in m.groups() if g is not None)
                    out.append((kind, body))
                i = m.end()
                matched = True
                break
        if not matched:
            buf.append(ch)
            i += 1
    flush()
    return out


def plain_inline(text: str, _depth=0) -> str:
    """去掉行内标记，留下纯文字（表格单元格、标题等用）。"""
    parts: List[str] = []
    for token in parse_inline(text or ""):
        kind = token[0]
        if kind in ("link", "image"):
            parts.append(token[1] if token[1] else "图片")
        elif kind == "footnote":
            parts.append("[%s]" % token[1])
        elif kind in ("strong", "em", "strong_em", "strike") and _depth < 6:
            parts.append(plain_inline(token[1], _depth + 1))
        else:
            parts.append(str(token[1]))
    return "".join(parts)


# ── 简单代码高亮（只分关键字/字符串/注释/数字四种颜色）──
_HASH_LANGS = {"py", "python", "python3", "bash", "sh", "shell", "zsh", "yaml", "yml",
               "toml", "ini", "conf", "ps1", "rb", "ruby", "r"}
_SLASH_LANGS = {"js", "javascript", "ts", "typescript", "jsx", "tsx", "java", "c", "cpp",
                "c++", "cs", "csharp", "go", "golang", "swift", "kotlin", "php", "rust",
                "rs", "scss", "css", "json"}
_DASH_LANGS = {"sql", "lua", "haskell"}
_KEYWORDS = set("""
and as assert async await break case catch class const continue def default del elif else enum
except export extends false final finally float for from function global if import in
instanceof int interface is lambda let long new nil None nonlocal not null or pass private
protected public raise return self static super switch this throw throws true True try typeof
undefined var void while with yield bool boolean byte char double short str string list dict
set tuple print len range open input format abs min max sum any all map filter zip sorted
reversed enumerate isinstance type object Exception ValueError TypeError
select from where insert update delete create table join left right inner outer group order
limit having union values into primary key foreign references index alter drop
""".split())


def highlight_code_line(line: str, lang: str = "") -> List[Tuple[str, str]]:
    """返回 [(片段, 类型)]，类型为 plain / keyword / string / comment / number。"""
    lang = (lang or "").lower()
    if lang in _HASH_LANGS:
        comment = "#"
    elif lang in _SLASH_LANGS:
        comment = "//"
    elif lang in _DASH_LANGS:
        comment = "--"
    else:
        comment = ""
    if lang not in _HASH_LANGS and lang not in _SLASH_LANGS and lang not in _DASH_LANGS:
        return [(line, "plain")]
    out: List[Tuple[str, str]] = []
    buf: List[str] = []
    n = len(line)
    pos = 0

    def flush() -> None:
        if buf:
            out.append(("".join(buf), "plain"))
            del buf[:]

    while pos < n:
        ch = line[pos]
        if comment and line.startswith(comment, pos):
            flush()
            out.append((line[pos:], "comment"))
            break
        if ch in ("'", '"', "`"):
            end = pos + 1
            while end < n:
                if line[end] == "\\" and end + 1 < n:
                    end += 2
                    continue
                if line[end] == ch:
                    end += 1
                    break
                end += 1
            flush()
            out.append((line[pos:end], "string"))
            pos = end
            continue
        if ch.isdigit() and (pos == 0 or not (line[pos - 1].isalnum() or line[pos - 1] == "_")):
            end = pos + 1
            while end < n and (line[end].isdigit() or line[end] == "."):
                end += 1
            flush()
            out.append((line[pos:end], "number"))
            pos = end
            continue
        if ch.isalpha() or ch == "_":
            end = pos + 1
            while end < n and (line[end].isalnum() or line[end] == "_"):
                end += 1
            word = line[pos:end]
            if word in _KEYWORDS:
                flush()
                out.append((word, "keyword"))
            else:
                buf.append(word)
            pos = end
            continue
        buf.append(ch)
        pos += 1
    flush()
    return out
