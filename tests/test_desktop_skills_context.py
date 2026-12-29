import unittest
import time
import zipfile
from pathlib import Path
from unittest.mock import patch

import desktop as d
import test_desktop_workspace as workspace
from miniagent import context, context_panel, skill_panel
from miniagent.llm import LLMResponse, MockLLM

TEXT = "---\nname: daily-report\ndescription: >\n  生成日报\n---\n按完成和待办两类列出。"


def widgets(root):
    for w in root.winfo_children():
        yield w
        yield from widgets(w)


def click(root, label):
    next(w for w in widgets(root) if hasattr(w, "invoke") and
         "text" in w.keys() and w.cget("text") == label).invoke()


def pump_until(app, predicate, timeout=4.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        app.root.update()
        if predicate():
            return True
        time.sleep(.01)
    return bool(predicate())


class FeatureTests(unittest.TestCase):
    setUp = workspace.WorkspaceTests.setUp
    make_app = workspace.WorkspaceTests.make_app

    def test_zip_selection_and_reload(self):
        app = self.make_app()
        lib = app.rt.skills
        path = self.base / "test.zip"
        with zipfile.ZipFile(str(path), "w") as z:
            z.writestr("daily-report/SKILL.md", TEXT)
            z.writestr("daily-report/references/a.md", "周一")
        lib.install(path)
        self.assertEqual(lib.get("daily-report").description.strip(), "生成日报")
        win = app.open_skills()
        panel = win.skill_panel
        entry = next(w for w in widgets(panel.frame) if isinstance(w, d.tk.Entry))
        entry.insert(0, "daily-report")
        app.root.update()
        title = next(w for w in widgets(panel.rows) if isinstance(w, d.tk.Label) and w["text"] == "daily-report")
        title.event_generate("<Button-1>")
        click(panel.frame, "在当前会话使用")
        self.assertIn("daily-report", app.rt.memory.chosen)
        app.rt.agent.llm = MockLLM({}, [LLMResponse("收到")])
        app.rt.agent.chat("整理")
        self.assertIn("按完成", app.rt.agent.llm.seen_messages[0]["content"])
        self.assertEqual(app.rt.registry.execute("skill_reference",
                         dict(name="daily-report", path="references/a.md")), "周一")
        click(panel.frame, "已启用")
        lib.load()
        self.assertNotIn("daily-report", lib.catalog())
        self.assertNotIn("按完成", app.rt.agent.extra_context())
        click(panel.frame, "已停用")
        click(panel.frame, "← 返回")
        self.assertEqual(panel.query.get(), "daily-report")
        with patch("tkinter.messagebox.askyesno", return_value=True):
            panel.remove(lib.get("daily-report"))
        self.assertIsNone(lib.get("daily-report"))
        win.destroy()
        with zipfile.ZipFile(str(path), "w") as z:
            z.writestr("../bad.md", "bad")
        with self.assertRaises(ValueError):
            lib.install(path)

    def test_settings_navigation(self):
        app = self.make_app()
        app.input.insert("1.0", "/skills")
        app.root.update()
        app.send()
        win = app.wizard
        self.assertEqual(win.active_page, "skills")
        self.assertIs(win.pages["skills"].winfo_toplevel(), win)
        self.assertFalse(app.busy)
        win.nav["model"].invoke()
        win.model_var.set("unsaved-model")
        win.nav["general"].invoke()
        self.assertEqual(win.active_page, "general")
        self.assertIs(app.open_skills(), win)
        self.assertEqual(win.active_page, "skills")
        self.assertEqual(win.model_var.get(), "unsaved-model")
        self.assertEqual(len(win.pages), 3)
        click(win, "  关闭设置")
        self.assertIsNone(app.wizard)
        self.assertNotEqual(app.rt.cfg.get("model"), "unsaved-model")

    def test_creator_ui(self):
        app = self.make_app()
        lib = app.rt.skills
        lib.directory = str(Path(d.__file__).parent / "skills")
        lib.load()
        app.rt.agent.llm = MockLLM({}, [LLMResponse(TEXT)])
        win = app.open_skills()
        click(win, "AI 创建")
        editor = win.pages["skills"]
        request, body = [w for w in widgets(editor) if isinstance(w, d.tk.Text)]
        click(editor, "整理周报")
        self.assertIn("本周进展", request.get("1.0", "end"))
        request.insert("end", "按两类生成日报")
        with patch("tkinter.messagebox.askyesno", return_value=True):
            click(editor, "生成草稿")
            end = time.monotonic() + 3
            while "daily-report" not in body.get("1.0", "end") and time.monotonic() < end:
                app.root.update()
                time.sleep(.01)
        self.assertIn("daily-report", body.get("1.0", "end"))
        self.assertIsNone(lib.get("daily-report"))
        click(editor, "保存并启用")
        self.assertIn("按完成", lib.get("daily-report").body)
        win.destroy()

    def test_skill_filters_detail_and_draft(self):
        app = self.make_app()
        skill_panel.save(app.rt.skills, TEXT + "\n\n# 步骤\n\n- **整理**\n- 检查")
        win = app.open_skills()
        panel = win.skill_panel
        page = panel.frame
        click(page, "已启用")
        click(page, "已停用 1")
        click(page, "已停用")
        self.assertTrue(any(isinstance(w, d.tk.Label) and w["text"] == "没有匹配的技能"
                            for w in widgets(page)))
        panel.detail(app.rt.skills.get("daily-report"))
        view = next(w for w in widgets(page) if isinstance(w, d.tk.Text))
        click(page, "说明")
        self.assertIn("• 整理", view.get("1.0", "end"))
        click(page, "展开原始指令")
        self.assertIn("**整理**", view.get("1.0", "end"))
        self.assertEqual(str(view["state"]), "disabled")
        click(page, "编辑技能")
        body = [w for w in widgets(page) if isinstance(w, d.tk.Text)][-1]
        body.insert("end", "新要求")
        win.select_page("model")
        click(win.pages["model"], "显示")
        self.assertFalse(win.key_entry.cget("show"))
        win.select_page("skills")
        self.assertEqual(win.key_entry.cget("show"), "*")
        with patch("tkinter.messagebox.askyesno", return_value=False):
            win._close()
            click(page, "← 返回")
        self.assertIn("新要求", body.get("1.0", "end"))
        click(page, "保存修改")
        self.assertIn("新要求", app.rt.skills.get("daily-report").body)
        win._close()

    def test_request_breakdown(self):
        app = self.make_app()
        values = context.breakdown(app.rt.agent, [
            {"role": "tool", "name": "use_skill", "content": "规则"},
            {"role": "tool", "name": "read_file", "content": "结果"}], [])
        self.assertEqual(values[6], 2)
        self.assertGreaterEqual(values[7], 2)
        llm = MockLLM({}, [LLMResponse("<summary>总结</summary>")])
        self.assertEqual(context_panel.summarize(llm, "前文", [(1, "user", "新问题")]), "总结")
        self.assertIn("前文", llm.seen_messages[1]["content"])
        self.assertIn("新问题", llm.seen_messages[1]["content"])
        llm2 = MockLLM({}, [LLMResponse("要点")])
        self.assertEqual(context_panel.summarize(llm2, "", [(1, "user", "数字42")], "保留数字"), "要点")
        self.assertIn("保留数字", llm2.seen_messages[0]["content"])

    def test_create_edit(self):
        app = self.make_app()
        lib = app.rt.skills
        lib.directory = str(Path(d.__file__).parent / "skills")
        lib.load()
        llm = MockLLM({}, [LLMResponse(TEXT)])
        generated = skill_panel.draft(llm, lib.get("skill-creator"), "日报")
        self.assertIn("SKILL.md", llm.seen_messages[0]["content"])
        self.assertFalse(lib.get("daily-report"))
        skill_panel.save(lib, generated)
        skill_panel.save(lib, TEXT + "每项附日期", lib.get("daily-report"))
        self.assertIn("附日期", lib.instructions("daily-report"))
        with self.assertRaises(ValueError):
            skill_panel.save(lib, TEXT)
        with self.assertRaises(ValueError):
            skill_panel.validate("不完整")
        legacy = self.a / "old.md"
        legacy.write_text("旧技能", "utf8")
        self.assertEqual(lib.install(legacy), "old")
        folder = self.a / "sample"
        folder.mkdir()
        (folder / "SKILL.md").write_text(TEXT.replace("daily-report", "sample"), "utf8")
        self.assertEqual(lib.install(folder), "sample")

    def test_slash_skills_and_commands(self):
        app = self.make_app()
        lib = app.rt.skills
        skill_panel.save(lib, TEXT)
        menu = app.slash_menu
        def enter(text):
            app.input.delete("1.0", "end")
            app.input.insert("end", text)
            app.root.update()
        enter("/")
        self.assertIn("skill:daily-report", [row[1] for row in menu.items])
        self.assertEqual(menu.move(1), "break")
        self.assertEqual(menu.box.curselection(), (1,))
        enter("/日报")
        self.assertEqual(len(menu.items), 1)
        app.send()
        self.assertEqual(app.rt.memory.chosen, ["daily-report"])
        self.assertFalse(app.busy)
        self.assertEqual(app.input.get("1.0", "end-1c"), "")
        self.assertIn("daily-report", menu.chips)
        app.input.insert("insert", "/skill:daily-report")
        app.root.update()
        menu.accept()
        self.assertFalse(app.rt.memory.chosen)
        self.assertEqual(menu.inline("/daily-report 整理今日工作"), "整理今日工作")
        self.assertIn("daily-report", app.rt.memory.chosen)
        lib.toggle("daily-report")
        enter("/日报")
        self.assertFalse(menu.items)
        enter("/plan")
        menu.accept()
        self.assertTrue(app.plan_mode.get())
        for plain in ("说明/plan", "https://example.org", "/tmp/files", "/unknown"):
            enter(plain)
            self.assertFalse(menu.items)
            self.assertEqual(menu.inline(plain), plain)

    def test_inline_skill_preserves_draft(self):
        app = self.make_app()
        skill_panel.save(app.rt.skills, TEXT)
        field = app.input
        menu = app.slash_menu
        field.insert("1.0", "请整理 资料")
        field.mark_set("insert", "1.4")
        field.insert("insert", "/日报")
        app.root.update()
        self.assertEqual(len(menu.items), 1)
        menu.accept()
        app.root.update()
        chip = menu.chips["daily-report"]
        self.assertEqual(field.index(chip), "1.4")
        self.assertEqual(field.get("1.0", "end-1c"), "请整理 资料")
        click(chip, "×")
        app.root.update()
        self.assertFalse(app.rt.memory.chosen)
        self.assertEqual(field.get("1.0", "end-1c"), "请整理 资料")
        menu.choose("daily-report")
        app.root.update()
        field.delete(field.index(menu.chips["daily-report"]))
        app.root.update()
        self.assertFalse(app.rt.memory.chosen)
        self.assertFalse(menu.chips)

    def test_selection_survives_clear_and_reload(self):
        app = self.make_app()
        skill_panel.save(app.rt.skills, TEXT)
        app.input.insert("end", "/skill:daily-report")
        app.root.update()
        app.slash_menu.accept()
        self.assertEqual(d.db.session_skills(app.current_sid), ["daily-report"])
        app.skill_choices.clear()
        app.clear_chat()
        app.root.update()
        self.assertEqual(app.rt.memory.chosen, ["daily-report"])

    def test_inline_context(self):
        app = self.make_app()
        popup = app.open_context()
        self.assertIs(popup.winfo_toplevel(), app.root)
        self.assertEqual(popup.winfo_manager(), "place")
        self.assertIsNone(app.root.grab_current())
        app.context_button.invoke()
        self.assertFalse(popup.winfo_exists())
        app.last_usage = list(app.context_values)
        popup = app.open_context()
        click(popup, "查看最近请求")
        self.assertFalse(popup.winfo_exists())
        click(app.context_popup, "返回当前会话")
        app.refresh_context()
        self.assertIsNone(app.context_popup)

    def test_menu_close_preserves_root_click_handlers(self):
        app = self.make_app()
        seq = "<ButtonPress-1>"
        before = app.root.bind(seq)
        self.assertTrue(before)
        app.perm_picker.open()
        self.assertIsNotNone(app.perm_picker.pop)
        app.perm_picker.close()
        bound = app.root.bind(seq)
        self.assertIn(before, bound)
        for _ in range(2):
            menu = d.ui_theme.ActionMenu(app.input, [("file", "查看", "", lambda: None)])
            menu.open(0, 0)
            menu.close()
            self.assertEqual(app.root.bind(seq), bound)

    def test_retry_preserves_entire_summary_source(self):
        app = self.make_app()
        rows = [(i, "user", str(i)) for i in range(6)]
        plan = {"source": rows, "old_summary": "约束"}
        with patch.object(context_panel, "summarize", side_effect=[TimeoutError(), "成功"]) as summarize:
            result = context_panel._summarize_with_retry(app, app.current_sid, plan, "")
        self.assertEqual(result, "成功")
        self.assertEqual([call[0][2] for call in summarize.call_args_list], [rows, rows])

    def test_large_tool_protocol_compacts_short_visible_messages(self):
        app = self.make_app()
        sid = app.current_sid
        for i in range(4):
            d.db.add_message(sid, "user", "查")
            protocol = [{"role": "assistant", "content": "", "reasoning_content": "隐藏思考"},
                        {"role": "tool", "name": "read_file", "content": "工具结果" * 2000},
                        {"role": "assistant", "content": "好"}]
            d.db.add_message(sid, "assistant", "好", {"protocol": protocol})
        app.rt.cfg.set("context_window", 16000)
        app._sync_memory(sid)
        app.refresh_context()
        self.assertTrue(context_panel.should_auto_compact(app))
        plan = context_panel.proposal(app, auto=True)
        self.assertGreater(plan["before"], 7000)
        self.assertIn("工具结果", str(plan["source"]))
        self.assertNotIn("隐藏思考", str(plan["source"]))

    def test_compact_now_and_restore(self):
        app = self.make_app()
        sid = app.current_sid
        for i in range(5):
            d.db.add_message(sid, "user", "任务%d" % i + "甲" * 300)
            d.db.add_message(sid, "assistant", "乙" * 400)
        app._sync_memory(sid)
        before = sum(app.context_values)
        app.rt.agent.llm = MockLLM({}, [LLMResponse("<summary>早期任务已完成，约束已记录</summary>"),
                                       LLMResponse("<summary>第二轮摘要</summary>")])
        win = app.open_context()
        click(win, "压缩上下文")
        self.assertIsNone(app.context_popup)
        self.assertTrue(pump_until(app, lambda: not app.busy and bool(app.rt.memory.summary)))
        self.assertIn("早期任务已完成", app.rt.memory.summary)
        self.assertLess(sum(app.context_values), before)
        self.assertGreater(app.context_values[3], 0)
        self.assertIn("历史摘要", app.rt.agent.build_messages("")[0]["content"])
        self.assertEqual(len(d.db.list_messages(sid)), 10)
        # 一键完成，不再弹预览或确认框；卡片和浮层只提供只读摘要查看
        click(app.text, "查看摘要")
        top = app.root.grab_current()
        self.assertIsNone(next((w for w in widgets(top) if hasattr(w, "invoke") and
                               "text" in w.keys() and w.cget("text") == "恢复原上下文"), None))
        click(top, "关闭")
        app.open_context()
        click(app.context_popup, "查看摘要")
        app.root.grab_current().destroy()
        # 只剩最近两条原文，没有足够旧内容可压时安全跳过
        self.assertFalse(context_panel.compact_now(app))
        self.assertTrue(app.rt.memory.summary)
        self.assertEqual(len(app.rt.memory.history()), 2)
        d.db.clear_messages(sid)
        self.assertEqual(d.db.active_context(sid, 40), ("", []))

    def test_proposal_covers_all_uncompacted_rows(self):
        app = self.make_app()
        sid = app.current_sid
        for i in range(30):
            d.db.add_message(sid, "user", "第%d问" % i + "甲" * 200)
            d.db.add_message(sid, "assistant", "答%d" % i + "乙" * 200)
        conn = d.db._connect()
        try:
            first_id = int(conn.execute(
                "SELECT MIN(id) FROM messages WHERE session_id=?", (sid,)).fetchone()[0])
        finally:
            conn.close()
        plan = context_panel.proposal(app)
        self.assertIsNotNone(plan)
        self.assertEqual(plan["source"][0][0], first_id)
        rows = d.db.active_context(sid, 0)[1]
        self.assertEqual(plan["source"][-1][0], plan["boundary"])
        self.assertLess(plan["boundary"], rows[-1][0])

    def test_auto_compact_then_send_and_fallback(self):
        app = self.make_app()
        sid = app.current_sid
        for i in range(5):
            d.db.add_message(sid, "user", "任务%d" % i + "甲" * 300)
            d.db.add_message(sid, "assistant", "乙" * 400)
        app._sync_memory(sid)
        app._show_page(0)
        app.rt.cfg.set("context_window", 1200)
        app.refresh_context()
        self.assertTrue(context_panel.should_auto_compact(app))
        app.rt.agent.llm = MockLLM({}, [LLMResponse("<summary>自动交接摘要</summary>"),
                                       LLMResponse("正常回复")])
        app.input.insert("1.0", "请继续刚才的事")
        app.send()
        self.assertEqual(app.input.get("1.0", "end-1c"), "")
        self.assertTrue(pump_until(app, lambda: not app.busy and
                                  any(m["content"] == "正常回复" for m in d.db.list_messages(sid))))
        self.assertEqual(app.rt.memory.summary, "自动交接摘要")
        roles = [(m["role"], m["content"]) for m in d.db.list_messages(sid)]
        self.assertIn(("user", "请继续刚才的事"), roles)
        # 自动压缩失败时保留原上下文并照常把消息发出去
        app.rt.cfg.set("context_window", 1)
        called = []
        with patch("miniagent.context_panel.summarize", side_effect=RuntimeError("network down")):
            context_panel.start_auto_compact(app, lambda: called.append(1))
            self.assertTrue(pump_until(app, lambda: bool(called) and not app.busy))
        app.rt.cfg.set("context_window", 0)
        d.db.clear_messages(sid)
        self.assertEqual(d.db.active_context(sid, 40), ("", []))
