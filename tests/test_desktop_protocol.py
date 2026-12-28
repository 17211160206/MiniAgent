"""用本机临时接口验证多轮请求、流式分片和异常中断。"""
import json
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
        self.assertEqual(result["tool_call_id"], "test-1")
        self.assertEqual(result["content"], "收到")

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
