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
        entry = next(w for w in widgets(win) if isinstance(w, d.ttk.Entry))
        entry.insert(0, "daily-report")
        click(win, "本会话使用")
        self.assertIn("daily-report", app.rt.memory.chosen)
        app.rt.agent.llm = MockLLM({}, [LLMResponse("收到")])
        app.rt.agent.chat("整理")
        self.assertIn("按完成", app.rt.agent.llm.seen_messages[0]["content"])
        self.assertEqual(app.rt.registry.execute("skill_reference",
                         dict(name="daily-report", path="references/a.md")), "周一")
        click(win, "禁用")
        lib.load()
        self.assertNotIn("daily-report", lib.catalog())
        self.assertNotIn("按完成", app.rt.agent.extra_context())
        click(win, "启用")
        with patch("tkinter.messagebox.askyesno", return_value=True):
            click(win, "移除")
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
        click(win.pages["skills"], "完成")
        self.assertIsNone(app.wizard)
        self.assertNotEqual(app.rt.cfg.get("model"), "unsaved-model")

    def test_creator_ui(self):
        app = self.make_app()
        lib = app.rt.skills
        lib.directory = str(Path(d.__file__).parent / "skills")
        lib.load()
        app.rt.agent.llm = MockLLM({}, [LLMResponse(TEXT)])
        win = app.open_skills()
        click(win, "创建技能")
        editor = next(w for w in widgets(win) if isinstance(w, d.tk.Toplevel))
        request, body = [w for w in widgets(editor) if isinstance(w, d.tk.Text)]
        request.insert("1.0", "按两类生成日报")
        with patch("tkinter.messagebox.askyesno", return_value=True):
            click(editor, "用 AI 生成草稿")
            end = time.monotonic() + 3
            while "daily-report" not in body.get("1.0", "end") and time.monotonic() < end:
                app.root.update()
                time.sleep(.01)
        self.assertIn("daily-report", body.get("1.0", "end"))
        self.assertIsNone(lib.get("daily-report"))
        click(editor, "确认保存")
        self.assertIn("按完成", lib.get("daily-report").body)
        win.destroy()

    def test_request_breakdown(self):
        app = self.make_app()
        values = context.breakdown(app.rt.agent, [
            {"role": "tool", "name": "use_skill", "content": "规则"},
            {"role": "tool", "name": "read_file", "content": "结果"}], [])
        self.assertEqual(values[6], 2)
        self.assertGreaterEqual(values[7], 2)
        llm = MockLLM({}, [LLMResponse("总结")])
        self.assertEqual(context_panel.summarize(llm, "前文", [(1, "user", "新问题")]), "总结")
        self.assertIn("前文", llm.seen_messages[1]["content"])
        self.assertIn("新问题", llm.seen_messages[1]["content"])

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

    def test_preview_compact_restore(self):
        app = self.make_app()
        sid = app.current_sid
        for i in range(5):
            d.db.add_message(sid, "user", "任务%d" % i + "甲" * 300)
            d.db.add_message(sid, "assistant", "乙" * 400)
        app._sync_memory(sid)
        before = sum(app.context_values)
        self.assertGreater(app.context_values[1], 0)
        self.assertGreater(app.context_values[2], 0)
        self.assertGreater(app.context_values[5], 0)
        win = app.open_context()
        click(win, "压缩上下文")
        click(win, "确认压缩")
        app._sync_memory(sid)
        self.assertLess(sum(app.context_values), before)
        self.assertGreater(app.context_values[3], 0)
        self.assertIn("历史摘要", app.rt.agent.build_messages("")[0]["content"])
        self.assertEqual(len(d.db.list_messages(sid)), 10)
        app._sync_memory(d.db.create_session())
        self.assertFalse(app.rt.memory.summary)
        app._sync_memory(sid)
        win = app.open_context()
        click(win, "查看摘要与恢复")
        click(win, "恢复原上下文")
        self.assertFalse(app.rt.memory.summary)
        self.assertEqual(len(app.rt.memory.history()), 10)
        app.rt.cfg.set("context_window", 1000)
        context_panel.auto_compact(app)
        self.assertTrue(app.rt.memory.summary)
        d.db.clear_messages(sid)
        self.assertEqual(d.db.active_context(sid, 40), ("", []))
