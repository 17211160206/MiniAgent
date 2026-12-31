# -*- coding: utf-8 -*-
"""配置系统：JSON 文件 + 环境变量覆盖，零第三方依赖。"""

from __future__ import annotations

import copy
import json
import os
from typing import Any, Dict, List, Optional

from .util import LOG, ensure_parent, read_text, write_text


def home_dir() -> str:
    return os.path.join(os.path.expanduser("~"), ".miniagent")


DEFAULT_HOME = home_dir()

DEFAULTS: Dict[str, Any] = {
    # ── 模型 ──
    "provider": "openai_compat",   # openai_compat | ollama | mock
    "model": "deepseek-flash",
    "api_base": "https://api.deepseek.com/v1",
    "api_key": "",
    "temperature": 0.3,
    # DeepSeek 思考强度："" 用服务端默认（high）| low | high | max | none 关闭思考
    "reasoning_effort": "",
    "max_tokens": 0,
    "output_limit_version": 1,
    "timeout": 120,
    "stream": True,
    "use_ripgrep": False,  # 可选，用 PATH 中的 rg 枚举搜索文件
    "fallback_text_protocol": True,  # 模型不支持 function calling 时降级为 JSON 块协议
    # ── 模型目录（插件化）：为空时自动由上面四个标量包装成一条「默认模型」──
    "models": [],
    "active_model": "",
    "providers": [],
    # ── 行为 ──
    "system_prompt": "你是 MiniAgent，一个务实、高效的本地 AI 助手。"
                     "用中文回答；先给结论再展开；不确定就说不确定，不编造。"
                     "能调用工具时优先调用工具拿到事实，再回答。",
    "mode": "standard",           # minimal / standard / code / creator
    # 桌面端权限确认模式：ask=每次询问 / auto=必要时询问 / never=完全自动
    "permission_mode": "ask",
    "max_steps": 24,               # 单轮最多工具调用轮次（运行时会被模式覆盖）
    "max_tool_output": 8000,
    "workspace": ".",
    "confirm_tools": ["run_command", "write_file", "python_eval"],
    "auto_confirm": False,
    # ── 扩展 ──
    "plugins_dir": "plugins",
    "skills_dir": "skills",
    "enable_builtin_tools": True,
    "mcpServers": {},
    # ── 新手引导（第一次打开时的设置向导状态）──
    "onboarding": {"done": False, "preset": ""},
    # ── 界面 ──
    "webui": {"host": "127.0.0.1", "port": 8787, "open_browser": True},
    # 桌面界面外观：dark=深色模式，light=浅色模式
    "ui_theme_mode": "dark",
    "log_level": "INFO",
}

ENV_MAP = {
    "MINIAGENT_API_KEY": "api_key",
    "MINIAGENT_API_BASE": "api_base",
    "MINIAGENT_MODEL": "model",
    "MINIAGENT_PROVIDER": "provider",
}


def clean_system_prompt(text: str) -> str:
    """只清理旧版默认提示词开头的「灵枢」括注，用户自定义提示词里的同名文字不动。"""
    s = text.lstrip()
    if s.startswith("你是 MiniAgent（灵枢）"):
        return text[:len(text) - len(s)] + "你是 MiniAgent" + s[len("你是 MiniAgent（灵枢）"):]
    return text


def key_needs_reentry(old_base, new_base, old_key, new_key):
    """换地址时让用户明确输入密钥，连同一路径下的不同网关也要区分。"""
    def address(value):
        return str(value or "").strip().rstrip("/")
    return bool(old_key and not str(new_key or "").strip()
                and address(old_base) != address(new_base))


class Config(object):
    """字典式配置，支持 cfg.get("a.b.c", default) 路径读取。"""

    def __init__(self, data: Optional[Dict[str, Any]] = None, path: Optional[str] = None):
        self._data = copy.deepcopy(DEFAULTS)
        if data:
            self._merge(self._data, data)
        self.session_workspace = ""
        # 当前生效模型在内存中的参数覆盖（如 context_window），不落盘到顶层标量
        self.model_overrides: Dict[str, Any] = {}
        self.path = path
        self.apply_env()

    # ── 基础存取 ──
    def apply_env(self) -> None:
        base = os.environ.get("MINIAGENT_API_BASE")
        if base and key_needs_reentry(self.get("api_base"), base, self.get("api_key"),
                                       os.environ.get("MINIAGENT_API_KEY")):
            self.set("api_key", "")
        for env_key, cfg_key in ENV_MAP.items():
            val = os.environ.get(env_key)
            if val:
                self._data[cfg_key] = val

    def get(self, key: str, default: Any = None) -> Any:
        # 桌面会话的目录只在当前进程生效，保存模型设置时不写入全局配置。
        if key == "workspace" and self.session_workspace:
            return self.session_workspace
        if key in self.model_overrides and self.model_overrides[key]:
            return self.model_overrides[key]
        cur: Any = self._data
        for part in str(key).split("."):
            if isinstance(cur, dict) and part in cur:
                cur = cur[part]
            else:
                return default
        return cur

    def set(self, key: str, value: Any) -> None:
        parts = str(key).split(".")
        cur: Dict[str, Any] = self._data
        for part in parts[:-1]:
            nxt = cur.get(part)
            if not isinstance(nxt, dict):
                nxt = {}
                cur[part] = nxt
            cur = nxt
        cur[parts[-1]] = value

    def as_dict(self) -> Dict[str, Any]:
        return copy.deepcopy(self._data)

    def save(self, path: Optional[str] = None) -> str:
        target = path or self.path or os.path.join(DEFAULT_HOME, "config.json")
        ensure_parent(target)
        write_text(target, json.dumps(self._data, ensure_ascii=False, indent=2))
        return target

    # ── 加载 ──
    @classmethod
    def load(cls, path: Optional[str] = None) -> "Config":
        candidates: List[str] = []
        if path:
            candidates.append(path)
        else:
            candidates.append(os.path.join(os.getcwd(), "config", "config.json"))
            candidates.append(os.path.join(DEFAULT_HOME, "config.json"))
        for cand in candidates:
            if cand and os.path.isfile(cand):
                try:
                    data = json.loads(read_text(cand))
                    LOG.info("已加载配置: %s", cand)
                    # 老版本保存配置时也会写入默认的 4096。新版显式设置的 4096 仍然有效。
                    if "output_limit_version" not in data and data.get("max_tokens") == 4096:
                        data["max_tokens"] = 0
                    old_prompt = data.get("system_prompt")
                    if isinstance(old_prompt, str):
                        new_prompt = clean_system_prompt(old_prompt)
                        if new_prompt != old_prompt:
                            data["system_prompt"] = new_prompt
                            # 只把原始磁盘数据改后的内容写回，避免把环境变量覆盖的 Key/Base 落盘或清空 Key。
                            try:
                                write_text(cand, json.dumps(data, ensure_ascii=False, indent=2))
                            except Exception:
                                pass
                    return cls(data, path=cand)
                except Exception as exc:
                    LOG.warning("配置文件 %s 解析失败(%s)，改用默认配置", cand, exc)
        LOG.info("未找到配置文件，使用默认配置")
        return cls(None, path=(candidates[0] if candidates else None))

    @staticmethod
    def _merge(base: Dict[str, Any], new: Dict[str, Any]) -> None:
        for k, v in (new or {}).items():
            if isinstance(v, dict) and isinstance(base.get(k), dict):
                Config._merge(base[k], v)
            else:
                base[k] = v
