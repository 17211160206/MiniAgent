"""桌面计划与审批回归测试，使用内存工具，不运行系统命令。"""
import json
import unittest
from unittest.mock import Mock

from desktop import DesktopApp
from miniagent.agent import Agent
from miniagent.llm import LLMResponse, MockLLM
from miniagent.tools import Registry


class PlanTest(unittest.TestCase):
    def setUp(self):
        self.calls = []
        self.registry = Registry()
        self.registry.register_func(self.record, risky=True)
        self.llm = MockLLM({})
        self.agent = Agent({}, self.registry, self.llm, Mock())
        self.agent.confirm = Mock(return_value=True)
        self.events = []
        self.agent.on_event = lambda k, v: self.events.append((k, v))

    def record(self, value: str):
        self.calls.append(value)
        return value

    def run_steps(self, allow=True, cancel=lambda: False, tail=None):
        steps = [{"action": "record", "args": {"value": "one"}},
                 tail or {"action": "record", "args": {"value": "two"}}]
        self.llm.script.append(LLMResponse(json.dumps({"steps": steps})))
        self.agent.run_reviewed_plan("goal", lambda preview: allow, cancel)

    def test_decline_preview(self):
        self.run_steps(False)
        self.assertFalse(self.calls)
        self.agent.confirm.assert_not_called()

    def test_invalid_tail_prevents_first_call(self):
        self.run_steps(tail={"action": "record", "args": {}})
        self.assertFalse(self.calls)
        self.assertIn("无法生成计划", self.events[-1][1])

    def test_stop_between_steps(self):
        self.run_steps(cancel=lambda: bool(self.calls))
        self.assertEqual(self.calls, ["one"])

    def test_each_step_still_needs_permission(self):
        self.agent.confirm.side_effect = [True, False]
        self.run_steps()
        self.assertEqual(self.calls, ["one"])
        self.assertIn("未完成", self.events[-1][1])

    def test_missing_or_broken_prompt(self):
        for cb in (None, Mock(side_effect=ValueError("test"))):
            self.agent.confirm = cb
            self.run_steps()
        self.assertFalse(self.calls)

    def test_two_steps(self):
        self.run_steps()
        self.assertEqual(self.calls, ["one", "two"])
        self.assertEqual([v["step"] for k, v in self.events if k == "step"], [1, 2])

    def test_grants_match_only_identical_network_parameters(self):
        ui = DesktopApp.__new__(DesktopApp)
        tool = self.registry.register_func(self.record, name="web_search", source="builtin")
        args = {"value": "one"}
        ui.session_grants = {ui._grant_key(tool, args)}
        self.assertFalse(ui._needs_approval(tool, args, False))
        self.assertTrue(ui._needs_approval(tool, args, True))
        self.assertTrue(ui._needs_approval(tool, {"value": "two"}, False))
        self.assertTrue(ui._needs_approval(self.registry.get("record"), args, False))
        ui.session_grants.clear()
        self.assertTrue(ui._needs_approval(tool, args, False))
