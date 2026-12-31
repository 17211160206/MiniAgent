import unittest
from types import SimpleNamespace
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

    def test_transfer_dialog(self):
        app = self.make_app()
        lib = app.rt.skills
        skill_panel.save(lib, TEXT)
        lib.toggle("daily-report")
        app.root.deiconify()
        app.root.update()
        panel = app.open_skills().skill_panel
        panel.win.deiconify()
        panel.win.geometry("940x620")
        app.root.update()
        for title in ("导入 ▾", "导出", "创建技能"):
            btn = next(w for w in widgets(panel.frame) if isinstance(w, d.ui_theme.FlatButton)
                       and w.cget("text") == title)
            self.assertGreaterEqual(btn.winfo_width(), btn.winfo_reqwidth())
        path = self.base / "backup.zip"
        def press(title):
            dialog = next(w for w in panel.win.winfo_children() if isinstance(w, d.tk.Toplevel)
                          and w.title() in ("导出技能", "导入预览"))
            dialog.after(1500, dialog.destroy)
            click(dialog, title)
        with patch("tkinter.filedialog.asksaveasfilename", return_value=str(path)), \
                patch("tkinter.messagebox.askyesno", return_value=False):
            app.root.after(100, press, "导出所选")
            panel.export_skills()
        self.assertTrue(path.exists())
        (lib.user_dir / "daily-report").rename(self.base / "saved")
        lib.toggle("daily-report")
        lib.load()
        with patch("tkinter.filedialog.askopenfilename", return_value=str(path)), \
                patch("tkinter.messagebox.showinfo"):
            app.root.after(100, press, "确认导入")
            panel.import_file(False)
        self.assertIn("daily-report", lib.disabled)
        self.assertIn("daily-report", lib._skills)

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
        click(panel.frame, "添加到下一条消息")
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

    def test_skill_directory_outside_workspace_is_read_only(self):
        app = self.make_app()
        lib = app.rt.skills
        root = lib.user_dir / "container-packing"
        root.mkdir(parents=True)
        entry = root / "SKILL.md"
        entry.write_text(TEXT.replace("daily-report", "container-packing"), encoding="utf8")
        (lib.user_dir / "single.md").write_text(TEXT.replace("daily-report", "single"), encoding="utf8")
        lib.load()
        run = app.rt.registry.execute
        self.assertIn("use_skill", run("skill_reference", dict(name="single")))
        self.assertIn("可用", run("skill_reference", dict(name="missing")))
        name = root.name
        self.assertIn("无需再列目录", lib.instructions(name))
        self.assertEqual(run("list_dir", dict(path=str(root))), "SKILL.md")
        listing = run("skill_reference", dict(name=name))
        self.assertIn(str(root), listing)
        self.assertEqual(listing.splitlines()[-1], "SKILL.md")
        folder = root / "references"
        folder.mkdir()
        ref = folder / "规则.md"
        ref.write_text("资料", encoding="utf8")
        self.assertIn("references", lib.instructions(name))
        self.assertIn("references/", run("skill_reference", dict(name=name)))
        self.assertIn("references/规则.md", run("list_dir", dict(path=str(root), recursive=True)))
        self.assertIn("资料", run("read_file", dict(path=str(ref))))
        self.assertIn("拒绝", run("write_file", dict(path=str(ref), content="覆盖")))
        self.assertIn("拒绝", run("list_dir", dict(path=str(root.parent))))
        self.assertIn("错误", run("skill_reference", dict(name=name, path="../")))
        self.assertIn("拒绝", run("list_dir", dict(path=str(self.b))))
        with patch("miniagent.skills._linked", side_effect=lambda p: p == folder):
            self.assertIn("拒绝", run("read_file", dict(path=str(ref))))
            self.assertNotIn("规则.md", run("list_dir", dict(path=str(root), recursive=True)))
        lib.toggle(name)
        self.assertIn("拒绝", run("list_dir", dict(path=str(root))))
        self.assertIn("拒绝", run("read_file", dict(path=str(ref))))

    def test_duplicate_skill_update_and_restore(self):
        app = self.make_app()
        lib = app.rt.skills
        source = self.base / "import"
        source.mkdir()
        Path(lib.directory).mkdir(exist_ok=True, parents=True)
        package = Path(lib.directory) / "daily-report"
        package.mkdir()
        (package / "SKILL.md").write_text(TEXT, encoding="utf8")
        (source / "SKILL.md").write_text(TEXT, encoding="utf8")
        lib.load()
        self.assertEqual(lib.install(source), "daily-report")
        self.assertFalse(lib.overrides)
        ref = source / "ref.txt"
        ref.write_text("v1", encoding="utf8")
        self.assertIsNone(lib.install(source, lambda name, personal: False))
        self.assertFalse(lib.overrides)
        lib.install(source, lambda name, personal: not personal)
        self.assertIn("daily-report", lib.overrides)
        self.assertFalse(lib.errors)
        self.assertEqual(lib.names().count("daily-report"), 1)
        ref.write_text("v2", encoding="utf8")
        lib.install(source, lambda name, personal: personal)
        self.assertEqual((lib.user_dir / "daily-report" / "ref.txt").read_text("utf8"), "v2")
        self.assertEqual(next((self.base / "skills-archive").rglob("ref.txt")).read_text("utf8"), "v1")
        panel = app.open_skills().skill_panel
        with patch("tkinter.messagebox.askyesno", return_value=True):
            panel.remove(lib.get("daily-report"))
        self.assertEqual(Path(lib.get("daily-report").path).parent, package)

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
        panel = win.provider_workspace
        original = app.rt.cfg.get("model")
        win.nav["general"].invoke()
        self.assertEqual(win.active_page, "general")
        self.assertIs(app.open_skills(), win)
        self.assertEqual(win.active_page, "skills")
        self.assertIs(win.provider_workspace, panel)
        self.assertEqual(len(win.pages), 3)
        self.assertNotIn("limits", win.nav)
        click(win, "  关闭设置")
        self.assertIsNone(app.wizard)
        self.assertEqual(app.rt.cfg.get("model"), original)

    def test_creator_keeps_existing_chat_on_cancel_or_failure(self):
        app = self.make_app()
        lib = app.rt.skills
        lib.directory = str(Path(d.__file__).parent / "skills")
        lib.load()
        lib.toggle("skill-creator")
        win = app.open_skills()
        old = app.current_sid
        app.input.insert("1.0", "继续写")
        with patch("tkinter.messagebox.askyesno", return_value=False):
            click(win, "创建技能")
        self.assertIsNone(lib.get("skill-creator"))
        with patch("tkinter.messagebox.askyesno", return_value=True), patch.object(app, "new_chat"):
            click(win, "创建技能")
        self.assertIs(app.wizard, win)
        self.assertEqual(app.current_sid, old)
        self.assertEqual(app.input.get("1.0", "end-1c"), "继续写")
        self.assertNotIn("skill-creator", app.rt.memory.chosen)
        win._close()

    def test_creator_ui(self):
        app = self.make_app()
        lib = app.rt.skills
        lib.directory = str(Path(d.__file__).parent / "skills")
        lib.load()
        app.rt.agent.llm = MockLLM({}, [LLMResponse(TEXT)])
        win = app.open_skills()
        old = app.current_sid
        app.input.insert("1.0", "原来的草稿")
        app.plan_mode.set(True)
        click(win, "创建技能")
        self.assertIsNone(app.wizard)
        self.assertNotEqual(old, app.current_sid)
        self.assertEqual(app.drafts[old], "原来的草稿")
        self.assertFalse(app.plan_mode.get())
        self.assertEqual(app.rt.memory.chosen, ["skill-creator"])
        self.assertEqual(d.db.session_skills(app.current_sid), ["skill-creator"])
        self.assertIn("请帮我创建", app.input.get("1.0", "end"))
        self.assertTrue(app.input.compare("insert", "==", "end-1c"))
        self.assertFalse(app.busy)
        app.input.insert("insert", "整理日报")
        app.send()
        self.assertTrue(pump_until(app, lambda: not app.busy))
        self.assertTrue(app.text.tag_ranges("save_skill"))
        self.assertIsNone(lib.get("daily-report"))
        ref = "reply_%d" % (len(app._reply_texts)-1)
        with patch.object(app.text, "tag_names", return_value=(ref, "save_skill")):
            app._reply_click(SimpleNamespace(x=0, y=0), "save_skill")
        click(app.wizard.pages["skills"], "保存并启用")
        self.assertIn("按完成", lib.get("daily-report").body)
        app.wizard._close()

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
        self.assertFalse(hasattr(win, "key_entry"))
        win.select_page("skills")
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
        generated = skill_panel.reply_draft(chr(96)*3 + "markdown\n" + TEXT + "\n" + chr(96)*3)
        self.assertEqual(generated, TEXT)
        self.assertIsNone(skill_panel.reply_draft("普通回复"))
        self.assertIsNone(skill_panel.reply_draft("---\n无效草稿"))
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
        self.assertIs(chip.master, menu.strip)
        self.assertFalse(field.window_names())
        self.assertEqual(field.get("1.0", "end-1c"), "请整理 资料")
        click(chip, "×")
        app.root.update()
        self.assertFalse(app.rt.memory.chosen)
        self.assertEqual(field.get("1.0", "end-1c"), "请整理 资料")
        menu.choose("daily-report")
        app.root.update()
        field.delete("1.0", "end")
        menu._backspace(None)
        app.root.update()
        self.assertFalse(app.rt.memory.chosen)
        self.assertFalse(menu.chips)

    def test_skill_consumed_only_on_successful_send(self):
        app = self.make_app()
        skill_panel.save(app.rt.skills, TEXT)
        app.slash_menu.choose("daily-report")
        app.root.update()
        self.assertEqual(app.slash_menu.strip.winfo_manager(), "pack")
        app.input.insert("1.0", "整理")
        with patch.object(d.db, "add_message", side_effect=OSError("disk")), patch.object(d.messagebox, "showerror"):
            app.send()
        self.assertTrue(app.slash_menu.chips)
        llm = app.rt.agent.llm = MockLLM({}, [LLMResponse("好"), LLMResponse("好的")])
        app.send()
        self.assertFalse(app.slash_menu.chips)
        self.assertTrue(pump_until(app, lambda: not app.busy))
        self.assertIn("按完成", llm.seen_messages[0]["content"])
        self.assertFalse(d.db.session_skills(app.current_sid))
        self.assertEqual(d.db.recent_messages(app.current_sid, 2)[0]["skills"], ["daily-report"])
        app._show_page(0)
        app.send("下一条")
        self.assertTrue(pump_until(app, lambda: not app.busy))
        self.assertNotIn("按完成", llm.seen_messages[0]["content"])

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

    def test_summary_overlay_markdown_and_progress(self):
        app = self.make_app()
        app.rt.memory.summary = "## 标题\n\n- **粗体** 和 " + chr(96) + "code" + chr(96)
        original = app.text.get("1.0", "end")
        top = context_panel.show_summary(app, app.root)
        self.assertIs(top.winfo_toplevel(), app.root)
        body = next(w for w in widgets(top) if isinstance(w, d.tk.Text))
        for tag in ("h2", "f_b", "f_code"):
            self.assertTrue(body.tag_ranges(tag))
        self.assertNotIn("**", body.get("1.0", "end"))
        self.assertEqual(str(body.cget("state")), "disabled")
        self.assertEqual(original, app.text.get("1.0", "end"))
        click(top, "关闭")
        context_panel._lock_busy(app, {"source": [1, 2]})
        self.assertIn("2 条", app.live_label.cget("text"))
        spinner = app._compact_spinner
        first = spinner.itemcget(1, "start")
        self.assertTrue(pump_until(app, lambda: spinner.itemcget(1, "start") != first))
        context_panel._finish_busy(app)
        self.assertFalse(spinner.winfo_exists())
        self.assertFalse(app.live_bar.winfo_manager())

    def test_compaction_snapshots_reopen_and_upgrade(self):
        app = self.make_app()
        sid = app.current_sid
        for i in range(6):
            d.db.add_message(sid, "user" if i % 2 == 0 else "assistant", "消息%d" % i)
        rows = d.db.recent_messages(sid, 6)
        first = rows[1]["id"]
        conn = d.db._connect()
        with conn:
            conn.execute("INSERT INTO summaries VALUES (?,?,?)", (sid, first, "旧版摘要"))
        conn.close()
        self.assertTrue(d.db.init_db())
        self.assertTrue(d.db.init_db())
        d.db.save_summary(sid, rows[3]["id"], "新版摘要", True, 900, expected=first)
        d.db.save_compaction_usage(sid, rows[3]["id"], 300)
        with self.assertRaises(ValueError):
            d.db.save_summary(sid, rows[4]["id"], "过期结果", expected=first)
        app._load_session(sid)
        self.assertEqual(app.rt.memory.summary, "新版摘要")
        self.assertEqual(len(app.rt.memory.history()), 2)
        self.assertEqual(len(d.db.recent_messages(sid, 10)), 6)
        self.assertEqual(list(d.db.page_compactions(sid, rows[:3])), [first])
        self.assertEqual(list(d.db.page_compactions(sid, rows[3:])), [rows[-1]["id"]])
        buttons = [w for w in widgets(app.text) if hasattr(w, "invoke") and
                   "text" in w.keys() and w.cget("text") == "查看摘要"]
        self.assertEqual(len(buttons), 2)
        for button, expected in zip(buttons, ("旧版摘要", "新版摘要")):
            button.invoke()
            top = app.root.grab_current()
            body = next(w for w in widgets(top) if isinstance(w, d.tk.Text))
            self.assertIn(expected, body.get("1.0", "end"))
            click(top, "关闭")
        d.db.delete_session(sid)
        self.assertFalse(d.db.page_compactions(sid, rows))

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
        app._load_session(sid)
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
        d.db.delete_session(sid)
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
        app.follow_output = False
        app.text.yview_moveto(0)
        app.send()
        self.assertTrue(app.follow_output)
        self.assertIn("完成后自动发送", app.live_label.cget("text"))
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
        d.db.delete_session(sid)
        self.assertEqual(d.db.active_context(sid, 40), ("", []))
