# -*- coding: utf-8 -*-
"""会话持久化（SQLite）：Win7 / Python 3.7 兼容，零第三方依赖。

数据放在 ~/.miniagent/miniagent.db，与配置、日志同目录。
消息写入失败向调用方报告。
"""

from __future__ import annotations

import json
import logging
import os
import shutil
import sqlite3
import time
import uuid
from typing import Any, Dict, List, Optional


def db_path() -> str:
    home = os.path.join(os.path.expanduser("~"), ".miniagent")
    try:
        if not os.path.isdir(home):
            os.makedirs(home)
    except Exception:
        logging.exception("数据库操作失败")
    return os.path.join(home, "miniagent.db")


def _connect() -> Any:
    conn = sqlite3.connect(db_path(), timeout=5)
    conn.execute("PRAGMA journal_mode=WAL")
    return conn


def init_db() -> bool:
    try:
        conn = _connect()
        conn.execute(
            "CREATE TABLE IF NOT EXISTS sessions ("
            "id TEXT PRIMARY KEY, title TEXT NOT NULL, model TEXT DEFAULT '', "
            "created_at REAL, updated_at REAL)")
        conn.execute(
            "CREATE TABLE IF NOT EXISTS messages ("
            "id INTEGER PRIMARY KEY AUTOINCREMENT, session_id TEXT NOT NULL, "
            "role TEXT NOT NULL, content TEXT NOT NULL, ts REAL)")
        conn.execute("CREATE TABLE IF NOT EXISTS summaries (session_id TEXT PRIMARY KEY, boundary INTEGER, body TEXT)")
        conn.execute("CREATE TRIGGER IF NOT EXISTS clear_summary AFTER DELETE ON messages "
                     "WHEN OLD.id=(SELECT boundary FROM summaries WHERE session_id=OLD.session_id) "
                     "BEGIN DELETE FROM summaries WHERE session_id=OLD.session_id; END")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_msg_sid ON messages(session_id, id)")
        # 任务跟随发起它的消息，清空会话时一起删除。
        if "task_status" not in {r[1] for r in conn.execute("PRAGMA table_info(messages)")}:
            conn.execute("ALTER TABLE messages ADD COLUMN task_status TEXT")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_tasks ON messages(id) WHERE task_status IS NOT NULL")
        conn.execute("CREATE TABLE IF NOT EXISTS schedules (id INTEGER PRIMARY KEY AUTOINCREMENT, "
                     "due REAL, cycle TEXT, kind TEXT, body TEXT, workspace TEXT, enabled INTEGER, note TEXT)")
        conn.execute(
            "CREATE TABLE IF NOT EXISTS trajectory ("
            "id INTEGER PRIMARY KEY AUTOINCREMENT, session_id TEXT NOT NULL, "
            "kind TEXT NOT NULL, detail TEXT NOT NULL, ts REAL)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_traj_sid ON trajectory(session_id, id)")
        # 协议记录和可见回复存在同一行，截断历史时不会拆散工具调用和结果。
        if "meta" not in {r[1] for r in conn.execute("PRAGMA table_info(messages)")}:
            conn.execute("ALTER TABLE messages ADD COLUMN meta TEXT")
        if "skills" not in {r[1] for r in conn.execute("PRAGMA table_info(sessions)")}:
            conn.execute("ALTER TABLE sessions ADD COLUMN skills TEXT")
        if "usage_json" not in {r[1] for r in conn.execute("PRAGMA table_info(sessions)")}:
            conn.execute("ALTER TABLE sessions ADD COLUMN usage_json TEXT")
        # 老版本会话继续使用配置里的工作目录。
        if "workspace" not in {row[1] for row in conn.execute("PRAGMA table_info(sessions)")}:
            conn.execute("ALTER TABLE sessions ADD COLUMN workspace TEXT DEFAULT ''")
        conn.execute(
            "CREATE TABLE IF NOT EXISTS workspaces ("
            "path TEXT PRIMARY KEY, name TEXT DEFAULT '', pinned INTEGER DEFAULT 0, "
            "collapsed INTEGER DEFAULT 0, hidden INTEGER DEFAULT 0, "
            "position INTEGER DEFAULT 0, created_at REAL, updated_at REAL)")
        conn.commit()
        conn.close()
        return True
    except Exception:
        logging.exception("数据库操作失败")
        return False


def list_sessions(limit: int = 60, query: str = "") -> List[Dict[str, Any]]:
    try:
        conn = _connect()
        cur = conn.cursor()
        cur.execute("SELECT id, title, model, updated_at, workspace FROM sessions "
                    "WHERE instr(lower(title), lower(?)) > 0 OR ? = '' "
                    "ORDER BY updated_at DESC LIMIT ?", (query, query, int(limit)))
        rows = cur.fetchall()
        conn.close()
        return [{"id": r[0], "title": r[1] or "新的对话", "model": r[2] or "",
                 "updated_at": r[3] or 0, "workspace": r[4] or ""} for r in rows]
    except Exception:
        logging.exception("数据库操作失败")
        return []


def normalize_workspace(path: Any) -> str:
    text = str(path or "").strip()
    if not text:
        return ""
    try:
        return os.path.normpath(os.path.abspath(os.path.expanduser(text)))
    except Exception:
        logging.exception("数据库操作失败")
        return text.rstrip("\\/") or text


def workspace_key(path: Any) -> str:
    """同一文件夹在 Windows 上大小写不同也归成同一个项目键。"""
    return os.path.normcase(normalize_workspace(path))


def _find_ws_row(conn: Any, path: str) -> Optional[str]:
    key = workspace_key(path)
    for row in conn.execute("SELECT path FROM workspaces").fetchall():
        if workspace_key(row[0]) == key:
            return row[0]
    return None


def ensure_workspace(path: Any, name: Optional[str] = None,
                     unhide: bool = True, expand: bool = False) -> bool:
    full = normalize_workspace(path)
    if not full:
        return False
    try:
        conn = _connect()
        now = time.time()
        existing = _find_ws_row(conn, full)
        if existing is None:
            pos = conn.execute("SELECT COALESCE(MAX(position), 0) + 1 FROM workspaces").fetchone()[0]
            conn.execute(
                "INSERT INTO workspaces (path, name, pinned, collapsed, hidden, "
                "position, created_at, updated_at) VALUES (?, ?, 0, 0, 0, ?, ?, ?)",
                (full, name or "", pos, now, now))
        else:
            sets, vals = [], []
            if name is not None:
                sets.append("name=?")
                vals.append(str(name).strip()[:60])
            if unhide:
                sets.append("hidden=0")
            if expand:
                sets.append("collapsed=0")
            if sets:
                vals.append(existing)
                conn.execute("UPDATE workspaces SET %s WHERE path=?" % ", ".join(sets), vals)
        conn.commit()
        conn.close()
        return True
    except Exception:
        logging.exception("数据库操作失败")
        return False


def list_workspaces() -> List[Dict[str, Any]]:
    try:
        conn = _connect()
        rows = conn.execute(
            "SELECT path, name, pinned, collapsed, hidden, position, updated_at "
            "FROM workspaces ORDER BY pinned DESC, position ASC, updated_at DESC").fetchall()
        conn.close()
        return [{"path": r[0], "key": workspace_key(r[0]), "name": r[1] or "",
                 "pinned": bool(r[2]), "collapsed": bool(r[3]), "hidden": bool(r[4]),
                 "position": r[5] or 0, "updated_at": r[6] or 0} for r in rows]
    except Exception:
        logging.exception("数据库操作失败")
        return []


def backfill_workspaces(default_workspace: str = "") -> None:
    """把历史会话里出现过的目录登记为项目，方便直接按项目分组管理。"""
    try:
        conn = _connect()
        paths = [r[0] for r in conn.execute(
            "SELECT DISTINCT workspace FROM sessions WHERE workspace IS NOT NULL AND workspace != ''"
        ).fetchall()]
        if default_workspace:
            paths.append(default_workspace)
        now = time.time()
        pos = conn.execute("SELECT COALESCE(MAX(position), 0) FROM workspaces").fetchone()[0]
        for p in paths:
            full = normalize_workspace(p)
            if not full or _find_ws_row(conn, full) is not None:
                continue
            pos += 1
            conn.execute(
                "INSERT OR IGNORE INTO workspaces (path, name, pinned, collapsed, hidden, "
                "position, created_at, updated_at) VALUES (?, '', 0, 0, 0, ?, ?, ?)",
                (full, pos, now, now))
        conn.commit()
        conn.close()
    except Exception:
        logging.exception("数据库操作失败")


def _set_ws_field(path: Any, field: str, value: Any) -> None:
    if field not in ("name", "pinned", "collapsed", "hidden"):
        return
    if not ensure_workspace(path, unhide=False):
        return
    try:
        conn = _connect()
        stored = _find_ws_row(conn, normalize_workspace(path))
        if stored is not None:
            conn.execute("UPDATE workspaces SET %s=? WHERE path=?" % field, (value, stored))
            conn.commit()
        conn.close()
    except Exception:
        logging.exception("数据库操作失败")


def rename_workspace(path: Any, name: str) -> None:
    _set_ws_field(path, "name", str(name or "").strip()[:60])


def set_workspace_pinned(path: Any, pinned: bool) -> None:
    _set_ws_field(path, "pinned", 1 if pinned else 0)


def set_workspace_collapsed(path: Any, collapsed: bool) -> None:
    _set_ws_field(path, "collapsed", 1 if collapsed else 0)


def hide_workspace(path: Any) -> None:
    _set_ws_field(path, "hidden", 1)


def _pause_workspace_tasks(conn, path):
    key = workspace_key(path)
    rows = conn.execute("SELECT id,workspace FROM schedules WHERE kind='执行' AND enabled=1").fetchall()
    conn.executemany("UPDATE schedules SET enabled=0,note='项目已移除' WHERE id=?",
                     [(mid,) for mid, folder in rows if workspace_key(folder) == key])


def remove_workspace(path: Any) -> None:
    try:
        conn = _connect()
        stored = _find_ws_row(conn, normalize_workspace(path))
        if stored is not None:
            conn.execute("DELETE FROM workspaces WHERE path=?", (stored,))
            _pause_workspace_tasks(conn, path)
            conn.commit()
        conn.close()
    except Exception:
        logging.exception("数据库操作失败")


def delete_sessions_in_workspace(path: Any, default_workspace: str = "", release=None) -> List[str]:
    """删除显式属于某项目的会话；只有目标恰好是默认目录时才顺带清 workspace='' 的老会话。"""
    target_key = workspace_key(path)
    # 仅隐藏项目不影响自动化，确认移除时先停用，再清理会话。
    conn = _connect()
    try:
        with conn:
            _pause_workspace_tasks(conn, path)
    finally:
        conn.close()
    default_key = workspace_key(default_workspace) if default_workspace else ""
    doomed = []
    try:
        conn = _connect()
        for sid, ws in conn.execute("SELECT id, workspace FROM sessions").fetchall():
            raw = (ws or "").strip()
            if not raw and target_key != default_key:
                continue
            eff_key = workspace_key(raw) if raw else default_key
            if eff_key and eff_key == target_key:
                doomed.append(sid)
        conn.close()
    except Exception:
        logging.exception("数据库操作失败")
        return []
    for sid in doomed:
        ids = delete_session(sid)
        if release:
            release(ids)
    return doomed


def session_workspace(sid: str) -> str:
    conn = _connect()
    try:
        row = conn.execute("SELECT workspace FROM sessions WHERE id=?", (sid,)).fetchone()
        return row[0] if row and row[0] else ""
    finally:
        conn.close()


def create_session(title: str = "新的对话", model: str = "", workspace: str = "") -> Optional[str]:
    sid = str(uuid.uuid4())
    now = time.time()
    try:
        conn = _connect()
        conn.execute("INSERT INTO sessions (id, title, model, created_at, updated_at, workspace) "
                     "VALUES (?, ?, ?, ?, ?, ?)", (sid, title or "新的对话", model or "", now, now, workspace))
        conn.commit()
        conn.close()
        if workspace:
            ensure_workspace(workspace, unhide=True, expand=False)
        return sid
    except Exception:
        logging.exception("数据库操作失败")
        return None


def rename_session(sid: str, title: str) -> None:
    try:
        conn = _connect()
        conn.execute("UPDATE sessions SET title=?, updated_at=? WHERE id=?",
                     ((title or "")[:80], time.time(), sid))
        conn.commit()
        conn.close()
    except Exception:
        logging.exception("数据库操作失败")


def touch_session(sid: str) -> None:
    try:
        conn = _connect()
        conn.execute("UPDATE sessions SET updated_at=? WHERE id=?", (time.time(), sid))
        conn.commit()
        conn.close()
    except Exception:
        logging.exception("数据库操作失败")


def _remove_history(sid, delete=False):
    conn = _connect()
    try:
        with conn:
            conn.execute("DELETE FROM trajectory WHERE session_id=?", (sid,))
            # 只清理上传接口返回的 ID，不能根据用户输入的标记删除云端文件。
            rows = conn.execute("SELECT meta FROM messages WHERE session_id=? AND role='user' AND meta IS NOT NULL", (sid,))
            ids = [fid for row in rows for fid in json.loads(row[0]).get("uploads", [])]
            conn.execute("DELETE FROM messages WHERE session_id=?", (sid,))
            if delete:
                conn.execute("DELETE FROM sessions WHERE id=?", (sid,))
            else:
                conn.execute("UPDATE sessions SET usage_json=NULL, updated_at=? WHERE id=?", (time.time(), sid))
        return ids
    finally:
        conn.close()


def delete_session(sid):
    ids = _remove_history(sid, delete=True)
    try:
        shutil.rmtree(os.path.join(os.path.dirname(db_path()), "sessions", str(sid)),
                      ignore_errors=True)
    except Exception:
        logging.exception("数据库操作失败")
    return ids


def add_message(sid, role, content, meta=None):
    conn = _connect()
    try:
        with conn:
            now = time.time()
            cursor = conn.execute("INSERT INTO messages (session_id,role,content,ts,meta) VALUES (?,?,?,?,?)",
                         (sid, role, content or "", now, json.dumps(meta, ensure_ascii=False) if meta else None))
            if not conn.execute("UPDATE sessions SET updated_at=? WHERE id=?", (now, sid)).rowcount:
                raise ValueError("会话不存在")
            return cursor.lastrowid
    finally:
        conn.close()


def set_task_status(mid, status):
    conn = _connect()
    try:
        with conn:
            conn.execute("UPDATE messages SET task_status=? WHERE id=? AND role='user'", (status, mid))
    finally:
        conn.close()


def list_tasks(limit=100):
    conn = _connect()
    try:
        return conn.execute(
            "SELECT m.id,m.session_id,m.task_status,m.ts,substr(m.content,1,100),s.title "
            "FROM messages m JOIN sessions s ON s.id=m.session_id "
            "WHERE m.task_status IS NOT NULL ORDER BY m.id DESC LIMIT ?", (limit,)).fetchall()
    finally:
        conn.close()


def task_offset(sid, mid):
    # 优先定位紧跟该请求的回复。中止时可能没有回复。
    conn = _connect()
    try:
        row = conn.execute("SELECT count(*), (SELECT role FROM messages WHERE session_id=? "
                           "AND id>? ORDER BY id LIMIT 1) FROM messages WHERE session_id=? AND id>?",
                           (sid, mid, sid, mid)).fetchone()
        return row[0] - int(row[1] == "assistant")
    finally:
        conn.close()


def session_usage(sid, sample=None):
    from .usage import accumulate
    conn = _connect()
    try:
        with conn:
            if sample is not None:
                conn.execute("BEGIN IMMEDIATE")
            row = conn.execute("SELECT usage_json FROM sessions WHERE id=?", (sid,)).fetchone()
            total = json.loads(row[0]) if row and row[0] else {}
            if row and sample is not None:
                accumulate(total, sample)
                conn.execute("UPDATE sessions SET usage_json=? WHERE id=?", (json.dumps(total), sid))
            return total
    finally:
        conn.close()


def session_skills(sid, names=None):
    conn = _connect()
    try:
        if names is None:
            row = conn.execute("SELECT skills FROM sessions WHERE id=?", (sid,)).fetchone()
            return json.loads(row[0]) if row and row[0] else []
        with conn:
            conn.execute("UPDATE sessions SET skills=? WHERE id=?", (json.dumps(names), sid))
    finally:
        conn.close()


def recent_messages(sid: str, limit: int, offset: int = 0) -> List[Dict[str, str]]:
    """从最新一条往前取，返回时恢复成阅读顺序。"""
    conn = _connect()
    try:
        rows = conn.execute("SELECT role, content FROM messages WHERE session_id=? "
                            "ORDER BY id DESC LIMIT ? OFFSET ?", (sid, limit, offset)).fetchall()
        return [{"role": role, "content": content} for role, content in reversed(rows)]
    finally:
        conn.close()


def list_messages(sid: str) -> List[Dict[str, str]]:
    try:
        conn = _connect()
        cur = conn.cursor()
        cur.execute("SELECT role, content FROM messages WHERE session_id=? ORDER BY id ASC",
                    (sid,))
        rows = cur.fetchall()
        conn.close()
        return [{"role": r[0], "content": r[1]} for r in rows]
    except Exception:
        logging.exception("数据库操作失败")
        return []


def clear_messages(sid):
    return _remove_history(sid)


def add_trace(sid: str, kind: str, detail: str) -> None:
    """记录一条 Agent 轨迹（thought / tool_call / tool_result / final）。"""
    try:
        conn = _connect()
        conn.execute("INSERT INTO trajectory (session_id, kind, detail, ts) "
                     "VALUES (?, ?, ?, ?)", (sid, str(kind), str(detail or ""), time.time()))
        conn.commit()
        conn.close()
    except Exception:
        logging.exception("数据库操作失败")


def list_trace(sid: str, limit: int = 200) -> List[Dict[str, str]]:
    try:
        conn = _connect()
        cur = conn.cursor()
        cur.execute("SELECT kind, detail FROM trajectory WHERE session_id=? "
                    "ORDER BY id DESC LIMIT ?", (sid, int(limit)))
        rows = cur.fetchall()
        conn.close()
        return [{"kind": r[0], "detail": r[1]} for r in reversed(rows)]
    except Exception:
        logging.exception("数据库操作失败")
        return []


def clear_trace(sid: str) -> None:
    try:
        conn = _connect()
        conn.execute("DELETE FROM trajectory WHERE session_id=?", (sid,))
        conn.commit()
        conn.close()
    except Exception:
        logging.exception("数据库操作失败")


if __name__ == "__main__":
    print("db:", db_path(), "init:", init_db())


def get_summary(sid):
    conn = _connect()
    try:
        return conn.execute("SELECT boundary, body FROM summaries WHERE session_id=?",
                            (sid,)).fetchone() or (0, "")
    finally:
        conn.close()


def active_context(sid, limit, detailed=False):
    conn = _connect()
    try:
        boundary, summary = conn.execute(
            "SELECT boundary, body FROM summaries WHERE session_id=?", (sid,)).fetchone() or (0, "")
        fields = "id, role, content, meta" if detailed else "id, role, content"
        rows = conn.execute("SELECT " + fields + " FROM messages WHERE session_id=? AND id>? "
                            "ORDER BY id DESC LIMIT ?", (sid, boundary, limit or -1)).fetchall()
        return summary, list(reversed(rows))
    finally:
        conn.close()


def save_summary(sid, boundary, body):
    conn = _connect()
    try:
        with conn:
            if not body:
                conn.execute("DELETE FROM summaries WHERE session_id=?", (sid,))
            elif conn.execute("SELECT 1 FROM messages WHERE session_id=? AND id=?", (sid, boundary)).fetchone():
                conn.execute("INSERT OR REPLACE INTO summaries VALUES (?,?,?)", (sid, boundary, body))
            else:
                raise ValueError("会话已更改，请重新压缩")
    finally:
        conn.close()
