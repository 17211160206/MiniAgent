"""用本机临时接口验证多轮请求、流式分片和异常中断。"""
import json
from pathlib import Path
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from unittest.mock import Mock, patch

from miniagent.agent import Agent
from miniagent.llm import OpenAICompatLLM, LLMError
from miniagent.tools import Registry


def event(delta, finish=None):
    return "data: " + json.dumps({"choices": [{"delta": delta, "finish_reason": finish}]}) + "\n\n"


class TextProtocolTest(unittest.TestCase):
    def test_examples_are_text(self):
        block = '```json\n{"tool":"get_time","arguments":{}}\n```'
        action = block.replace("json", "miniagent-tool")
        for text in (block, "示例" + block, "示例" + action, action + action):
            self.assertEqual(Agent._parse_text_calls(text), [])
        self.assertEqual([c.name for c in Agent._parse_text_calls(action)], ["get_time"])

    def test_legacy_history(self):
        from desktop import _history_answer
        block = '```json\n{"tool":"get_time","arguments":{}}\n```'
        body = "正文" * 4100 + block
        msg = {"role": "assistant", "content": body, "tool_calls": [
            {"id": "call_123", "function": {"name": "get_time"}}]}
        row = {"content": "补充", "protocol": [msg]}
        self.assertEqual(_history_answer(row), body + "\n\n补充")
        msg["content"] = block
        self.assertEqual(_history_answer(row), "补充")


class ProtocolTest(unittest.TestCase):
    def setUp(self):
        requests, responses = [], []

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_POST(self):
                requests.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
                if not responses:
                    self.send_error(400)
                    return
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.end_headers()
                self.wfile.write(responses.pop(0).encode("utf-8"))

        server = HTTPServer(("127.0.0.1", 0), Handler)
        self.addCleanup(server.server_close)
        thread = threading.Thread(target=server.serve_forever, args=(0.03,), daemon=True)
        thread.start()
        self.addCleanup(server.shutdown)
        bypass = patch.dict("os.environ", {"NO_PROXY": "127.0.0.1"})
        bypass.start()
        self.addCleanup(bypass.stop)
        self.requests, self.responses = requests, responses
        self.calls = []
        registry = Registry()
        registry.register_func(self.record)
        cfg = {"api_base": "http://127.0.0.1:%d" % server.server_port,
               "api_key": "local-test", "model": "local", "timeout": 3}
        self.llm = OpenAICompatLLM(cfg)
        self.agent = Agent(cfg, registry, self.llm, Mock(history=lambda: []))
        self.first = event({"reasoning_content": "part1", "tool_calls": [
            {"index": 0, "id": "test-1", "function": {"name": "record", "arguments": '{"value":'}}]})
        self.last = event({"reasoning_content": "part2", "tool_calls": [
            {"index": 0, "function": {"arguments": '"中文"}'}}]})

    def record(self, value: str):
        self.calls.append(value)
        return "收到"

    def scripted(self, values, limits=None):
        from miniagent.llm import LLMResponse, MockLLM, ToolCall
        self.agent.live_progress = True
        self.agent.memory.summary = ""
        self.agent.memory.chosen = []
        self.agent.cfg["task_limits"] = limits or {}
        self.agent.llm = MockLLM({}, [
            LLMResponse("", [ToolCall("record", {"value": str(v)}, str(i))])
            for i, v in enumerate(values)] + [LLMResponse("完成")])
        self.notices = []
        self.agent.on_event = lambda kind, data: self.notices.append(data) if kind == "task_notice" else None

    def test_private_temp_survives_turn(self):
        import tempfile
        from miniagent.agent import AgentContext
        from miniagent.builtin import register_builtins
        from miniagent.llm import LLMResponse, MockLLM, ToolCall
        with tempfile.TemporaryDirectory() as root:
            self.agent.cfg["workspace"] = root
            self.agent.auto_confirm = True
            register_builtins(self.agent.registry, AgentContext(self.agent))
            code = ("import tempfile, os, pathlib\n"
                    "d = pathlib.Path(tempfile.gettempdir())\n"
                    "assert d == pathlib.Path(__file__).parent == pathlib.Path(os.environ['MINIAGENT_TMP'])\n"
                    "pathlib.Path('result.txt').write_bytes((d/'data.txt').read_bytes())")
            self.agent.llm = MockLLM({}, [
                LLMResponse("", [ToolCall("write_file", {"path": "%MINIAGENT_TMP%/data.txt", "content": "ok"}),
                                 ToolCall("python_eval", {"code": code})]),
                LLMResponse("done")])
            self.assertEqual(self.agent.chat("test"), "done")
            self.assertEqual((Path(root)/"result.txt").read_bytes(), b"ok")
            self.assertEqual(len(list(Path(root).glob(".tmp/task-*/data.txt"))), 1)

    def test_long_desktop_turn_and_explicit_limit(self):
        self.scripted(range(30))
        self.assertEqual(self.agent.chat("整理"), "完成")
        self.assertEqual(len(self.calls), 30)
        self.scripted(range(5), {"rounds": 2})
        self.assertIn("最大步数 2", self.agent.chat("限制"))
        self.assertEqual(len(self.calls), 32)

    def test_repeat_and_failure_protection(self):
        self.scripted(["a", "b"] * 7)
        self.assertIn("重复 5 次", self.agent.chat("循环"))
        self.assertEqual(len(self.calls), 10)
        self.scripted(range(15))
        with patch.object(self.agent, "_run_tool", return_value="[退出码 1]"):
            self.assertIn("失败 10 次", self.agent.chat("失败"))
        self.assertIn("连续失败 5 次", self.notices[0])

    def test_stop_after_24(self):
        self.scripted(range(35))
        self.assertEqual(self.agent.chat("停", cancelled=lambda: len(self.calls) >= 26), "")
        self.assertEqual(len(self.calls), 26)

    def test_cost_ceiling_and_missing_usage(self):
        from miniagent.usage import RequestMeter
        prices = dict(input=10, cached=1, output=20, budget=0.01)
        self.scripted(range(4), prices)
        respond = self.agent.llm.chat
        def metered(*args, **kwargs):
            RequestMeter().finish(dict(prompt_tokens=1000, prompt_cache_hit_tokens=1000,
                                       completion_tokens=250))
            return respond(*args, **kwargs)
        with patch.object(self.agent.llm, "chat", metered):
            self.assertIn("0.0120", self.agent.chat("费用"))
        self.assertEqual(self.calls, ["0"])
        self.scripted(range(4), prices)
        self.assertIn("未返回完整用量", self.agent.chat("无用量"))
        self.assertEqual(self.calls, ["0"])

    def test_mid_task_compaction(self):
        self.scripted(range(5))
        self.agent.cfg["context_window"] = 6000
        with patch.object(self.agent, "_run_tool", return_value="甲" * 2600):
            self.assertEqual(self.agent.chat("继续"), "完成")
        self.assertTrue(any("压缩" in item for item in self.notices))
        seen = self.agent.llm.seen_messages
        ids = [call["id"] for m in seen for call in m.get("tool_calls", [])]
        self.assertEqual(ids, [m["tool_call_id"] for m in seen if m["role"] == "tool"])
        self.assertEqual(ids[-1], "4")

    def test_insert_while_streaming_without_tools(self):
        from miniagent.live_progress import Steering
        pending = Steering()
        self.responses.extend([event({"content": "初稿"}, "stop"),
                               event({"content": "简版"}, "stop")])
        def update(kind, data):
            if kind == "delta" and data == "初稿":
                pending.put("改短一些")
                pending.put("保留金额")
        self.agent.on_event = update
        self.assertEqual(self.agent.chat("写报告", steering=pending), "简版")
        self.assertEqual(self.requests[1]["messages"][-1],
                         {"role": "user", "content": "改短一些\n保留金额"})
        self.assertFalse(pending.pending())

    def test_insert_between_two_operations(self):
        from miniagent.live_progress import Steering
        from miniagent.llm import LLMResponse, ToolCall
        pending = Steering()
        def update(kind, data):
            if kind == "tool_result":
                pending.put("先别继续")
        self.agent.on_event = update
        calls = [ToolCall("record", {"value": value}, value) for value in ("a", "b")]
        with patch.object(self.llm, "chat", side_effect=[LLMResponse("", calls),
                                                        LLMResponse("已暂停")]) as chat:
            self.agent.chat("执行两项", steering=pending)
        self.assertEqual(self.calls, ["a"])
        messages = chat.call_args[0][0]
        self.assertEqual([m["tool_call_id"] for m in messages if m["role"] == "tool"], ["a", "b"])
        self.assertEqual(messages[-2]["content"], "先别继续")

    def test_stream_round_trip(self):
        self.responses.extend([self.first + self.last + event({}, "tool_calls") + "data: [DONE]\n\n",
                               event({"content": "完"}) + event({"content": "成"}, "stop")])
        self.assertEqual(self.agent.chat("测试"), "完成")
        self.assertEqual(self.calls, ["中文"])
        call, result = self.requests[-1]["messages"][-2:]
        self.assertEqual(call["reasoning_content"], "part1part2")
        self.assertEqual(call["tool_calls"][0]["function"]["arguments"], '{"value":"中文"}')
        self.assertEqual(result["tool_call_id"], "test-1")
        self.assertEqual(result["content"], "收到")

    def test_cross_turn_protocol_and_error(self):
        from miniagent.memory import Memory
        import tempfile
        with tempfile.TemporaryDirectory() as home:
            mem = self.agent.memory = Memory(home)
            self.responses.extend([
                self.first + self.last + event({}, "tool_calls"),
                event({"reasoning_content": "reason", "content": "完成"}, "stop"),
                event({"reasoning_content": "alone", "content": "确认"}, "stop"),
                self.first + self.last])
            self.agent.chat("测试")
            self.agent.chat("继续")
            self.assertIn("失败", self.agent.chat("再问"))
            messages = self.requests[-1]["messages"]
            self.assertEqual([m["role"] for m in messages[1:]],
                             ["user", "assistant", "tool", "assistant", "user", "assistant", "user"])
            self.assertEqual(messages[2]["reasoning_content"], "part1part2")
            self.assertEqual(messages[3]["tool_call_id"], messages[2]["tool_calls"][0]["id"])
            self.assertEqual(messages[4]["reasoning_content"], "reason")
            self.assertEqual(messages[6]["reasoning_content"], "alone")
            self.assertEqual(self.calls, ["中文"])
            self.assertEqual(mem.history()[-1]["role"], "user")
            self.assertNotIn("模型调用失败", Path(mem.path).read_text(encoding="utf8"))

    def enable_desktop(self):
        self.agent.live_progress = True
        self.agent.memory.summary = ""
        self.agent.memory.chosen = []

    def test_continue_text_without_tool_replay(self):
        self.enable_desktop()
        self.responses.extend([event({"content": "报告前半段12345678", "reasoning_content": "a"}, "length"),
                               event({"content": "12345678后半段", "reasoning_content": "b"}, "stop")])
        self.assertEqual(self.agent.chat("写报告"), "报告前半段12345678后半段")
        self.assertNotIn("tools", self.requests[-1])
        self.assertEqual(self.requests[-1]["messages"][-2]["reasoning_content"], "a")
        protocol = self.agent.memory.add.call_args[0][2]["protocol"]
        self.assertEqual(len(protocol), 1)
        self.assertEqual(protocol[0]["reasoning_content"], "ab")

    def test_progress_continues_beyond_two_retries(self):
        self.enable_desktop()
        parts = ["第%d条内容" % n for n in range(8)]
        self.responses.extend(event({"content": t}, "length") for t in parts)
        self.responses.append(event({"content": "结束"}, "stop"))
        self.assertEqual(self.agent.chat("写报告"), "".join(parts) + "结束")
        self.assertEqual(len(self.requests), 9)
        self.assertNotIn("max_tokens", self.requests[0])

    def test_stalled_output_and_round_cap(self):
        self.enable_desktop()
        self.responses.extend(event({"content": t}, "length")
                              for t in ("甲段", "乙段", "甲段！", "乙段", "甲段"))
        result = self.agent.chat("报告")
        self.assertIn("连续三次", result)
        self.assertEqual(result.count("甲段"), 1)
        self.agent.cfg["task_limits"] = {"rounds": 2}
        self.responses.extend(event({"content": t}, "length") for t in ("一段", "二段"))
        self.assertIn("轮数上限", self.agent.chat("限制"))
        self.assertEqual(len(self.requests), 7)

    def test_task_limits_file(self):
        from tempfile import TemporaryDirectory
        from pathlib import Path
        from miniagent.config import Config
        from miniagent.task_limits import Guard
        with TemporaryDirectory() as home:
            cfg = Config({"task_limits": {"rounds": 12}}, path=str(Path(home) / "config.json"))
            path = Path(home) / "task_limits.json"
            self.assertEqual(Guard(cfg).options["rounds"], 12)
            path.write_text('{"rounds": 3}', encoding="utf8")
            self.assertEqual(Guard(cfg).options["rounds"], 3)
            path.write_text('{"input": 2}', encoding="utf8")
            self.assertEqual(Guard(cfg).options["rounds"], 12)
            for bad in ('{"budget": 1}', '[]', '{"rounds": 1.2}', '{"round": 3}', '{'):
                path.write_text(bad, encoding="utf8")
                with self.assertRaisesRegex(ValueError, "task_limits.json"):
                    Guard(cfg)

    def test_auto_output_limits(self):
        from miniagent.config import Config
        import tempfile
        with tempfile.TemporaryDirectory() as home:
            path = str(Path(home) / "old.json")
            Path(path).write_text('{"max_tokens":4096}')
            cfg = Config.load(path)
            self.assertEqual(cfg.get("max_tokens"), 0)
            cfg.set("max_tokens", 4096)
            cfg.save()
            self.assertEqual(Config.load(path).get("max_tokens"), 4096)
        llm = OpenAICompatLLM(Config())
        self.assertEqual(llm._output_limit([], None), 393216)
        llm.base = "https://api.anthropic.com"
        llm.model = "claude-haiku-4-5"
        self.assertEqual(llm._output_limit([], None, anthropic=True), 64000)
        llm = OpenAICompatLLM(Config())
        llm.cfg.set("context_window", 12000)
        self.assertLess(llm._output_limit([{"content": "中"*3000}], None), 9000)
        llm.base = "https://gateway.example"
        self.assertIsNone(llm._output_limit([], None))
        llm.cfg.set("max_tokens", 8192)
        self.assertEqual(llm._output_limit([], None), 8192)

    def test_regenerate_truncated_tools(self):
        self.enable_desktop()
        call = self.first + self.last + event({}, "tool_calls")
        self.responses.extend([call, self.first + event({}, "length"), call, event({"content":"完成"}, "stop")])
        self.assertEqual(self.agent.chat("记录"), "完成")
        self.assertEqual(self.calls, ["中文"])
        self.assertIn("复用", self.requests[-1]["messages"][-1]["content"])
        self.assertEqual(len(self.requests[2]["messages"]), len(self.requests[1]["messages"]) + 1)

    def test_truncated_reasoning_and_retry_limit(self):
        self.enable_desktop()
        events = []
        self.agent.on_event = lambda kind, data: events.append(kind)
        self.responses.extend([event({"reasoning_content":"尚未完成"}, "length")] * 3)
        self.assertIn("可继续", self.agent.chat("长任务"))
        self.assertEqual(events.count("recovering"), 2)
        self.assertIn("resume_available", events)
        self.assertEqual(len(self.requests), 3)
        self.assertFalse(self.calls)

    def test_length_respects_budget_and_filter(self):
        self.enable_desktop()
        self.agent.cfg["task_limits"] = {"budget": 1, "input": 1, "output": 1}
        self.responses.append(event({"content":"开头"}, "length"))
        self.assertIn("用量", self.agent.chat("预算"))
        self.agent.cfg["task_limits"] = {}
        self.responses.append(event({}, "content_filter"))
        self.assertIn("过滤", self.agent.chat("过滤"))
        self.assertEqual(len(self.requests), 2)

    def test_incomplete_response_never_runs_tools(self):
        for body in (self.first + self.last, self.first + event({}, "tool_calls"),
                     self.first + self.last + event({}, "length"),
                     self.first + self.last + 'data: {"error":"failed"}\n\n'):
            self.responses.append(body)
            self.assertIn("失败", self.agent.chat("测试"))
            self.assertFalse(self.calls)

    def test_invalid_nonstream_call(self):
        call = {"function": {"name": "record", "arguments": "[1]"}}
        with self.assertRaises(LLMError):
            self.llm._parse({"choices": [{"message": {"tool_calls": [call]}}]})

    def test_reasoning_stream_emits_thought_delta(self):
        self.responses.append(
            event({"reasoning_content": "先想"}, "reasoning")
            + event({"reasoning_content": "再答"})
            + event({"content": "答案"}, "stop")
            + "data: [DONE]\n\n")
        events = []
        self.agent.on_event = lambda k, v: events.append((k, v))
        self.assertEqual(self.agent.chat("测试"), "答案")
        thoughts = "".join(str(v) for k, v in events if k == "thought_delta")
        self.assertEqual(thoughts, "先想再答")

    def test_cache_across_tool_and_followup(self):
        import queue
        import tempfile
        from miniagent.memory import Memory
        from miniagent import usage

        def report(prompt, hit, output, finish=None):
            choices = [{"delta": {}, "finish_reason": finish}] if finish else []
            return "data: " + json.dumps({"choices": choices, "usage": {
                "prompt_tokens": prompt, "prompt_cache_hit_tokens": hit,
                "completion_tokens": output}}) + "\n\ndata: [DONE]\n\n"

        self.responses.extend([self.first + self.last + report(100, 0, 10, "tool_calls"),
                               event({"content": "完成", "reasoning_content": "ok"}, "stop")
                               + report(200, 150, 30),
                               event({"content": "继续"}) + report(700, 650, 40, "stop")])
        events = queue.Queue()
        with tempfile.TemporaryDirectory() as home, usage.track(events, "test"):
            self.agent.memory = Memory(home)
            self.agent.chat("工具测试")
            self.agent.chat("追问")
        self.assertEqual(len(self.requests), 3)
        for a, b in zip(self.requests, self.requests[1:]):
            self.assertEqual(a["messages"], b["messages"][:len(a["messages"])])
            self.assertEqual(a["tools"], b["tools"])
        self.assertEqual(events.qsize(), 3)
        stats = {}
        while not events.empty():
            kind, (sid, sample) = events.get()
            self.assertEqual((kind, sid), ("model_usage", "test"))
            self.assertIsNotNone(sample["first"])
            usage.accumulate(stats, sample)
        self.assertEqual(usage.display(stats)[0][:3], ("80", "80.0%", "1k"))

    def test_nonstream_usage_and_missing_cache(self):
        import queue
        from miniagent import usage
        events = queue.Queue()
        for extra in ({}, {"prompt_tokens_details": {"cached_tokens": 0}}):
            self.responses.append(json.dumps({"choices": [{"message": {"content": "ok"}}],
                "usage": dict(extra, prompt_tokens=10, completion_tokens=5)}))
        with usage.track(events, "sid"):
            for _ in range(2):
                self.llm.chat([], stream=False)
        stats = {}
        for expected in ("—", "0.0%"):
            sample = events.get_nowait()[1][1]
            self.assertIsNone(sample["first"])
            usage.accumulate(stats, sample)
            self.assertEqual(usage.display(stats)[0][1], expected)
        self.assertEqual(stats["eligible"], 10)
        self.assertEqual(stats["prompt"], 20)

    def test_probe_uses_same_connection_policy(self):
        from miniagent.onboarding import test_connection
        with patch("miniagent.llm.BaseLLM._open") as connect:
            config = {"api_base": "https://api.deepseek.com", "api_key": "offline"}
            self.assertTrue(test_connection(config)["ok"])
            self.assertEqual(connect.call_args[0][1], "https://api.deepseek.com/v1/models")

    def test_upload_has_expiration(self):
        import tempfile
        from miniagent.deepseek_api import upload_file
        with tempfile.TemporaryDirectory() as home, patch("miniagent.deepseek_api._open") as send:
            path = Path(home) / "example.txt"
            path.write_bytes(b"example")
            send.return_value.__enter__.return_value.read.return_value = b'{"id":"fake"}'
            upload_file({"api_base": "https://api.deepseek.com", "api_key": "offline"}, str(path))
            body = send.call_args[0][1].data
            self.assertIn(b'expires_after[anchor]"\r\n\r\ncreated_at', body)
            self.assertIn(b'expires_after[seconds]"\r\n\r\n86400', body)

    def test_deepseek_host_goes_direct(self):
        from miniagent.llm import BaseLLM
        self.assertTrue(BaseLLM._direct_host("https://api.deepseek.com/v1/chat/completions"))
        self.assertTrue(BaseLLM._direct_host("https://deepseek.com/v1"))
        self.assertFalse(BaseLLM._direct_host("https://api.openai.com/v1/chat/completions"))
        self.assertFalse(BaseLLM._direct_host("https://api.deepseek.com.evil.example/v1"))
        self.assertFalse(BaseLLM._direct_host("https://example.com/?u=deepseek.com"))

    def test_retry_when_connection_closed(self):
        attempts = []

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_POST(self):
                self.rfile.read(int(self.headers["Content-Length"]))
                attempts.append(1)
                if len(attempts) == 1:
                    self.close_connection = True
                    try:
                        self.connection.close()
                    except Exception:
                        pass
                    return
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.end_headers()
                self.wfile.write((event({"content": "重试成功"}, "stop")
                                  + "data: [DONE]\n\n").encode("utf-8"))

        server = HTTPServer(("127.0.0.1", 0), Handler)
        self.addCleanup(server.server_close)
        threading.Thread(target=server.serve_forever, args=(0.03,), daemon=True).start()
        self.addCleanup(server.shutdown)
        llm = OpenAICompatLLM({"api_base": "http://127.0.0.1:%d" % server.server_port,
                               "api_key": "local-test", "model": "local", "timeout": 3})
        with patch("miniagent.llm.time.sleep"):
            resp = llm.chat([{"role": "user", "content": "hi"}], stream=True)
        self.assertEqual(len(attempts), 2)
        self.assertEqual(resp.content, "重试成功")

    def test_reasoning_effort_payload(self):
        self.responses.append(event({"content": "好"}, "stop") + "data: [DONE]\n\n")
        self.llm.cfg["reasoning_effort"] = "max"
        self.agent.chat("测试")
        self.assertEqual(self.requests[-1].get("reasoning_effort"), "max")
        self.assertNotIn("thinking", self.requests[-1])
        self.responses.append(event({"content": "好"}, "stop") + "data: [DONE]\n\n")
        self.llm.cfg["reasoning_effort"] = "off"
        self.agent.chat("测试")
        self.assertEqual(self.requests[-1].get("reasoning_effort"), "none")
        self.assertNotIn("thinking", self.requests[-1])
        self.responses.append(event({"content": "好"}, "stop") + "data: [DONE]\n\n")
        self.llm.cfg["reasoning_effort"] = "high"
        self.agent.chat("测试")
        self.assertEqual(self.requests[-1].get("reasoning_effort"), "high")
        self.responses.append(event({"content": "好"}, "stop") + "data: [DONE]\n\n")
        self.llm.cfg["reasoning_effort"] = ""
        self.agent.chat("测试")
        self.assertNotIn("reasoning_effort", self.requests[-1])
        self.assertNotIn("thinking", self.requests[-1])
