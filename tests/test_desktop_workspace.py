"""桌面工作区回归，数据库和模型全部隔离。"""
import os
import sqlite3
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import desktop as d
from miniagent import autostart


class WorkspaceTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.a, self.b = self.base / "一", self.base / "二"
        for folder in (self.a, self.b):
            folder.mkdir()
            (folder / "文件.txt").write_text(folder.name, encoding="utf8")
        env = patch.dict(os.environ, {"USERPROFILE": tmp.name, "HOME": tmp.name})
        env.start()
        self.addCleanup(env.stop)

    @unittest.skipUnless(os.name == "nt", "Windows 桌面")
    def test_second_instance_signals_first(self):
        import uuid
        name = "Local\\MiniAgent.Test." + uuid.uuid4().hex
        kernel, handle = d._instance_event(name)
        try:
            self.assertIsNone(d._instance_event(name))
            self.assertEqual(kernel.WaitForSingleObject(handle, 0), 0)
            self.assertEqual(kernel.WaitForSingleObject(handle, 0), 258)
        finally:
            kernel.CloseHandle(handle)

    def test_packaged_autostart(self):
        root = self.base / "含 空格"
        exe = root / "MiniAgent.exe"
        app = root / "app"
        (app / "python").mkdir(parents=True)
        exe.touch()
        with patch.object(autostart, "__file__", str(app / "miniagent" / "autostart.py")), \
                patch.object(d.sys, "executable", str(app / "python" / "pythonw.exe")):
            self.assertEqual(autostart.command_line(), '"%s"' % exe)

    def test_offline_check_button(self):
        app = self.make_app()
        win = app.open_settings(page="general")
        with patch.object(subprocess, "Popen") as run:
            run.return_value.poll.side_effect = [None, 0]
            win.check_btn.invoke()
            win._offline_check()
            run.assert_called_once()
            self.assertTrue(run.call_args[0][0][-1].endswith("desktop_check.py"))
            self.assertEqual(str(win.check_btn.cget("state")), "disabled")
            with patch.object(d.messagebox, "askyesno", return_value=False) as question:
                win._check_status()
                self.assertIn("自检通过", question.call_args[0][0])
            self.assertIsNone(app.check_process)
        win._close()

    def test_themed_sidebar_and_copy_menus(self):
        from types import SimpleNamespace
        app = self.make_app()
        root = app.root
        root.deiconify()
        app._refresh_sessions()
        root.update()
        app._show_view_menu(app.text)
        self.assertIsInstance(root._action_menu, d.ui_theme.ActionMenu)
        key = d.db.workspace_key(str(self.a))
        app._popup_project_menu(key, 50, 50)
        self.assertEqual(app._menu_open_key, key)
        app._popup_session_menu(app.current_sid, 50, 50)
        self.assertIsNone(app._menu_open_key)
        self.assertEqual(root._action_menu.items[-1][1], "删除")
        with patch.object(app, "_copy_text") as copy:
            next(row[-1] for row in root._action_menu.items if row[1] == "复制 sessionId")()
            copy.assert_called_once_with(app.current_sid)
        event = SimpleNamespace(x_root=50, y_root=50)
        app.text.tag_remove("sel", "1.0", "end")
        app._text_menu(event)
        self.assertIsNone(root._action_menu.items[0][-1])
        app._bubble_menu(event, "消息内容", app.text)
        with patch.object(app, "_copy_text") as copy:
            root._action_menu.items[-1][-1]()
            copy.assert_called_once_with("消息内容")
        root._action_menu.close()

    def test_themed_tray_menu_when_hidden(self):
        app = self.make_app()
        root = app.root
        root.withdraw()
        app.tray_hidden = True
        app._tray_action("menu")
        root.update()
        menu = root._action_menu
        self.assertTrue(menu.pop.winfo_viewable())
        self.assertEqual(root.state(), "withdrawn")
        with patch.object(app, "on_close") as close:
            menu.items[-1][-1]()
            close.assert_called_once_with(force=True)
        menu.close()
        app._tray_action("menu")
        root._action_menu.items[0][-1]()
        root.update()
        self.assertFalse(app.tray_hidden)
        self.assertTrue(root.winfo_viewable())

    def test_tray_background(self):
        from datetime import datetime
        from miniagent import schedule as s
        app = self.make_app()
        app.tray = tray = Mock()
        with patch.object(d.messagebox, "askokcancel") as prompt,                 patch.object(d.messagebox, "askyesnocancel") as legacy_prompt:
            app._close_window()
            prompt.assert_not_called()
            legacy_prompt.assert_not_called()
        tray.notify.assert_not_called()
        self.assertTrue(app.tray_hidden)
        self.assertFalse(app.closing)
        now = datetime.now()
        s.create(now, s.ONCE, "提醒", "喝水", str(self.a))
        with patch.object(d.messagebox, "showinfo") as popup:
            app.scheduler.check(now)
            popup.assert_not_called()
        self.assertIn("喝水", tray.notify.call_args[0][1])
        rec = {"event": d.threading.Event(), "allow": False}
        app._open_confirm({"record": rec})
        self.assertFalse(rec["event"].is_set())
        with patch.object(d, "ConfirmDialog") as dialog, patch.object(app.root, "deiconify"):
            app._handle(("tray", "show"))
            dialog.assert_called_once()
        self.assertFalse(app.tray_hidden)
        self.assertFalse(rec["allow"])

    def test_tray_fallback(self):
        from miniagent.tray import clip
        self.assertEqual(clip("开会😀", 3), "开会")
        app = self.make_app()
        with patch.object(app, "on_close") as close:
            app._close_window()
            close.assert_called_once()
        app.tray = tray = Mock()
        app.tray_hidden = True
        tray.add.return_value = False
        with patch.object(app.root, "deiconify") as show:
            app._tray_action("restart")
            show.assert_called_once()
        tray.close.assert_called_once()
        self.assertIsNone(app.tray)

    def test_schedule_time(self):
        from datetime import datetime, timedelta
        from miniagent import schedule as s
        now = datetime(2026, 12, 25, 17)
        self.assertEqual(s.parse("每周五下午四点帮我写周报", now),
                         (datetime(2027, 1, 1, 16), s.WEEKLY, "执行", "写周报"))
        self.assertEqual(s.parse("明天上午9点半提醒我开会", now)[0], datetime(2026, 12, 26, 9, 30))
        self.assertIsNone(s.parse("帮我看看明天的计划", now))
        self.assertEqual(s.advance(now, s.DAILY, now + timedelta(days=3)), now + timedelta(days=4))

    def test_schedule_reminder(self):
        from datetime import datetime, timedelta
        from miniagent import schedule as s
        app = self.make_app()
        now = datetime.now().replace(microsecond=0) + timedelta(seconds=1)
        s.create(now, s.DAILY, "提醒", "会议", str(self.a))
        s.create(now - timedelta(days=1), s.ONCE, "执行", "错过", str(self.a))
        app.scheduler.open()
        with patch.object(s.messagebox, "showinfo") as notice, patch.object(app.scheduler, "start") as run:
            app.scheduler.check(now)
            app.scheduler.check(now)
            self.assertEqual(notice.call_count, 2)
            run.assert_not_called()
        rows = s.sql("SELECT * FROM schedules ORDER BY id")
        self.assertFalse(s.claim(rows[1], now, "重复"))
        self.assertEqual(rows[0]["due"], (now + timedelta(days=1)).timestamp())
        app.scheduler.tree.selection_set(str(rows[0]["id"]))
        app.scheduler.toggle()
        self.assertFalse(s.sql("SELECT * FROM schedules WHERE enabled=1"))
        self.assertFalse(d.db.list_tasks())

    def test_schedule_draft_timeout(self):
        from datetime import datetime, timedelta
        from miniagent import schedule as s
        app = self.make_app()
        now = datetime.now()
        app.tray = Mock()
        app.tray_hidden = True
        app.input.insert("end", "未发的草稿")
        s.create(now, s.DAILY, "执行", "报表", str(self.a))
        with patch.object(app.scheduler, "start") as run:
            app.scheduler.check(now)
            app.scheduler.check(now + timedelta(minutes=5))
            self.assertIn("未发的草稿", app.input.get("1.0", "end"))
            app.input.delete("1.0", "end")
            app.scheduler.check(now + timedelta(hours=1))
            run.assert_not_called()
        app.tray.notify.assert_called_once()
        row = s.sql("SELECT * FROM schedules")[0]
        self.assertEqual(row["note"], "等待超时")
        self.assertEqual(row["due"], (now + timedelta(days=1)).timestamp())

    def test_plan_outcome_reaches_task_and_notification(self):
        import time
        app = self.make_app()
        app.tray = Mock()
        app.plan_mode.set(True)
        read = {"action": "read_file", "args": {"path": "文件.txt", "limit": 0}}
        write = {"action": "create_document", "args": {"path": "output.docx"}, "sources": ["文件.txt"]}
        for steps, approved, status in ((ValueError("计划无效"), True, "失败"),
                                        ([read], False, "已取消"), ([read, write], True, "失败")):
            with self.subTest(status=status, steps=str(steps)), \
                    patch("miniagent.planner.Planner.checked_steps", side_effect=[steps]), \
                    patch.object(app, "_ask", return_value=approved), \
                    patch.object(app.rt.agent, "_compose_document", side_effect=ValueError("正文失败")):
                app.scheduler.running = True
                app.send("整理资料")
                end = time.monotonic() + 5
                while app.busy and time.monotonic() < end:
                    app.root.update()
                self.assertFalse(app.busy)
                self.assertEqual(d.db.list_tasks()[0][2], status)
                self.assertEqual(app.tray.notify.call_args[0][0], "MiniAgent · " + status)

    def test_send_failure_preserves_attachments(self):
        import time
        app = self.make_app()
        image = {"name": "a.png", "path": "a.png"}
        doc = {"name": "a.docx", "file_id": "test", "expires": time.time() + 600}
        app.attachments = [image]
        app.doc_attachments = [doc]
        app.input.insert("end", "核对")
        with patch.object(d.db, "add_message", side_effect=sqlite3.OperationalError("full")), \
                patch.object(d.messagebox, "showerror") as error, patch.object(app, "_release_docs") as release:
            app.send()
            error.assert_called_once()
            release.assert_not_called()
        self.assertEqual(app.input.get("1.0", "end-1c"), "核对")
        self.assertEqual(app.attachments, [image])
        self.assertEqual(app.doc_attachments, [doc])

    def test_schedule_busy_and_run(self):
        import time
        from datetime import datetime, timedelta
        from miniagent import schedule as s
        from miniagent.llm import LLMResponse, MockLLM
        app = self.make_app()
        sid = app.current_sid
        now = datetime.now()
        app.rt.agent.llm = MockLLM({}, [LLMResponse("完成")])
        app.tray = Mock()
        app.tray_hidden = True
        s.create(now, s.ONCE, "执行", "生成报告", str(self.b))
        app.input.insert("end", "草稿")
        app.scheduler.check(now)
        self.assertEqual(app.current_sid, sid)
        app.input.delete("1.0", "end")
        with patch.object(s.messagebox, "showerror", side_effect=AssertionError):
            app.scheduler.check(now + timedelta(minutes=2))
        self.assertTrue(app.scheduler.running)
        self.assertNotEqual(app.current_sid, sid)
        self.assertEqual(d.db.session_workspace(app.current_sid), str(self.b))
        end = time.monotonic() + 5
        while app.busy and time.monotonic() < end:
            app.root.update()
        self.assertFalse(app.scheduler.running)
        self.assertIn("已完成", app.tray.notify.call_args[0][0])
        self.assertEqual(d.db.list_tasks()[0][2], "已完成")

    def test_file_changes_window(self):
        from miniagent.llm import ToolCall
        app = self.make_app()
        mid = d.db.add_message(app.current_sid, "user", "改写")
        d.db.set_task_status(mid, "已完成")
        agent = app.rt.agent
        agent.permission_check = lambda *args: False
        path = self.a / "文件.txt"
        with d.changes.tracking(mid, str(self.a), self.fail):
            for value in ("第一次", "第二次"):
                result = agent._run_tool(ToolCall("write_file", {"path": path.name, "content": value}))
                self.assertIn("已写入", result)
        self.assertIn("+第二次", d.changes.preview(mid, str(path)))
        d.db.set_task_status(mid, "已停止", True)
        app._show_page(0)
        self.assertIn(mid, app.change_buttons)
        win = app._open_changes(mid)
        win.update_idletasks()
        self.assertTrue(win.winfo_exists())
        buttons = {w.cget("text"): w for w in win.winfo_children() if isinstance(w, d.ui_theme.FlatButton)}
        with patch.object(d.messagebox, "askyesno", return_value=False) as ask:
            buttons["撤销选中"].invoke()
            self.assertIn(str(path), ask.call_args[0][1])
            self.assertTrue(d.changes.records(mid))
            ask.return_value = True
            buttons["撤销选中"].invoke()
        self.assertEqual(path.read_bytes(), "一".encode())
        self.assertFalse(d.changes.records(mid))
        self.assertFalse(win.winfo_exists())
        self.assertEqual(str(app.change_buttons[mid].cget("state")), "disabled")
        app._show_page(0)
        self.assertNotIn(mid, app.change_buttons)
        app.input.insert("end", "撤销刚才的文件修改")
        with patch.object(d.messagebox, "showinfo") as info:
            app.send()
            self.assertIn("已过期或已撤销", info.call_args[0][1])
        self.assertEqual(app.input.get("1.0", "end-1c"), "")

    def test_chat_undo_opens_local_preview(self):
        from miniagent.llm import LLMResponse, ToolCall
        app = self.make_app()
        agent = app.rt.agent
        self.assertNotIn("undo_file_changes", agent.registry.names())
        path = self.a / "文件.txt"
        extra = self.a / "新增.txt"
        calls = [ToolCall("write_file", {"path": f.name, "content": "修改"}, str(i))
                 for i, f in enumerate((path, extra))]
        replies = [LLMResponse("", calls), LLMResponse("处理结束")]
        with patch.object(app, "_ask", return_value=True), patch("desktop.threading.Thread.start"), \
                patch.object(agent.llm, "chat", side_effect=replies):
            app.send("改写")
            mid = app.task_mid
            app._chat_worker("改写")
            while not app.events.empty():
                app._handle(app.events.get_nowait())
        self.assertIn(mid, app.change_buttons)
        app._show_page(0)
        with patch.object(app, "_open_changes") as preview, patch.object(app, "_send_message") as send:
            for prompt in ("撤销刚才的文件修改", "把刚才的文件全部恢复原样"):
                app.send(prompt)
                preview.assert_called_with(mid)
            send.assert_not_called()
        win = app._open_changes(mid)
        buttons = {w.cget("text"): w for w in win.winfo_children() if isinstance(w, d.ui_theme.FlatButton)}
        with patch.object(d.messagebox, "askyesno", return_value=True), patch.object(d.messagebox, "showerror") as error:
            path.write_bytes(b"edited later")
            buttons["撤销整轮"].invoke()
            self.assertIn("文件已变化", error.call_args[0][1])
            self.assertEqual(path.read_bytes(), b"edited later")
            self.assertTrue(extra.exists())
            path.write_bytes("修改".encode())
            buttons["撤销选中"].invoke()
            self.assertEqual(len(d.changes.records(mid)), 1)
            self.assertIn("1 个文件", app.change_buttons[mid].cget("text"))
            buttons["撤销整轮"].invoke()
        self.assertEqual(path.read_bytes(), "一".encode())
        self.assertFalse(extra.exists())
        self.assertFalse(d.changes.records(mid))

    def test_command_snapshot(self):
        from miniagent import changes as c
        from miniagent.office import create_office
        from types import SimpleNamespace
        original = self.a / "报表.xlsx"
        lock = self.a / "~$报表.XLSX"
        lock.write_bytes(b"locked")
        read = c._read
        def locked_read(path):
            if Path(path) == lock:
                raise PermissionError(path)
            return read(path)
        self.assertNotIn(str(lock), c._scan(str(self.a)))
        create_office(str(original), "甲\t乙")
        data = original.read_bytes()
        new = self.a / "新增.docx"
        text = self.a / "文件.txt"
        with c.tracking(1, str(self.a), self.fail), patch.object(c, "_read", locked_read):
            with c.capture(SimpleNamespace(source="builtin", name="run_command"), {}):
                original.unlink()
                (self.a / "~$新增.xlsm").write_bytes(b"locked")
                create_office(str(new), "新内容")
                text.write_bytes(b"changed")
        rows = c.records(1)
        self.assertEqual(len(rows), 3)
        self.assertEqual({r["kind"] for r in rows}, {"新增", "删除", "修改"})
        self.assertTrue(all(r["indirect"] for r in rows))
        paths = [str(new), str(original), str(text)]
        text.write_bytes(b"manual")
        with self.assertRaises(ValueError):
            c.undo(1, paths)
        self.assertTrue(new.exists())
        self.assertFalse(original.exists())
        c.undo(1, paths[:2])
        self.assertEqual(original.read_bytes(), data)
        self.assertFalse(new.exists())
        self.assertEqual(text.read_bytes(), b"manual")

    def test_backup_limits_and_expiry(self):
        from miniagent import changes as c
        from types import SimpleNamespace
        d.db.init_db()
        mid = d.db.add_message(d.db.create_session("记录"), "user", "测试")
        path = self.a / "文件.txt"
        args = {"path": path.name, "content": "新"}
        self.assertIn("-一", c.write_preview(str(self.a), args))
        tool = SimpleNamespace(source="builtin", name="write_file")
        with c.tracking(mid, str(self.a), self.fail):
            with patch.object(c, "LIMIT", 1), self.assertRaises(ValueError):
                with c.capture(tool, args):
                    self.fail("没有备份不应写入")
            with c.capture(tool, args):
                path.write_bytes(b"new")
        c.cleanup()
        self.assertEqual(len(c.records(mid)), 1)
        with patch.object(c.time, "time", return_value=c.time.time() + 8 * 86400):
            c.cleanup()
        self.assertFalse(c.records(mid))
        self.assertEqual(path.read_bytes(), b"new")

    def test_search_request_across_pages(self):
        app = self.make_app()
        first = d.db.create_session("资料", workspace=str(self.a))
        second = d.db.create_session("表格", workspace=str(self.b))
        d.db.add_message(first, "user", "更早汇总ABC")
        mid = d.db.add_message(first, "user", "汇总ABC")
        d.db.set_task_status(mid, "已完成")
        d.db.add_message(first, "assistant", "汇总结果")
        for i in range(d.PAGE_SIZE):
            d.db.add_message(first, "user", str(i))
        other = d.db.add_message(second, "user", "核对")
        d.db.set_task_status(other, "执行中")
        d.db.add_message(second, "assistant", "汇总ABC")
        app._refresh_sessions()
        self.assertEqual(app._session_items[second][0].time_lbl.cget("text"), "中断")
        app.session_filter.set("汇总abc")
        app._refresh_sessions()
        self.assertNotIn(second, app._session_items)
        item, select, _ = app._session_items[first]
        self.assertEqual(item.match_id, mid)
        select.invoke()
        self.assertEqual(app.current_sid, first)
        self.assertEqual(app.page_index, 1)
        self.assertIn("汇总结果", app.text.get("1.0", "end"))
        view = app._user_bubbles[-1]["view"]
        self.assertEqual(view.get(*view.tag_ranges("match")), "汇总ABC")
        d.db.delete_session(first)
        self.assertEqual([r[0] for r in d.db.list_tasks()], [other])
        d.db.delete_session(second)
        self.assertFalse(d.db.list_tasks())

    def test_bubble_height_after_hidden_layout(self):
        app = self.make_app()
        app.root.withdraw()
        app._clear_view()
        app._append_user_text("还有其他东西呢，比如skill之类的")
        item = app._user_bubbles[-1]
        app.root.update()
        line = app._bubble_font.metrics("linespace")
        self.assertLess(item["frame"].winfo_reqheight(), line * 2 + 24)
        app.root.attributes("-alpha", 0)
        app.root.geometry("1100x720")
        app.root.deiconify()
        app.root.update()
        self.assertEqual(item["frame"].winfo_height(), line + 22)
        app._append_user_text("第一行\n第二行\n第三行")
        app.root.update()
        self.assertEqual(app._user_bubbles[-1]["frame"].winfo_height(), line * 3 + 22)

    def test_send_pins_after_user_bubble(self):
        app = self.make_app()
        app.root.attributes("-alpha", 0)
        app.root.geometry("880x600")
        app.root.deiconify()
        app.root.update()
        app.page_count = 1
        app._rich_answer("旧消息\n" * 150)
        app.root.update()
        app._scroll_chat("moveto", 0)
        self.assertFalse(app.follow_output)
        with patch("desktop.threading.Thread.start"):
            app.send("新消息\n" * 8)
            app.root.update()
        self.assertTrue(app.follow_output)
        self.assertAlmostEqual(app.text.yview()[1], 1, places=3)

    def test_live_progress_and_steering(self):
        from miniagent.llm import LLMResponse, ToolCall
        app = self.make_app()
        agent = app.rt.agent
        plan = {"steps": [{"step": "读文件", "status": "in_progress"}]}
        requests = []

        def respond(messages, **kwargs):
            requests.append(list(messages))
            if len(requests) == 1:
                kwargs["on_delta"]("先读文件")
                return LLMResponse("先读文件", [ToolCall("update_plan", plan)])
            if len(requests) == 2:
                app.follow_output = False
                app.input.insert("1.0", "只看文件名")
                app._sync_send_buttons()
                app.send_button.invoke()
                self.assertTrue(app.follow_output)
                self.assertIn("待送入", app.live_label.cget("text"))
                return LLMResponse("", [ToolCall("read_file", {"path": "文件.txt"}, "old")])
            kwargs["on_delta"]("新的回答")
            return LLMResponse("新的回答")

        with patch("desktop.threading.Thread.start"), patch.object(agent.llm, "chat", respond):
            app.send("整理")
            app._chat_worker("整理")
            while not app.events.empty():
                app._handle(app.events.get_nowait())
        self.assertFalse(app.busy)
        self.assertEqual(len(requests), 3)
        skipped, note = requests[-1][-2:]
        self.assertEqual(skipped["tool_call_id"], "old")
        self.assertIn("未执行", skipped["content"])
        self.assertEqual(note, {"role": "user", "content": "只看文件名"})
        self.assertEqual(agent.build_messages("").count(note), 1)
        self.assertEqual(d.db.recent_messages(app.current_sid, 1)[0]["supplements"], ["只看文件名"])
        self.assertIn("0/1", app.progress_head.cget("text"))
        self.assertEqual(app.text.tag_cget(app.process_tag, "elide"), "1")
        self.assertEqual(app.last_reply, "新的回答")
        self.assertFalse(app.live_bar.winfo_manager())
        toggle = next(w for w in app.text.winfo_children()
                      if isinstance(w, d.ui_theme.FlatButton) and "执行过程" in w.cget("text"))
        toggle.invoke()
        self.assertFalse(app.text.tag_cget(app.process_tag, "elide"))

    def test_balance_hidden_for_non_deepseek_channel(self):
        app = self.make_app()
        app.refresh_balance()
        self.assertEqual(app.balance_label.winfo_manager(), "")
        self.assertEqual(app.balance_var.get(), "")
        app.refresh_balance(manual=True)
        self.assertNotIn("DeepSeek", app.status_var.get())

        app.rt.cfg.set("provider", "openai_compat")
        app.rt.cfg.set("api_base", "https://token-plan.cn-beijing.maas.aliyuncs.com/apps/anthropic")
        app.rt.cfg.set("api_key", "sk-test")
        app.refresh_balance()
        self.assertEqual(app.balance_label.winfo_manager(), "")

        with patch.object(d.threading.Thread, "start",
                          lambda t: t._target() if t._target else None), \
                patch.object(d.deepseek_api, "get_balance", return_value={
                    "currency": "CNY", "total": "12.34", "is_available": True}):
            app.rt.cfg.set("api_base", "https://api.deepseek.com/v1")
            app.refresh_balance()
            self.assertEqual(app.balance_label.winfo_manager(), "pack")
            app.balance_var.set("余额：¥12.34")
            # 消费后台放入队列的余额结果，确认数值正常落回标签。
            app._handle(app.events.get_nowait())
            self.assertEqual(app.balance_var.get(), "余额：¥12.34")

        app.rt.cfg.set("api_base", "https://token-plan.cn-beijing.maas.aliyuncs.com/apps/anthropic")
        app.refresh_balance()
        self.assertEqual(app.balance_label.winfo_manager(), "")

    def test_history_replay_shows_folded_process(self):
        app = self.make_app()
        sid = app.current_sid
        d.db.add_message(sid, "user", "帮我看下文件")
        protocol = [
            {"role": "assistant", "content": "先读一下文件",
             "reasoning_content": "用户要看文件，我先调用 read_file",
             "tool_calls": [{"id": "c1", "type": "function",
                             "function": {"name": "read_file",
                                          "arguments": '{"path": "文件.txt"}'}}]},
            {"role": "tool", "tool_call_id": "c1", "name": "read_file",
             "content": "文件开头\n" + "详细内容行\n" * 60},
            {"role": "assistant", "content": "最终结论：文件正常", "reasoning_content": ""},
        ]
        d.db.add_message(sid, "assistant", "最终结论：文件正常", {"protocol": protocol})
        latest = d.db.recent_messages(sid, 10)[-1]
        self.assertIn("protocol", latest)
        self.assertEqual(len(latest["protocol"]), 3)

        other = d.db.create_session("另一个会话")
        app._load_session(other)
        app._load_session(sid)
        body_tags = [tag for tag in app.text.tag_names() if tag.startswith("hp_body_")]
        self.assertEqual(len(body_tags), 1)
        body_tag = body_tags[0]
        self.assertEqual(str(app.text.tag_cget(body_tag, "elide")), "1")
        visible_dump = app.text.get("1.0", "end")
        self.assertIn("用户要看文件，我先调用 read_file", visible_dump)
        self.assertIn("先读一下文件", visible_dump)
        self.assertEqual(visible_dump.count("最终结论：文件正常"), 1)
        full_text = "文件开头\n" + "详细内容行\n" * 60
        self.assertNotIn(full_text.strip(), visible_dump)

        toggle = next(w for w in app.text.winfo_children()
                      if isinstance(w, d.ui_theme.FlatButton) and "执行过程" in w.cget("text"))
        self.assertTrue(toggle.cget("text").startswith("▸"))
        toggle.invoke()
        self.assertEqual(str(app.text.tag_cget(body_tag, "elide")), "0")
        self.assertTrue(toggle.cget("text").startswith("▾"))

        link_tags = sorted(t for t in app.text.tag_names() if t.startswith("hp_link_"))
        self.assertTrue(link_tags)
        toggle_link = app._hp_actions[link_tags[0]]
        toggle_link()
        self.assertIn(full_text.strip(), app.text.get("1.0", "end"))
        link_line = app.text.get(link_tags[0] + ".first", link_tags[0] + ".first lineend")
        self.assertIn("收起完整结果", link_line)
        toggle_link()
        self.assertIn("查看完整结果", app.text.get(link_tags[0] + ".first", link_tags[0] + ".first lineend"))
        toggle.invoke()
        self.assertEqual(str(app.text.tag_cget(body_tag, "elide")), "1")
        # 清屏后历史回放的临时 tag 不应残留累积。
        app._clear_view()
        self.assertFalse([t for t in app.text.tag_names() if t.startswith("hp_")])

    def test_resume_truncated_after_reload(self):
        from miniagent.llm import LLMResponse, ToolCall, OutputLimit
        app = self.make_app()
        agent = app.rt.agent
        call = LLMResponse("", [ToolCall("record", {"value": "ok"})])
        script = [call, OutputLimit("第一段"), OutputLimit("第二段"), OutputLimit("第三段"),
                  *[OutputLimit("第三段")] * 3, call, LLMResponse("任务完成")]
        def respond(messages, **kwargs):
            response = script.pop(0)
            if isinstance(response, OutputLimit):
                kwargs["on_delta"](response.text)
                raise response
            return response
        with patch("desktop.threading.Thread.start"), patch.object(agent.llm, "chat", respond), \
                patch.object(agent, "_run_tool", return_value="记录成功") as execute:
            app.send("整理")
            app._chat_worker("整理")
            while not app.events.empty():
                app._handle(app.events.get_nowait())
            self.assertIn("第一段第二段第三段", app.last_reply)
            app._show_page(0)
            btn = next(w for w in app.text.winfo_children()
                       if isinstance(w, d.ui_theme.FlatButton) and w.cget("text") == "继续执行")
            btn.invoke()
            from miniagent.agent import RESUME
            app._chat_worker(RESUME)
            while not app.events.empty():
                app._handle(app.events.get_nowait())
            self.assertEqual(execute.call_count, 1)
            self.assertEqual(app.last_reply, "任务完成")

    def test_late_supplement_is_restored(self):
        app = self.make_app()
        with patch("desktop.threading.Thread.start"):
            app.send("开始")
        app._render("final", "完成")
        app.input.insert("1.0", "补充")
        app.send()
        app.input.insert("1.0", "草稿")
        app._render("worker_done", None)
        self.assertEqual(app.input.get("1.0", "end-1c"), "补充\n草稿")
        self.assertFalse(app.busy)

    def test_live_wait_and_plan_validation(self):
        from miniagent.live_progress import status_text, parse_plan
        self.assertIn("已等待模型 65 秒", status_text("等待模型回复", 90, 65))
        self.assertIn("01:30", status_text("正在读取", 90, 5))
        with self.assertRaises(ValueError):
            parse_plan({"steps": [{"step": "读", "status": "in_progress"}] * 2})

    def test_task_progress(self):
        app = self.make_app()
        app.history_bar.grid()
        call = {"name": "get_time", "arguments": {}}
        app._render("tool_call", call)
        self.assertFalse(app.progress_panel.winfo_manager())
        app._render("tool_result", dict(call, output="ok"))
        app._render("tool_call", call)
        self.assertEqual(app.progress_panel.winfo_manager(), "grid")
        self.assertNotEqual(app.progress_panel.grid_info()["row"], app.history_bar.grid_info()["row"])
        self.assertIn("已完成 1 步", app.progress_head.cget("text"))
        self.assertIn("执行中", app.progress_rows.get(1))
        app.progress_head.invoke()
        self.assertFalse(app.progress_rows.winfo_manager())
        app._render("tool_result", dict(call, output="错误：读取失败"))
        app._render("tool_call", call)
        app._render("stopped", None)
        app.pending_final = ""
        app._render("worker_done", None)
        self.assertIn("已停止", app.progress_head.cget("text"))
        app.progress_head.invoke()
        self.assertIn("失败", app.progress_rows.get(1))
        self.assertIn("未完成", app.progress_rows.get(2))
        app._clear_view()
        self.assertFalse(app.progress_panel.winfo_manager())

    def test_recovered_tool_failure(self):
        import time
        from miniagent.llm import LLMResponse, MockLLM, ToolCall
        app = self.make_app()
        app.rt.agent.llm = MockLLM({}, [
            LLMResponse("", [ToolCall("read_file", {"path": "missing.txt"}, "first")]),
            LLMResponse("", [ToolCall("get_time", {}, "second")]),
            LLMResponse("已获取时间")])
        app.send("现在几点")
        end = time.monotonic() + 5
        while app.busy and time.monotonic() < end:
            app.root.update()
        self.assertFalse(app.busy)
        self.assertEqual([step["progress"] for step in app._tool_cards], ["失败", "完成"])
        self.assertEqual(d.db.list_tasks()[0][1:3], (app.current_sid, "已完成"))
        item = app._session_items[app.current_sid][0]
        item.last_status = "有失败"
        app._session_badge(item)
        self.assertNotEqual(item.time_lbl.cget("text"), "异常")

    def test_replay_after_reload_and_compression(self):
        import time
        from miniagent.llm import LLMResponse, MockLLM, ToolCall
        app = self.make_app()
        llm = app.rt.agent.llm = MockLLM({}, [
            LLMResponse("", [ToolCall("get_time", {}, "abc")], reasoning_content="one"),
            LLMResponse("完成", reasoning_content="two")])
        app.send("现在几点")
        end = time.monotonic() + 5
        while app.busy and time.monotonic() < end:
            app.root.update()
        self.assertFalse(app.busy)
        sid = app.current_sid
        self.assertEqual(d.db.list_tasks()[0][1:3], (sid, "已完成"))
        app._sync_memory(sid)
        messages = app.rt.agent.build_messages("追问")
        self.assertEqual(messages[-4]["reasoning_content"], "one")
        self.assertEqual(messages[-3]["tool_call_id"], "abc")
        self.assertEqual(messages[-2]["reasoning_content"], "two")
        self.assertFalse(Path(app.rt.memory.path).exists())
        self.assertFalse(d.db.list_trace(sid))
        rows = d.db.active_context(sid, 40)[1]
        d.db.save_summary(sid, rows[-1][0], "历史")
        app._sync_memory(sid)
        self.assertEqual(len(app.rt.agent.build_messages("追问")), 2)

    def test_delete_only_owned_uploads_and_trace(self):
        d.db.init_db()
        sid = d.db.create_session()
        d.db.add_message(sid, "user", "[[file:other|abc]]", {"uploads": ["mine"]})
        d.db.add_trace(sid, "step", "1")
        self.assertEqual(d.db.delete_session(sid), ["mine"])
        self.assertFalse(d.db.list_trace(sid))
        d.db.delete_session(sid)
        with self.assertRaises(ValueError):
            d.db.add_message(sid, "user", "failed")
        self.assertFalse(d.db.list_messages(sid))

    def test_session_usage_sidebar(self):
        app = self.make_app()
        sid = app.current_sid
        sample = dict(prompt=200, hit=120, output=30, elapsed=2, first=0.4)
        app._render("model_usage", (sid, sample))
        def labels():
            return [w.cget("text") for w in app.usage_values]
        self.assertEqual(labels(), ["30", "60.0%", "200", "15.0 tok/s"])
        self.assertIn("0.4s", app.speed_label.cget("text"))
        app._load_session(d.db.create_session())
        self.assertEqual(labels(), ["—"] * 4)
        app._render("model_usage", (sid, sample))
        self.assertEqual(labels(), ["—"] * 4)
        app._load_session(sid)
        self.assertEqual(labels(), ["60", "60.0%", "400", "15.0 tok/s"])

    def test_command_decoding(self):
        from miniagent.builtin import _decode_command
        self.assertEqual(_decode_command("中文".encode("utf8")), "中文")
        if os.name == "nt":
            with patch("ctypes.windll.kernel32.GetConsoleOutputCP", return_value=936):
                self.assertEqual(_decode_command("文件".encode("gbk")), "文件")

    def test_upgrade_existing_db(self):
        conn = sqlite3.connect(d.db.db_path())
        conn.execute("CREATE TABLE sessions (id TEXT PRIMARY KEY,title TEXT,model TEXT,created_at REAL,updated_at REAL)")
        conn.execute("INSERT INTO sessions VALUES ('old','原会话','',1,1)")
        conn.commit()
        conn.close()
        self.assertTrue(d.db.init_db())
        self.assertTrue(d.db.init_db())
        self.assertEqual(d.db.list_sessions()[0]["title"], "原会话")
        self.assertEqual(d.db.session_workspace("old"), "")

    def test_only_tray_menu_exit_closes_without_prompt(self):
        app = self.make_app()
        app.tray = tray = Mock()
        with patch.object(d.messagebox, "askokcancel") as prompt:
            app._close_window()
            self.assertTrue(app.tray_hidden)
            self.assertFalse(app.closing)
            prompt.assert_not_called()
            tray.notify.assert_not_called()

            app.busy = True
            with patch.object(app.rt, "shutdown") as shutdown,                     patch.object(app.root, "destroy") as destroy:
                app._tray_action("exit")
                self.assertTrue(app.closing)
                shutdown.assert_called_once()
                destroy.assert_called_once()
            prompt.assert_not_called()

    def test_theme_switch_from_settings_preserves_draft(self):
        import json
        app = self.make_app()
        self.assertEqual(app.theme_mode, "dark")
        sid = app.current_sid
        app.input.insert("end", "未发送草稿")
        grid = d.ttk.Treeview(app.root, style="Report.Treeview")
        grid.tag_configure("stripe", background=d.ui_theme.FIELD_BG)
        win = app.open_settings(page="appearance")
        self.assertEqual(win.active_page, "appearance")
        names = {win._theme_cards[k][1].cget("text") for k in ("dark", "light")}
        self.assertEqual(names, {"深色模式", "浅色模式"})

        win._theme_cards["light"][1].invoke()
        root_bg = app.root.cget("bg")
        self.assertEqual(app.theme_mode, "light")
        self.assertEqual(str(root_bg).upper(), d.ui_theme.PALETTES["light"]["BG"])
        saved = json.loads(Path(app.rt.config_path).read_text(encoding="utf-8"))
        self.assertEqual(saved["ui_theme_mode"], "light")

        app.set_theme_mode("dark", True)
        self.assertEqual(str(app.root.cget("bg")).upper(), d.ui_theme.PALETTES["dark"]["BG"])
        self.assertEqual(app.current_sid, sid)
        self.assertEqual(app.input.get("1.0", "end-1c"), "未发送草稿")
        win._close(checked=True)

    def test_archive_unarchive_and_manual_rename_ui(self):
        app = self.make_app()
        ws = str(self.a)
        sid = d.db.create_session("原始标题", workspace=ws)
        app._load_session(sid)
        self.assertEqual(app.current_sid, sid)

        d.db.rename_session(sid, "我的自定义标题")
        d.db.rename_session(sid, "系统想改的自动名", custom=False)
        self.assertEqual(d.db.get_session(sid)["title"], "我的自定义标题")

        app._archive_session(sid)
        self.assertTrue(d.db.get_session(sid)["archived"])
        self.assertNotEqual(app.current_sid, sid)
        self.assertNotIn(sid, app._session_items)

        app._toggle_archived_view()
        self.assertTrue(app._show_archived)
        self.assertIn(sid, app._session_items)
        item = app._session_items[sid][0]
        self.assertEqual(item.time_lbl.cget("text"), "已归档")

        app._unarchive_session(sid, open_after=True)
        self.assertFalse(app._show_archived)
        self.assertFalse(d.db.get_session(sid)["archived"])
        self.assertEqual(d.db.session_workspace(sid), ws)
        self.assertEqual(app.current_sid, sid)
        self.assertEqual(d.db.get_session(sid)["title"], "我的自定义标题")

    def test_editing_provider_keeps_custom_address(self):
        app = self.make_app()
        app.rt.cfg.set("onboarding.done", True)
        app.rt.cfg.set("api_base", "https://third.invalid")
        win = app.open_settings(page="model")
        base = "https://api.deepseek.com/v1"
        self.assertFalse(hasattr(win, "key_entry"))
        win._edit_provider_dialog({"name": "DeepSeek", "type": "openai", "api_base": base})
        def values(widget):
            for child in widget.winfo_children():
                if isinstance(child, d.tk.Entry):
                    yield child.get()
                yield from values(child)
        popup = next(w for w in win.winfo_children() if isinstance(w, d.tk.Toplevel))
        self.assertIn(base, list(values(popup)))
        self.assertNotIn("https://third.invalid", list(values(popup)))
        self.assertEqual(app.rt.cfg.get("api_base"), "https://third.invalid")
        popup.destroy()
        win._close(checked=True)

    def test_provider_management_and_model_switch_ui(self):
        app = self.make_app()
        win = app.open_settings(page="model")
        self.assertTrue(win.provider_list_frame.winfo_exists())

        r = app.rt.save_provider({"name": "Claude测试", "type": "anthropic",
                                  "api_base": "https://api.anthropic.com", "api_key": "sk-test-123"})
        self.assertTrue(r.get("ok"), r)
        pid = next(p["id"] for p in app.rt.models.providers() if p["name"] == "Claude测试")
        r2 = app.rt.save_model({"id": "claude-m1", "label": "Claude Sonnet",
                                "provider_id": pid, "model": "claude-sonnet-4-5", "enabled": True})
        self.assertTrue(r2.get("ok"), r2)

        win.refresh_provider_list()
        texts = []
        def collect(w):
            for c in w.winfo_children():
                if isinstance(c, d.tk.Label):
                    texts.append(str(c.cget("text")))
                collect(c)
        collect(win.provider_list_frame)
        self.assertIn("Claude测试", texts)

        app._switch_model("claude-m1")
        self.assertEqual(app.rt.models.active_id(), "claude-m1")
        self.assertEqual(app.rt.cfg.get("provider"), "anthropic")
        self.assertEqual(type(app.rt.llm).__name__, "AnthropicLLM")

        sw = app.open_model_switcher()
        self.assertIsNotNone(sw)
        self.assertTrue(sw.winfo_exists())
        sw.destroy()
        app._model_switch_win = None
        win._close(checked=True)

    def test_step_status_has_no_turn_limit_text(self):
        app = self.make_app()
        app._render("step", {"step": 3, "max": 24})
        self.assertEqual(app.status_var.get(), "正在处理…")
        self.assertNotIn("/ 24", app.status_var.get())

    def test_model_selector_in_input_bar_and_menu(self):
        app = self.make_app()
        mm = app.model_menu
        self.assertIsNotNone(mm)
        self.assertTrue(str(mm.wrap.winfo_manager()) == "pack")
        # 旧的右上角两个下拉不再 pack 显示，更多菜单保留
        self.assertEqual(str(app.model_picker.wrap.winfo_manager()), "")
        self.assertEqual(str(app.effort_picker.wrap.winfo_manager()), "")
        self.assertEqual(str(app.more_btn.winfo_manager()), "pack")

        pop = mm.open()
        self.assertIsNotNone(pop)
        self.assertTrue(pop.winfo_exists())
        labels = []
        def walk(w):
            for c in w.winfo_children():
                if isinstance(c, d.tk.Label):
                    labels.append(str(c.cget("text")))
                walk(c)
        walk(pop)
        self.assertIn("切换供应商", labels)
        self.assertIn("思考", labels)

        # 右侧飞出思考子菜单并切换为低
        mm._toggle_sub("effort", mm._effort_row)
        self.assertIsNotNone(mm.flyout)
        mm._pick_effort("low")
        self.assertEqual(app.rt.cfg.get("reasoning_effort"), "low")
        self.assertIsNone(mm.pop)
        self.assertIsNone(mm.flyout)

    def test_ask_user_dialog_submit_and_dismiss(self):
        import threading
        import time
        app = self.make_app()
        qs = [{
            "question": "选哪个方向？",
            "header": "方向",
            "options": [{"label": "方案甲", "description": "稳妥"}, {"label": "方案乙", "description": "激进"}],
            "multi_select": False,
        }]
        results = []
        t1 = threading.Thread(target=lambda: results.append(app._ask_user_from_worker(qs)))
        t1.start()
        deadline = time.time() + 3
        while app.question_dialog is None and time.time() < deadline:
            app.root.update()
            time.sleep(0.02)
        self.assertIsNotNone(app.question_dialog)
        dlg = app.question_dialog
        dlg._toggle(dlg._blocks[0], dlg._blocks[0]["items"][1])
        dlg._submit()
        t1.join(timeout=3)
        self.assertFalse(t1.is_alive())
        self.assertEqual(results[0]["answers"]["选哪个方向？"], "方案乙")
        self.assertIsNone(app.question_dialog)

        # 第二次模拟用户跳过/关闭
        results2 = []
        t2 = threading.Thread(target=lambda: results2.append(app._ask_user_from_worker(qs)))
        t2.start()
        deadline = time.time() + 3
        while app.question_dialog is None and time.time() < deadline:
            app.root.update()
            time.sleep(0.02)
        self.assertIsNotNone(app.question_dialog)
        app.question_dialog._dismiss()
        t2.join(timeout=3)
        self.assertEqual(results2[0]["answers"], {})
        self.assertIn("note", results2[0])
        self.assertIsNone(app.question_dialog)

    def test_plus_menu_and_plan_mode_ui(self):
        app = self.make_app()
        self.assertEqual(str(app.plus_btn.winfo_manager()), "pack")
        self.assertEqual(str(app.model_menu.wrap.winfo_manager()), "pack")
        self.assertEqual(str(app.plan_btn.winfo_manager()), "")

        pop = app._open_plus_menu(app.plus_btn)
        self.assertIsNotNone(pop)
        self.assertTrue(pop.winfo_exists())
        labels = []
        def walk(w):
            for c in w.winfo_children():
                if isinstance(c, d.tk.Label):
                    labels.append(str(c.cget("text")))
                walk(c)
        walk(pop)
        self.assertIn("文件", labels)
        self.assertIn("计划", labels)
        self.assertIn("启用计划模式", labels)
        app.plus_menu.close()

        app.plan_mode.set(True)
        app.root.update()
        self.assertEqual(str(app.plan_btn.winfo_manager()), "pack")
        self.assertIn("计划模式", app.plan_btn.cget("text"))

        app._toggle_plan_shortcut(None)
        self.assertFalse(app.plan_mode.get())
        self.assertEqual(str(app.plan_btn.winfo_manager()), "")

    def make_app(self):
        # 在主线程回收已经销毁的 Tk 窗口，避免后续网络线程触发 Tcl 析构。
        import gc
        self.addCleanup(gc.collect)
        cfg = d.Config()
        cfg.set("provider", "mock")
        cfg.set("workspace", str(self.a))
        cfg.set("plugins_dir", str(self.base / "plugins"))
        cfg.set("skills_dir", str(self.base / "skills"))
        rt = d.Runtime(cfg, home=str(self.base))
        rt.build()
        self.addCleanup(rt.shutdown)
        root = d.tk.Tk()
        root.withdraw()
        def cleanup():
            root.update_idletasks()
            for timer in root.tk.splitlist(root.tk.call("after", "info")):
                try:
                    root.tk.call("after", "cancel", timer)
                except d.tk.TclError:
                    pass
            root.destroy()
        self.addCleanup(cleanup)
        app = d.DesktopApp(root, rt, str(self.base), False)
        return app

    def test_report_plan_uses_read_results_and_real_dialogs(self):
        import json
        import time
        from miniagent.llm import LLMResponse, MockLLM
        from miniagent.office import create_office, office_lines

        app = self.make_app()
        create_office(self.a / "统计.xlsx", "地区\t金额\n杭州\t135")
        steps = [{"action": "read_file", "args": {"path": "文件.txt"}},
                 {"action": "read_file", "args": {"path": "统计.xlsx"}},
                 {"action": "create_document", "args": {"path": "汇总.docx", "content": "错误预填"}}]
        llm = MockLLM({}, [LLMResponse(json.dumps({"steps": steps})), LLMResponse("# 汇总\n杭州 135")])
        app.rt.agent.llm = llm
        app.plan_mode.set(True)
        app.send("读取两份材料生成汇总")
        prompts = []
        end = time.monotonic() + 6
        while app.busy and time.monotonic() < end:
            app.root.update()
            dialog = app.confirm_dialog
            if dialog:
                def content(widget):
                    if isinstance(widget, d.tk.Text):
                        return widget.get("1.0", "end")
                    return "".join(content(child) for child in widget.winfo_children())
                prompts.append(content(dialog))
                dialog._finish(True)
            time.sleep(0.01)
        self.assertFalse(app.busy)
        # 每次询问模式只读操作自动放行：只剩「计划确认」和「新建文档」两次弹窗
        self.assertEqual(len(prompts), 2)
        self.assertNotIn("错误预填", prompts[0])
        self.assertIn("杭州 135", prompts[-1])
        sources = json.loads(llm.seen_messages[-1]["content"])["来源"]
        self.assertEqual(sources[0]["text"], "一")
        self.assertIn("B2=135", sources[1]["text"])
        self.assertEqual(list(office_lines(str(self.a / "汇总.docx"))), ["汇总", "杭州 135"])

    def test_follow_stream_and_resume(self):
        app = self.make_app()
        app.root.attributes("-alpha", 0)
        app.root.geometry("880x600")
        app.root.deiconify()
        app.root.update()
        app._clear_view()
        app.busy = True
        app._start_live(False)
        for mode in ("light", "dark"):
            app.set_theme_mode(mode, False)
            app._render("delta", "很长的回答\n" * 120)
            app.root.update()
            self.assertGreater(app.text.yview()[1], 0.999)
            app.text.event_generate("<MouseWheel>", delta=120)
            app.root.update()
            anchor = app.text.index("@0,0")
            self.assertFalse(app.follow_output)
            self.assertTrue(app.jump_latest.winfo_ismapped())
            app._render("delta", "继续生成\n" * 20)
            app.root.update()
            self.assertEqual(anchor, app.text.index("@0,0"))
            app.jump_latest.invoke()
            app.root.update()
            self.assertTrue(app.follow_output)
            self.assertFalse(app.jump_latest.winfo_ismapped())
            self.assertGreater(app.text.yview()[1], 0.999)
            app._scroll_chat("moveto", 0.2)
            self.assertFalse(app.follow_output)
            app.root.update()
            position = app.text.index("@0,0")
            app._close_answer("".join(app.answer_buf))
            app.answer_buf = []
            app.root.update()
            self.assertEqual(position, app.text.index("@0,0"))
            app._scroll_chat("moveto", 1)
            self.assertTrue(app.follow_output)

    def test_small_window_scrolling(self):
        app = self.make_app()
        root = app.root
        root.attributes("-alpha", 0)
        root.geometry("880x600")
        app._render("model_usage", (app.current_sid, dict(
            prompt=104800000, hit=103752000, output=498700, elapsed=3865, first=2.2)))
        root.deiconify()
        root.update()
        self.assertGreaterEqual(app.send_button.winfo_width(), app.send_button.winfo_reqwidth())
        self.assertGreater(app.input.winfo_width(), 200)
        for label in app.usage_values + [app.speed_label]:
            self.assertGreaterEqual(label.winfo_width(), label.winfo_reqwidth())
        self.assertGreater(app._sess_canvas.winfo_height(), 80)
        app._clear_view()
        app._rich_answer("历史内容\n" * 120)
        root.update()
        app.text.yview_moveto(0.25)
        root.update()
        anchor = app.text.index("@0,0")
        app.answer_buf = []
        app._render("delta", "流式片段" * 200)
        app._close_answer()
        app._tool_result({"output": "示例"})
        root.update()
        self.assertEqual(anchor, app.text.index("@0,0"))
        app._latest()
        root.update()
        self.assertGreater(app.text.yview()[1], 0.98)

    def test_reply_actions_target_selected_message(self):
        app = self.make_app()
        root = app.root
        root.attributes("-alpha", 0)
        root.deiconify()
        app._clear_view()
        app._rich_answer("第一条\n第二行")
        app._rich_answer("另一条")
        root.update()
        def click(tag, index):
            pos = app.text.tag_ranges(tag)[2 * index]
            x, y, width, height = app.text.bbox(pos)
            app.text.event_generate("<Motion>", x=x+1, y=y+1)
            app.text.event_generate("<Button-1>", x=x+1, y=y+1)
            app.text.event_generate("<ButtonRelease-1>", x=x+1, y=y+1)
            root.update()
        click("quote", 0)
        self.assertIn("> 第一条\n> 第二行", app.input.get("1.0", "end"))
        with patch.object(app, "_export") as export:
            click("word", 1)
            export.assert_called_once_with(".docx", "另一条")
        app._clear_view()
        self.assertFalse(app._reply_texts)

    def test_session_rows_and_search_focus(self):
        app = self.make_app()
        first = app.current_sid
        other = d.db.create_session("另一个任务")
        app._refresh_sessions()
        original = app._session_items[first][0]
        app._load_session(other)
        self.assertIs(original, app._session_items[first][0])
        self.assertEqual(app.title_var.get(), "另一个任务")
        with patch.object(app, "_focus_input") as focus:
            event = d.tk.Event()
            event.widget = original
            app._on_map_focus(event)
            focus.assert_not_called()
        app.session_filter.set("另一个")
        app._refresh_sessions()
        self.assertNotIn(first, app._session_items)
        self.assertFalse(original.winfo_exists())
        self.assertIn(other, app._session_items)

    def test_history_pages(self):
        app = self.make_app()
        sid = app.current_sid
        conn = d.db._connect()
        conn.executemany("INSERT INTO messages(session_id, role, content, ts) VALUES(?,?,?,?)",
                         [(sid, "assistant", "msg-%03d" % i, i) for i in range(85)])
        conn.commit()
        conn.close()
        app._load_session(sid)
        context = list(app.rt.memory.history())
        self.assertEqual(len(context), app.rt.memory.max_history)
        app.input.insert("end", "未发送")
        app.session_grants.add("test")
        pages = []
        app._auto_load_older("another-session", 0)
        for page in range(3):
            self.assertTrue(app.history_bar.grid_info())
            self.assertEqual(app.page_index, page)
            pages.append([line for line in app.text.get("1.0", "end").splitlines()
                          if line.startswith("msg-")])
            app.older.invoke()
        self.assertEqual([v for block in reversed(pages) for v in block],
                         ["msg-%03d" % i for i in range(85)])
        self.assertEqual(app.rt.memory.history(), context)
        self.assertEqual(app.input.get("1.0", "end-1c"), "未发送")
        self.assertEqual(app.session_grants, {"test"})
        app._latest()
        self.assertIn("msg-084", app.text.get("1.0", "end"))
        self.assertNotIn("msg-000", app.text.get("1.0", "end"))
        app._rich_answer("|列一|列二|\n|---|---|\n|甲|乙|")
        self.assertTrue(app.text.winfo_children())
        app._turn_page(1)
        self.assertFalse(app.text.children)

    def test_projects_group_collapse_alias_and_hide_search(self):
        app = self.make_app()
        first_a = app.current_sid
        app.new_chat(workspace=str(self.b))
        sid_b = app.current_sid
        self.assertNotEqual(first_a, sid_b)
        key_a, key_b = d.db.workspace_key(str(self.a)), d.db.workspace_key(str(self.b))
        app._refresh_sessions()
        self.assertIn(key_a, app._project_items)
        self.assertIn(key_b, app._project_items)

        d.db.rename_workspace(str(self.b), "乙项目")
        app._refresh_sessions()
        self.assertEqual(app._project_items[key_b]._full_name, "乙项目")
        header_b = app._project_items[key_b]
        app.root.update_idletasks()
        self.assertNotEqual(header_b.acts.winfo_manager(), "place")
        app._set_project_hover(header_b, True)
        self.assertEqual(header_b.acts.winfo_manager(), "place")
        app._set_project_hover(header_b, False)
        self.assertNotEqual(header_b.acts.winfo_manager(), "place")
        row_item = app._session_items[first_a][0]
        slaves = row_item.pack_slaves()
        self.assertLess(slaves.index(row_item.right), slaves.index(row_item.select))
        app._set_session_hover(row_item, True)
        kids = app.root.tk.splitlist(app.root.tk.call("winfo", "children", row_item.right))
        self.assertEqual(kids[-1], str(row_item.more))

        # 超过 5 条时出现「展开更多」行，点击后全部展开并能收起
        extra_sids = [d.db.create_session("甲的更多会话%d" % i, workspace=str(self.a))
                      for i in range(7)]
        app._refresh_sessions()
        self.assertIn(key_a, app._project_items)
        visible_a = lambda: sum(1 for sid in extra_sids if sid in app._session_items)
        self.assertEqual(visible_a(), 5)
        btns = {b.cget("text"): b for r in app._extra_rows for b in r.winfo_children()
                if isinstance(b, d.tk.Button)}
        btns["展开更多"].invoke()
        self.assertEqual(visible_a(), 7)
        btns = {b.cget("text"): b for r in app._extra_rows for b in r.winfo_children()
                if isinstance(b, d.tk.Button)}
        btns["收起"].invoke()
        self.assertEqual(visible_a(), 5)

        # 折叠甲项目时当前会话在乙项目，甲的会话行收起来、再展开恢复
        newest_a = extra_sids[-1]
        app._toggle_project(key_a)
        self.assertNotIn(newest_a, app._session_items)
        self.assertIn(sid_b, app._session_items)
        self.assertIn(key_a, app._project_items)
        app._toggle_project(key_a)
        self.assertIn(newest_a, app._session_items)

        # 隐藏乙项目（切到甲后生效），乙的会话仍在数据库里，且搜索标题能找回来
        d.db.rename_session(sid_b, "蓝鲸项目会议")
        app._load_session(first_a)
        d.db.hide_workspace(str(self.b))
        app._refresh_sessions()
        self.assertNotIn(key_b, app._project_items)
        self.assertIn(sid_b, [r["id"] for r in d.db.list_sessions(limit=500)])
        app.session_filter.set("蓝鲸")
        app._refresh_sessions()
        self.assertIn(sid_b, app._session_items)

    def test_remove_project_sessions_keeps_disk_folder(self):
        from datetime import datetime
        from miniagent import schedule as s
        self.assertTrue(d.db.init_db())
        sid_a = d.db.create_session("甲目录会话", workspace=str(self.a))
        sid_b = d.db.create_session("乙目录会话", workspace=str(self.b))
        legacy = d.db.create_session("老版本空目录会话")
        for folder, kind in ((self.a, "执行"), (self.b, "执行"), (self.b, "提醒")):
            s.create(datetime.now(), s.DAILY, kind, "测试", str(folder))
        d.db.hide_workspace(str(self.b))
        self.assertEqual(len(s.sql("SELECT * FROM schedules WHERE enabled=1")), 3)
        deleted = d.db.delete_sessions_in_workspace(str(self.b), str(self.a))
        self.assertEqual([row["enabled"] for row in s.sql("SELECT enabled FROM schedules ORDER BY id")],
                         [1, 0, 1])
        self.assertEqual(deleted, [sid_b])
        remaining = {r["id"] for r in d.db.list_sessions(limit=100)}
        self.assertIn(sid_a, remaining)
        self.assertIn(legacy, remaining)
        self.assertNotIn(sid_b, remaining)
        self.assertTrue((self.b / "文件.txt").is_file())

    def test_session_title_search(self):
        self.assertTrue(d.db.init_db())
        old = d.db.create_session("采购单 ABC 10%")
        for i in range(65):
            d.db.create_session("其他记录")
        self.assertEqual([row["id"] for row in d.db.list_sessions(query="采购单 abc")], [old])
        self.assertEqual([row["id"] for row in d.db.list_sessions(query="%")], [old])

    def test_switch_and_restore(self):
        app = self.make_app()
        rt = app.rt
        cfg = rt.cfg
        first = app.current_sid
        app.input.insert("end", "草稿")
        app.session_grants.add("test")
        def read():
            return rt.registry.execute("read_file", {"path": "文件.txt"})
        self.assertEqual(read(), "一")
        with patch.object(d.filedialog, "askopenfilenames", return_value=(str(self.b / "文件.txt"),)), \
                patch.object(d.messagebox, "askyesno", return_value=True):
            app.choose_files()
        second = app.current_sid
        self.assertNotEqual(first, second)
        self.assertFalse(app.session_grants)
        self.assertEqual(read(), "二")
        self.assertIn("文件.txt", app.input.get("1.0", "end"))
        self.assertNotIn("草稿", app.input.get("1.0", "end"))
        self.assertIn(str(self.b), rt.agent.system_prompt())
        self.assertEqual(cfg.as_dict()["workspace"], str(self.a))
        app._load_session(first)
        self.assertEqual(read(), "一")
        self.assertEqual(app.input.get("1.0", "end-1c"), "草稿")
        app._load_session(second)
        self.assertEqual(read(), "二")
        self.assertIn("文件.txt", app.input.get("1.0", "end"))

    def test_effort_dropdown_persists(self):
        app = self.make_app()
        app.effort_var.set("思考·最强")
        app._on_effort_pick()
        self.assertEqual(app.rt.cfg.get("reasoning_effort"), "max")
        saved = Path(app.rt.config_path).read_text(encoding="utf8")
        self.assertIn('"reasoning_effort": "max"', saved)
        app.effort_var.set("思考·关闭")
        app._on_effort_pick()
        self.assertEqual(app.rt.cfg.get("reasoning_effort"), "none")

    def test_choose_images_and_remove(self):
        import base64
        app = self.make_app()
        img = self.base / "照片.png"
        img.write_bytes(base64.b64decode(
            "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="))
        with patch.object(d.filedialog, "askopenfilenames", return_value=(str(img),)):
            app.choose_images()
        self.assertEqual(len(app.attachments), 1)
        item = app.attachments[0]
        self.assertTrue(os.path.isfile(item["path"]))
        self.assertTrue(app.attach_bar.winfo_children())
        name = item["name"]
        app._append_user(d.attachments.add_markers("看看这张", [name]))
        self.assertEqual(app._user_bubbles[-1]["view"].get("1.0", "end-1c"), "看看这张")
        app.remove_attachment(0)
        self.assertFalse(os.path.exists(item["path"]))
        self.assertFalse(app.attachments)
