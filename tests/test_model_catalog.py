# -*- coding: utf-8 -*-
"""多供应商模型元数据、目录补全合并、按模型思考记忆与 LLM 参数生成测试（不联网、隔离目录）。"""

from __future__ import annotations

import io
import json
import urllib.request
import os
import shutil
import tempfile
import time
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
import sys
sys.path.insert(0, ROOT)

from miniagent import model_catalog  # noqa: E402
from miniagent.config import Config  # noqa: E402
from miniagent.context import capacity  # noqa: E402
from miniagent.llm import AnthropicLLM, OpenAICompatLLM  # noqa: E402
from miniagent.models import ModelRegistry, norm_headers, norm_thinking  # noqa: E402
from miniagent.util import api_endpoint, api_request, normalize_base_url  # noqa: E402


class ProviderModelSchemaTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="mc_schema_")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.path = os.path.join(self.tmp, "config.json")
        self.cfg = Config({"provider": "mock", "model": "演示模式", "api_base": "", "api_key": ""},
                          path=self.path)
        self.reg = ModelRegistry(self.cfg, config_path=self.path)

    def _prov(self, pid="ds"):
        return self.reg.upsert_provider({
            "id": pid, "name": "DeepSeek", "type": "openai",
            "api_base": "https://api.deepseek.com/v1", "api_key": "sk-secret",
            "custom_headers": {"X-Team": "infra", "X-Bad": "evil\r\nX-Inject: 1"},
            "extra_body": {"top_p": 0.9, "options": {"a": 1}},
        })["provider"]

    def test_headers_sanitization_and_extra_merge(self):
        self.assertEqual(norm_headers({"A": "1\r\nB:2"}), {"A": "1B:2"})
        p = self._prov()
        self.assertNotIn("\n", str(p["custom_headers"]))
        self.reg.upsert({"id": "m1", "provider_id": "ds", "model": "deepseek-flash",
                         "context_window": 1000000, "max_output": 32768,
                         "input_types": ["image", "text", "pdf"],
                         "thinking": {"supported": True, "efforts": ["high", "low"],
                                      "default_effort": "high"},
                         "extra_body": {"options": {"b": 2}}})
        m = self.reg.get("m1")
        self.assertEqual(m["context_window"], 1000000)
        self.assertEqual(m["input_types"], ["text", "image", "pdf"])
        self.assertEqual(m["thinking"]["efforts"], ["low", "high"])
        # 模型与供应商 extra_body 深合并，模型值优先
        self.assertEqual(m["extra_body"], {"top_p": 0.9, "options": {"a": 1, "b": 2}})
        self.assertEqual(m["custom_headers"].get("X-Team"), "infra")
        # 只改 label 不丢扩展字段
        self.reg.upsert({"id": "m1", "provider_id": "ds", "model": "deepseek-flash", "label": "闪"})
        self.assertEqual(self.reg.get("m1")["context_window"], 1000000)
        self.assertEqual(self.reg.get("m1")["label"], "闪")

    def test_context_window_and_max_output_reach_runtime_without_persist_pollution(self):
        self._prov()
        self.reg.upsert({"id": "m1", "provider_id": "ds", "model": "deepseek-flash",
                         "context_window": 500000, "max_output": 32000, "effort": "low"})
        self.reg.set_active("m1")
        self.assertEqual(capacity(self.cfg), 500000)
        view = self.reg.resolve()
        self.assertEqual(view.get("max_tokens"), 32000)
        self.assertEqual(view.get("reasoning_effort"), "low")
        self.cfg.save(self.path)
        with open(self.path, "r", encoding="utf-8") as f:
            disk = json.load(f)
        self.assertNotIn("context_window", disk)

    def test_user_overrides_protect_manual_fields(self):
        self._prov()
        self.reg.upsert({"id": "m1", "provider_id": "ds", "model": "m1-id",
                         "context_window": 200000, "max_output": 8192})
        # 导入/自动补全的初始值不计入用户覆盖
        self.assertEqual(self.reg.raw("m1")["user_overrides"], [])
        # 用户手动改上下文
        self.reg.upsert({"id": "m1", "provider_id": "ds", "model": "m1-id",
                         "context_window": 64000}, user_edit=True)
        self.assertIn("context_window", self.reg.raw("m1")["user_overrides"])
        self.assertNotIn("max_output", self.reg.raw("m1")["user_overrides"])

        updated = self.reg.apply_metadata("ds", [
            {"model": "m1-id", "context_window": 1000000, "max_output": 32768}])
        self.assertEqual(updated, 1)
        m = self.reg.get("m1")
        self.assertEqual(m["context_window"], 64000)  # 手改字段受保护
        self.assertEqual(m["max_output"], 32768)      # 未手改字段正常刷新

        self.reg.clear_overrides("m1")
        self.reg.apply_metadata("ds", [{"model": "m1-id", "context_window": 1000000}])
        self.assertEqual(self.reg.get("m1")["context_window"], 1000000)

    def test_per_model_effort_memory_and_thinking_fallback(self):
        self._prov()
        self.reg.upsert({"id": "a", "provider_id": "ds", "model": "model-a"})
        self.reg.upsert({"id": "b", "provider_id": "ds", "model": "model-b",
                         "thinking": {"supported": True, "efforts": ["low", "high"],
                                      "default_effort": "high"}})
        self.reg.set_active("a")
        self.reg.set_effort("a", "low")
        self.assertEqual(self.cfg.get("reasoning_effort"), "low")
        self.reg.set_active("b")
        # b 无独立记忆时保留当前 low（b 支持 low）
        self.reg.set_effort("b", "high")
        self.assertEqual(self.cfg.get("reasoning_effort"), "high")
        self.reg.set_active("a")
        self.assertEqual(self.cfg.get("reasoning_effort"), "low")  # 恢复 a 的记忆
        self.reg.set_active("b")
        self.assertEqual(self.cfg.get("reasoning_effort"), "high")  # 恢复 b 的记忆

        # c 不支持 max，全局当前是 high/max 类时切过去回退默认档
        self.reg.upsert({"id": "c", "provider_id": "ds", "model": "model-c",
                         "thinking": {"supported": True, "efforts": ["minimal", "low"],
                                      "default_effort": "low"}})
        self.reg.set_effort("b", "high")
        self.cfg.set("reasoning_effort", "high")
        self.reg.set_active("c")
        self.assertEqual(self.cfg.get("reasoning_effort"), "low")

    def test_upsert_many_dedup(self):
        self._prov()
        items = [
            {"provider_id": "ds", "model": "m-a", "context_window": 128000},
            {"provider_id": "ds", "model": "m-a", "context_window": 99999},
            {"provider_id": "ds", "model": "m-b", "context_window": 262144},
        ]
        r = self.reg.upsert_many(items)
        self.assertEqual(r["count"], 2)
        self.assertEqual(r["skipped"], 1)
        # 再次导入重复模型全部跳过
        r2 = self.reg.upsert_many(items)
        self.assertEqual(r2["count"], 0)


class ModelCatalogEngineTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="mc_engine_")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        model_catalog._MEM_CACHE.clear()

    def tearDown(self):
        model_catalog._MEM_CACHE.clear()

    def test_migration_keeps_disk_credentials(self):
        path = os.path.join(self.tmp, "cfg.json")
        for env_key in ("temporary", ""):
            with open(path, "w", encoding="utf8") as f:
                json.dump({"system_prompt": "你是 MiniAgent（灵枢），保留（灵枢）", "api_key": "disk",
                           "api_base": "https://old.example"}, f)
            with mock.patch.dict(os.environ, {"MINIAGENT_API_KEY": env_key,
                                               "MINIAGENT_API_BASE": "https://new.example"}):
                Config.load(path)
            with open(path, encoding="utf8") as f:
                saved = json.load(f)
            self.assertEqual(saved["api_key"], "disk")
            self.assertEqual(saved["api_base"], "https://old.example")
            self.assertEqual(saved["system_prompt"], "你是 MiniAgent，保留（灵枢）")

    def test_memory_cache_isolated_by_home(self):
        shard = {"models": {"m": {"name": "M", "limit": {"context": 12345}}}}
        with mock.patch.object(model_catalog, "_fetch_url_json", return_value=shard):
            self.assertIn("m", model_catalog.lookup_catalog_models("vendor", self.tmp, allow_network=True))
        other = os.path.join(self.tmp, "other")
        self.assertEqual(model_catalog.lookup_catalog_models("vendor", other, allow_network=False), {})

    def test_corrupt_catalog_cache_recovers(self):
        os.makedirs(os.path.join(self.tmp, "cache"), exist_ok=True)
        with open(os.path.join(self.tmp, "cache", "models_dev.json"), "w") as f:
            f.write("{")
        self.assertEqual(model_catalog.lookup_catalog_models("anthropic", self.tmp, allow_network=False), {})

    def test_catalog_budget_survives_normalization(self):
        budget = {"min": 1024, "max": 4096}
        info = model_catalog.parse_v2_catalog_model({"capabilities": {
            "reasoning": {"supported": True, "toggle": True, "budget": budget}}})
        self.assertEqual(norm_thinking(info["thinking"])["budget"], budget)
        merged = model_catalog.merge_metadata("model", {"thinking": {"supported": True}}, info, None)
        self.assertEqual(merged["thinking"]["budget"], budget)

    def test_parse_native_api_formats(self):
        or_m = model_catalog.parse_api_model({
            "id": "anthropic/claude-x", "context_length": 200000,
            "architecture": {"input_modalities": ["text", "image"]},
            "supported_parameters": ["tools", "reasoning"]})
        self.assertEqual(or_m["context_window"], 200000)
        self.assertEqual(or_m["input_types"], ["text", "image"])
        self.assertTrue(or_m["thinking"]["supported"])
        self.assertTrue(or_m["tool_use"])

        ant = model_catalog.parse_api_model({
            "id": "claude-sonnet", "display_name": "Claude Sonnet",
            "max_input_tokens": 1000000, "max_tokens": 64000,
            "capabilities": {"image_input": {"supported": True},
                             "pdf_input": {"supported": True},
                             "thinking": {"supported": True},
                             "effort": {"supported": True, "low": {"supported": True},
                                        "high": {"supported": True}, "medium": {"supported": False}}}})
        self.assertEqual(ant["context_window"], 1000000)
        self.assertEqual(ant["max_output"], 64000)
        self.assertIn("pdf", ant["input_types"])
        self.assertEqual(ant["thinking"]["efforts"], ["low", "high"])
        self.assertEqual(ant["name"], "Claude Sonnet")

        moon = model_catalog.parse_api_model({
            "id": "kimi-k2", "context_length": 262144,
            "supports_image_in": True, "supports_reasoning": True})
        self.assertEqual(moon["input_types"], ["text", "image"])
        self.assertTrue(moon["thinking"]["supported"])

        self.assertFalse(model_catalog.is_chat_model("text-embedding-3-large"))
        self.assertFalse(model_catalog.is_chat_model("bge-m3-rerank"))
        self.assertTrue(model_catalog.is_chat_model("deepseek-chat"))

    def test_v1_v2_parse_and_merge_order(self):
        v1 = model_catalog.parse_v1_catalog_model({
            "name": "M1", "limit": {"context": 128000, "output": 8192},
            "modalities": {"input": ["text", "image"]}, "reasoning": True,
            "reasoning_options": [{"type": "effort", "values": ["low", "high", "max"]}],
            "tool_call": True, "cost": {"input": 1.2, "output": 3.4}})
        self.assertEqual(v1["context_window"], 128000)
        self.assertEqual(v1["input_types"], ["text", "image"])
        self.assertTrue(v1["thinking"]["supported"])
        self.assertEqual(v1["thinking"]["efforts"], ["low", "high", "max"])

        v2 = model_catalog.parse_v2_catalog_model({
            "name": "M2", "limit": {"context": 1000000},
            "modalities": {"input": ["text", "image/png", "application/pdf"]},
            "capabilities": {"reasoning": {"supported": True, "toggle": True,
                                            "effort": ["low", "high", "max"],
                                            "default": {"type": "effort", "value": "max"}},
                             "tools": {"supported": True}}})
        self.assertEqual(v2["input_types"], ["text", "image", "pdf"])
        self.assertEqual(v2["thinking"]["efforts"], ["low", "high", "max"])
        self.assertEqual(v2["thinking"]["default_effort"], "max")

        merged = model_catalog.merge_metadata(
            "m", {"context_window": 64000}, {"context_window": 128000, "max_output": 4096},
            model_catalog.guess_by_name("gpt-4o"))
        self.assertEqual(merged["context_window"], 64000)   # 接口优先
        self.assertEqual(merged["max_output"], 4096)        # 目录补空
        self.assertEqual(merged["input_types"], ["text", "image"])  # 规则兜底

    def test_cache_write_offline_fallback_and_fetch_merge(self):
        fake_shard = {"models": {
            "claude-x": {
                "name": "Claude X", "limit": {"context": 1000000},
                "modalities": {"input": ["text", "image", "pdf"]},
                "capabilities": {"reasoning": {"supported": True, "toggle": True,
                                                "effort": ["low", "medium", "high"], "default": {"type": "effort", "value": "medium"}}},
                "status": "active",
            }
        }}
        with mock.patch.object(model_catalog, "_fetch_url_json", return_value=fake_shard) as mget:
            table = model_catalog.lookup_catalog_models("anthropic", self.tmp, allow_network=True)
        self.assertIn("claude-x", table)
        cache_file = os.path.join(self.tmp, "cache", "models_dev.json")
        self.assertTrue(os.path.isfile(cache_file))
        self.assertFalse(os.path.exists(os.path.join(self.tmp, ".miniagent", "cache", "models_dev.json")))

        # 时间跨过有效期，证明真的请求了分片和全量接口，断网后还会重试。
        model_catalog._MEM_CACHE.clear()
        future = time.time() + model_catalog.CACHE_TTL + 1
        with mock.patch.object(time, "time", return_value=future), mock.patch.object(
                model_catalog, "_fetch_url_json", side_effect=OSError("offline")) as fetch:
            offline_table = model_catalog.lookup_catalog_models("anthropic", self.tmp, allow_network=True)
            self.assertEqual([c[0][0] for c in fetch.call_args_list],
                             [model_catalog.CATALOG_SHARD_URL % "anthropic", model_catalog.CATALOG_URL])
            fetch.reset_mock()
            model_catalog.lookup_catalog_models("anthropic", self.tmp, allow_network=True)
            self.assertTrue(fetch.called)
        self.assertIn("claude-x", offline_table)
        self.assertEqual(offline_table["claude-x"]["context_window"], 1000000)

        def fake_fetcher(prov):
            return [
                {"id": "claude-x", "max_tokens": 128000},  # 接口只报了输出上限，其余靠目录补
                {"id": "text-embedding-99"},                # 非对话模型应被过滤
            ]
        res = model_catalog.fetch_remote_models(
            {"id": "p1", "type": "anthropic", "catalog_id": "anthropic"},
            home=self.tmp, fetcher=fake_fetcher, allow_catalog_network=False)
        self.assertTrue(res["ok"], res)
        self.assertEqual(len(res["models"]), 1)
        m = res["models"][0]
        self.assertEqual(m["context_window"], 1000000)
        self.assertEqual(m["max_output"], 128000)
        self.assertIn("image", m["input_types"])
        self.assertEqual(m["thinking"]["default_effort"], "medium")


class LLMConfigBehaviorTests(unittest.TestCase):
    def test_openai_thinking_filter_extra_body_and_reasoning_key(self):
        cfg = Config({
            "provider": "openai_compat", "model": "m", "api_base": "https://gw.example.com/v1",
            "api_key": "k", "reasoning_effort": "medium",
            "custom_headers": {"X-Custom": "yes"},
            "extra_body": {"stream_options": {"include_usage": False}, "extra_flag": True},
            "thinking": {"supported": True, "efforts": ["low", "high"], "default_effort": "high"},
            "reasoning_key": "reasoning",
        })
        llm = OpenAICompatLLM(cfg)
        self.assertEqual(llm._headers().get("X-Custom"), "yes")
        captured = {}

        def fake_post(url, payload, headers, stream=False):
            captured["payload"] = payload
            return _FakeResp({"choices": [{"message": {"content": "ok", "reasoning": "思考了"},
                                            "finish_reason": "stop"}]})

        llm._post_json = fake_post
        llm.chat([{"role": "user", "content": "hi"}])
        self.assertNotIn("reasoning_effort", captured["payload"])  # medium 不受支持，不瞎发
        self.assertTrue(captured["payload"]["extra_flag"])
        self.assertEqual(captured["payload"]["stream_options"], {"include_usage": False})
        resp = llm.chat([{"role": "user", "content": "hi"}])
        self.assertEqual(resp.reasoning_content, "思考了")

        llm.cfg.set("reasoning_effort", "low")
        llm.chat([{"role": "user", "content": "hi"}])
        self.assertEqual(captured["payload"]["reasoning_effort"], "low")

        llm.cfg.set("thinking", {"supported": False})
        llm.chat([{"role": "user", "content": "hi"}])
        self.assertNotIn("reasoning_effort", captured["payload"])

    def test_anthropic_thinking_budget_and_headers(self):
        cfg = Config({
            "provider": "anthropic", "model": "claude-x", "api_base": "https://api.anthropic.com",
            "api_key": "k", "max_tokens": 8192, "temperature": 0.3, "reasoning_effort": "low",
            "custom_headers": {"anthropic-beta": "test"},
            "thinking": {"supported": True, "efforts": ["low", "high"], "default_effort": "high"},
        })
        llm = AnthropicLLM(cfg)
        self.assertEqual(llm._headers().get("anthropic-beta"), "test")
        captured = {}

        def fake_post(url, payload, headers, stream=False):
            captured["payload"] = payload
            return _FakeResp({"content": [{"type": "text", "text": "ok"}], "stop_reason": "end_turn"})

        llm._post_json = fake_post
        llm.chat([{"role": "user", "content": "hi"}])
        p = captured["payload"]
        self.assertEqual(p["thinking"]["type"], "enabled")
        self.assertLess(p["thinking"]["budget_tokens"], p["max_tokens"])
        self.assertEqual(p["temperature"], 1.0)

        llm.cfg.set("reasoning_effort", "none")
        llm.chat([{"role": "user", "content": "hi"}])
        self.assertEqual(captured["payload"]["thinking"]["type"], "disabled")

        parsed = llm._parse({"content": [{"type": "thinking", "thinking": "先想想"},
                                         {"type": "text", "text": "结论"}]})
        self.assertEqual(parsed.reasoning_content, "先想想")
        self.assertEqual(parsed.content, "结论")

    def test_gateway_user_agent(self):
        url = "https://example.org/v1/models"
        self.assertEqual(api_request(url, {}).get_header("User-agent"), "MiniAgent/1.0")
        self.assertEqual(api_request(url, {"user-agent": "Custom"}).get_header("User-agent"), "Custom")

    def test_redirect_drops_custom_credentials(self):
        req = api_request("https://first.example/models", {"X-Custom-Token": "private"})
        redirected = urllib.request.HTTPRedirectHandler().redirect_request(
            req, None, 302, "Found", {}, "https://second.example/models")
        self.assertEqual(req.get_header("X-custom-token"), "private")
        self.assertIsNone(redirected.get_header("X-custom-token"))

    def test_model_pagination_preserves_query_and_first_page(self):
        page = {"data": [{"id": "m"}, {"id": "m"}], "has_more": True, "last_id": "a+b"}
        for client, query in ((OpenAICompatLLM, "after=a%2Bb"),
                              (AnthropicLLM, "limit=1000&after_id=a%2Bb")):
            llm = client(Config({"api_base": "https://example.com?route=x", "api_key": "k"}))
            with mock.patch.object(llm, "_open", side_effect=[
                    io.BytesIO(json.dumps(page).encode()), OSError("offline")]) as opened:
                self.assertEqual(llm.fetch_models_raw(), [{"id": "m"}])
            self.assertEqual(opened.call_args[0][1], "https://example.com/v1/models?route=x&" + query)

    def test_gateway_query_after_endpoint(self):
        base = normalize_base_url("https://gateway.example/v1beta?route=a%2Fb")
        self.assertEqual(api_endpoint(base, "/models?limit=1000"),
                         "https://gateway.example/v1beta/models?route=a%2Fb&limit=1000")

    def test_qwen_toggle_and_request_path(self):
        for host in ("dashscope.aliyuncs.com", "gateway.example"):
            cfg = Config({"model": "qwen3-32b", "api_base": "https://" + host + "/proxy?route=a/",
                          "api_key": "k", "thinking": {"supported": True, "efforts": []}})
            llm = OpenAICompatLLM(cfg)
            for effort in ("high", "none"):
                cfg.set("reasoning_effort", effort)
                with mock.patch.object(llm, "_post_json", return_value=_FakeResp(
                        {"choices": [{"message": {"content": "ok"}}]})) as post:
                    llm.chat([{"role": "user", "content": "hi"}])
                url, payload = post.call_args[0][:2]
                self.assertEqual(url, "https://" + host + "/proxy/v1/chat/completions?route=a/")
                if host == "gateway.example":
                    self.assertNotIn("enable_thinking", payload)
                else:
                    self.assertIs(payload["enable_thinking"], effort != "none")
                    self.assertNotIn("reasoning_effort", payload)

    def test_anthropic_budget_limits(self):
        for cap, lower, upper, expected in [(8192, 3000, 4000, 3000), (8192, 1024, 1500, 1500),
                                            (1024, 1024, 4096, None), (4096, 5000, 6000, None)]:
            cfg = Config({"model": "claude-x", "api_key": "k", "max_tokens": cap,
                          "reasoning_effort": "medium", "thinking": {"supported": True,
                          "budget": {"min": lower, "max": upper}}})
            llm = AnthropicLLM(cfg)
            with mock.patch.object(llm, "_post_json", return_value=_FakeResp(
                    {"content": [{"type": "text", "text": "ok"}]})) as post:
                llm.chat([{"role": "user", "content": "hi"}])
            payload = post.call_args[0][1]
            self.assertEqual(payload["max_tokens"], cap)
            self.assertEqual(payload.get("thinking", {}).get("budget_tokens"), expected)

    def test_anthropic_stream_signature_replay(self):
        llm = AnthropicLLM(Config({"model": "claude-x", "api_key": "k"}))
        events = [{"type": "content_block_start", "index": 0, "content_block": {"type": "thinking"}},
                  {"type": "content_block_delta", "index": 0, "delta": {"type": "thinking_delta", "thinking": "x"}}]
        for part in ("sig", "nature"):
            events.append({"type": "content_block_delta", "index": 0,
                           "delta": {"type": "signature_delta", "signature": part}})
        events.append({"type": "message_stop"})
        lines = [("data: " + json.dumps(e)).encode() for e in events]
        with mock.patch.object(llm, "_post_json", return_value=lines):
            blocks = llm._stream("local", {}, lambda text: None).thinking_blocks
        self.assertEqual(blocks[0]["signature"], "signature")
        for signed in (True, False):
            if not signed:
                blocks[0].pop("signature")
            messages = [{"role": "user", "content": "hi"},
                        {"role": "assistant", "anthropic_thinking": blocks,
                         "tool_calls": [{"id": "a", "function": {"name": "read", "arguments": "{}"}}]},
                        {"role": "tool", "tool_call_id": "a", "content": "ok"}]
            _, converted = llm._convert_messages(messages)
            self.assertEqual(llm._has_unbacked_tool_turn(converted), not signed)
            if signed:
                self.assertEqual(converted[1]["content"][0], blocks[0])

    def test_base_url_keeps_custom_paths(self):
        from miniagent.onboarding import humanize_error
        self.assertEqual(normalize_base_url("https://api.deepseek.com"), "https://api.deepseek.com/v1")
        self.assertEqual(normalize_base_url("https://open.bigmodel.cn/api/paas/v4"),
                         "https://open.bigmodel.cn/api/paas/v4")
        # Anthropic 端点必须带 /v1 拼 /messages；已带 /v1 的不重复补
        self.assertEqual(normalize_base_url("https://token-plan.cn-beijing.maas.aliyuncs.com/apps/anthropic", anthropic=True),
                         "https://token-plan.cn-beijing.maas.aliyuncs.com/apps/anthropic/v1")
        self.assertEqual(AnthropicLLM(Config({"api_base": "https://token-plan.cn-beijing.maas.aliyuncs.com/apps/anthropic"})).base,
                         "https://token-plan.cn-beijing.maas.aliyuncs.com/apps/anthropic/v1")
        self.assertEqual(AnthropicLLM(Config({"api_base": "https://token-plan.cn-beijing.maas.aliyuncs.com/apps/anthropic/v1"})).base,
                         "https://token-plan.cn-beijing.maas.aliyuncs.com/apps/anthropic/v1")
        # 纯 404 空 body 不再误报成「模型名字不对」
        self.assertEqual(humanize_error("HTTP 404: ")["title"], "接口路径找不到（404）")
        self.assertEqual(humanize_error("HTTP 404: model not found")["title"], "模型名字不对")


class _FakeResp(object):
    def __init__(self, body):
        self._raw = json.dumps(body).encode("utf-8")

    def read(self, n=-1):
        data, self._raw = self._raw, b""
        return data

    def close(self):
        pass


if __name__ == "__main__":
    unittest.main()
