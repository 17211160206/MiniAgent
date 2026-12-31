"""会话归档、改名保护、按对话时间排序的数据库测试（全程隔离临时库）。"""
import os
import shutil
import sqlite3
import tempfile
import time
import unittest
from unittest.mock import patch

from miniagent import db


class SessionArchiveDbTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="miniagent_db_test_")
        self.db_file = os.path.join(self.tmp, "miniagent.db")
        patcher = patch.object(db, "db_path", return_value=self.db_file)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.assertTrue(db.init_db())

    def _fetch(self, sql, params=()):
        conn = sqlite3.connect(self.db_file)
        try:
            return conn.execute(sql, params).fetchone()
        finally:
            conn.close()

    def _execute(self, sql, params=()):
        conn = sqlite3.connect(self.db_file)
        try:
            conn.execute(sql, params)
            conn.commit()
        finally:
            conn.close()

    def test_broken_protocol_meta_keeps_messages(self):
        sid = db.create_session("损坏元数据", "model-x", "")
        db.add_message(sid, "user", "问题")
        db.add_message(sid, "assistant", "答复")
        self._execute("UPDATE messages SET meta=? WHERE session_id=?", ('{"protocol":', sid))
        self.assertEqual([r["content"] for r in db.recent_messages(sid, 10)], ["问题", "答复"])

    def test_archive_and_unarchive_lists(self):
        sid = db.create_session("会话一", "model-x", "")
        keep = db.create_session("会话二", "model-x", "")
        self.assertTrue(db.set_session_archived(sid, True))
        default_ids = [s["id"] for s in db.list_sessions()]
        self.assertNotIn(sid, default_ids)
        self.assertIn(keep, default_ids)
        archived = db.list_sessions(archived=True)
        self.assertEqual([s["id"] for s in archived], [sid])
        self.assertTrue(archived[0]["archived"])
        self.assertFalse(db.get_session(keep)["archived"])
        got = db.get_session(sid)
        self.assertEqual(got["id"], sid)
        self.assertEqual(got["title"], "会话一")
        self.assertTrue(got["archived"])
        self.assertIsNone(db.get_session("not-exist"))
        self.assertTrue(db.set_session_archived(sid, False))
        self.assertIn(sid, [s["id"] for s in db.list_sessions()])
        self.assertEqual(db.list_sessions(archived=True), [])

    def test_unarchive_restores_original_workspace(self):
        ws = os.path.join(self.tmp, "项目A")
        os.makedirs(ws)
        sid = db.create_session("归档会话", "", ws)
        db.hide_workspace(ws)
        db.set_workspace_collapsed(ws, True)
        self.assertTrue(db.list_workspaces()[0]["hidden"])
        self.assertTrue(db.list_workspaces()[0]["collapsed"])
        self.assertTrue(db.set_session_archived(sid, True))
        row = db.list_workspaces()[0]
        self.assertTrue(row["hidden"])
        self.assertTrue(row["collapsed"])
        self.assertTrue(db.set_session_archived(sid, False))
        row = db.list_workspaces()[0]
        self.assertFalse(row["hidden"])
        self.assertFalse(row["collapsed"])
        got = db.get_session(sid)
        self.assertEqual(db.workspace_key(got["workspace"]), db.workspace_key(ws))

    def test_manual_title_protects_from_auto_rename(self):
        sid = db.create_session("原名字", "")
        before = self._fetch("SELECT updated_at FROM sessions WHERE id=?", (sid,))[0]
        db.rename_session(sid, "自定义名字")
        after = self._fetch("SELECT updated_at, title, title_custom FROM sessions WHERE id=?", (sid,))
        self.assertEqual(after[0], before)
        self.assertEqual(after[1], "自定义名字")
        self.assertEqual(after[2], 1)
        db.rename_session(sid, "自动标题", custom=False)
        self.assertEqual(self._fetch("SELECT title FROM sessions WHERE id=?", (sid,))[0], "自定义名字")
        self.assertEqual(self._fetch("SELECT updated_at FROM sessions WHERE id=?", (sid,))[0], before)

        auto = db.create_session("自动会话", "")
        auto_before = self._fetch("SELECT updated_at FROM sessions WHERE id=?", (auto,))[0]
        db.rename_session(auto, "首条消息标题", custom=False)
        row = self._fetch("SELECT title, updated_at, title_custom FROM sessions WHERE id=?", (auto,))
        self.assertEqual(row[0], "首条消息标题")
        self.assertEqual(row[1], auto_before)
        self.assertEqual(row[2], 0)
        db.rename_session(auto, "长" * 100)
        self.assertEqual(self._fetch("SELECT title FROM sessions WHERE id=?", (auto,))[0], "长" * 80)

    def test_sorting_by_latest_message_time(self):
        a = db.create_session("A", "")
        b = db.create_session("B", "")
        db.add_message(a, "user", "hi")
        db.add_message(b, "user", "hi")
        future = time.time() + 10000
        self._execute("UPDATE sessions SET updated_at=? WHERE id=?", (future, b))
        newer_ts = future + 10000
        self._execute("INSERT INTO messages (session_id, role, content, ts) VALUES (?, ?, ?, ?)",
                      (a, "user", "更新的消息", newer_ts))
        c = db.create_session("C", "")
        self._execute("UPDATE sessions SET created_at=?, updated_at=0 WHERE id=?",
                      (newer_ts + 10000, c))
        rows = db.list_sessions()
        self.assertEqual([r["id"] for r in rows], [c, a, b])
        self.assertAlmostEqual(rows[1]["chat_ts"], newer_ts)
        self.assertEqual(rows[2]["updated_at"], future)
        self.assertAlmostEqual(rows[0]["chat_ts"], newer_ts + 10000)
        self.assertEqual([r["id"] for r in db.list_sessions(limit=1)], [c])

    def test_legacy_table_without_new_columns(self):
        legacy = os.path.join(self.tmp, "legacy.db")
        conn = sqlite3.connect(legacy)
        conn.execute("CREATE TABLE sessions (id TEXT PRIMARY KEY,title TEXT,model TEXT,"
                     "created_at REAL,updated_at REAL)")
        conn.execute("INSERT INTO sessions VALUES ('old','原会话','m',1,1)")
        conn.execute("INSERT INTO sessions VALUES ('newer','新会话','m',2,2)")
        conn.commit()
        conn.close()
        with patch.object(db, "db_path", return_value=legacy):
            rows = db.list_sessions()
            self.assertEqual([r["id"] for r in rows], ["newer", "old"])
            self.assertEqual(rows[0]["title"], "新会话")
            self.assertEqual(rows[0]["workspace"], "")
            self.assertFalse(rows[0]["archived"])
            self.assertAlmostEqual(rows[0]["chat_ts"], 2.0)
            self.assertEqual(rows[0]["updated_at"], 2)
            self.assertEqual(db.list_sessions(archived=True), [])
            db.rename_session("old", "自定义")
            db.rename_session("old", "自动", custom=False)
            self.assertEqual(db.get_session("old")["title"], "自动")
            self.assertFalse(db.set_session_archived("old", True))
            self.assertIsNone(db.get_session("missing"))
            self.assertTrue(db.init_db())
            self.assertTrue(db.set_session_archived("old", True))
            self.assertEqual([r["id"] for r in db.list_sessions(archived=True)], ["old"])


if __name__ == "__main__":
    unittest.main()
