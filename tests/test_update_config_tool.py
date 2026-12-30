# -*- coding: utf-8 -*-
import json
import os
import shutil
import tempfile
import unittest

from miniagent.config import Config
from miniagent.runtime import Runtime


class UpdateConfigToolTests(unittest.TestCase):
    def setUp(self):
        self.home = tempfile.mkdtemp(prefix="ma_cfg_test_")
        self.addCleanup(shutil.rmtree, self.home, True)
        cfg = Config({"provider": "mock", "api_key": "", "workspace": self.home,
                      "plugins_dir": os.path.join(self.home, "plugins"),
                      "skills_dir": os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "skills"),
                      "permission_mode": "ask"})
        self.rt = Runtime(cfg, home=self.home)
        self.rt.build()
        self.addCleanup(self.rt.shutdown)

    def test_update_config_skill_loaded(self):
        names = self.rt.skills.names()
        self.assertIn("updateConfig", names)
        skill = self.rt.skills.get("updateConfig")
        self.assertIn("update_config", skill.body)

    def test_no_key_in_tool_or_endpoint_reuse(self):
        provider = {"id": "demo", "name": "demo", "type": "openai",
                    "api_base": "https://one.invalid", "api_key": "private-test"}
        result = self.rt.registry.execute("update_config", {"provider": provider})
        self.assertIn("错误", result)
        self.assertNotIn("private-test", result)
        self.assertTrue(self.rt.save_provider(provider)["ok"])
        provider.pop("api_key")
        provider["api_base"] = "https://two.invalid"
        self.assertIn("错误", self.rt.registry.execute("update_config", {"provider": provider}))
        self.assertEqual(self.rt.models.get_provider("demo")["api_base"], "https://one.invalid")

    def test_unknown_provider_cannot_be_activated(self):
        before = self.rt.models.active_id()
        result = self.rt.registry.execute("update_config", {
            "model": {"provider_id": "missing", "model": "sample"},
            "activate_new_model": True})
        self.assertIn("错误", result)
        self.assertEqual(self.rt.models.active_id(), before)

    def test_get_masks_api_key(self):
        r = self.rt.save_provider({"name": "DS", "type": "openai",
                                   "api_base": "https://api.deepseek.com/v1", "api_key": "sk-secret-999"})
        self.assertTrue(r.get("ok"))
        out = self.rt.registry.execute("update_config", {"action": "get"})
        self.assertNotIn("sk-secret-999", out)
        data = json.loads(out)
        self.assertTrue(any(p.get("has_key") for p in data["providers"]))
        self.assertEqual(data["config_path"], self.rt.config_path)

    def test_apply_provider_model_and_hot_switch(self):
        out = self.rt.registry.execute("update_config", {
            "provider": {"name": "Claude", "type": "anthropic",
                         "api_base": "https://api.anthropic.com"},
            "model": {"provider_id": "", "model": "claude-x", "label": "Claude X"},
            "reasoning_effort": "low", "ui_theme_mode": "light", "temperature": 0.7,
        })
        # model.provider_id 故意传空会校验失败并回滚，随后用正确流程测试
        self.assertIn("错误", out)

        # 先创建供应商拿到 id
        self.rt.registry.execute("update_config", {
            "provider": {"name": "Claude", "type": "anthropic",
                         "api_base": "https://api.anthropic.com"},
        })
        pid = next(p["id"] for p in self.rt.models.providers() if p["name"] == "Claude")
        out2 = self.rt.registry.execute("update_config", {
            "model": {"provider_id": pid, "model": "claude-sonnet-4-5", "label": "Sonnet"},
            "activate_new_model": True, "reasoning_effort": "low", "ui_theme_mode": "light", "temperature": 0.7,
        })
        data = json.loads(out2)
        self.assertTrue(data.get("ok"), out2)
        self.assertNotIn("sk-ant-key", out2)
        self.assertEqual(self.rt.cfg.get("provider"), "anthropic")
        self.assertEqual(self.rt.cfg.get("model"), "claude-sonnet-4-5")
        self.assertEqual(type(self.rt.llm).__name__, "AnthropicLLM")
        self.assertEqual(self.rt.cfg.get("reasoning_effort"), "low")
        self.assertEqual(self.rt.cfg.get("ui_theme_mode"), "light")
        self.assertAlmostEqual(float(self.rt.cfg.get("temperature")), 0.7)
        # 旧配置时间戳备份已生成
        bdir = os.path.join(self.rt.home, "backups")
        self.assertTrue(os.path.isdir(bdir) and len(os.listdir(bdir)) >= 1)

    def test_rollback_on_bad_model_and_no_privilege_escalation(self):
        before = self.rt.models.active_id()
        out = self.rt.registry.execute("update_config", {"active_model": "no-such-model-xyz"})
        self.assertIn("错误", out)
        self.assertEqual(self.rt.models.active_id(), before)
        # 模型不能通过额外参数篡改 permission_mode
        out2 = self.rt.registry.execute("update_config", {
            "reasoning_effort": "high", "permission_mode": "never"})
        self.assertIn("参数不匹配", out2)
        self.assertEqual(self.rt.cfg.get("permission_mode"), "ask")


if __name__ == "__main__":
    unittest.main()
