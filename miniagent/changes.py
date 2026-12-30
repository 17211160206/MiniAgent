"""桌面任务的本地文件快照。每轮一个库，过期时可以直接释放磁盘。"""
import difflib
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
    if not task or tool.source != "builtin" or (not indirect and tool.name not in ("write_file", "create_document")):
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
