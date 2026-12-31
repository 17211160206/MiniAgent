"""单文件 Python 符号定位，不导入目标模块。"""
import ast
import inspect
import io
import os
import tokenize
from typing import NamedTuple

from .tools import ToolError


class Symbol(NamedTuple):
    name: str
    kind: str
    first: int
    last: int

    def label(self):
        return "%d-%d %s %s" % (self.first, self.last, self.kind, self.name)


def _bounds(node, lines):
    first = min([node.lineno] + [d.lineno for d in node.decorator_list])
    last = getattr(node, "end_lineno", None)
    if last is None:
        # Win7 包使用 Python 3.7，交给标准库按缩进和词法边界识别代码块。
        block = inspect.getblock(lines[first - 1:])
        last = first + len(block) - 1
        if last < node.body[-1].lineno:
            raise ToolError("当前 Python 无法确定定义的结束位置，请按行读取")
    return first, last


def parse(path):
    if not path.lower().endswith((".py", ".pyw", ".pyi")):
        raise ToolError("仅支持 Python 源文件（.py、.pyw、.pyi），其他文件请用 grep_text")
    if not os.path.isfile(path):
        raise ToolError("文件不存在或不是普通文件")
    # AST 会占用源文件数倍内存，限制单次解析规模，尤其是 32 位桌面端。
    limit = 2 * 1024 * 1024
    with open(path, "rb") as stream:
        raw = stream.read(limit + 1)
    if len(raw) > limit:
        raise ToolError("Python 文件超过 2 MB，请用 grep_text 和按行读取")
    try:
        encoding, _ = tokenize.detect_encoding(io.BytesIO(raw).readline)
        text = raw.decode(encoding).replace("\r\n", "\n").replace("\r", "\n")
        tree = ast.parse(text)
        lines = io.StringIO(text).readlines()
        entries = []

        def visit(node, prefix="", in_class=False):
            if isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
                name = prefix + node.name
                kind = "class" if isinstance(node, ast.ClassDef) else "method" if in_class else "def"
                if isinstance(node, ast.AsyncFunctionDef):
                    kind = "async " + kind
                entries.append(Symbol(name, kind, *_bounds(node, lines)))
                prefix = name + "."
                in_class = isinstance(node, ast.ClassDef)
            for child in ast.iter_child_nodes(node):
                visit(child, prefix, in_class)

        visit(tree)
    except SyntaxError as exc:
        raise ToolError("Python 第 %s 行无法解析：%s，请改用 grep_text" % (exc.lineno or "?", exc.msg))
    except (ValueError, LookupError, RecursionError, tokenize.TokenError) as exc:
        raise ToolError("无法解析 Python 文件，请改用 grep_text：%s" % exc)
    return lines, entries, encoding in ("utf-8", "utf-8-sig", "ascii")


def resolve(entries, name):
    if not isinstance(name, str) or not name.strip():
        raise ToolError("请提供非空的符号名")
    name = name.strip()
    matches = [e for e in entries if e.name == name or ("." not in name and e.name.endswith("." + name))]
    if not matches:
        raise ToolError("找不到 %s，请用 get_symbols 查询完整名称" % name)
    if len(matches) > 1:
        raise ToolError("名称不唯一，请用完整名称或按行读取：\n" +
                        "\n".join(e.label() for e in matches[:10]))
    return matches[0]
