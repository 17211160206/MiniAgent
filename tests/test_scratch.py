# -*- coding: utf-8 -*-
"""本轮临时目录与 delete_temp_files 的边界、审批和重建测试。"""
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import desktop as d
from miniagent import changes, scratch, task_limits
from miniagent.agent import Agent
from miniagent.builtin import register_builtins
from miniagent.llm import ToolCall
from miniagent.tools import Registry


class ScratchTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.ws = tmp.name
        self.registry = Registry()
        ctx = SimpleNamespace(cfg={"workspace": self.ws}, memory=Mock(),
                              agent=SimpleNamespace(skills=None, memory=Mock()))
        register_builtins(self.registry, ctx)
        fake_app = SimpleNamespace(
            permission_mode="ask", scheduler=None, session_grants=set(),
            _sensitive_arguments=d.DesktopApp._sensitive_arguments,
            _dangerous_command=d.DesktopApp._dangerous_command,
            _grant_key=lambda tool, args: "",
        )
        self.agent = Agent({"workspace": self.ws}, self.registry, None,
                           SimpleNamespace(history=lambda: [], add=lambda *a, **k: None))
        self.agent.permission_check = lambda t, a, r: d.DesktopApp._needs_approval(fake_app, t, a, r)
        self.agent.confirm = Mock(return_value=False)

    def run_in_turn(self, fn):
        @scratch.scoped
        def wrapped(agent):
            return fn(scratch.current())
        return wrapped(self.agent)

    def test_temp_search_paths(self):
        def body(cur):
            Path(cur.directory(), "taste.py").write_text("TASTE", encoding="utf-8")
            run = self.agent._run_tool
            self.assertIn("TASTE", run(ToolCall("grep_text", {
                "path": "%MINIAGENT_TMP%/taste.py", "pattern": "TASTE"})))
            self.assertIn("taste.py", run(ToolCall("search_files", {
                "root": "%MINIAGENT_TMP%", "pattern": "*.py"})))
            for name, key in (("grep_text", "path"), ("search_files", "root"), ("run_command", "cwd")):
                self.assertIn("临时路径超出", run(ToolCall(name, {key: "%MINIAGENT_TMP%/.."})))
        self.run_in_turn(body)

    def test_clean_files_auto_approved_and_confirm_prompts_kept(self):
        def body(cur):
            folder = Path(cur.directory())
            (folder / "sub").mkdir()
            (folder / "sub" / "data.json").write_text("{}", encoding="utf-8")
            (folder / "analyze.py").write_text("print(1)", encoding="utf-8")
            out = self.agent._run_tool(ToolCall(
                "delete_temp_files",
                {"paths": ["%MINIAGENT_TMP%/analyze.py", os.path.join(cur.path, "sub")]}))
            self.assertIn("已清理 2 项", out)
            self.assertFalse(task_limits.failed(out))
            self.assertFalse((folder / "analyze.py").exists())
            self.assertFalse((folder / "sub").exists())
            self.agent.confirm.assert_not_called()

            # 原有写文件/命令工具仍然保留风险确认
            self.agent._run_tool(ToolCall("run_command", {"command": "echo hi"}))
            self.assertEqual(self.agent.confirm.call_count, 1)
        self.run_in_turn(body)

    def test_rejects_user_files_outside_and_partial_attack(self):
        official = Path(self.ws) / "原始货单.xlsx"
        official.write_bytes(b"user data")
        tmp_root = Path(self.ws) / ".tmp"
        tmp_root.mkdir()
        root_file = tmp_root / "root.txt"
        root_file.write_text("root", encoding="utf-8")
        old_task = tmp_root / "task-old"
        old_task.mkdir()
        (old_task / "old.txt").write_text("old", encoding="utf-8")
        outside = Path(self.ws).parent / (Path(self.ws).name + "_outside.txt")
        outside.write_text("out", encoding="utf-8")
        self.addCleanup(lambda: outside.unlink() if outside.exists() else None)

        def body(cur):
            inner = Path(cur.directory()) / "keep.py"
            inner.write_text("pass", encoding="utf-8")
            bad_lists = [
                [str(official)],
                [".tmp/root.txt"],
                [str(old_task / "old.txt")],
                [str(outside)],
                ["%MINIAGENT_TMP%/../../原始货单.xlsx"],
                [""],
                # 合法与越界混在一起时，先整体拒绝，不能删一半
                ["%MINIAGENT_TMP%/keep.py", str(official)],
            ]
            for paths in bad_lists:
                out = self.agent._run_tool(ToolCall("delete_temp_files", {"paths": paths}))
                self.assertTrue(out.startswith("错误："), (paths, out))
            self.assertTrue(official.read_bytes() == b"user data")
            self.assertTrue(root_file.exists())
            self.assertTrue((old_task / "old.txt").exists())
            self.assertTrue(outside.exists())
            self.assertTrue(inner.exists(), "越界整批拒绝时，包内的合法临时文件也不应被删")
        self.run_in_turn(body)

    def test_junction_inside_scratch_rejected(self):
        if os.name != "nt":
            self.skipTest("Windows junction 测试")
        victim = Path(self.ws).parent / (Path(self.ws).name + "_victim")
        victim.mkdir()
        (victim / "重要.txt").write_text("keep", encoding="utf-8")

        def body(cur):
            folder = Path(cur.directory())
            link = folder / "linked"
            subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(victim)],
                           check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            out = self.agent._run_tool(ToolCall("delete_temp_files", {"paths": [str(link)]}))
            self.assertTrue(out.startswith("错误："), out)
            self.assertTrue((victim / "重要.txt").exists())
        try:
            self.run_in_turn(body)
        finally:
            import shutil
            for link in (Path(self.ws) / ".tmp").glob("task-*/linked"):
                subprocess.run(["cmd", "/c", "rmdir", str(link)],
                               check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            shutil.rmtree(str(victim), ignore_errors=True)

    def test_clear_whole_turn_and_recreate(self):
        def body(cur):
            folder = Path(cur.directory())
            (folder / "a.txt").write_text("a", encoding="utf-8")
            out = self.agent._run_tool(ToolCall(
                "delete_temp_files", {"paths": ["%MINIAGENT_TMP%"]}))
            self.assertIn("已清理", out)
            self.assertFalse(folder.exists())
            # 清理后模型继续写临时文件，本轮目录应自动重建
            self.agent.confirm.return_value = True
            out2 = self.agent._run_tool(ToolCall(
                "write_file", {"path": "%MINIAGENT_TMP%/next.txt", "content": "hi"}))
            self.assertTrue(out2.startswith("已写入"), out2)
            self.assertEqual((Path(cur.directory()) / "next.txt").read_text(encoding="utf-8"), "hi")
        self.run_in_turn(body)

    def test_empty_turn_and_prompt_and_snapshot(self):
        def body(cur):
            out = self.agent._run_tool(ToolCall("delete_temp_files", {"paths": ["%MINIAGENT_TMP%"]}))
            self.assertIn("无需清理", out)
            self.assertFalse(os.path.exists(os.path.join(self.ws, ".tmp")))
        self.run_in_turn(body)

        out = self.registry.execute("delete_temp_files", {"paths": ["x"]})
        self.assertTrue(out.startswith("错误："))

        prompt = self.agent.system_prompt()
        self.assertIn("delete_temp_files", prompt)
        self.assertIn("中断取消", prompt)

        tmp_dir = Path(self.ws) / ".tmp" / "task-old"
        tmp_dir.mkdir(parents=True)
        (tmp_dir / "old.txt").write_text("x", encoding="utf-8")
        scanned = changes._scan(self.ws)
        self.assertFalse(any(".tmp" in p for p in scanned))


if __name__ == "__main__":
    unittest.main()
