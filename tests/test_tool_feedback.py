import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from miniagent import changes
from miniagent.llm import ToolCall

from miniagent.config import Config
from miniagent.runtime import Runtime


class ToolFeedbackTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        home = Path(temp.name)
        self.work = home / "work"
        self.work.mkdir()
        cfg = Config({"provider": "mock", "workspace": str(self.work),
                      "plugins_dir": str(home / "plugins"), "skills_dir": str(home / "skills")})
        self.rt = Runtime(cfg, home=temp.name)
        self.rt.build()
        self.addCleanup(self.rt.shutdown)
        self.execute = self.rt.registry.execute

    def test_search_edit_schema_and_preview(self):
        from desktop import DesktopApp
        tools = self.rt.registry
        self.assertIn("hashline", tools.get("grep_text").parameters["properties"])
        fields = tools.get("edit_file").parameters["properties"]["edits"]["items"]["properties"]
        for key, label in (("insert_before", "在该行前插入"), ("insert_after", "在该行后插入")):
            self.assertIn(key, fields)
            args = dict(path="a.txt", edits=[{key: "1#abc", "new_string": "content"}])
            preview = DesktopApp._tool_preview("edit_file", args)
            self.assertIn(label, preview)
            self.assertIn("1#abc", preview)
            self.assertIn("content", preview)

    def test_grep_direct_edits(self):
        path = self.work / "demo.py"
        path.write_bytes(b"\xef\xbb\xbfone\r\ntwo\r\nthree")
        result = self.execute("grep_text", dict(pattern=".", hashline=True))
        tokens = [row.split(":")[1] for row in result.splitlines()]
        self.assertEqual(tokens, [changes.line_anchor(n, v) for n, v in
                                  enumerate(("one", "two", "three"), 1)])
        edits = [dict(insert_before=tokens[0], new_string="first\n"),
                 dict(anchor=tokens[1], new_string="second"),
                 dict(insert_after=tokens[2], new_string="four\nfive\n")]
        self.execute("edit_file", dict(path=path.name, edits=edits))
        self.assertEqual(path.read_bytes(), b"\xef\xbb\xbffirst\r\none\r\nsecond\r\nthree\r\nfour\r\nfive")

    def test_grep_conflicts(self):
        path = self.work / "a.txt"
        path.write_bytes(b"a\nb\n")
        token = self.execute("grep_text", dict(pattern="^a", hashline=True)).split(":")[1]
        args = dict(path=path.name, edits=[dict(insert_after=token, new_string="x")])
        path.write_bytes(b"a\nc\n")
        self.assertIn("已变化", self.execute("edit_file", args))
        self.execute("grep_text", dict(pattern="^a", hashline=True))
        extra = dict(insert_before=changes.line_anchor(2, "b"), new_string="y")
        self.assertIn("失效", self.execute("edit_file", dict(args, edits=args["edits"]+[extra])))
        extra["insert_before"] = changes.line_anchor(2, "c")
        self.assertIn("重叠", self.execute("edit_file", dict(args, edits=args["edits"]+[extra])))
        self.assertEqual(path.read_bytes(), b"a\nc\n")
        self.execute("edit_file", args)
        self.assertEqual(path.read_bytes(), b"a\nx\nc\n")

    def test_grep_anchors_only_for_visible_editable_hits(self):
        path = self.work / "a.txt"
        args = dict(pattern="hit", hashline=True, context=1)
        for data in (b"hit" + b"x"*200, b"hit\0", "hit中文".encode("gbk"), "hit".encode("utf16")):
            path.write_bytes(data)
            self.assertNotIn("#", self.execute("grep_text", args))
        path.write_bytes(b"before\nhit\nafter\n")
        self.assertEqual(self.execute("grep_text", args).count("#"), 1)
        self.assertEqual(self.execute("grep_text", dict(args, mode="count")), "a.txt:1")

    def test_search_read_edit_and_undo(self):
        folder = self.work / "src"
        folder.mkdir()
        path = folder / "demo.py"
        original = b"\xef\xbb\xbfhead\r\n  foo\r\n  foo2\r\nend"
        path.write_bytes(original)
        rel = self.execute("search_files", {"pattern": "*.py", "root": "src"})
        self.assertEqual(rel, "src/demo.py")
        self.assertEqual(self.execute("list_dir", {"path": "src"}), rel)
        hits = self.execute("grep_text", {"path": "src", "pattern": "foo", "context": 1})
        self.assertEqual(hits.splitlines(), [rel + suffix for suffix in
                         (":1|head", ":2:  foo", ":3:  foo2", ":4|end")])
        name, line, _ = hits.splitlines()[1].split(":", 2)
        args = dict(path=name, start_line=int(line), limit=2)
        self.assertEqual(self.execute("read_file", dict(args, line_numbers=True)), "2|  foo\n3|  foo2\n[src/demo.py | 2-3/4 行 | 剩余 1 行]")
        old = self.execute("read_file", args)
        call = ToolCall("edit_file", dict(path=name, old_string=old, new_string="  bar\n  foo2"))
        agent = self.rt.agent
        agent.auto_confirm = False
        agent.confirm = lambda *_: False
        self.assertIn("取消", agent._run_tool(call))
        self.assertEqual(path.read_bytes(), original)
        agent.confirm = lambda *_: True
        with patch.object(changes, "_folder", return_value=str(self.work.parent / "undo")):
            with changes.tracking(1, str(self.work), self.fail):
                self.assertIn("src/demo.py:2", agent._run_tool(call))
            self.assertEqual(path.read_bytes(), original.replace(b"foo", b"bar", 1))
            changes.undo(1, [str(path)])
            self.assertEqual(path.read_bytes(), original)

    def test_context_limit_and_legacy_offset(self):
        (self.work / "a.txt").write_bytes(b"a\nb\nc\nd\ne\n")
        args = dict(path="a.txt", pattern="b|d", context=1, max_results=1)
        result = self.execute("grep_text", args)
        self.assertIn("已截断", result)
        self.assertEqual(result.splitlines()[1:], ["a.txt:1|a", "a.txt:2:b", "a.txt:3|c"])
        self.assertEqual(self.execute("read_file", dict(path="a.txt", offset=1, limit=2)), "b\nc")
        self.assertIn("不能与", self.execute("read_file", dict(path="a.txt", offset=1, start_line=1)))

    def test_edit_rejects_unsafe_targets(self):
        for name, data in (("binary", b"a\0b"), ("invalid", b"a\xff"), ("../outside", b"a")):
            path = self.work / name
            path.write_bytes(data)
            result = self.execute("edit_file", dict(path=name, old_string="a", new_string="b"))
            self.assertIn("错误", result)
            self.assertEqual(path.read_bytes(), data)

    def test_edit_conflicts(self):
        path = self.work / "a.txt"
        path.write_bytes(b"aaa")
        for old in ("", "missing", "aa", "a"):
            result = self.execute("edit_file", dict(path="a.txt", old_string=old, new_string="b"))
            self.assertIn("错误", result)
            self.assertEqual(path.read_bytes(), b"aaa")
        with patch.object(changes, "_read", side_effect=[b"aaa", b"updated"]):
            self.assertIn("文件已变化", self.execute("edit_file", dict(
                path="a.txt", old_string="aaa", new_string="b")))
        self.assertEqual(path.read_bytes(), b"aaa")
        self.assertEqual(list(self.work.iterdir()), [path])

    def test_batch_all_or_nothing_and_original_positions(self):
        path = self.work / "demo.py"
        original = b"first\nsecond\n"
        path.write_bytes(original)
        one = dict(old_string="first", new_string="second")
        args = dict(path=path.name)
        for bad in (dict(old_string="secnd", new_string="z"), dict(old_string="irs", new_string="z")):
            result = self.execute("edit_file", dict(args, edits=[one, bad]))
            self.assertIn("相似原文" if bad["old_string"] == "secnd" else "重叠", result)
            self.assertEqual(path.read_bytes(), original)
        edits = [one, dict(old_string="second", new_string="third")]
        self.assertIn("2 处", self.execute("edit_file", dict(args, edits=edits)))
        self.assertEqual(path.read_bytes(), b"second\nthird\n")
        schema = self.rt.registry.get("edit_file").parameters
        self.assertEqual(schema["required"], ["path"])
        self.assertEqual(schema["properties"]["edits"]["items"]["type"], "object")

    def test_stale_read_and_anchor(self):
        path = self.work / "demo.py"
        path.write_bytes(b"one\r\none\r\n")
        args = dict(path=path.name, hashline=True)
        anchor = self.execute("read_file", args).splitlines()[1].split("|")[0]
        edit = dict(path=path.name, edits=[dict(anchor=anchor, new_string="two")])
        path.write_bytes(b"new\r\none\r\n")
        self.assertIn("读取后已变化", self.execute("edit_file", edit))
        self.assertEqual(path.read_bytes(), b"new\r\none\r\n")
        self.execute("read_file", args)
        self.assertIn("已修改", self.execute("edit_file", edit))
        self.assertEqual(path.read_bytes(), b"new\r\ntwo\r\n")
        self.assertIn("失效", self.execute("edit_file", edit))

    def test_search_modes_and_ignore(self):
        (self.work / ".gitignore").write_bytes(b"*.log\n!keep.log\n")
        (self.work / "keep.log").write_bytes("中文()\n中文()\n".encode("gbk"))
        (self.work / "skip.log").write_bytes("中文()".encode())
        (self.work / "dist").mkdir()
        (self.work / "dist" / "demo").write_bytes("中文()".encode())
        (self.work / "demo").write_bytes("中文abc".encode())
        args = dict(pattern="中文()", literal=True)
        for use_rg in (False, True):
            self.rt.cfg.set("use_ripgrep", use_rg)
            self.assertEqual(self.execute("grep_text", dict(args, mode="count")), "keep.log:2")
            self.assertEqual(self.execute("grep_text", dict(args, mode="files")), "keep.log")
        result = self.execute("grep_text", dict(args, mode="files", respect_ignore=False))
        self.assertEqual(set(result.splitlines()), {"keep.log", "skip.log", "dist/demo"})

    def test_search_keeps_complete_rows(self):
        (self.work / "a.txt").write_bytes(b"abc123\n" * 20)
        result = self.execute("grep_text", dict(pattern="abc"), max_output=80)
        self.assertLessEqual(len(result), 80)
        self.assertIn("已截断", result)
        for line in result.splitlines()[:-1]:
            self.assertTrue(line.endswith("abc123"))

    def test_batch_permission_preview_and_undo(self):
        from desktop import DesktopApp
        path = self.work / "demo.py"
        path.write_bytes(b"a\nb\n")
        edits = [dict(old_string="a", new_string="first"), dict(old_string="b", new_string="last")]
        call = ToolCall("edit_file", dict(path=path.name, edits=edits))
        previews = []
        agent = self.rt.agent
        agent.auto_confirm = False
        def confirm(tool, args):
            previews.append(DesktopApp._tool_preview(tool.name, args))
            return True
        agent.confirm = confirm
        with patch.object(changes, "_folder", return_value=str(self.work.parent / "undo")):
            with changes.tracking(1, str(self.work), self.fail):
                self.assertIn("2 处", agent._run_tool(call))
            self.assertEqual(len(previews), 1)
            self.assertIn("first", previews[0])
            self.assertIn("last", previews[0])
            self.assertEqual(path.read_bytes(), b"first\nlast\n")
            self.assertEqual(len(changes.records(1)), 1)
            changes.undo(1, [str(path)])
            self.assertEqual(path.read_bytes(), b"a\nb\n")

    def test_rg_fallback(self):
        (self.work / "a.txt").write_bytes(b"match")
        self.rt.cfg.set("use_ripgrep", True)
        with patch("miniagent.builtin.os.get_exec_path", return_value=[]):
            self.assertEqual(self.execute("grep_text", dict(pattern="match", mode="files")), "a.txt")

    def test_range_edit_diff_and_deletion(self):
        path = self.work / "demo.py"
        path.write_bytes(b"\xef\xbb\xbfhead\r\none\r\ntwo\r\nthree\r\nend")
        read = dict(path=path.name, start_line=2, limit=3, hashline=True)
        output = self.execute("read_file", read)
        self.assertIn("2-4/5 行 | 剩余 1 行", output)
        token = output.split("range_anchor=")[1].rstrip("]")
        edit = dict(range_anchor=token, new_string="a\nb")
        result = self.execute("edit_file", dict(path=path.name, edits=[edit,
                              dict(old_string="end", new_string="tail")], show_diff=True))
        self.assertIn("demo.py:2-4、5", result)
        self.assertIn("-two", result)
        self.assertIn("+tail", result)
        self.assertEqual(path.read_bytes(), b"\xef\xbb\xbfhead\r\na\r\nb\r\ntail")
        output = self.execute("read_file", dict(read, limit=2))
        token = output.split("range_anchor=")[1].rstrip("]")
        self.execute("edit_file", dict(path=path.name, edits=[dict(range_anchor=token, new_string="")]))
        self.assertEqual(path.read_bytes(), b"\xef\xbb\xbfhead\r\ntail")

    def test_range_rejects_modified_middle_and_overlap(self):
        path = self.work / "demo.py"
        path.write_bytes(b"a\nb\nc\n")
        read = dict(path=path.name, hashline=True)
        output = self.execute("read_file", read)
        token = output.split("range_anchor=")[1].rstrip("]")
        edit = dict(range_anchor=token, new_string="x")
        args = dict(path=path.name, edits=[edit, dict(old_string="b", new_string="y")])
        self.assertIn("重叠", self.execute("edit_file", args))
        self.assertEqual(path.read_bytes(), b"a\nb\nc\n")
        path.write_bytes(b"a\nz\nc\n")
        self.execute("read_file", read)  # 刷新整文件版本，单独验证区间摘要。
        self.assertIn("区间内容已变化", self.execute("edit_file", dict(path=path.name, edits=[edit])))
        self.assertEqual(path.read_bytes(), b"a\nz\nc\n")

    def test_read_bounds(self):
        path = self.work / "a.txt"
        path.write_bytes(b"")
        args = dict(path=path.name, include_info=True)
        self.assertIn("无内容/0 行", self.execute("read_file", args))
        path.write_bytes(b"line\n" * 80)
        self.assertIn("已到文件末尾", self.execute("read_file", dict(args, start_line=80)))
        self.assertIn("无内容/80 行", self.execute("read_file", dict(args, start_line=81)))
        result = self.execute("read_file", dict(args, hashline=True), max_output=160)
        self.assertNotIn("range_anchor", result)
        self.assertIn("已截断", result)
        self.assertIn("共 80 行", result)
        path.write_bytes(b"x" * 70000)
        result = self.execute("read_file", dict(args, hashline=True), max_output=90000)
        self.assertIn("内容已截断", result)
        self.assertNotIn("range_anchor", result)

    def test_case_and_return_paths(self):
        args = dict(path="src/demo.txt", content="Config\nconfig\nCONFIG")
        self.assertTrue(self.execute("write_file", args).startswith("已写入 src/demo.txt"))
        for literal in (True, False):
            query = dict(pattern="Config", literal=literal, mode="count")
            self.assertEqual(self.execute("grep_text", query), "src/demo.txt:3")
            self.assertEqual(self.execute("grep_text", dict(query, case_sensitive=True)), "src/demo.txt:1")
        self.assertEqual(self.execute("create_document", dict(path="src/test.docx", content="文本")),
                         "已新建 src/test.docx")

    def test_document_event_preserves_absolute_path(self):
        agent = self.rt.agent
        agent.auto_confirm = True
        events = []
        agent.emit = lambda kind, data: events.append((kind, data))
        result = agent._run_tool(ToolCall("create_document", dict(path="report.docx", content="正文")))
        self.assertEqual(result, "已新建 report.docx")
        self.assertEqual(events[-1][1]["document"], str(self.work / "report.docx"))

    def test_symbols_read_and_replace(self):
        path = self.work / "demo.py"
        path.write_bytes(b"raise RuntimeError()\r\nclass Client:\r\n    @staticmethod\r\n"
                         b"    async def send(x):\r\n        def inner():\r\n            return x\r\n"
                         b"        return inner()\r\n\r\n    def close(self): pass\r\n")
        listing = self.execute("get_symbols", dict(path=path.name, query="SEND"))
        self.assertIn("3-7 async method Client.send", listing)
        self.assertIn("5-6 def Client.send.inner", listing)
        self.assertNotIn("Client.close", listing)
        output = self.execute("read_file", dict(path=path.name, symbol="Client.send"))
        self.assertIn("3|    @staticmethod", output)
        self.assertNotIn("def close", output)
        token = output.split("range_anchor=")[1].rstrip("]")
        edit = dict(range_anchor=token, new_string="    async def send(self): return 1")
        result = self.execute("edit_file", dict(path=path.name, edits=[edit]))
        self.assertIn("3-7", result)
        self.assertEqual(path.read_bytes(), b"raise RuntimeError()\r\nclass Client:\r\n"
                         b"    async def send(self): return 1\r\n\r\n    def close(self): pass\r\n")

    def test_symbol_resolution_and_limits(self):
        path = self.work / "a.py"
        path.write_bytes(b"class A:\n    def f(self): pass\nclass B:\n    def f(self): pass\n")
        args = dict(path=path.name)
        out = self.execute("read_file", dict(args, symbol="f"))
        self.assertIn("名称不唯一", out)
        self.assertIn("B.f", out)
        self.assertNotIn("range_anchor=", out)
        self.assertIn("1-2/4", self.execute("read_file", dict(args, symbol="A")))
        self.assertIn("已截断", self.execute("get_symbols", dict(args, max_results=1)))
        self.assertIn("找不到", self.execute("read_file", dict(args, symbol="missing")))
        self.assertIn("拒绝访问", self.execute("get_symbols", dict(path="../outside.py")))
        self.assertIn("仅支持", self.execute("get_symbols", dict(path="a.js")))
        path.write_bytes(b"def bad(:\n")
        self.assertIn("无法解析", self.execute("get_symbols", args))
        path.write_bytes(b"def big():\n" + b"    print(123)\n" * 80)
        clipped = self.execute("read_file", dict(args, symbol="big"), max_output=120)
        self.assertIn("已截断", clipped)
        self.assertNotIn("range_anchor=", clipped)

    def test_directory_details_and_path_errors(self):
        (self.work / "a.txt").write_bytes(b"abc")
        self.assertEqual(self.execute("list_dir", {}), "a.txt")
        detail = self.execute("list_dir", {"detailed": True})
        self.assertIn("a.txt", detail)
        self.assertRegex(detail, r"3\s*B")
        self.assertRegex(detail, r"\d{4}-\d{2}-\d{2}")
        self.assertIn("路径不存在", self.execute("list_dir", {"path": "missing"}))
        self.assertIn("不是目录", self.execute("list_dir", {"path": "a.txt"}))
        self.assertIn("路径不存在", self.execute("grep_text", {"pattern": "x", "path": "missing"}))
        self.assertIn("不是目录", self.execute("search_files", {"pattern": "*", "root": "a.txt"}))

    def test_limit_is_not_itself_evidence_of_truncation(self):
        for name in ("a.txt", "b.txt"):
            (self.work / name).write_bytes(b"match")
        # 两条结果，刚好装下时不能误报截断。
        for tool, args, limit in (
            ("list_dir", {}, "max_entries"),
            ("list_dir", {"recursive": True}, "max_entries"),
            ("search_files", {"pattern": "*.txt"}, "max_results"),
            ("grep_text", {"pattern": "match"}, "max_results"),
        ):
            with self.subTest(tool=tool, args=args):
                full = self.execute(tool, {**args, limit: 2})
                self.assertNotIn("已截断", full)
                self.assertEqual(full.count(".txt"), 2, full)
                partial = self.execute(tool, {**args, limit: 1})
                self.assertIn("已截断", partial)
                self.assertEqual(partial.count(".txt"), 1, partial)
                if tool == "list_dir" and not args:
                    self.assertIn("共 2 条", partial)
                    self.assertIn("剩余 1 条", partial)

    def test_single_file_skill_guidance_and_package_listing(self):
        root = Path(self.rt.skills.directory)
        package = root / "sample"
        (package / "references").mkdir(parents=True)
        (root / "one.md").write_text("单文件正文", encoding="utf8")
        (package / "SKILL.md").write_text(
            "---\nname: sample\ndescription: 示例\n---\n技能包正文", encoding="utf8")
        self.rt.skills.load()
        single = self.execute("skill_reference", {"name": "one"})
        self.assertIn("单文件", single)
        self.assertIn("use_skill", single)
        self.assertNotIn("单文件", self.execute("skill_reference", {"name": "missing"}))
        listing = self.execute("skill_reference", {"name": "sample"})
        self.assertIn(str(package), listing)
        self.assertIn("references/", listing.splitlines())
        self.assertIn("SKILL.md", listing.splitlines())

    def test_command_shell_and_separate_streams(self):
        command = ("echo first & echo second 1>&2 & exit /b 7" if os.name == "nt"
                   else "echo first; echo second >&2; exit 7")
        result = self.execute("run_command", {"command": command})
        self.assertTrue(result.startswith("[退出码 7]"), result)
        self.assertIn("cmd" if os.name == "nt" else "sh", result.lower())
        self.assertRegex(result, r"(?is)stdout.*first.*stderr.*second")

    def test_active_model_and_exact_effort_names(self):
        models = self.rt.models
        models.upsert({"id": "q", "model": "qwen4-max", "provider": "mock",
                       "thinking": {"supported": True, "efforts": ["low", "high", "xhigh"],
                                    "default_effort": "high"}})
        models.set_active("q")
        data = json.loads(self.execute("update_config", {"action": "get"}))
        self.assertEqual(data["active_model_id"], "q")
        self.assertEqual([m["id"] for m in data["models"] if m["active"]], ["q"])
        result = self.execute("update_config", {"reasoning_effort": "xhigh"})
        self.assertTrue(json.loads(result)["ok"], result)
        self.assertEqual(self.rt.cfg.get("reasoning_effort"), "xhigh")
        error = self.execute("update_config", {"reasoning_effort": "max"})
        self.assertIn("错误", error)
        self.assertIn("xhigh", error)
        self.assertEqual(self.rt.cfg.get("reasoning_effort"), "xhigh")
