# -*- coding: utf-8 -*-
"""把一条 Markdown 回复转成 HTML，用系统浏览器预览（离线 Mermaid / KaTeX）。"""
from __future__ import annotations

import hashlib
import html
import os
import shutil
import time
from typing import Any, Dict, List

from .mdblocks import parse_inline, parse_markdown

ASSETS_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "assets", "web")
_CDN = {
    "mermaid": "https://cdn.jsdelivr.net/npm/mermaid@11/dist/mermaid.min.js",
    "katex_css": "https://cdn.jsdelivr.net/npm/katex@0.16.22/dist/katex.min.css",
    "katex_js": "https://cdn.jsdelivr.net/npm/katex@0.16.22/dist/katex.min.js",
    "katex_auto": "https://cdn.jsdelivr.net/npm/katex@0.16.22/dist/contrib/auto-render.min.js",
}


def _safe_url(url: str) -> str:
    value = str(url or "").strip()
    if value.lower().startswith(("http://", "https://", "mailto:")):
        return value
    return ""


def _inline_html(text: str) -> str:
    parts: List[str] = []
    for token in parse_inline(text or ""):
        kind = token[0]
        if kind == "text":
            parts.append(html.escape(token[1]))
        elif kind == "strong":
            parts.append("<strong>%s</strong>" % html.escape(token[1]))
        elif kind == "em":
            parts.append("<em>%s</em>" % html.escape(token[1]))
        elif kind == "strong_em":
            parts.append("<strong><em>%s</em></strong>" % html.escape(token[1]))
        elif kind == "strike":
            parts.append("<del>%s</del>" % html.escape(token[1]))
        elif kind == "code":
            parts.append("<code>%s</code>" % html.escape(token[1]))
        elif kind in ("link", "image", "autolink"):
            if kind == "link":
                label, url = token[1], _safe_url(token[2])
            elif kind == "autolink":
                label, url = token[1], _safe_url(token[1])
            else:
                label = "［图片：%s］" % (token[1] or "查看")
                url = _safe_url(token[2])
            if url:
                parts.append('<a href="%s" target="_blank" rel="noreferrer">%s</a>'
                             % (html.escape(url), html.escape(label)))
            else:
                parts.append(html.escape(label))
        elif kind == "math":
            parts.append('<span class="math-inline">$%s$</span>' % html.escape(token[1]))
        elif kind == "footnote":
            parts.append('<sup class="fnref">[%s]</sup>' % html.escape(token[1]))
    return "".join(parts)


def _list_html(items: List[Dict[str, Any]]) -> str:
    parts: List[str] = []
    stack: List[List[Any]] = []  # [level, tag]

    def close_to(level: int) -> None:
        while stack and stack[-1][0] > level:
            parts.append("</%s>" % stack.pop()[1])

    for item in items:
        level = int(item.get("level", 0))
        tag = "ol" if item.get("ordered") else "ul"
        close_to(level)
        if not stack or stack[-1][0] < level:
            parts.append("<%s>" % tag)
            stack.append([level, tag])
        elif stack[-1][1] != tag:
            parts.append("</%s>" % stack.pop()[1])
            parts.append("<%s>" % tag)
            stack.append([level, tag])
        content = _inline_html(item.get("text", ""))
        task = item.get("task")
        if task is not None:
            content = ("☑ " if task else "☐ ") + content
        parts.append("<li>%s</li>" % content)
    while stack:
        parts.append("</%s>" % stack[-1][1])
        stack.pop()
    return "".join(parts)


def _blocks_html(blocks: List[Dict[str, Any]]) -> str:
    out: List[str] = []
    for block in blocks:
        kind = block.get("type")
        if kind == "heading":
            level = int(block.get("level", 1))
            out.append("<h%d>%s</h%d>" % (level, _inline_html(block.get("text", "")), level))
        elif kind == "paragraph":
            lines = block.get("text", "").split("\n")
            out.append("<p>%s</p>" % "<br>".join(_inline_html(line) for line in lines))
        elif kind == "code":
            lang = block.get("lang") or ""
            if lang == "mermaid":
                out.append('<div class="mermaid">%s</div>' % html.escape(block.get("text", "")))
            else:
                cls = ' class="language-%s"' % html.escape(lang) if lang else ""
                out.append('<pre class="code"><code%s>%s</code></pre>'
                           % (cls, html.escape(block.get("text", ""))))
        elif kind == "math":
            out.append('<div class="math-block">$$%s$$</div>' % html.escape(block.get("text", "")))
        elif kind == "table":
            rows = [block["header"]] + list(block.get("rows") or [])
            aligns = block.get("aligns") or []
            parts = ["<table>"]
            for i, row in enumerate(rows):
                cell_tag = "th" if i == 0 else "td"
                cells = []
                for j, cell in enumerate(row):
                    align = aligns[j] if j < len(aligns) else None
                    style = (' style="text-align:%s"' % align
                             if align in ("left", "center", "right") else "")
                    cells.append("<%s%s>%s</%s>" % (cell_tag, style, _inline_html(cell), cell_tag))
                parts.append("<tr>%s</tr>" % "".join(cells))
            parts.append("</table>")
            out.append("".join(parts))
        elif kind == "list":
            out.append(_list_html(block.get("items") or []))
        elif kind == "quote":
            lines = []
            for line in block.get("lines") or []:
                depth = max(1, int(line.get("depth", 1)))
                lines.append('<span class="qbar">%s</span>%s'
                             % (html.escape("▎ " * depth), _inline_html(line.get("text", ""))))
            out.append("<blockquote>%s</blockquote>" % "<br>".join(lines))
        elif kind == "hr":
            out.append("<hr>")
        elif kind == "footnotes":
            items = ["<li>[%s] %s</li>" % (html.escape(it.get("label", "")),
                                           _inline_html(it.get("text", "")))
                     for it in (block.get("items") or [])]
            out.append('<div class="footnotes"><ol>%s</ol></div>' % "".join(items))
    return "\n".join(out)


_TEMPLATE = """<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>__TITLE__</title>
<link rel="stylesheet" href="__KATEX_CSS__">
<style>
body { margin: 0; background: #f4f7f8; color: #162e38;
       font-family: "Microsoft YaHei", "Segoe UI", sans-serif; line-height: 1.65; }
main.doc { max-width: 900px; margin: 24px auto; background: #fff; padding: 28px 36px;
           border: 1px solid #d5e1e4; border-radius: 10px; }
h1, h2, h3, h4, h5, h6 { color: #143d4e; margin: 1.1em 0 .4em; }
h1 { font-size: 26px; border-bottom: 1px solid #e1eaee; padding-bottom: 6px; }
h2 { font-size: 22px; } h3 { font-size: 18px; } h4 { font-size: 16px; }
p { margin: .6em 0; }
code { font-family: Consolas, "Courier New", monospace; background: #eaf0f6; color: #173452;
       padding: 1px 4px; border-radius: 3px; }
pre.code { background: #f4f6f9; border: 1px solid #e1e8ee; border-radius: 6px; padding: 12px 14px;
           overflow-x: auto; }
pre.code code { background: transparent; padding: 0; }
blockquote { margin: .8em 0; padding: 4px 14px; border-left: 4px solid #9db4c0;
             background: #f7fafb; color: #40596a; }
table { border-collapse: collapse; margin: .8em 0; width: 100%; }
th, td { border: 1px solid #d5e1e4; padding: 6px 10px; }
th { background: #eef5f5; color: #12665f; }
hr { border: none; border-top: 1px solid #d5e1e4; margin: 1.2em 0; }
.math-inline { background: #fff8e1; padding: 1px 3px; border-radius: 3px; }
.math-block { padding: 8px 0; overflow-x: auto; }
.qbar { color: #9db4c0; }
.fnref { color: #1177aa; }
.footnotes { font-size: 90%; color: #586f79; }
.mermaid { text-align: center; margin: 1em 0; }
</style>
</head>
<body>
<main class="doc">
__BODY__
</main>
<script src="__MERMAID__"></script>
<script src="__KATEX_JS__"></script>
<script src="__KATEX_AUTO__"></script>
<script>
window.addEventListener("load", function () {
  try {
    if (window.mermaid) {
      mermaid.initialize({ startOnLoad: false, securityLevel: "strict", theme: "default" });
      mermaid.run({ querySelector: ".mermaid" }).catch(function () {});
    }
  } catch (e) {}
  try {
    if (window.renderMathInElement) {
      renderMathInElement(document.querySelector("main"), {
        delimiters: [
          {left: "$$", right: "$$", display: true},
          {left: "$", right: "$", display: false}
        ],
        throwOnError: false
      });
    }
  } catch (e) {}
});
</script>
</body>
</html>
"""


def render_html(markdown_text: str, title: str = "MiniAgent 预览") -> str:
    body = _blocks_html(parse_markdown(markdown_text))
    local = os.path.isfile(os.path.join(ASSETS_DIR, "mermaid.min.js"))
    if local:
        mermaid = "assets/mermaid.min.js"
        katex_css = "assets/katex/katex.min.css"
        katex_js = "assets/katex/katex.min.js"
        katex_auto = "assets/katex/contrib/auto-render.min.js"
    else:
        mermaid = _CDN["mermaid"]
        katex_css = _CDN["katex_css"]
        katex_js = _CDN["katex_js"]
        katex_auto = _CDN["katex_auto"]
    return (_TEMPLATE.replace("__TITLE__", html.escape(title or "MiniAgent 预览"))
            .replace("__KATEX_CSS__", katex_css)
            .replace("__MERMAID__", mermaid)
            .replace("__KATEX_JS__", katex_js)
            .replace("__KATEX_AUTO__", katex_auto)
            .replace("__BODY__", body))


def _sync_assets(target: str) -> None:
    if not os.path.isdir(ASSETS_DIR):
        return
    for root, _dirs, files in os.walk(ASSETS_DIR):
        rel = os.path.relpath(root, ASSETS_DIR)
        folder = target if rel == "." else os.path.join(target, rel)
        if not os.path.isdir(folder):
            os.makedirs(folder)
        for name in files:
            src = os.path.join(root, name)
            dst = os.path.join(folder, name)
            if not os.path.isfile(dst) or os.path.getsize(dst) != os.path.getsize(src):
                shutil.copyfile(src, dst)


def preview_dir() -> str:
    base = os.path.join(os.path.expanduser("~"), ".miniagent", "preview")
    if not os.path.isdir(base):
        os.makedirs(base)
    _sync_assets(os.path.join(base, "assets"))
    return base


def write_preview_file(markdown_text: str, title: str = "MiniAgent 预览") -> str:
    base = preview_dir()
    content = render_html(markdown_text, title)
    digest = hashlib.md5(markdown_text.encode("utf-8")).hexdigest()[:10]
    path = os.path.join(base, "view_%s_%d.html" % (digest, int(time.time() * 1000)))
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(content)
    try:
        views = sorted((os.path.join(base, name) for name in os.listdir(base)
                        if name.startswith("view_") and name.endswith(".html")),
                       key=os.path.getmtime, reverse=True)
        for old in views[8:]:
            os.remove(old)
    except OSError:
        pass
    return path
