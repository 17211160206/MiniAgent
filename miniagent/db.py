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


_HOME_OVERRIDE: Optional[str] = None


def _data_dir(home: str) -> str:
    full = os.path.abspath(home)
    # 默认 rt.home 本身就是 ~/.miniagent；自定义 home 时统一收进其下 .miniagent 子目录，
    # 避免把测试工作区的上级目录当成应用数据目录（changes._check 会跳过该目录）。
    if os.path.basename(os.path.normpath(full)).lower() == ".miniagent":
        return full
    return os.path.join(full, ".miniagent")


def set_home(home: Optional[str]) -> None:
    """指定数据目录，供 Runtime 按自身 home 隔离（测试不会污染正式库）。"""
    global _HOME_OVERRIDE
    _HOME_OVERRIDE = _data_dir(home) if home else None


def reset_home(home: str) -> None:
    """仅当当前绑定仍是该 home 时解除绑定。"""
    if _HOME_OVERRIDE and os.path.normcase(_HOME_OVERRIDE) == os.path.normcase(_data_dir(home)):
        set_home(None)


def db_path() -> str:
    home = _HOME_OVERRIDE or os.path.join(os.path.expanduser("~"), ".miniagent")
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
        # boundary 是摘要覆盖到的位置，after_id 是压缩卡片在聊天中的位置。
        conn.execute("CREATE TABLE IF NOT EXISTS compactions (session_id TEXT, boundary INTEGER, "
                     "after_id INTEGER, body TEXT, automatic INTEGER, before_tokens INTEGER, "
                     "after_tokens INTEGER, PRIMARY KEY(session_id, boundary))")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_compact_page ON compactions(session_id, after_id)")
        conn.execute("CREATE TRIGGER IF NOT EXISTS clear_compactions AFTER DELETE ON messages "
                     "BEGIN DELETE FROM compactions WHERE session_id=OLD.session_id AND "
                     "(boundary=OLD.id OR after_id=OLD.id); END")
        # 旧版只有最后一份摘要，按真实覆盖边界显示，不猜测压缩发生时间。
        conn.execute("INSERT OR IGNORE INTO compactions(session_id,boundary,after_id,body) "
                     "SELECT session_id,boundary,boundary,body FROM summaries")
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
        session_cols = {row[1] for row in conn.execute("PRAGMA table_info(sessions)")}
        # 归档与手动命名保护，老库按需补列。
        if "archived" not in session_cols:
            conn.execute("ALTER TABLE sessions ADD COLUMN archived INTEGER DEFAULT 0")
        if "title_custom" not in session_cols:
            conn.execute("ALTER TABLE sessions ADD COLUMN title_custom INTEGER DEFAULT 0")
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


def _table_columns(conn: Any, table: str) -> Any:
    return {row[1] for row in conn.execute("PRAGMA table_info(%s)" % table)}


def _session_select_sql(conn: Any, query: str = "") -> str:
    """兼容缺列的老库：按实际列拼 SELECT。"""
    cols = _table_columns(conn, "sessions")
    has_archived = "archived" in cols
    ws = "s.workspace" if "workspace" in cols else "''"
    arch = "s.archived" if has_archived else "0"
    cols = _table_columns(conn, "messages")
    if {"ts", "session_id"} <= cols:
        chat = ("COALESCE((SELECT MAX(ts) FROM messages WHERE session_id = s.id), "
                "s.created_at, s.updated_at, 0)")
    else:
        chat = "COALESCE(s.created_at, s.updated_at, 0)"
    # 只找每个会话最后一条命中的提问，不搜索工具输出或附件正文。
    match = status = "NULL"
    if {"session_id", "role", "id", "content"} <= cols:
        if query:
            match = ("(SELECT id FROM messages WHERE session_id=s.id AND role='user' "
                     "AND instr(lower(content), lower(:q))>0 ORDER BY id DESC LIMIT 1)")
        if "task_status" in cols:
            status = ("(SELECT task_status FROM messages WHERE session_id=s.id AND role='user' "
                      "ORDER BY id DESC LIMIT 1)")
    sql = ("SELECT s.id, s.title, s.model, s.updated_at, %s AS ws, %s AS arch, %s AS chat_ts, "
           "%s AS match_id, %s AS last_status FROM sessions s " % (ws, arch, chat, match, status))
    return sql


def _session_dict(row: Any) -> Dict[str, Any]:
    return {"id": row[0], "title": row[1] or "新的对话", "model": row[2] or "",
            "updated_at": row[3] or 0, "workspace": row[4] or "",
            "chat_ts": float(row[6] or 0), "archived": bool(row[5]),
            "match_id": row[7], "last_status": row[8]}


def list_sessions(limit: int = 60, query: str = "", archived: bool = False) -> List[Dict[str, Any]]:
    try:
        conn = _connect()
        try:
            select_sql = _session_select_sql(conn, query)
            where = "COALESCE(arch, 0) = :archived"
            if query:
                where += " AND (instr(lower(s.title), lower(:q)) > 0 OR match_id IS NOT NULL)"
            rows = conn.execute(select_sql + "WHERE " + where +
                                " ORDER BY chat_ts DESC, s.rowid DESC LIMIT :limit",
                                {"q": query, "archived": int(archived), "limit": int(limit)}).fetchall()
        finally:
            conn.close()
        return [_session_dict(r) for r in rows]
    except Exception:
        logging.exception("数据库操作失败")
        return []


def get_session(sid: str) -> Optional[Dict[str, Any]]:
    try:
        conn = _connect()
        try:
            select_sql = _session_select_sql(conn)
            row = conn.execute(select_sql + "WHERE s.id = ? LIMIT 1", (sid,)).fetchone()
        finally:
            conn.close()
        return _session_dict(row) if row else None
    except Exception:
        logging.exception("数据库操作失败")
        return None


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


def rename_session(sid: str, title: str, custom: bool = True) -> None:
    """改名不刷新 updated_at；custom=True 标记手动命名，后续自动命名不再覆盖。"""
    value = (title or "")[:80]
    try:
        conn = _connect()
        try:
            has_custom = "title_custom" in _table_columns(conn, "sessions")
            if custom:
                if has_custom:
                    conn.execute("UPDATE sessions SET title=?, title_custom=1 WHERE id=?",
                                 (value, sid))
                else:
                    conn.execute("UPDATE sessions SET title=? WHERE id=?", (value, sid))
            elif has_custom:
                conn.execute("UPDATE sessions SET title=? WHERE id=? AND COALESCE(title_custom, 0) != 1",
                             (value, sid))
            else:
                conn.execute("UPDATE sessions SET title=? WHERE id=?", (value, sid))
            conn.commit()
        finally:
            conn.close()
    except Exception:
        logging.exception("数据库操作失败")


def set_session_archived(sid: str, archived: bool) -> bool:
    """归档/取消归档；取消归档时恢复原工作区为可见并展开。"""
    try:
        conn = _connect()
        try:
            cols = _table_columns(conn, "sessions")
            if "archived" not in cols:
                return False
            ws = ""
            if "workspace" in cols:
                row = conn.execute("SELECT workspace FROM sessions WHERE id=?", (sid,)).fetchone()
                if row is None:
                    return False
                ws = row[0] or ""
            cur = conn.execute("UPDATE sessions SET archived=? WHERE id=?",
                               (1 if archived else 0, sid))
            conn.commit()
            if cur.rowcount == 0:
                return False
        finally:
            conn.close()
        if not archived and ws:
            ensure_workspace(ws, unhide=True, expand=True)
        return True
    except Exception:
        logging.exception("数据库操作失败")
        return False


def touch_session(sid: str) -> None:
    try:
        conn = _connect()
        conn.execute("UPDATE sessions SET updated_at=? WHERE id=?", (time.time(), sid))
        conn.commit()
        conn.close()
    except Exception:
        logging.exception("数据库操作失败")


def delete_session(sid):
    conn = _connect()
    try:
        with conn:
            conn.execute("DELETE FROM trajectory WHERE session_id=?", (sid,))
            # 只清理上传接口返回的 ID，不能根据用户输入的标记删除云端文件。
            rows = conn.execute("SELECT meta FROM messages WHERE session_id=? AND role='user' AND meta IS NOT NULL", (sid,))
            ids = [fid for row in rows for fid in json.loads(row[0]).get("uploads", [])]
            conn.execute("DELETE FROM messages WHERE session_id=?", (sid,))
            conn.execute("DELETE FROM sessions WHERE id=?", (sid,))
    finally:
        conn.close()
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


def set_task_status(mid, status, had_changes=False):
    conn = _connect()
    try:
        with conn:
            if had_changes:
                # 备份清理之后，仍能告诉用户这一轮曾有文件变更。
                row = conn.execute("SELECT meta FROM messages WHERE id=? AND role='user'", (mid,)).fetchone()
                if row:
                    try:
                        meta = json.loads(row[0] or "{}")
                    except (ValueError, TypeError, RecursionError):
                        meta = None
                    if isinstance(meta, dict):
                        meta["had_changes"] = True
                        conn.execute("UPDATE messages SET meta=? WHERE id=?", (json.dumps(meta, ensure_ascii=False), mid))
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


def message_offset(sid, mid):
    conn = _connect()
    try:
        return conn.execute("SELECT count(*) FROM messages WHERE session_id=? AND id>?",
                            (sid, mid)).fetchone()[0]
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


def recent_messages(sid: str, limit: int, offset: int = 0) -> List[Dict[str, Any]]:
    """从最新一条往前取，返回时恢复成阅读顺序。"""
    conn = _connect()
    try:
        rows = conn.execute("SELECT role, content, CASE WHEN role='user' OR "
                            "instr(meta, '\"supplements\":') > 0 OR instr(meta, '\"resume_available\":') > 0 "
                            "OR instr(meta, '\"protocol\":') > 0 "
                            "THEN meta END, id, task_status FROM messages WHERE session_id=? "
                            "ORDER BY id DESC LIMIT ? OFFSET ?", (sid, limit, offset)).fetchall()
        result = []
        for role, content, raw, mid, status in reversed(rows):
            item = {"role": role, "content": content}
            item.update(id=mid, task_status=status)
            if raw:
                key = "skills" if role == "user" else "supplements"
                try:
                    meta = json.loads(raw)
                except (ValueError, TypeError, RecursionError):
                    # 附加信息损坏时仍要显示消息正文。
                    meta = {}
                if not isinstance(meta, dict):
                    meta = {}
                if role == "user" and meta.get("had_changes"):
                    item["had_changes"] = True
                values = meta.get(key)
                if meta.get("resume_available"):
                    item["resume_available"] = True
                if values:
                    item[key] = values
                if role == "assistant":
                    protocol = meta.get("protocol")
                    if isinstance(protocol, list) and protocol:
                        item["protocol"] = protocol
            result.append(item)
        return result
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


def page_compactions(sid, rows):
    """只读取当前页的卡片，不占消息分页名额，也不进入模型历史。"""
    if not rows:
        return {}
    conn = _connect()
    try:
        result = {}
        for mid, text, auto, before, after in conn.execute(
                "SELECT after_id,body,automatic,before_tokens,after_tokens FROM compactions "
                "WHERE session_id=? AND after_id BETWEEN ? AND ? ORDER BY after_id,boundary",
                (sid, rows[0]["id"], rows[-1]["id"])):
            result.setdefault(mid, []).append(dict(summary=text, auto=auto, total_before=before, after=after))
        return result
    finally:
        conn.close()


def save_compaction_usage(sid, boundary, after):
    conn = _connect()
    try:
        with conn:
            conn.execute("UPDATE compactions SET after_tokens=? WHERE session_id=? AND boundary=?",
                         (after, sid, boundary))
    finally:
        conn.close()


def save_summary(sid, boundary, body, auto=False, before=None, expected=None):
    conn = _connect()
    try:
        with conn:
            conn.execute("BEGIN IMMEDIATE")
            if expected is not None:
                current = conn.execute("SELECT boundary FROM summaries WHERE session_id=?", (sid,)).fetchone()
                if (current[0] if current else 0) != expected:
                    raise ValueError("会话已更改，请重新压缩")
            if not body:
                conn.execute("DELETE FROM compactions WHERE session_id=?", (sid,))
                conn.execute("DELETE FROM summaries WHERE session_id=?", (sid,))
            elif conn.execute("SELECT 1 FROM messages WHERE session_id=? AND id=?", (sid, boundary)).fetchone():
                conn.execute("INSERT OR REPLACE INTO summaries VALUES (?,?,?)", (sid, boundary, body))
                conn.execute("INSERT OR REPLACE INTO compactions "
                             "(session_id,boundary,after_id,body,automatic,before_tokens) "
                             "SELECT ?,?,MAX(id),?,?,? FROM messages WHERE session_id=?",
                             (sid, boundary, body, auto, before, sid))
            else:
                raise ValueError("会话已更改，请重新压缩")
    finally:
        conn.close()
