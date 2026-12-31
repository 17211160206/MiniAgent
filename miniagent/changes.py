"""桌面任务的本地文件快照。每轮一个库，过期时可以直接释放磁盘。"""
import difflib
import heapq
import hashlib
import os
import sqlite3
import stat
import tempfile
import threading
import time
from contextlib import contextmanager

from . import db, scratch
from .util import is_within

_local = threading.local()
LIMIT = 64 * 1024 * 1024
DAYS = 7
SKIP = {".git", ".miniagent", ".tmp", ".venv", "node_modules", "__pycache__"}


def _folder():
    return os.path.join(os.path.dirname(db.db_path()), "undo")


def cleanup():
    folder = _folder()
    if not os.path.isdir(folder):
        return
    conn = db._connect()
    try:
        for name in os.listdir(folder):
            if not name.endswith(".db") or not name[:-3].isdigit():
                continue
            path = os.path.join(folder, name)
            try:
                if (time.time() - os.path.getmtime(path) > DAYS * 86400 or
                        not conn.execute("SELECT 1 FROM messages WHERE id=?", (int(name[:-3]),)).fetchone()):
                    os.remove(path)
            except OSError:
                continue
    finally:
        conn.close()


@contextmanager
def tracking(mid, workspace, warn):
    _local.task = (mid, os.path.abspath(workspace), warn) if mid else None
    try:
        yield
    finally:
        _local.task = None


@contextmanager
def _store(mid, create=False):
    path = os.path.join(_folder(), "%d.db" % int(mid))
    if not create and not os.path.isfile(path):
        yield None
        return
    os.makedirs(_folder(), exist_ok=True)
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    try:
        with conn:
            if create:
                conn.execute("PRAGMA auto_vacuum=FULL")
            conn.execute("CREATE TABLE IF NOT EXISTS files (path TEXT PRIMARY KEY COLLATE NOCASE, "
                         "original BLOB, digest TEXT, kind TEXT, preview TEXT, indirect INTEGER)")
            yield conn
    finally:
        conn.close()


def _check(path):
    # Win7 上 realpath 无法可靠展开目录联接。遇到重解析点直接跳过。
    if ":" in os.path.splitdrive(path)[1] or is_within(os.path.dirname(db.db_path()), path):
        raise ValueError("不支持此路径：" + path)
    part = path
    while part:
        if os.path.lexists(part):
            info = os.lstat(part)
            if (os.path.islink(part) or getattr(info, "st_file_attributes", 0) & 1024 or
                    (part == path and (not stat.S_ISREG(info.st_mode) or info.st_nlink > 1))):
                raise ValueError("跳过链接或特殊文件：" + part)
        parent = os.path.dirname(part)
        if parent == part:
            break
        part = parent


def _read(path):
    _check(path)
    try:
        with open(path, "rb") as stream:
            if os.fstat(stream.fileno()).st_size > LIMIT:
                raise ValueError("文件超过 64 MB：" + path)
            data = stream.read(LIMIT + 1)
            if len(data) > LIMIT:
                raise ValueError("文件过大：" + path)
            return data
    except FileNotFoundError:
        return None


def _hash(data):
    return hashlib.sha256(data).hexdigest() if data is not None else None


def diff(before, after):
    parts = []
    for data in (before or b"", after or b""):
        if len(data) > 131072 or b"\0" in data:
            return "二进制或较大文件，仅支持整文件恢复。"
        for encoding in ("utf-8-sig", "gb18030"):
            try:
                parts.append(data.decode(encoding).splitlines(True))
                break
            except UnicodeError:
                continue
        else:
            return "无法预览此编码，可恢复原始文件。"
    if max(map(len, parts)) > 3000:
        return "行数较多，仅支持整文件恢复。"
    lines = difflib.unified_diff(*parts, fromfile="修改前", tofile="修改后")
    result = "\n".join(line.rstrip("\r\n") for line in lines)
    return (result[:24000] + ("\n…差异已截断" if len(result) > 24000 else "")
            or "仅文件存在状态、编码或换行发生变化。")


def line_anchor(number, line):
    return "%d#%s" % (number, hashlib.sha256(line.encode("utf8")).hexdigest()[:10])


def range_anchor(first, last, body):
    # 行号和区间正文一起校验，模型只需原样回传一个标识。
    key = "%d-%d" % (first, last)
    digest = hashlib.sha256((key + "\n" + body).encode("utf8")).hexdigest()
    return key + "#" + digest[:20]


def _range_span(text, token, new):
    try:
        first, last = map(int, token.split("#", 1)[0].split("-"))
    except (ValueError, AttributeError, TypeError):
        raise ValueError("区间锚点格式错误，请原样使用 read_file 返回的 range_anchor")
    if first < 1 or last < first:
        raise ValueError("区间行号无效")
    start = 0
    for _ in range(first - 1):
        start = text.find("\n", start) + 1
        if not start:
            raise ValueError("区间起点已失效，请重新读取")
    end = start
    for _ in range(last - first + 1):
        if end >= len(text):
            raise ValueError("区间终点已失效，请重新读取")
        stop = text.find("\n", end)
        end = len(text) if stop < 0 else stop + 1
    original = text[start:end]
    ending = "\r\n" if original.endswith("\r\n") else "\n" if original.endswith("\n") else ""
    body = original[:-len(ending)] if ending else original
    if token != range_anchor(first, last, body.replace("\r\n", "\n")):
        raise ValueError("区间内容已变化，请重新读取")
    # 空串删除整段，非空时保留与下一行的分隔符。
    if new and not new.endswith("\n"):
        new += ending
    return start, original, new


def _suggest(text, old):
    # 只提示候选，永远不根据相似度写入。
    if len(text) > 2000000:
        return "请用 grep_text 搜索一个有辨识度的片段"
    lines = text.split("\n")
    needle = old.split("\n", 1)[0].strip()[:160]
    if not needle:
        return "请重新读取并核对空行"
    candidates = heapq.nlargest(3, range(min(len(lines), 30000)),
                               key=lambda i: difflib.SequenceMatcher(
                                   None, needle, lines[i].strip()[:160]).quick_ratio())
    for i in candidates:
        if difflib.SequenceMatcher(None, needle, lines[i].strip()[:160]).ratio() >= 0.55:
            return "相似原文（仅供核对）\n" + "\n".join(
                "%d|%s" % (n + 1, lines[n][:240]) for n in range(i, min(i + 3, len(lines))))
    return "请重新读取目标行并核对缩进"


def edit_text(path, edits, expected=None, show_diff=False):
    """全部基于原文定位，通过校验后只写一次。"""
    if not isinstance(edits, list) or not 1 <= len(edits) <= 100:
        raise ValueError("edits 必须包含 1 到 100 项")
    original = _read(path)
    if original is None:
        raise ValueError("文件不存在，请先搜索确认路径")
    if expected is not None and _hash(original) != expected:
        raise ValueError("文件在读取后已变化，请重新读取再编辑")
    if b"\0" in original:
        raise ValueError("不能局部编辑二进制文件")
    try:
        text = original.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise ValueError("局部编辑仅支持 UTF-8 文本，请先确认文件编码")
    # 读取工具返回 LF，匹配时还原文件的换行符，不重排其他行。
    newline = "\r\n" if "\r\n" in text else "\n"
    spans = []
    for index, item in enumerate(edits, 1):
        if not isinstance(item, dict) or set(item) not in (
                {"insert_before", "new_string"}, {"insert_after", "new_string"},
                {"old_string", "new_string"}, {"anchor", "new_string"}, {"range_anchor", "new_string"}):
            raise ValueError("第 %d 项需提供 old_string、anchor、insert_before、insert_after 或 range_anchor 之一，以及 new_string" % index)
        new = item["new_string"]
        if not isinstance(new, str) or "\0" in new:
            raise ValueError("第 %d 项替换内容必须是文本" % index)
        new = new.replace("\r\n", "\n").replace("\n", newline)
        if "range_anchor" in item:
            pos, old, new = _range_span(text, item["range_anchor"], new)
        elif "old_string" not in item:
            action = next(key for key in item if key != "new_string")
            anchor = str(item[action])
            number = int(anchor.split("#", 1)[0])
            pos = 0
            for _ in range(number - 1):
                pos = text.find("\n", pos) + 1
                if not pos:
                    break
            end = text.find("\n", pos)
            old = text[pos:end if end >= 0 else len(text)].rstrip("\r")
            if (number < 1 or (number > 1 and not pos) or pos >= len(text)
                    or anchor != line_anchor(number, old)):
                raise ValueError("第 %d 项行锚点已失效，请重新读取" % index)
            if action != "anchor":
                if not new:
                    raise ValueError("第 %d 项插入内容不能为空" % index)
                # 插入完整行，文件末行本来没有换行时保留这一习惯。
                if new.endswith(newline):
                    new = new[:-len(newline)]
                if action == "insert_after" and end < 0:
                    pos = len(text)
                    new = newline + new
                else:
                    if action == "insert_after":
                        pos = end + 1
                    new += newline
                old = ""
        else:
            old = item["old_string"]
            if not isinstance(old, str) or not old:
                raise ValueError("第 %d 项原文必须是非空字符串" % index)
            old = old.replace("\r\n", "\n").replace("\n", newline)
            pos = text.find(old)
            if pos < 0:
                raise ValueError("第 %d 项未找到原文，未写入。%s" % (index, _suggest(text, old)))
            other = text.find(old, pos + 1)
            if other >= 0:
                raise ValueError("第 %d 项存在多处匹配（第 %d、%d 行），请增加相邻行" %
                                 (index, text.count("\n", 0, pos) + 1, text.count("\n", 0, other) + 1))
        if old == new:
            raise ValueError("第 %d 项替换前后相同，未写入" % index)
        spans.append((pos, pos + len(old), new))
    spans.sort()
    pieces = []
    locations = []
    line = 1
    cursor = 0
    previous = -1
    for start, end, replacement in spans:
        if start < cursor or start == previous:
            raise ValueError("修改范围重叠，请合并相邻修改后重试")
        line += text.count("\n", cursor, start)
        end_line = line + text.count("\n", start, end)
        if end > start and text[end - 1] == "\n":
            end_line -= 1
        locations.append(str(line) if line == end_line else "%d-%d" % (line, end_line))
        line += text.count("\n", start, end)
        pieces.extend((text[cursor:start], replacement))
        previous, cursor = start, end
    pieces.append(text[cursor:])
    encoding = "utf-8-sig" if original.startswith(b"\xef\xbb\xbf") else "utf-8"
    result = "".join(pieces).encode(encoding)
    if len(result) > LIMIT:
        raise ValueError("写入后将超过 64 MB")
    preview = diff(original, result) if show_diff else ""
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path))
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(result)
        os.chmod(tmp, stat.S_IMODE(os.stat(path).st_mode))
        if _read(path) != original:
            raise ValueError("文件已变化，未覆盖，请重新读取")
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)
    return locations, _hash(result), preview


def write_preview(root, args):
    path = os.path.abspath(os.path.join(root, args["path"]))
    if not is_within(root, path):
        raise ValueError("目标超出工作目录")
    old = _read(path)
    append = args.get("append", False)
    content = args["content"].replace("\n", os.linesep).encode("utf8")
    new = (old or b"") + content if append else content
    action = "新建" if old is None else "追加" if append else "覆盖"
    return "%s文件\n%s\n\n%s" % (action, path, diff(old, new))


def _scan(root):
    paths = set()
    def fail(exc):
        raise exc
    for base, dirs, files in os.walk(root, onerror=fail):
        dirs[:] = [d for d in dirs if d.lower() not in SKIP and
                   not scratch.contains(os.path.join(base, d)) and
                   not getattr(os.lstat(os.path.join(base, d)), "st_file_attributes", 0) & 1024]
        for name in files:
            # Excel 打开工作簿时会独占同目录下的临时锁文件。
            if name.startswith("~$") and name.lower().endswith((".xlsx", ".xls", ".xlsm", ".xlsb", ".xltx", ".xltm", ".xlt")):
                continue
            paths.add(os.path.join(base, name))
            if len(paths) > 2000:
                raise ValueError("目录超过 2000 个文件")
    return paths


def _prepare(conn, paths, indirect):
    total = conn.execute("SELECT sum(length(original)) FROM files").fetchone()[0] or 0
    for path in paths:
        old = _read(path)
        row = conn.execute("SELECT digest,kind FROM files WHERE path=?", (path,)).fetchone()
        if row:
            if not row["kind"] or row["digest"] != _hash(old):
                raise ValueError("文件在任务期间被其他程序修改：" + path)
            continue
        total += len(old or b"")
        if total > LIMIT:
            raise ValueError("本轮备份超过 64 MB")
        conn.execute("INSERT INTO files VALUES (?,?,NULL,NULL,NULL,?)", (path, old, indirect))
    # 工具执行前先落盘，崩溃时未确认的结果禁止直接撤销。
    conn.commit()


def _finish(conn, paths, indirect, warn):
    skipped = 0
    for path in paths:
        row = conn.execute("SELECT original, digest, kind, indirect FROM files WHERE path=?", (path,)).fetchone()
        old = row["original"] if row else None
        try:
            new = _read(path)
        except (ValueError, OSError):
            # 一个被占用的文件不能影响其余文件的恢复。
            skipped += 1
            conn.execute("UPDATE files SET kind=NULL,preview=NULL WHERE path=?", (path,))
            continue
        if old == new:
            conn.execute("DELETE FROM files WHERE path=?", (path,))
        elif not row or not row["kind"] or row["digest"] != _hash(new):
            kind = "新增" if old is None else "删除" if new is None else "修改"
            conn.execute("INSERT OR REPLACE INTO files VALUES (?,?,?,?,?,?)",
                         (path, old, _hash(new), kind, diff(old, new), indirect or bool(row and row["indirect"])))
    if skipped:
        warn("%d 个文件无法核对，已禁用这些文件的撤销。" % skipped)


@contextmanager
def capture(tool, args):
    task = getattr(_local, "task", None)
    indirect = tool.name in ("run_command", "python_eval")
    if not task or tool.source != "builtin" or (not indirect and tool.name not in ("write_file", "edit_file", "create_document")):
        yield
        return
    mid, root, warn = task
    if not indirect and scratch.contains(os.path.join(root, args.get("path", ""))):
        yield
        return
    with _store(mid, True) as conn:
        try:
            if indirect:
                paths = _scan(root)
            else:
                path = os.path.abspath(os.path.join(root, args["path"]))
                if not is_within(root, path):
                    raise ValueError("目标超出工作目录")
                if tool.name == "write_file":
                    size = len(args["content"].replace("\n", os.linesep).encode("utf8"))
                    if args.get("append") and os.path.isfile(path):
                        size += os.path.getsize(path)
                    if size > LIMIT:
                        raise ValueError("写入后将超过 64 MB")
                paths = {path}
            _prepare(conn, paths, indirect)
        except Exception as exc:
            conn.rollback()
            if not indirect:
                raise
            warn("命令未建立快照，无法撤销：" + str(exc))
            yield
            return
        try:
            yield
        finally:
            try:
                if indirect:
                    try:
                        paths |= _scan(root)
                    except (ValueError, OSError) as exc:
                        warn("未能记录全部新增文件：" + str(exc))
                _finish(conn, paths, indirect, warn)
                conn.commit()
            except Exception as exc:
                conn.rollback()
                warn("文件变更记录不完整，无法安全撤销：" + str(exc))


def records(mid):
    with _store(mid) as conn:
        if conn is None:
            return []
        return conn.execute("SELECT path,kind,indirect FROM files ORDER BY path").fetchall()


def preview(mid, path):
    with _store(mid) as conn:
        row = conn and conn.execute("SELECT preview FROM files WHERE path=?", (path,)).fetchone()
        return row and row[0] or "文件状态未确认，无法安全撤销。"


def undo(mid, paths):
    with _store(mid) as conn:
        if conn is None:
            raise ValueError("备份已清理")
        # 整轮先全部核对，发现任何冲突都不动磁盘。
        def verify(path):
            row = conn.execute("SELECT digest,kind FROM files WHERE path=?", (path,)).fetchone()
            if not row or not row["kind"] or _hash(_read(path)) != row["digest"]:
                raise ValueError("文件已变化或记录失效，未覆盖：" + path)
        for path in paths:
            verify(path)
        for path in paths:
            old = conn.execute("SELECT original FROM files WHERE path=?", (path,)).fetchone()[0]
            if old is None:
                verify(path)
                os.remove(path)
            else:
                folder = os.path.dirname(path)
                os.makedirs(folder, exist_ok=True)
                fd, tmp = tempfile.mkstemp(dir=folder)
                try:
                    with os.fdopen(fd, "wb") as stream:
                        stream.write(old)
                    verify(path)
                    if os.path.exists(path):
                        os.replace(tmp, path)
                    else:
                        os.rename(tmp, path)
                finally:
                    if os.path.exists(tmp):
                        os.remove(tmp)
            conn.execute("DELETE FROM files WHERE path=?", (path,))
            conn.commit()
