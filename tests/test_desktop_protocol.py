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
            self.assertEqual(connect.call_args[0][1], "https://api.deepseek.com/models")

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
