# -*- coding: utf-8 -*-
import json
import unittest
from types import SimpleNamespace

from miniagent.builtin import register_builtins
from miniagent.tools import Registry


class FakeMemory(object):
    def remember(self, text, tag=""):
        return "ok"

    def recall(self, keyword=""):
        return ""


class AskUserToolTests(unittest.TestCase):
    def _registry(self, permission_mode="ask", handler=None):
        reg = Registry()
        cfg = SimpleNamespace(get=lambda k, d=None: permission_mode if k == "permission_mode" else d)
        ctx = SimpleNamespace(cfg=cfg, memory=FakeMemory(), ask_user_handler=handler)
        register_builtins(reg, ctx)
        return reg

    def _questions(self):
        return [{
            "question": "这次先整理哪一类文件？",
            "header": "范围",
            "options": [
                {"label": "合同 (Recommended)", "description": "先处理客户合同目录"},
                {"label": "报销单", "description": "先处理财务报销单据"},
            ],
            "multi_select": False,
        }]

    def test_registered_with_nested_schema_and_not_risky(self):
        reg = self._registry()
        t = reg.get("ask_user_question")
        self.assertIsNotNone(t)
        self.assertFalse(t.risky)
        props = t.parameters["properties"]["questions"]
        self.assertEqual(props["type"], "array")
        self.assertIn("options", props["items"]["properties"])
        self.assertEqual(t.parameters["required"], ["questions"])

    def test_answers_returned_as_json(self):
        def handler(qs):
            return {"answers": {qs[0]["question"]: "合同 (Recommended)"}}
        reg = self._registry(handler=handler)
        out = reg.execute("ask_user_question", {"questions": self._questions()})
        data = json.loads(out)
        self.assertEqual(data["answers"]["这次先整理哪一类文件？"], "合同 (Recommended)")

    def test_dismissed_returns_note(self):
        reg = self._registry(handler=lambda qs: {"answers": {}})
        out = json.loads(reg.execute("ask_user_question", {"questions": self._questions()}))
        self.assertEqual(out["answers"], {})
        self.assertIn("note", out)

    def test_auto_mode_disables_question(self):
        called = []
        reg = self._registry(permission_mode="never", handler=lambda qs: called.append(1) or {})
        out = reg.execute("ask_user_question", {"questions": self._questions()})
        self.assertIn("完全自动模式", out)
        self.assertEqual(called, [])

    def test_unsupported_environment_fallback(self):
        reg = self._registry(handler=None)
        out = reg.execute("ask_user_question", {"questions": self._questions()})
        self.assertIn("不支持弹窗提问", out)

    def test_invalid_inputs_report_error(self):
        reg = self._registry(handler=lambda qs: {"answers": {}})
        dup = self._questions() + self._questions()
        self.assertIn("重复", reg.execute("ask_user_question", {"questions": dup}))
        few = [{"question": "只有一个选项？", "options": [{"label": "A"}]}]
        self.assertIn("2 到 4 个选项", reg.execute("ask_user_question", {"questions": few}))
        # 模型多传 background 参数也不应报参数不匹配异常
        ok = reg.execute("ask_user_question", {"questions": self._questions(), "background": True})
        self.assertNotIn("参数不匹配", ok)


if __name__ == "__main__":
    unittest.main()
