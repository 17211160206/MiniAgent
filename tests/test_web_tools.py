import base64
import json
import tempfile
import unittest
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from urllib.error import HTTPError

from miniagent import web_tools as web
from miniagent.builtin import register_builtins
from miniagent.tools import Registry


class WebToolsTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.cache = Path(tmp.name, "cache.json")
        self.cfg = dict(provider="openai_compat", api_base="https://gateway.test/proxy/v1/",
                        api_key="private-test-key")
        cache = patch.object(web, "_cache", str(self.cache))
        cache.start()
        self.addCleanup(cache.stop)
        opener = patch.object(web.request, "build_opener")
        self.open = opener.start().return_value.open
        self.addCleanup(opener.stop)
        self.registry = Registry()
        register_builtins(self.registry, SimpleNamespace(cfg=self.cfg, memory=None))

    def test_independent_operations_and_credentials(self):
        self.open.side_effect = [HTTPError("", 404, "", {}, BytesIO()), BytesIO(b'{"content":"page"}')]
        self.assertIn("404", web.post(self.cfg, "search", {})["_error"])
        self.assertIsNone(web.post(self.cfg, "search", {}))
        self.assertEqual("page", self.registry.execute("fetch_url", {"url": "https://example.org"}))
        self.assertEqual("支持", web.capability(self.cfg, "fetch"))
        self.assertIn("404", web.capability(self.cfg, "search"))
        self.assertNotIn(self.cfg["api_key"], self.cache.read_text())
        self.assertEqual("首次使用时检测", web.capability(dict(self.cfg, api_key="new"), "search"))
        self.assertEqual("首次使用时检测", web.capability(self.cfg, "search", reset=True))
        self.assertEqual("支持", web.capability(self.cfg, "fetch"))

    def test_provider_request(self):
        self.open.return_value = BytesIO(b'{"results":[{"url":"https://example.org","title":"Python"}]}')
        result = self.registry.execute("web_search", {"query": "Python"})
        self.assertIn("example.org", result)
        req = self.open.call_args[0][0]
        self.assertEqual("https://gateway.test/proxy/v1/tools/search", req.full_url)
        self.assertEqual({"query":"Python", "count":5}, json.loads(req.data))
        self.assertEqual("Bearer private-test-key", req.get_header("Authorization"))
        self.assertNotIn("Authorization", req.headers)

    def test_cooldown(self):
        self.open.side_effect = HTTPError("", 429, "", {}, BytesIO())
        with patch.object(web.time, "time", return_value=100):
            web.post(self.cfg, "fetch", {})
            self.assertIsNone(web.post(self.cfg, "fetch", {}))
        with patch.object(web.time, "time", return_value=161):
            self.assertIn("429", web.post(self.cfg, "fetch", {})["_error"])
        self.assertEqual(2, self.open.call_count)

    def test_fallback(self):
        self.open.return_value = BytesIO(b"<html>wrong route</html>")
        with patch.object(web, "fallback_search", return_value=[dict(title="Python", url="https://example.org")]):
            self.assertIn("Python", self.registry.execute("web_search", {"query":"Python"}))
        self.open.side_effect = TimeoutError()
        response = BytesIO(b"<html><body>Example Domain</body></html>")
        response.headers = {}
        with patch.object(web.request, "urlopen", return_value=response):
            self.assertIn("Example Domain", self.registry.execute("fetch_url", {"url":"https://example.org"}))

    def test_relevance_and_links(self):
        page = """<h3 class="res-title"><a href="https://weather.test">深圳市气象局 2025</a></h3>
        <h3 class="res-title"><a href="https://so.com/link" data-mdurl="https://guide.test">软件著作权登记指南</a></h3>
        <h3 class="res-title"><a href="https://bad.test/test.css">软件著作权登记</a></h3>"""
        bing = """<li class="b_algo"><link href="https://r.test/a.css"><h2><a href="https://wx.test">微信文件传输助手</a></h2>"""
        def load(req, timeout):
            return BytesIO((page if "so.com" in req.full_url else bing).encode())
        with patch.object(web.request, "urlopen", load):
            rows = web.fallback_search("计算机软件著作权登记 申请条件 2025 所需材料 中国版权保护中心", 10, "test")
            self.assertEqual(["https://guide.test"], [r["url"] for r in rows])
            self.assertFalse(web.fallback_search("天气预报 site:other.test", 5, "test"))

    def test_bing_redirect(self):
        url = "https://example.org/a?x=1&y=2"
        token = base64.urlsafe_b64encode(url.encode()).decode().rstrip("=")
        tag = '<a href="https://www.bing.com/ck/a?p=1&amp;u=a1%s">' % token
        self.assertEqual(url, web._link(tag))

    def test_bailian_model_scope(self):
        self.cfg.update(api_base="https://token-plan.cn-beijing.maas.aliyuncs.com/compatible-mode/v1",
                        model="qwen4-max")
        src = {"url": "https://docs.python.org/"}
        calls = [{"type": "web_search_call", "action": {"sources": [src, src]}},
                 {"type": "message", "content": [{"type": "output_text", "text": "Python docs"}]}]
        self.open.return_value = BytesIO(json.dumps({"output": calls}).encode())
        result = self.registry.execute("web_search", {"query": "Python"})
        req = self.open.call_args[0][0]
        self.assertEqual(self.cfg["api_base"] + "/responses", req.full_url)
        self.assertEqual("qwen4-max", json.loads(req.data)["model"])
        self.assertEqual(1, result.count(src["url"]))
        self.assertIn("Python docs", result)
        self.assertEqual("支持", web.capability(self.cfg, "search"))
        self.assertNotEqual("支持", web.capability(self.cfg, "fetch"))
        self.assertNotEqual("支持", web.capability(dict(self.cfg, model="other"), "search"))

    def test_bailian_fetch_evidence(self):
        self.cfg.update(api_base="https://dashscope.aliyuncs.com/compatible-mode/v1", model="test")
        call = {"type": "web_extractor_call", "urls": ["https://example.org/"], "output": "example text"}
        self.open.return_value = BytesIO(json.dumps({"output": [call]}).encode())
        result = self.registry.execute("fetch_url", {"url": "https://example.org"})
        tools = json.loads(self.open.call_args[0][0].data)["tools"]
        self.assertEqual(["web_search", "web_extractor"], [t["type"] for t in tools])
        self.assertIn("example text", result)
        self.assertIn("_error", web._native_result({"output": [call]}, "fetch", {"url":"https://other.test"}))

    def test_bailian_unverified_message_falls_back(self):
        self.cfg.update(api_base="https://dashscope.aliyuncs.com/compatible-mode/v1", model="test")
        self.open.return_value = BytesIO(b'{"output":[{"type":"message","content":[{"type":"output_text","text":"fake"}]}]}')
        with patch.object(web, "fallback_search", return_value=[dict(url="https://real.test")]):
            result = self.registry.execute("web_search", {"query": "Python"})
        self.assertIn("real.test", result)
        self.assertNotIn("fake", result)
        self.assertFalse(web.is_bailian(dict(api_base="https://dashscope.aliyuncs.com.fake.test")))

    def test_skip_non_openai(self):
        for cfg in [dict(self.cfg, provider="anthropic"), dict(self.cfg, api_key="")]:
            self.assertIsNone(web.post(cfg, "search", {}))
        self.open.assert_not_called()
