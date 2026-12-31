# -*- coding: utf-8 -*-
"""AGENTS.md 双层自定义规则、热更新与「灵枢」提示词清理测试（隔离临时目录）。"""

from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
import tkinter as tk
import unittest
from unittest.mock import patch

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import desktop as d  # noqa: E402
from miniagent import agents_md, scratch  # noqa: E402
from miniagent.agent import FALLBACK_INSTRUCTION, Agent  # noqa: E402
from miniagent.llm import LLMResponse, ToolCall  # noqa: E402
from miniagent.memory import Memory  # noqa: E402
from miniagent.tools import Registry, Tool  # noqa: E402
from miniagent.util import read_text, write_text  # noqa: E402


class FakeLLM(object):
    def __init__(self, fn):
        self.fn = fn
        self.calls = []

    def chat(self, messages, **kwargs):
        self.calls.append(messages)
        return self.fn(len(self.calls), messages, **kwargs)


class AgentsMdCoreTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="agents_md_test_")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        env = patch.dict(os.environ, {"USERPROFILE": self.tmp, "HOME": self.tmp})
        env.start()
        self.addCleanup(env.stop)
        self.home = os.path.join(self.tmp, "miniagent_home")
        self.ws = os.path.join(self.tmp, "project_a")
        self.ws2 = os.path.join(self.tmp, "project_b")
        for p in (self.home, self.ws, self.ws2):
            os.makedirs(p)

    def make_agent(self, llm):
        cfg = d.Config({"provider": "mock", "workspace": self.ws, "max_steps": 8})
        reg = Registry()
        reg.register(Tool("ping", "测试工具", {"type": "object", "properties": {}}, lambda **kw: "pong"))
        mem = Memory(self.home, session="s1")
        return Agent(cfg, reg, llm, mem)

    def test_prompt_brand_removed_and_legacy_config_cleaned(self):
        self.assertNotIn("灵枢", d.Config().get("system_prompt"))
        cfg_path = os.path.join(self.tmp, "config.json")
        write_text(cfg_path, json.dumps({
            "system_prompt": "你是 MiniAgent（灵枢），一个务实、高效的本地 AI 助手。"
        }, ensure_ascii=False))
        cfg = d.Config.load(cfg_path)
        self.assertNotIn("灵枢", cfg.get("system_prompt"))
        self.assertEqual(cfg.get("system_prompt"), "你是 MiniAgent，一个务实、高效的本地 AI 助手。")
        on_disk = json.loads(read_text(cfg_path))
        self.assertNotIn("灵枢", on_disk["system_prompt"])

    def test_layers_alias_dedup_and_workspace_switch(self):
        write_text(os.path.join(self.home, "AGENTS.md"), "全局规则：回答控制在五行内")
        write_text(os.path.join(self.ws, "AGENT.md"), "项目A规则：改动前先跑测试")
        write_text(os.path.join(self.ws2, "AGENTS.md"), "项目B规则：用简体中文")
        agent = self.make_agent(FakeLLM(None))
        prompt = agent.system_prompt()
        self.assertIn("全局规则：回答控制在五行内", prompt)
        self.assertIn("项目A规则：改动前先跑测试", prompt)
        self.assertLess(prompt.index("全局规则"), prompt.index("项目A规则"))
        self.assertIn(os.path.join(self.ws, "AGENT.md"), prompt)
        self.assertEqual(prompt.count(agents_md.RULES_BEGIN), 1)

        agent.cfg.session_workspace = self.ws2
        prompt2 = agent.system_prompt()
        self.assertIn("项目B规则：用简体中文", prompt2)
        self.assertNotIn("项目A规则", prompt2)

        # 全局目录和项目目录相同时只注入一次。
        agent.cfg.session_workspace = self.home
        prompt3 = agent.system_prompt()
        self.assertEqual(prompt3.count("全局规则：回答控制在五行内"), 1)

    def test_hot_reload_between_turns_and_mid_run(self):
        global_path = os.path.join(self.home, "AGENTS.md")
        proj_path = os.path.join(self.ws, "AGENTS.md")
        write_text(global_path, "初始全局规则 V1")
        write_text(proj_path, "初始项目规则 V1")

        def respond(step, messages, **kwargs):
            if step == 1:
                # 模拟模型思考过程中用户编辑保存了规则文件。
                write_text(proj_path, "新版项目规则 V2：立刻改用新约束执行后续步骤，长度加长一些避免覆盖缓存。")
                return LLMResponse("", [ToolCall("ping", {}, "c1")])
            return LLMResponse("完成")

        agent = self.make_agent(FakeLLM(respond))
        first_prompt = agent.system_prompt()
        self.assertIn("初始项目规则 V1", first_prompt)

        result = agent.chat("开始执行任务", stream=False)
        self.assertEqual(result, "完成")
        self.assertEqual(len(agent.llm.calls), 2)
        second_system = agent.llm.calls[1][0]["content"]
        self.assertIn("新版项目规则 V2", second_system)
        self.assertNotIn("初始项目规则 V1", second_system)
        self.assertIn("初始全局规则 V1", second_system)
        self.assertIn(scratch.RULE, second_system)
        self.assertIn(FALLBACK_INSTRUCTION, second_system)
        self.assertEqual(second_system.count(agents_md.RULES_BEGIN), 1)
        self.assertEqual(second_system.count(agents_md.RULES_END), 1)

        # 删除规则文件后，下一轮立即不再注入对应内容。
        os.remove(proj_path)
        after_remove = agent.system_prompt()
        self.assertNotIn("新版项目规则 V2", after_remove)
        self.assertIn("初始全局规则 V1", after_remove)


@unittest.skipUnless(os.name == "nt", "Windows 桌面")
class AgentsMdSettingsUITests(unittest.TestCase):
    def test_edit_agents_md_dialog_saves_and_applies(self):
        from miniagent import desktop_settings
        ws = tempfile.mkdtemp(prefix="agents_md_ui_")
        self.addCleanup(shutil.rmtree, ws, ignore_errors=True)
        env = patch.dict(os.environ, {"USERPROFILE": ws, "HOME": ws})
        env.start()
        self.addCleanup(env.stop)
        project_dir = os.path.join(ws, "proj")
        os.makedirs(project_dir)
        cfg = d.Config({"provider": "mock", "model": "演示模式", "api_base": "", "api_key": "",
                        "workspace": project_dir, "onboarding": {"done": True}},
                       path=os.path.join(ws, "config.json"))
        rt = d.Runtime(cfg, home=ws)
        rt.build()
        root = tk.Tk()
        root.withdraw()

        def cleanup():
            root.update_idletasks()
            for timer in root.tk.splitlist(root.tk.call("after", "info")):
                try:
                    root.tk.call("after", "cancel", timer)
                except tk.TclError:
                    pass
            try:
                root.destroy()
            except Exception:
                pass
            rt.shutdown()

        self.addCleanup(cleanup)
        app = d.DesktopApp(root, rt, ws, False)
        win = app.open_settings(page="general")
        self.assertIn("AGENTS.md", win.agents_rules_info.cget("text"))
        self.assertIn("未创建", win.agents_rules_info.cget("text"))

        dlg = win._edit_agents_md("project")
        editor = next(c for w in dlg.winfo_children()
                      if isinstance(w, tk.Frame) for c in w.winfo_children() if isinstance(c, tk.Text))
        editor.insert("1.0", "# 项目约定\n所有文件改动前先说明计划。")
        with patch.object(desktop_settings.messagebox, "showinfo"):
            self.assertTrue(dlg._save_for_test())
        dlg.destroy()

        saved = read_text(os.path.join(project_dir, "AGENTS.md"))
        self.assertIn("所有文件改动前先说明计划。", saved)
        self.assertIn("所有文件改动前先说明计划。", app.rt.agent.system_prompt())
        self.assertIn("已配置", win.agents_rules_info.cget("text"))

        # 兼容已有 AGENT.md：按钮直接打开旧文件而不是另建一份。
        legacy_path = os.path.join(ws, "AGENT.md")
        write_text(legacy_path, "旧单数文件名规则")
        dlg2 = win._edit_agents_md("global")
        self.assertIn(legacy_path, [str(c.cget("text")) for c in dlg2.winfo_children()[0].winfo_children()
                                    if isinstance(c, tk.Label)])
        dlg2.destroy()


if __name__ == "__main__":
    unittest.main()
