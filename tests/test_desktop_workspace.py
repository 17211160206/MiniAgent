"""桌面工作区回归，数据库和模型全部隔离。"""
import os
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import desktop as d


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

    def test_clear_only_owned_uploads_and_trace(self):
        d.db.init_db()
        sid = d.db.create_session()
        d.db.add_message(sid, "user", "[[file:other|abc]]", {"uploads": ["mine"]})
        d.db.add_trace(sid, "step", "1")
        self.assertEqual(d.db.clear_messages(sid), ["mine"])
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
        app.clear_chat()
        self.assertEqual(labels(), ["—"] * 4)
        self.assertFalse(d.db.session_usage(sid))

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
            for timer in root.tk.call("after", "info"):
                root.after_cancel(timer)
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
        for page in range(3):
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
        self.assertTrue(d.db.init_db())
        sid_a = d.db.create_session("甲目录会话", workspace=str(self.a))
        sid_b = d.db.create_session("乙目录会话", workspace=str(self.b))
        legacy = d.db.create_session("老版本空目录会话")
        deleted = d.db.delete_sessions_in_workspace(str(self.b), str(self.a))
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
