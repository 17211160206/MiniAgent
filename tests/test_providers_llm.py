# -*- coding: utf-8 -*-
"""多供应商 / Anthropic LLM 单测：不联网、不写真实用户目录、不 import desktop。

运行： python -m unittest discover -s tests -p "test_providers_llm.py"
"""

from __future__ import annotations

import io
import json
import os
import shutil
import sys
import tempfile
import unittest
import urllib.error

from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from miniagent import onboarding as ob  # noqa: E402
from miniagent import usage  # noqa: E402
from miniagent.config import ENV_MAP, Config  # noqa: E402
from miniagent.llm import (  # noqa: E402
    AnthropicLLM, BaseLLM, LLMError, OpenAICompatLLM, create_llm,
)
from miniagent.models import ModelRegistry  # noqa: E402


class _FakeResponse(object):
    """非流式 / 流式共用的假响应：支持 read、迭代与 close。"""

    def __init__(self, body):
        if isinstance(body, bytes):
            raw = body
        else:
            raw = json.dumps(body, ensure_ascii=False).encode("utf-8")
        self._buf = io.BytesIO(raw)
        self.closed = False

    def read(self, n=-1):
        return self._buf.read(n)

    def __iter__(self):
        return iter(self._buf)

    def close(self):
        self.closed = True


def _sse(events):
    lines = []
    for etype, data in events:
        lines.append("event: %s" % etype)
        lines.append("data: %s" % json.dumps(data, ensure_ascii=False))
        lines.append("")
    return ("\n".join(lines) + "\n").encode("utf-8")


class _Events(object):
    def __init__(self):
        self.items = []

    def put(self, item):
        self.items.append(item)


def _anthropic_cfg(**extra):
    data = {
        "provider": "anthropic",
        "model": "claude-3-5-sonnet",
        "api_base": "https://api.anthropic.com",
        "api_key": "sk-ant-test",
        "max_tokens": 1024,
        "temperature": 0.2,
    }
    data.update(extra)
    return Config(data)


class TestAnthropicHeadersAndPayload(unittest.TestCase):
    def test_headers(self):
        llm = AnthropicLLM(_anthropic_cfg())
        headers = llm._headers()
        self.assertEqual(headers["Content-Type"], "application/json")
        self.assertEqual(headers["x-api-key"], "sk-ant-test")
        self.assertEqual(headers["anthropic-version"], "2023-06-01")

    def test_base_autocompleted(self):
        cfg = Config({"provider": "anthropic", "model": "claude-3",
                      "api_base": "https://api.anthropic.com", "api_key": "k"})
        self.assertEqual(AnthropicLLM(cfg).base, "https://api.anthropic.com/v1")
        cfg2 = Config({"provider": "anthropic", "model": "claude-3",
                       "api_base": "https://api.anthropic.com/v1", "api_key": "k"})
        self.assertEqual(AnthropicLLM(cfg2).base, "https://api.anthropic.com/v1")
        cfg3 = Config({"provider": "anthropic", "model": "claude-3",
                       "api_base": "", "api_key": "k"})
        self.assertEqual(AnthropicLLM(cfg3).base, "https://api.anthropic.com/v1")

    def test_create_llm_anthropic(self):
        cfg = Config({"provider": "anthropic", "model": "claude-3",
                      "api_base": "https://api.anthropic.com", "api_key": "k"})
        self.assertIsInstance(create_llm(cfg), AnthropicLLM)
        cfg_alias = Config({"provider": "claude", "model": "claude-3",
                            "api_base": "https://api.anthropic.com", "api_key": "k"})
        self.assertIsInstance(create_llm(cfg_alias), AnthropicLLM)

    def test_non_stream_payload_text_and_tool_use(self):
        cfg = _anthropic_cfg(reasoning_effort="high")
        llm = AnthropicLLM(cfg)
        captured = {}

        def fake_post(url, payload, headers, stream=False):
            captured["url"] = url
            captured["payload"] = payload
            captured["headers"] = headers
            captured["stream"] = stream
            return _FakeResponse({
                "id": "msg_1",
                "type": "message",
                "role": "assistant",
                "content": [
                    {"type": "text", "text": "好的"},
                    {"type": "tool_use", "id": "toolu_1", "name": "read_file",
                     "input": {"path": "a.txt"}},
                ],
                "stop_reason": "tool_use",
                "usage": {"input_tokens": 10, "output_tokens": 5},
            })

        llm._post_json = fake_post
        messages = [
            {"role": "system", "content": "你是助手"},
            {"role": "user", "content": "读一下 a.txt"},
        ]
        tools = [{
            "type": "function",
            "function": {"name": "read_file", "description": "读文件",
                         "parameters": {"type": "object",
                                        "properties": {"path": {"type": "string"}}}},
        }]
        resp = llm.chat(messages, tools=tools, stream=False, title=True)

        self.assertEqual(captured["url"], "https://api.anthropic.com/v1/messages")
        self.assertFalse(captured["stream"])
        payload = captured["payload"]
        self.assertEqual(payload["model"], "claude-3-5-sonnet")
        self.assertEqual(payload["max_tokens"], 1024)
        self.assertAlmostEqual(payload["temperature"], 0.2)
        self.assertFalse(payload["stream"])
        self.assertEqual(payload["system"], "你是助手")
        self.assertEqual(payload["messages"],
                         [{"role": "user", "content": [{"type": "text", "text": "读一下 a.txt"}]}])
        self.assertEqual(payload["tools"][0]["name"], "read_file")
        self.assertEqual(payload["tools"][0]["input_schema"]["type"], "object")
        self.assertNotIn("title", payload)
        self.assertNotIn("reasoning_effort", payload)
        self.assertEqual(captured["headers"]["x-api-key"], "sk-ant-test")
        self.assertEqual(captured["headers"]["anthropic-version"], "2023-06-01")

        self.assertEqual(resp.content, "好的")
        self.assertEqual(resp.finish_reason, "tool_use")
        self.assertEqual(len(resp.tool_calls), 1)
        call = resp.tool_calls[0]
        self.assertEqual(call.name, "read_file")
        self.assertEqual(call.arguments, {"path": "a.txt"})
        self.assertEqual(call.id, "toolu_1")
        self.assertEqual(json.loads(call.raw_arguments), {"path": "a.txt"})

    def test_non_stream_max_tokens_raises(self):
        llm = AnthropicLLM(_anthropic_cfg())
        llm._post_json = lambda url, payload, headers, stream=False: _FakeResponse({
            "content": [{"type": "text", "text": "半截"}],
            "stop_reason": "max_tokens",
            "usage": {"input_tokens": 1, "output_tokens": 1},
        })
        with self.assertRaises(LLMError) as ctx:
            llm.chat([{"role": "user", "content": "hi"}])
        self.assertIn("截断", str(ctx.exception))

    def test_non_stream_error_body_raises(self):
        llm = AnthropicLLM(_anthropic_cfg())
        llm._post_json = lambda url, payload, headers, stream=False: _FakeResponse({
            "type": "error",
            "error": {"type": "invalid_request_error", "message": "bad request"},
        })
        with self.assertRaises(LLMError) as ctx:
            llm.chat([{"role": "user", "content": "hi"}])
        self.assertIn("模型服务返回错误", str(ctx.exception))


class TestAnthropicStream(unittest.TestCase):
    def _llm_with_sse(self, events, captured=None):
        llm = AnthropicLLM(_anthropic_cfg())

        def fake_post(url, payload, headers, stream=False):
            if captured is not None:
                captured["url"] = url
                captured["payload"] = payload
                captured["stream"] = stream
            return io.BytesIO(_sse(events))

        llm._post_json = fake_post
        return llm

    def test_stream_text_tool_usage_and_stop(self):
        events = [
            ("message_start", {"type": "message_start",
                               "message": {"usage": {"input_tokens": 12,
                                                     "cache_creation_input_tokens": 2, "cache_read_input_tokens": 3}}}),
            ("ping", {"type": "ping"}),
            ("content_block_start", {"type": "content_block_start", "index": 0,
                                     "content_block": {"type": "text", "text": ""}}),
            ("content_block_delta", {"type": "content_block_delta", "index": 0,
                                     "delta": {"type": "text_delta", "text": "你"}}),
            ("content_block_delta", {"type": "content_block_delta", "index": 0,
                                     "delta": {"type": "text_delta", "text": "好"}}),
            ("content_block_stop", {"type": "content_block_stop", "index": 0}),
            ("content_block_start", {"type": "content_block_start", "index": 1,
                                     "content_block": {"type": "tool_use",
                                                       "id": "toolu_abc",
                                                       "name": "read_file", "input": {}}}),
            ("content_block_delta", {"type": "content_block_delta", "index": 1,
                                     "delta": {"type": "input_json_delta",
                                               "partial_json": "{\"path\": "}}),
            ("content_block_delta", {"type": "content_block_delta", "index": 1,
                                     "delta": {"type": "input_json_delta",
                                               "partial_json": "\"a.txt\"}"}}),
            ("content_block_stop", {"type": "content_block_stop", "index": 1}),
            ("message_delta", {"type": "message_delta",
                               "delta": {"stop_reason": "tool_use"},
                               "usage": {"output_tokens": 20}}),
            ("message_stop", {"type": "message_stop"}),
        ]
        captured = {}
        llm = self._llm_with_sse(events, captured)
        deltas = []
        events_box = _Events()
        with usage.track(events_box, "sid-1"):
            resp = llm.chat([{"role": "user", "content": "hi"}], stream=True,
                            on_delta=deltas.append)

        self.assertTrue(captured["stream"])
        self.assertEqual(captured["url"], "https://api.anthropic.com/v1/messages")
        self.assertEqual(deltas, ["你", "好"])
        self.assertEqual(resp.content, "你好")
        self.assertEqual(resp.finish_reason, "tool_use")
        self.assertEqual(len(resp.tool_calls), 1)
        call = resp.tool_calls[0]
        self.assertEqual(call.id, "toolu_abc")
        self.assertEqual(call.name, "read_file")
        self.assertEqual(call.arguments, {"path": "a.txt"})
        self.assertEqual(call.raw_arguments, "{\"path\": \"a.txt\"}")

        self.assertEqual(len(events_box.items), 1)
        kind, payload = events_box.items[0]
        self.assertEqual(kind, "model_usage")
        sid, sample = payload
        self.assertEqual(sid, "sid-1")
        self.assertEqual(sample["prompt"], 17)
        self.assertEqual(sample["output"], 20)
        self.assertEqual(sample["hit"], 3)

    def test_stream_without_message_stop_raises(self):
        events = [
            ("message_start", {"type": "message_start",
                               "message": {"usage": {"input_tokens": 1}}}),
            ("content_block_start", {"type": "content_block_start", "index": 0,
                                     "content_block": {"type": "text", "text": ""}}),
            ("content_block_delta", {"type": "content_block_delta", "index": 0,
                                     "delta": {"type": "text_delta", "text": "半截"}}),
        ]
        llm = self._llm_with_sse(events)
        with self.assertRaises(LLMError) as ctx:
            llm.chat([{"role": "user", "content": "hi"}], stream=True)
        self.assertIn("模型回复不完整", str(ctx.exception))

    def test_stream_max_tokens_raises(self):
        events = [
            ("message_start", {"type": "message_start",
                               "message": {"usage": {"input_tokens": 1}}}),
            ("content_block_start", {"type": "content_block_start", "index": 0,
                                     "content_block": {"type": "text", "text": ""}}),
            ("content_block_delta", {"type": "content_block_delta", "index": 0,
                                     "delta": {"type": "text_delta", "text": "半截"}}),
            ("message_delta", {"type": "message_delta",
                               "delta": {"stop_reason": "max_tokens"},
                               "usage": {"output_tokens": 9}}),
            ("message_stop", {"type": "message_stop"}),
        ]
        llm = self._llm_with_sse(events)
        with self.assertRaises(LLMError) as ctx:
            llm.chat([{"role": "user", "content": "hi"}], stream=True)
        self.assertIn("截断", str(ctx.exception))

    def test_stream_bad_tool_json_raises(self):
        events = [
            ("message_start", {"type": "message_start",
                               "message": {"usage": {"input_tokens": 1}}}),
            ("content_block_start", {"type": "content_block_start", "index": 0,
                                     "content_block": {"type": "tool_use",
                                                       "id": "toolu_1",
                                                       "name": "read_file", "input": {}}}),
            ("content_block_delta", {"type": "content_block_delta", "index": 0,
                                     "delta": {"type": "input_json_delta",
                                               "partial_json": "{bad"}}),
            ("message_delta", {"type": "message_delta",
                               "delta": {"stop_reason": "tool_use"},
                               "usage": {"output_tokens": 5}}),
            ("message_stop", {"type": "message_stop"}),
        ]
        llm = self._llm_with_sse(events)
        with self.assertRaises(LLMError) as ctx:
            llm.chat([{"role": "user", "content": "hi"}], stream=True)
        self.assertIn("工具参数不完整", str(ctx.exception))

    def test_stream_error_event_raises(self):
        events = [
            ("error", {"type": "error",
                       "error": {"type": "overloaded_error", "message": "Overloaded"}}),
        ]
        llm = self._llm_with_sse(events)
        with self.assertRaises(LLMError) as ctx:
            llm.chat([{"role": "user", "content": "hi"}], stream=True)
        self.assertIn("模型服务返回错误", str(ctx.exception))

    def test_stream_thinking_and_tool_start_text(self):
        events = [
            ("message_start", {"type": "message_start",
                               "message": {"usage": {"input_tokens": 2, "output_tokens": 0}}}),
            ("content_block_start", {"type": "content_block_start", "index": 0,
                                     "content_block": {"type": "thinking", "thinking": ""}}),
            ("content_block_delta", {"type": "content_block_delta", "index": 0,
                                     "delta": {"type": "thinking_delta",
                                               "thinking": "先想想"}}),
            ("content_block_start", {"type": "content_block_start", "index": 1,
                                     "content_block": {"type": "text", "text": "开头"}}),
            ("message_delta", {"type": "message_delta",
                               "delta": {"stop_reason": "end_turn"},
                               "usage": {"output_tokens": 4}}),
            ("message_stop", {"type": "message_stop"}),
        ]
        thoughts = []
        llm = self._llm_with_sse(events)
        resp = llm.chat([{"role": "user", "content": "hi"}], stream=True,
                        on_reasoning=thoughts.append)
        self.assertEqual(thoughts, ["先想想"])
        self.assertEqual(resp.content, "开头")
        self.assertEqual(resp.reasoning_content, "先想想")
        self.assertEqual(resp.finish_reason, "end_turn")


class TestConvertMessages(unittest.TestCase):
    def test_system_and_tool_merge(self):
        messages = [
            {"role": "system", "content": "S1"},
            {"role": "system", "content": [{"type": "text", "text": "S2"}]},
            {"role": "user", "content": "hi"},
            {"role": "assistant", "content": None, "tool_calls": [
                {"id": "call_1", "type": "function",
                 "function": {"name": "read_file", "arguments": "{\"path\": \"a.txt\"}"}},
                {"id": "call_2", "type": "function",
                 "function": {"name": "broken", "arguments": "not json"}},
            ]},
            {"role": "tool", "tool_call_id": "call_1", "content": "R1"},
            {"role": "tool", "tool_call_id": "call_2", "content": "R2"},
            {"role": "user", "content": "继续"},
        ]
        system_text, out = AnthropicLLM._convert_messages(messages)
        self.assertEqual(system_text, "S1\nS2")
        self.assertEqual([m["role"] for m in out], ["user", "assistant", "user"])

        self.assertEqual(out[0]["content"], [{"type": "text", "text": "hi"}])
        assistant_blocks = out[1]["content"]
        self.assertEqual(len(assistant_blocks), 2)
        self.assertEqual(assistant_blocks[0]["type"], "tool_use")
        self.assertEqual(assistant_blocks[0]["id"], "call_1")
        self.assertEqual(assistant_blocks[0]["input"], {"path": "a.txt"})
        self.assertEqual(assistant_blocks[1]["id"], "call_2")
        self.assertEqual(assistant_blocks[1]["name"], "broken")
        self.assertEqual(assistant_blocks[1]["input"], {})

        user_blocks = out[2]["content"]
        self.assertEqual(len(user_blocks), 3)
        self.assertEqual(user_blocks[0],
                         {"type": "tool_result", "tool_use_id": "call_1", "content": "R1"})
        self.assertEqual(user_blocks[1],
                         {"type": "tool_result", "tool_use_id": "call_2", "content": "R2"})
        self.assertEqual(user_blocks[2], {"type": "text", "text": "继续"})

    def test_multimodal_images(self):
        messages = [{
            "role": "user",
            "content": [
                {"type": "text", "text": "看图"},
                {"type": "image_url",
                 "image_url": {"url": "data:image/png;base64,AAAA"}},
                {"type": "image_url",
                 "image_url": {"url": "https://example.com/a.png"}},
            ],
        }]
        _, out = AnthropicLLM._convert_messages(messages)
        blocks = out[0]["content"]
        self.assertEqual(blocks[0], {"type": "text", "text": "看图"})
        self.assertEqual(blocks[1], {
            "type": "image",
            "source": {"type": "base64", "media_type": "image/png", "data": "AAAA"},
        })
        self.assertEqual(blocks[2], {
            "type": "image",
            "source": {"type": "url", "url": "https://example.com/a.png"},
        })

    def test_consecutive_user_merge_and_leading_assistant(self):
        _, out = AnthropicLLM._convert_messages([
            {"role": "user", "content": "a"},
            {"role": "user", "content": "b"},
        ])
        self.assertEqual(len(out), 1)
        self.assertEqual(out[0]["role"], "user")
        self.assertEqual(out[0]["content"], [
            {"type": "text", "text": "a"},
            {"type": "text", "text": "b"},
        ])

        _, out2 = AnthropicLLM._convert_messages([
            {"role": "assistant", "content": "I am ready"},
            {"role": "user", "content": "do it"},
        ])
        self.assertEqual([m["role"] for m in out2], ["user", "assistant", "user"])
        self.assertEqual(out2[0]["content"], [{"type": "text", "text": "（继续）"}])

    def test_empty_message_skipped_and_assistant_list_content(self):
        _, out = AnthropicLLM._convert_messages([
            {"role": "user", "content": ""},
            {"role": "user", "content": "ok"},
            {"role": "assistant",
             "content": [{"type": "text", "text": "准备调用"}],
             "tool_calls": [{"id": "call_x", "type": "function",
                             "function": {"name": "get_time", "arguments": ""}}]},
        ])
        self.assertEqual([m["role"] for m in out], ["user", "assistant"])
        self.assertEqual(out[0]["content"], [{"type": "text", "text": "ok"}])
        blocks = out[1]["content"]
        self.assertEqual(blocks[0], {"type": "text", "text": "准备调用"})
        self.assertEqual(blocks[1]["type"], "tool_use")
        self.assertEqual(blocks[1]["id"], "call_x")
        self.assertEqual(blocks[1]["name"], "get_time")
        self.assertEqual(blocks[1]["input"], {})


class TestOpenAIReasoningEffort(unittest.TestCase):
    def _run(self, base, effort):
        cfg = Config({"provider": "openai_compat", "model": "m",
                      "api_base": base, "api_key": "k", "reasoning_effort": effort})
        llm = OpenAICompatLLM(cfg)
        captured = {}

        def fake_post(url, payload, headers, stream=False):
            captured["payload"] = payload
            return _FakeResponse({
                "choices": [{"message": {"content": "ok"}, "finish_reason": "stop"}],
            })

        llm._post_json = fake_post
        llm.chat([{"role": "user", "content": "hi"}])
        return captured["payload"]

    def test_non_deepseek_filters_deepseek_only_values(self):
        base = "https://api.openai.com/v1"
        for effort in ("none", "max", "off", ""):
            payload = self._run(base, effort)
            self.assertNotIn("reasoning_effort", payload, effort)
        for effort in ("low", "medium", "high"):
            payload = self._run(base, effort)
            self.assertEqual(payload.get("reasoning_effort"), effort)

    def test_deepseek_keeps_original_values(self):
        base = "https://api.deepseek.com/v1"
        self.assertEqual(self._run(base, "none").get("reasoning_effort"), "none")
        self.assertEqual(self._run(base, "off").get("reasoning_effort"), "none")
        self.assertEqual(self._run(base, "max").get("reasoning_effort"), "max")
        self.assertEqual(self._run(base, "high").get("reasoning_effort"), "high")


class TestProviderRegistry(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="miniagent_providers_")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.path = os.path.join(self.tmp, "config.json")
        self._env = {}
        for key in ENV_MAP:
            self._env[key] = os.environ.pop(key, None)
        self.addCleanup(self._restore_env)

    def _restore_env(self):
        for key, value in self._env.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value

    def _registry(self, data=None):
        cfg = Config(data or {"provider": "mock", "model": "演示模式",
                              "api_base": "", "api_key": ""}, path=self.path)
        return cfg, ModelRegistry(cfg, config_path=self.path)

    def test_deleting_provider_preserves_selection_and_removes_credentials(self):
        cfg, reg = self._registry()
        for pid in ("alpha", "beta", "gamma"):
            reg.upsert_provider(dict(id=pid, type="openai", name=pid, api_key="secret"))
            reg.upsert(dict(id=pid, provider_id=pid, model=pid))
        reg.set_active("gamma")
        reg.remove_provider("beta")
        self.assertEqual(reg.active_id(), "gamma")
        reg.remove_provider("alpha")
        if "default" in reg.ids():
            reg.remove("default")
        reg.remove_provider("gamma")
        self.assertFalse(cfg.get("api_key"))
        self.assertEqual(cfg.get("provider"), "mock")

    def test_legacy_and_environment_changes_dont_reuse_key(self):
        from unittest.mock import patch
        from miniagent.onboarding import apply_setup
        old = {"provider": "openai_compat", "model": "model", "api_key": "saved",
               "api_base": "https://one.invalid/v1"}
        new = "https://two.invalid/v1"
        with patch.dict(os.environ, {"MINIAGENT_API_BASE": new, "MINIAGENT_API_KEY": ""}):
            self.assertFalse(Config(old).get("api_key"))
        cfg, reg = self._registry(old)
        self.assertFalse(apply_setup(cfg, {"api_base": new})["ok"])
        self.assertEqual(cfg.get("api_base"), old["api_base"])
        self.assertFalse(reg.upsert(dict(id="default", provider="openai_compat",
                                         model="model", api_base=new))["ok"])
        self.assertEqual(reg.active()["api_base"], old["api_base"])

    def test_redirect_drops_credentials(self):
        from miniagent.util import api_request
        import urllib.request
        for header in ("Authorization", "x-api-key"):
            req = api_request("https://one.invalid", {header: "secret"})
            self.assertIn("secret", dict(req.header_items()).values())
            nxt = urllib.request.HTTPRedirectHandler().redirect_request(
                req, None, 302, "", {}, "https://two.invalid")
            self.assertNotIn("secret", dict(nxt.header_items()).values())

    def test_key_bound_to_endpoint(self):
        from unittest.mock import patch
        from miniagent.llm import OpenAICompatLLM
        cfg, reg = self._registry()
        p = dict(id="first", name="first", type="openai", api_base="https://one.invalid/v1")
        self.assertTrue(reg.upsert_provider(dict(p, api_key="original"))["ok"])
        self.assertTrue(reg.upsert_provider(dict(p, api_base=p["api_base"] + "/"))["ok"])
        for base in ("https://two.invalid/v1", "http://one.invalid/v1", "https://one.invalid/other"):
            self.assertFalse(reg.upsert_provider(dict(p, api_base=base))["ok"])
        self.assertEqual(reg.get_provider("first")["api_key"], "original")
        self.assertTrue(reg.upsert_provider(dict(p, api_base=base, api_key="new"))["ok"])
        self.assertEqual(reg.get_provider("first")["api_key"], "new")
        with patch.dict(os.environ, {"OPENAI_API_KEY": "env-test"}):
            self.assertFalse(OpenAICompatLLM({"api_base": base}).api_key)
            self.assertEqual(OpenAICompatLLM({"api_base": "https://api.openai.com"}).api_key, "env-test")

    def test_provider_crud_and_model_inheritance(self):
        cfg, reg = self._registry()
        self.assertEqual(reg.providers(), [])
        self.assertEqual(reg.get_provider("missing"), None)

        r = reg.upsert_provider({"name": "Anthropic 官方", "type": "anthropic",
                                 "api_base": "", "api_key": "sk-ant-1"})
        self.assertTrue(r["ok"], r)
        prov = r["provider"]
        self.assertTrue(prov["id"])
        self.assertEqual(prov["type"], "anthropic")
        self.assertEqual(prov["api_base"], "https://api.anthropic.com")
        self.assertTrue(prov["enabled"])
        ants = prov["id"]
        self.assertEqual(reg.get_provider(ants)["api_key"], "sk-ant-1")

        r2 = reg.upsert_provider({"name": "My Provider", "type": "openai_compat",
                                  "api_base": "", "api_key": "sk-oai"})
        self.assertTrue(r2["ok"], r2)
        self.assertEqual(r2["provider"]["type"], "openai")
        self.assertEqual(r2["provider"]["api_base"], "https://api.openai.com/v1")
        self.assertEqual(r2["provider"]["id"], "my-provider")

        r_dup = reg.upsert_provider({"name": "My Provider", "type": "openai",
                                     "api_key": "k2"})
        self.assertTrue(r_dup["ok"], r_dup)
        self.assertEqual(r_dup["provider"]["id"], "my-provider-2")

        r_custom = reg.upsert_provider({"id": "custom_p", "name": "Custom",
                                        "type": "anthropic", "api_key": "kc"})
        self.assertTrue(r_custom["ok"])
        self.assertEqual(r_custom["provider"]["id"], "custom_p")

        r_cn = reg.upsert_provider({"name": "供应商", "type": "openai", "api_key": "k"})
        self.assertTrue(r_cn["ok"])
        self.assertTrue(r_cn["provider"]["id"].startswith("p_"), r_cn["provider"]["id"])

        # 编辑：api_key 留空保留原 Key；enabled 省略保留原值
        r_edit = reg.upsert_provider({"id": ants, "name": "Anthropic 主账号",
                                      "type": "anthropic", "api_base": "",
                                      "api_key": "   "})
        self.assertTrue(r_edit["ok"], r_edit)
        edited = reg.get_provider(ants)
        self.assertEqual(edited["api_key"], "sk-ant-1")
        self.assertEqual(edited["name"], "Anthropic 主账号")
        self.assertEqual(edited["api_base"], "https://api.anthropic.com")

        for bad in (
            {"name": "", "type": "anthropic"},
            {"name": "x" * 41, "type": "anthropic"},
            {"name": "B", "type": "unknown"},
            {"name": "B", "type": "openai", "api_base": "ftp://x"},
        ):
            self.assertFalse(reg.upsert_provider(bad)["ok"], bad)

        # 模型挂在供应商下：继承协议 / 地址 / Key，models 存储态不重复落 Key
        r_model = reg.upsert({"id": "claude", "provider_id": ants,
                              "model": "claude-3-5-sonnet", "label": ""})
        self.assertTrue(r_model["ok"], r_model)
        entry = reg.get("claude")
        self.assertEqual(entry["provider"], "anthropic")
        self.assertEqual(entry["provider_type"], "anthropic")
        self.assertEqual(entry["api_base"], "https://api.anthropic.com")
        self.assertEqual(entry["api_key"], "sk-ant-1")
        self.assertEqual(entry["provider_name"], "Anthropic 主账号")
        self.assertEqual(entry["provider_id"], ants)
        self.assertEqual(entry["label"], "claude-3-5-sonnet")

        stored = [e for e in reg.entries() if e["id"] == "claude"][0]
        self.assertEqual(stored["provider_id"], ants)
        self.assertEqual(stored["api_key"], "")

        pub = [m for m in reg.catalog()["models"] if m["id"] == "claude"][0]
        self.assertEqual(pub["provider"], "anthropic")
        self.assertEqual(pub["provider_id"], ants)
        self.assertEqual(pub["provider_name"], "Anthropic 主账号")
        self.assertTrue(pub["has_key"])
        self.assertNotIn("api_key", pub)
        groups = {g["provider"]: g for g in reg.catalog()["providers"]}
        self.assertIn("anthropic", groups)
        self.assertIn("claude", [m["id"] for m in groups["anthropic"]["models"]])

        # 切换到引用供应商的模型：顶层标量同步为解析后的值
        r_active = reg.set_active("claude")
        self.assertTrue(r_active["ok"])
        self.assertEqual(cfg.get("provider"), "anthropic")
        self.assertEqual(cfg.get("model"), "claude-3-5-sonnet")
        self.assertEqual(cfg.get("api_base"), "https://api.anthropic.com")
        self.assertEqual(cfg.get("api_key"), "sk-ant-1")

        llm = create_llm(reg.resolve())
        self.assertIsInstance(llm, AnthropicLLM)
        self.assertEqual(llm.base, "https://api.anthropic.com/v1")
        self.assertEqual(llm.api_key, "sk-ant-1")

        # 编辑被激活模型引用的供应商：顶层标量同步更新
        r_sync = reg.upsert_provider({"id": ants, "name": "Anthropic 主账号",
                                      "type": "anthropic", "api_key": "sk-ant-2"})
        self.assertTrue(r_sync["ok"])
        self.assertEqual(cfg.get("api_key"), "sk-ant-2")
        self.assertEqual(reg.resolve().get("api_key"), "sk-ant-2")

        # 落盘在临时目录，且 providers 写入配置
        self.assertTrue(os.path.isfile(self.path))
        with open(self.path, "r", encoding="utf-8") as f:
            saved = json.load(f)
        self.assertTrue(any(p["id"] == ants for p in saved.get("providers", [])))

    def test_model_under_openai_provider(self):
        cfg, reg = self._registry()
        p = reg.upsert_provider({"id": "oai", "name": "OpenAI", "type": "openai",
                                 "api_key": "sk-oai"})["provider"]
        r = reg.upsert({"id": "gpt", "provider_id": p["id"],
                        "model": "gpt-4o", "label": "GPT-4o"})
        self.assertTrue(r["ok"], r)
        entry = reg.get("gpt")
        self.assertEqual(entry["provider"], "openai_compat")
        self.assertEqual(entry["provider_type"], "openai")
        self.assertEqual(entry["api_base"], "https://api.openai.com/v1")
        self.assertEqual(entry["api_key"], "sk-oai")
        self.assertEqual(entry["provider_name"], "OpenAI")
        r_active = reg.set_active("gpt")
        self.assertTrue(r_active["ok"])
        self.assertEqual(cfg.get("provider"), "openai_compat")
        llm = create_llm(reg.resolve())
        self.assertIsInstance(llm, OpenAICompatLLM)
        self.assertEqual(llm.api_key, "sk-oai")

    def test_provider_id_validation(self):
        cfg, reg = self._registry()
        p = reg.upsert_provider({"id": "ant", "name": "Anthropic",
                                 "type": "anthropic", "api_key": "k"})["provider"]
        self.assertFalse(reg.upsert({"id": "bad id", "provider_id": p["id"],
                                     "model": "m"})["ok"])
        self.assertFalse(reg.upsert({"id": "m1", "provider_id": "bad id!",
                                     "model": "m"})["ok"])
        self.assertFalse(reg.upsert({"id": "m2", "provider_id": p["id"],
                                     "model": ""})["ok"])
        # provider_id 不存在时解析为空 base（不可用）
        self.assertTrue(reg.upsert({"id": "ghost", "provider_id": "nope",
                                    "model": "m"})["ok"])
        ghost = reg.get("ghost")
        self.assertEqual(ghost["api_base"], "")
        self.assertEqual(ghost["api_key"], "")

    def test_remove_provider_removes_models_and_keeps_active(self):
        cfg, reg = self._registry()
        reg.upsert_provider({"id": "ant", "name": "Anthropic",
                             "type": "anthropic", "api_key": "sk-a"})
        reg.upsert_provider({"id": "oai", "name": "OpenAI",
                             "type": "openai", "api_key": "sk-o"})
        reg.upsert({"id": "claude", "provider_id": "ant", "model": "claude-x"})
        reg.upsert({"id": "gpt", "provider_id": "oai", "model": "gpt-4o"})
        reg.set_active("claude")
        r = reg.remove_provider("ant")
        self.assertTrue(r["ok"], r)
        self.assertIsNone(reg.get_provider("ant"))
        self.assertIsNone(reg.get("claude"))
        self.assertIsNotNone(reg.get("gpt"))
        self.assertTrue(reg.active_id())
        self.assertIsNotNone(reg.active())
        self.assertNotEqual(reg.active_id(), "claude")
        self.assertFalse(reg.remove_provider("missing")["ok"])

    def test_remove_provider_fallback_when_no_models_left(self):
        data = {
            "provider": "mock",
            "model": "",
            "api_base": "",
            "api_key": "",
            "providers": [{"id": "ant", "name": "Anthropic",
                           "type": "anthropic", "api_key": "sk-a"}],
            "models": [{"id": "claude", "provider_id": "ant", "model": "claude-x"}],
            "active_model": "claude",
        }
        cfg = Config(data, path=self.path)
        reg = ModelRegistry(cfg, config_path=self.path)
        self.assertEqual(reg.active_id(), "claude")
        r = reg.remove_provider("ant")
        self.assertTrue(r["ok"], r)
        self.assertTrue(reg.active_id())
        active = reg.active()
        self.assertIsNotNone(active)
        self.assertEqual(reg.catalog()["count"], 1)
        self.assertEqual(cfg.get("providers"), [])

    def test_legacy_config_unchanged(self):
        cfg, reg = self._registry()
        self.assertEqual(reg.providers(), [])
        cat = reg.catalog()
        self.assertEqual(cat["count"], 1)
        model = cat["models"][0]
        self.assertEqual(model["id"], "default")
        self.assertEqual(model["provider"], "mock")
        self.assertEqual(model["provider_id"], "")
        self.assertIn("provider_name", model)
        self.assertEqual(reg.active_id(), "default")
        self.assertEqual(reg.active()["provider"], "mock")

    def test_legacy_models_list_without_provider_id(self):
        data = {
            "provider": "mock",
            "model": "演示模式",
            "api_base": "",
            "api_key": "",
            "models": [
                {"id": "cloud", "label": "云端", "provider": "deepseek",
                 "model": "deepseek-chat",
                 "api_base": "https://api.deepseek.com/v1", "api_key": "SECRET-123"},
                {"id": "local", "label": "本地", "provider": "ollama",
                 "model": "qwen2.5:7b", "api_base": "http://127.0.0.1:11434"},
            ],
            "active_model": "local",
        }
        cfg = Config(data, path=self.path)
        reg = ModelRegistry(cfg, config_path=self.path)
        cloud = reg.get("cloud")
        self.assertEqual(cloud["provider"], "openai_compat")
        self.assertEqual(cloud["api_key"], "SECRET-123")
        self.assertEqual(cloud["provider_name"], "DeepSeek")
        self.assertEqual(cloud["provider_id"], "")
        view = reg.resolve("cloud")
        self.assertEqual(view.get("model"), "deepseek-chat")
        self.assertEqual(view.get("api_key"), "SECRET-123")
        self.assertEqual(view.get("temperature"), 0.3)
        pub = [m for m in reg.catalog()["models"] if m["id"] == "cloud"][0]
        self.assertEqual(pub["provider"], "openai_compat")
        self.assertEqual(pub["provider_id"], "")
        self.assertTrue(pub["has_key"])
        self.assertNotIn("api_key", pub)
        # 旧模型编辑仍保留原 Key
        self.assertTrue(reg.upsert({"id": "cloud", "provider": "deepseek",
                                    "model": "deepseek-reasoner"})["ok"])
        self.assertEqual(reg.get("cloud")["api_key"], "SECRET-123")


class TestOnboardingAnthropic(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="miniagent_onboard_providers_")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self._env = {}
        for key in ENV_MAP:
            self._env[key] = os.environ.pop(key, None)
        self.addCleanup(self._restore_env)

    def _restore_env(self):
        for key, value in self._env.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value

    def test_test_connection_anthropic_url_and_headers(self):
        cfg = Config({"provider": "anthropic", "model": "claude-3",
                      "api_base": "https://api.anthropic.com", "api_key": "sk-ant-x"})
        captured = {}

        def fake_open(client, req, url, ctx):
            captured["url"] = url
            captured["headers"] = dict((k.lower(), v) for k, v in req.header_items())
            resp = _FakeResponse(b'{"data": []}')
            captured["resp"] = resp
            return resp

        with mock.patch.object(BaseLLM, "_open", new=fake_open):
            result = ob.test_connection(cfg, timeout=3)
        self.assertTrue(result["ok"], result)
        self.assertEqual(captured["url"], "https://api.anthropic.com/v1/models")
        self.assertEqual(captured["headers"].get("x-api-key"), "sk-ant-x")
        self.assertEqual(captured["headers"].get("anthropic-version"), "2023-06-01")
        self.assertTrue(captured["resp"].closed)

    def test_test_connection_anthropic_no_duplicate_v1(self):
        cfg = Config({"provider": "anthropic", "model": "claude-3",
                      "api_base": "https://api.anthropic.com/v1", "api_key": "sk-ant-x"})
        captured = {}

        def fake_open(client, req, url, ctx):
            captured["url"] = url
            return _FakeResponse(b'{"data": []}')

        with mock.patch.object(BaseLLM, "_open", new=fake_open):
            result = ob.test_connection(cfg, timeout=3)
        self.assertTrue(result["ok"], result)
        self.assertEqual(captured["url"], "https://api.anthropic.com/v1/models")

    def test_test_connection_anthropic_401_friendly(self):
        cfg = Config({"provider": "anthropic", "model": "claude-3",
                      "api_base": "https://api.anthropic.com", "api_key": "bad"})

        def fake_open(client, req, url, ctx):
            raise urllib.error.HTTPError(url, 401, "Unauthorized", {}, None)

        with mock.patch.object(BaseLLM, "_open", new=fake_open):
            result = ob.test_connection(cfg, timeout=3)
        self.assertFalse(result["ok"])
        self.assertIn("Key", result["message"])
        self.assertIn("权限", result["message"])

    def test_check_setup_anthropic_key_branch(self):
        cfg = Config({"provider": "anthropic", "model": "claude-3",
                      "api_base": "https://api.anthropic.com", "api_key": ""})
        self.assertFalse(ob.check_setup(cfg)["configured"])
        cfg.set("api_key", "sk-ant-x")
        state = ob.check_setup(cfg)
        self.assertTrue(state["configured"])
        self.assertEqual(state["provider"], "anthropic")

    def test_validate_and_apply_setup_anthropic(self):
        self.assertTrue(ob.validate_setup({"provider": "anthropic"})[0])
        cfg = Config({"provider": "openai_compat", "model": "deepseek-flash",
                      "api_base": "https://api.deepseek.com/v1", "api_key": ""})
        cfg.config_target = os.path.join(self.tmp, "config.json")
        r1 = ob.apply_setup(cfg, {"provider": "anthropic", "model": "claude-3",
                                  "api_base": "https://api.anthropic.com"})
        self.assertFalse(r1["ok"])
        r2 = ob.apply_setup(cfg, {"provider": "anthropic", "model": "claude-3",
                                  "api_base": "https://api.anthropic.com",
                                  "api_key": "sk-ant-x"})
        self.assertTrue(r2["ok"], r2)
        self.assertEqual(cfg.get("provider"), "anthropic")
        self.assertTrue(os.path.isfile(os.path.join(self.tmp, "config.json")))


if __name__ == "__main__":
    unittest.main(verbosity=2)
