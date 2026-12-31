"""验证桌面导出和工具审批，无需安装 Office。"""
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import desktop as d
from miniagent.builtin import register_builtins
from miniagent.office import create_office, office_lines
from miniagent.tools import Registry, ToolError


class OfficeTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        self.ctx = SimpleNamespace(cfg={"workspace": tmp.name}, memory=None)
        self.registry = Registry()
        register_builtins(self.registry, self.ctx)

    def test_create_guard(self):
        self.assertTrue(self.registry.get("create_document").risky)
        args = {"path": "../wrong.docx", "content": "正文"}
        self.assertIn("拒绝访问", self.registry.execute("create_document", args))
        args["path"] = "报告.docx"
        self.assertIn("已新建", self.registry.execute("create_document", args))
        args["content"] = "修改"
        self.assertIn("已存在", self.registry.execute("create_document", args))
        self.assertEqual(list(office_lines(str(self.folder / "报告.docx"))), ["正文"])

    def test_plan_write_boundaries(self):
        import json
        from unittest.mock import Mock
        from miniagent.agent import Agent
        from miniagent.llm import LLMResponse, MockLLM, ToolCall

        source = self.folder / "材料.txt"
        output = self.folder / "统计.xlsx"
        steps = [{"action": "read_file", "args": {"path": source.name}},
                 {"action": "create_document", "args": {"path": output.name}}]
        for mode in ("deny_read", "deny_write", "cancel", "incomplete", "tool", "ok"):
            with self.subTest(mode=mode):
                source.write_text("内容" * (25000 if mode == "incomplete" else 5000), encoding="utf8")
                draft = LLMResponse("产品\t金额\n甲\t42", [ToolCall("run_command", {})] if mode == "tool" else [])
                llm = MockLLM({}, [LLMResponse(json.dumps({"steps": steps})), draft])
                agent = Agent(self.ctx.cfg, self.registry, llm, Mock())
                agent.permission_check = lambda *args: True
                agent.confirm = Mock(side_effect=[mode != "deny_read", mode != "deny_write"])
                agent.run_reviewed_plan("生成表格", lambda text: True, lambda: mode == "cancel" and not llm.script)
                if mode in ("deny_read", "incomplete"):
                    self.assertEqual(len(llm.script), 1)
                if mode == "ok":
                    self.assertIn("A2=甲  |  B2=42", list(office_lines(str(output))))
                else:
                    self.assertFalse(output.exists())

    def test_local_report_plan(self):
        from unittest.mock import Mock
        from miniagent.agent import Agent
        from miniagent.llm import MockLLM, LLMResponse
        from miniagent.planner import REPORT_PROMPT
        (self.folder / "甲.txt").write_text("甲组 12 件", encoding="utf8")
        (self.folder / "乙.txt").write_text("乙组 23 件", encoding="utf8")
        llm = MockLLM({}, [LLMResponse("合计 35 件")])
        agent = Agent(self.ctx.cfg, self.registry, llm, Mock())
        agent.permission_check = lambda *args: True
        agent.confirm = Mock(return_value=True)
        approve = Mock(return_value=True)
        agent.run_reviewed_plan('引用文件：["甲.txt","乙.txt"]\n' + REPORT_PROMPT, approve, lambda: False)
        self.assertIn("依据：甲.txt、乙.txt", approve.call_args[0][0])
        self.assertEqual(agent.confirm.call_count, 3)
        self.assertIn("甲组 12 件", llm.seen_messages[-1]["content"])
        self.assertIn("乙组 23 件", llm.seen_messages[-1]["content"])
        self.assertEqual(list(office_lines(str(self.folder / "汇总报告.docx"))), ["合计 35 件"])

    def test_invalid_cell(self):
        path = self.folder / "过长.xlsx"
        with self.assertRaises(ToolError):
            create_office(path, "x" * 32768)
        self.assertFalse(path.exists())

    def test_native_actions(self):
        root = d.tk.Tk()
        self.addCleanup(root.destroy)
        self.addCleanup(root.update_idletasks)
        root.withdraw()
        app = d.DesktopApp.__new__(d.DesktopApp)
        app.root, app.rt, app.busy = root, self.ctx, False
        app.text = d.tk.Text(root)
        app._bubble_font = d.tkfont.Font(root=root, font=("Microsoft YaHei UI", 11))
        app.last_reply = "# 周报\n**进度** & 预算"
        app._rich_answer("|编号|金额|\n|---|---|\n|001|15.2|")
        word, sheet = self.folder / "报告.docx", self.folder / "报价.xlsx"
        def controls(widget):
            for child in widget.winfo_children():
                yield child
                yield from controls(child)
        export = next(c for c in controls(app.text)
                      if isinstance(c, d.tk.Button) and c["text"] == "导出 Excel")
        with patch.object(d.filedialog, "asksaveasfilename", side_effect=[str(word), str(sheet)]), \
                patch.object(d.messagebox, "showinfo"), patch.object(d.messagebox, "showerror") as errors:
            app.export_reply()
            export.invoke()
            errors.assert_not_called()
        self.assertEqual(list(office_lines(str(word))), ["周报", "进度 & 预算"])
        self.assertIn("A2=001  |  B2=15.2", list(office_lines(str(sheet))))
