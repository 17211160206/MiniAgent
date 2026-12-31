# -*- coding: utf-8 -*-
"""模型注册表：把「单个模型标量配置」升级成「可管理多个模型的目录」。

设计灵感来自插件化架构里「模型是可插拔路由」的思路（参考开源项目 DeepSeek Harness 的公开设计思路；对方许可证以其仓库声明为准）。
本文件为独立实现，未使用、未复制任何第三方项目源码。

兼容性（重要）：
  - 旧配置只有 provider / model / api_base / api_key 四个标量；
    注册表会自动把它们包装成一条 id="default" 的模型，行为完全不变。
  - 新配置用 models: [ {id, label, provider, model, api_base, api_key, enabled} ]
    + active_model: "<id>"。
  - 无论新旧，顶层四个标量始终表示「当前生效模型」，写入配置时同步刷新，
    这样 CLI 的 --model、环境变量、老代码路径都不需要改。

安全：对外输出目录时不回显完整 API Key，只给 has_key 布尔；配置只写用户目录。
"""

from __future__ import annotations

import os
import re
import uuid
from typing import Any, Dict, List, Optional

from .config import DEFAULT_HOME, key_needs_reentry
from .util import deep_merge

# 一条模型允许出现的字段白名单（防写入任意配置键）
MODEL_FIELDS = ("id", "label", "provider", "model", "api_base", "api_key", "enabled",
                "provider_id", "context_window", "max_output", "input_types", "tool_use",
                "thinking", "effort", "reasoning_key", "extra_body", "user_overrides", "cost")
PROVIDER_FIELDS = ("id", "name", "type", "api_base", "api_key", "enabled",
                   "custom_headers", "extra_body", "catalog_id", "source")

# 用户可在编辑弹窗里手动指定、自动刷新时不允许覆盖的字段
OVERRIDABLE_FIELDS = ("context_window", "max_output", "input_types", "thinking",
                      "tool_use", "reasoning_key")
INPUT_TYPES = ("text", "image", "audio", "video", "pdf")
EFFORT_LEVELS = ("minimal", "low", "medium", "high", "xhigh", "max")
ALLOWED_PROVIDERS = ("mock", "ollama", "openai_compat", "anthropic")

# create_llm 历来接受的别名，统一归一化到标准来源
_PROVIDER_ALIASES = {
    "openai": "openai_compat",
    "compat": "openai_compat",
    "deepseek": "openai_compat",
    "openai_compat": "openai_compat",
    "ollama": "ollama",
    "ollama_native": "ollama",
    "mock": "mock",
    "anthropic": "anthropic",
    "claude": "anthropic",
}

# 供应商类型：只负责协议格式，openai_compat 视为 openai 协议
_PROVIDER_TYPE_ALIASES = {
    "openai": "openai",
    "openai_compat": "openai",
    "anthropic": "anthropic",
}
_PROVIDER_DEFAULT_BASE = {
    "openai": "https://api.openai.com/v1",
    "anthropic": "https://api.anthropic.com",
}

# id 只允许字母数字 / 点 / 短横 / 下划线，避免拿它拼路径或当命令参数
_ID_RE = re.compile(r"^[A-Za-z0-9._-]{1,48}$")


def _normalize_provider_safe(item: Any) -> Optional[Dict[str, Any]]:
    return ModelRegistry._normalize_provider(item)


def _safe_int(value: Any, default: int = 0) -> int:
    try:
        n = int(value)
    except (TypeError, ValueError):
        return default
    return n if n >= 0 else default


def norm_headers(value: Any) -> Dict[str, str]:
    """清理自定义请求头：去掉换行符，防 HTTP 头注入。"""
    out: Dict[str, str] = {}
    if isinstance(value, dict):
        for k, v in value.items():
            name = str(k or "").strip().replace("\r", "").replace("\n", "")
            val = str(v if v is not None else "").replace("\r", "").replace("\n", "")
            if name and val:
                out[name] = val
    return out


def headers_to_text(headers: Dict[str, str]) -> str:
    return "\n".join("%s: %s" % (k, v) for k, v in (headers or {}).items())


def parse_headers_text(text: str) -> Dict[str, str]:
    headers: Dict[str, str] = {}
    for line in str(text or "").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or ":" not in line:
            continue
        name, val = line.split(":", 1)
        name, val = name.strip(), val.strip()
        if name and val:
            headers[name] = val
    return headers


def norm_input_types(value: Any) -> Optional[List[str]]:
    if value is None:
        return None
    if not isinstance(value, (list, tuple)):
        return None
    out: List[str] = []
    for v in value:
        s = str(v or "").strip().lower()
        if s in INPUT_TYPES and s not in out:
            out.append(s)
    if not out:
        return ["text"]
    return [t for t in INPUT_TYPES if t in out]


def norm_thinking(value: Any) -> Optional[Dict[str, Any]]:
    if value is None:
        return None
    if isinstance(value, bool):
        return {"supported": value, "always": False, "efforts": [], "default_effort": ""}
    if not isinstance(value, dict):
        return None
    supported = bool(value.get("supported", True))
    always = bool(value.get("always", False)) and supported
    raw_efforts = value.get("efforts") or []
    if not isinstance(raw_efforts, (list, tuple)):
        raw_efforts = []
    efforts = [e for e in EFFORT_LEVELS if e in [str(x).lower() for x in raw_efforts]]
    default_effort = str(value.get("default_effort") or "").strip().lower()
    if default_effort == "off":
        default_effort = "none"
    if default_effort not in efforts:
        default_effort = ("high" if "high" in efforts else efforts[0]) if efforts else ""
    if not supported:
        efforts = []
        default_effort = ""
        always = False
    result = {"supported": supported, "always": always,
              "efforts": efforts, "default_effort": default_effort}
    # 保存模型时保留目录提供的有效预算边界。
    budget = value.get("budget")
    if supported and isinstance(budget, dict):
        bounds = {k: _safe_int(budget.get(k)) for k in ("min", "max")}
        if any(v > 0 for v in bounds.values()):
            result["budget"] = {k: v for k, v in bounds.items() if v > 0}
    return result


def effort_codes(entry: Optional[Dict[str, Any]]) -> List[str]:
    """界面和配置工具共用同一份可选档位。"""
    thinking = (entry or {}).get("thinking")
    if not isinstance(thinking, dict):
        return ["low", "high", "max", "none"]
    if not thinking.get("supported"):
        return []
    codes = [e for e in EFFORT_LEVELS if e in (thinking.get("efforts") or [])] or ["high"]
    if not thinking.get("always"):
        codes.append("none")
    return codes


def norm_effort(value: Any) -> str:
    e = str(value or "").strip().lower()
    if e == "off":
        e = "none"
    return e if e in ("none",) + EFFORT_LEVELS else ""


class ModelConfigView(object):
    """把某条模型覆盖到基础配置上的只读视图，可直接传给 create_llm。

    覆盖连接、上下文、输出、思考等模型级参数，其余（temperature / timeout 等）沿用基础配置。
    """

    _OVERLAY = ("provider", "model", "api_base", "api_key", "context_window",
                "thinking", "input_types", "tool_use", "custom_headers", "extra_body")

    def __init__(self, cfg: Any, entry: Dict[str, Any]):
        self._cfg = cfg
        self._entry = entry

    def get(self, key: str, default: Any = None) -> Any:
        if key == "max_tokens":
            mo = _safe_int(self._entry.get("max_output"), 0)
            return mo if mo > 0 else self._cfg.get(key, default)
        if key == "reasoning_effort":
            eff = str(self._entry.get("effort") or "").strip()
            return eff if eff else self._cfg.get(key, default)
        if key == "reasoning_key":
            rk = str(self._entry.get("reasoning_key") or "").strip()
            return rk if rk else self._cfg.get(key, default)
        if key in self._OVERLAY and self._entry.get(key) is not None:
            return self._entry.get(key)
        return self._cfg.get(key, default)

    def set(self, key: str, value: Any) -> None:
        # 视图只读：改配置请走 ModelRegistry / Config 本身
        raise AttributeError("ModelConfigView 是只读视图")


class ModelRegistry(object):
    """模型目录 + 当前生效模型。所有写操作落到 cfg，并保存到 config_path。

    config_path 由 Runtime 传入（跟随 rt.home）。测试/自定义 --home 时会写进
    临时目录，不会污染用户真实的 ~/.miniagent/config.json。
    即便独立使用、未传显式路径，也会优先跟随 cfg 自身携带的路径信息。
    """

    def __init__(self, cfg: Any, config_path: Optional[str] = None):
        self.cfg = cfg
        self.config_path = self._resolve_path(cfg, config_path)
        self._entries: List[Dict[str, Any]] = []
        self._reload()

    def _sync_model_overrides(self) -> None:
        """把当前模型的上下文窗口同步到运行时内存视图，供压缩水位与上下文面板读取。"""
        overrides: Dict[str, Any] = {}
        try:
            active = self.active()
        except Exception:
            active = None
        if active:
            cw = _safe_int(active.get("context_window"), 0)
            if cw > 0:
                overrides["context_window"] = cw
        try:
            self.cfg.model_overrides = overrides
        except Exception:
            pass

    @staticmethod
    def _resolve_path(cfg: Any, config_path: Optional[str]) -> str:
        """决定落盘位置：显式参数 > cfg.config_target > cfg.path > 用户默认目录。

        显式参数由 Runtime 传入（跟随 rt.home）；后两者让独立使用注册表时
        也跟着 Config 走，避免测试 / 脚本把数据写进用户真实配置。
        """
        for candidate in (config_path,
                          getattr(cfg, "config_target", None),
                          getattr(cfg, "path", None)):
            if candidate:
                s = str(candidate).strip()
                if s:
                    return s
        return os.path.join(DEFAULT_HOME, "config.json")

    # ── 读取 / 规范化 ──────────────────────────────────────────
    def _reload(self) -> None:
        raw = self.cfg.get("models", [])
        entries: List[Dict[str, Any]] = []
        if isinstance(raw, list):
            for item in raw:
                norm = self._normalize(item)
                if norm:
                    entries.append(norm)
        if not entries:
            # 旧配置兼容：把四个标量包装成一条默认模型
            legacy = {
                "id": "default",
                "label": str(self.cfg.get("model", "") or "默认模型"),
                "provider": str(self.cfg.get("provider", "openai_compat") or "openai_compat"),
                "model": str(self.cfg.get("model", "") or ""),
                "api_base": str(self.cfg.get("api_base", "") or ""),
                "api_key": str(self.cfg.get("api_key", "") or ""),
                "enabled": True,
            }
            if legacy["model"]:
                entries.append(legacy)
        # 去重（同 id 保留最后一条）
        seen: Dict[str, Dict[str, Any]] = {}
        for e in entries:
            seen[e["id"]] = e
        self._entries = [seen[k] for k in sorted(seen.keys())]
        self._sync_model_overrides()

    @staticmethod
    def _model_extra(item: Dict[str, Any]) -> Dict[str, Any]:
        raw_cost = item.get("cost")
        cost = None
        if isinstance(raw_cost, dict) and raw_cost:
            cost = {k: v for k, v in raw_cost.items()
                    if isinstance(v, (int, float))}
            cost = cost or None
        overrides = item.get("user_overrides") or []
        if not isinstance(overrides, list):
            overrides = []
        clean_overrides = []
        for f in overrides:
            if f in OVERRIDABLE_FIELDS and f not in clean_overrides:
                clean_overrides.append(f)
        extra_body = item.get("extra_body")
        return {
            "context_window": _safe_int(item.get("context_window"), 0),
            "max_output": _safe_int(item.get("max_output"), 0),
            "input_types": norm_input_types(item.get("input_types")),
            "tool_use": True if item.get("tool_use") is None else bool(item.get("tool_use")),
            "thinking": norm_thinking(item.get("thinking")),
            "effort": norm_effort(item.get("effort")),
            "reasoning_key": str(item.get("reasoning_key") or "").strip()[:60],
            "extra_body": deep_merge({}, extra_body) if isinstance(extra_body, dict) else {},
            "user_overrides": clean_overrides,
            "cost": cost,
        }

    @staticmethod
    def _normalize(item: Any) -> Optional[Dict[str, Any]]:
        if not isinstance(item, dict):
            return None
        mid = str(item.get("id", "") or "").strip()
        raw_provider = str(item.get("provider", "") or "").strip().lower()
        provider = _PROVIDER_ALIASES.get(raw_provider, "")
        model = str(item.get("model", "") or "").strip()
        provider_id = str(item.get("provider_id", "") or "").strip()
        if not _ID_RE.match(mid) or not model:
            return None
        if provider_id and not _ID_RE.match(provider_id):
            return None
        if raw_provider and not provider:
            return None
        base = str(item.get("api_base", "") or "").strip()
        if base and not (base.startswith("http://") or base.startswith("https://")):
            return None
        label = str(item.get("label", "") or "").strip()
        extra = ModelRegistry._model_extra(item)
        if provider_id:
            # 挂在供应商下的模型：连接参数由供应商提供，模型本身不落 Key。
            if not label:
                label = model
            out = {
                "id": mid,
                "label": label,
                "provider": provider or "",
                "model": model,
                "api_base": base,
                "api_key": "",
                "enabled": bool(item.get("enabled", True)),
                "provider_id": provider_id,
            }
        else:
            out = {
                "id": mid,
                "label": label or mid,
                "provider": provider or "openai_compat",
                "model": model,
                "api_base": base,
                "api_key": str(item.get("api_key", "") or ""),
                "enabled": bool(item.get("enabled", True)),
            }
        out.update(extra)
        return out

    @staticmethod
    def _normalize_provider(item: Any) -> Optional[Dict[str, Any]]:
        if not isinstance(item, dict):
            return None
        pid = str(item.get("id", "") or "").strip()
        name = str(item.get("name", "") or "").strip()
        raw_type = str(item.get("type", "") or "").strip().lower()
        ptype = _PROVIDER_TYPE_ALIASES.get(raw_type, "")
        if not _ID_RE.match(pid) or not name or len(name) > 40 or not ptype:
            return None
        base = str(item.get("api_base", "") or "").strip()
        if not base:
            base = _PROVIDER_DEFAULT_BASE.get(ptype, "")
        if base and not (base.startswith("http://") or base.startswith("https://")):
            return None
        extra_body = item.get("extra_body")
        return {
            "id": pid,
            "name": name,
            "type": ptype,
            "api_base": base,
            "api_key": str(item.get("api_key", "") or ""),
            "enabled": bool(item.get("enabled", True)),
            "custom_headers": norm_headers(item.get("custom_headers")),
            "extra_body": deep_merge({}, extra_body) if isinstance(extra_body, dict) else {},
            "catalog_id": str(item.get("catalog_id", "") or "").strip()[:60],
            "source": str(item.get("source", "") or "custom").strip()[:20],
        }

    @staticmethod
    def _slugify(name: str) -> str:
        slug = re.sub(r"[^A-Za-z0-9._-]+", "-", str(name or "").strip().lower())
        slug = re.sub(r"-{2,}", "-", slug).strip("-._")
        return slug[:48].strip("-._")

    def _stored(self, mid: str) -> Optional[Dict[str, Any]]:
        for e in self._entries:
            if e["id"] == mid:
                return e
        return None

    @staticmethod
    def _infer_provider_name(provider: str, base: str) -> str:
        if provider == "mock":
            return "演示模式"
        if provider == "ollama":
            return "Ollama"
        host = str(base or "").lower()
        for prefix in ("http://", "https://"):
            if host.startswith(prefix):
                host = host[len(prefix):]
                break
        host = host.split("/", 1)[0]
        if host == "deepseek.com" or host.endswith(".deepseek.com"):
            return "DeepSeek"
        if host == "openai.com" or host.endswith(".openai.com"):
            return "OpenAI"
        if host == "anthropic.com" or host.endswith(".anthropic.com"):
            return "Anthropic"
        if host.endswith("moonshot.cn"):
            return "Kimi"
        if host.endswith("bigmodel.cn"):
            return "智谱"
        if host.endswith("siliconflow.cn"):
            return "SiliconFlow"
        if host.endswith("dashscope.aliyuncs.com"):
            return "通义千问"
        return ""

    def _resolved(self, entry: Any) -> Dict[str, Any]:
        """把存储态条目解析成实际连接参数（继承供应商的地址 / Key / 协议）。"""
        if not isinstance(entry, dict):
            return {}
        out = dict(entry)
        pid = str(out.get("provider_id", "") or "").strip()
        out["provider_id"] = pid
        if pid:
            prov = self.get_provider(pid)
            if prov:
                ptype = prov.get("type", "openai")
                out["provider"] = "anthropic" if ptype == "anthropic" else "openai_compat"
                out["api_base"] = prov.get("api_base", "")
                out["api_key"] = prov.get("api_key", "")
                out["provider_name"] = prov.get("name", "")
                out["custom_headers"] = norm_headers(prov.get("custom_headers"))
                out["extra_body"] = deep_merge(prov.get("extra_body") or {},
                                               entry.get("extra_body") or {})
                out["catalog_id"] = prov.get("catalog_id", "")
            else:
                ptype = "anthropic" if out.get("provider") == "anthropic" else "openai"
                out["provider"] = "anthropic" if ptype == "anthropic" else "openai_compat"
                out["api_base"] = ""
                out["api_key"] = ""
                out["provider_name"] = ""
                out["custom_headers"] = {}
                out["catalog_id"] = ""
            out["provider_type"] = ptype
            return out
        provider = str(out.get("provider", "") or "")
        out["provider_name"] = self._infer_provider_name(provider, out.get("api_base", ""))
        out["custom_headers"] = {}
        out["catalog_id"] = ""
        if provider == "anthropic":
            out["provider_type"] = "anthropic"
        elif provider == "openai_compat":
            out["provider_type"] = "openai"
        else:
            out["provider_type"] = ""
        return out

    def providers(self) -> List[Dict[str, Any]]:
        """供应商列表（规范化副本，按配置顺序，跳过坏项）。"""
        raw = self.cfg.get("providers", [])
        out: List[Dict[str, Any]] = []
        seen = set()
        if isinstance(raw, list):
            for item in raw:
                norm = self._normalize_provider(item)
                if norm and norm["id"] not in seen:
                    seen.add(norm["id"])
                    out.append(norm)
        return out

    def get_provider(self, pid: str) -> Optional[Dict[str, Any]]:
        want = str(pid or "").strip()
        if not want:
            return None
        for p in self.providers():
            if p["id"] == want:
                return p
        return None

    def upsert_provider(self, item: Dict[str, Any]) -> Dict[str, Any]:
        if not isinstance(item, dict):
            return {"ok": False, "message": "供应商信息格式不对"}
        name = str(item.get("name", "") or "").strip()
        if not name:
            return {"ok": False, "message": "供应商名称不能为空"}
        if len(name) > 40:
            return {"ok": False, "message": "供应商名称不能超过 40 个字符"}
        raw_type = str(item.get("type", "") or "").strip().lower()
        ptype = _PROVIDER_TYPE_ALIASES.get(raw_type, "")
        if not ptype:
            return {"ok": False, "message": "不认识的供应商类型：%s" % raw_type}
        base = str(item.get("api_base", "") or "").strip()
        if not base:
            base = _PROVIDER_DEFAULT_BASE.get(ptype, "")
        if not (base.startswith("http://") or base.startswith("https://")):
            return {"ok": False, "message": "服务地址要以 http:// 或 https:// 开头"}
        provs = self.providers()
        existing_ids = set(p["id"] for p in provs)
        requested = str(item.get("id", "") or "").strip()
        if requested and _ID_RE.match(requested):
            pid = requested
        else:
            slug = self._slugify(name)
            if slug and _ID_RE.match(slug):
                pid = slug
                suffix = 2
                while pid in existing_ids:
                    tail = "-%d" % suffix
                    pid = slug[:48 - len(tail)] + tail
                    suffix += 1
            else:
                pid = "p_" + uuid.uuid4().hex[:8]
                while pid in existing_ids:
                    pid = "p_" + uuid.uuid4().hex[:8]
        existing = None
        for p in provs:
            if p["id"] == pid:
                existing = p
                break
        key = str(item.get("api_key", "") or "")
        if existing and key_needs_reentry(existing["api_base"], base, existing["api_key"], key):
            return {"ok": False, "message": "服务地址已改变，请在设置中为新地址重新填写 API Key。"}
        if not key.strip() and existing:
            key = existing.get("api_key", "")
        if "enabled" in item and item.get("enabled") is not None:
            enabled = bool(item.get("enabled"))
        elif existing:
            enabled = bool(existing.get("enabled", True))
        else:
            enabled = True
        merged_in = dict(existing) if existing else {}
        merged_in.update(item or {})
        norm = _normalize_provider_safe({
            "id": pid,
            "name": name,
            "type": ptype,
            "api_base": base,
            "api_key": key,
            "enabled": enabled,
            "custom_headers": merged_in.get("custom_headers"),
            "extra_body": merged_in.get("extra_body"),
            "catalog_id": merged_in.get("catalog_id"),
            "source": merged_in.get("source", "custom"),
        })
        if norm is None:
            return {"ok": False, "message": "供应商信息不合法"}
        new_list = [norm if p["id"] == pid else p for p in provs]
        if existing is None:
            new_list.append(norm)
        self.cfg.set("providers", new_list)
        active_stored = self._stored(self.active_id())
        if active_stored and active_stored.get("provider_id") == pid:
            self._sync_scalars()
        self.cfg.save(self.config_path)
        return {"ok": True, "id": pid, "message": "已保存供应商 %s" % name,
                "provider": dict(norm), "catalog": self.catalog()}

    def remove_provider(self, pid: str) -> Dict[str, Any]:
        want = str(pid or "").strip()
        provs = self.providers()
        if not any(p["id"] == want for p in provs):
            return {"ok": False, "message": "没有这个供应商：%s" % pid}
        self.cfg.set("providers", [p for p in provs if p["id"] != want])
        kept = [e for e in self._entries if str(e.get("provider_id", "") or "") != want]
        removed = len(self._entries) - len(kept)
        self._entries = kept
        # 顶层字段还指向刚删除的供应商，不能再用它们恢复旧模型。
        if not self.active_id():
            fallback = "default" if "default" not in self.ids() else "mock_" + uuid.uuid4().hex[:12]
            self._entries.append({
                "id": fallback,
                "label": "默认模型",
                "provider": "mock",
                "model": "演示模式",
                "api_base": "",
                "api_key": "",
                "enabled": True,
            })
        self._flush()
        self._sync_scalars()
        self.cfg.save(self.config_path)
        return {"ok": True,
                "message": "已删除供应商 %s（同时移除 %d 个模型）" % (want, removed),
                "catalog": self.catalog()}

    # ── 查询 ──────────────────────────────────────────────────
    def entries(self) -> List[Dict[str, Any]]:
        return [dict(e) for e in self._entries]

    def ids(self) -> List[str]:
        return [e["id"] for e in self._entries]

    def get(self, mid: str) -> Optional[Dict[str, Any]]:
        for e in self._entries:
            if e["id"] == mid:
                return self._resolved(e)
        return None

    def active_id(self) -> str:
        want = str(self.cfg.get("active_model", "") or "").strip()
        if want and any(e["id"] == want and e["enabled"] for e in self._entries):
            return want
        for e in self._entries:
            if e["enabled"]:
                return e["id"]
        return ""

    def active(self) -> Optional[Dict[str, Any]]:
        mid = self.active_id()
        return self.get(mid) if mid else None

    def resolve(self, mid: Optional[str] = None) -> Optional[ModelConfigView]:
        """取一条模型的配置视图；mid 为空则取当前生效模型。"""
        entry = self.get(mid) if mid else self.active()
        if not entry:
            return None
        return ModelConfigView(self.cfg, entry)

    def list_providers(self) -> List[Dict[str, Any]]:
        """按来源分组的目录，供界面渲染（不回显 Key）。"""
        groups: Dict[str, Dict[str, Any]] = {}
        active = self.active_id()
        for e in self._entries:
            resolved = self._resolved(e)
            p = resolved["provider"]
            if p not in groups:
                groups[p] = {"provider": p, "label": _PROVIDER_LABELS.get(p, p),
                             "models": []}
            groups[p]["models"].append(self.public(resolved, active))
        return [groups[k] for k in sorted(groups.keys())]

    def list_models(self, provider: Optional[str] = None) -> List[Dict[str, Any]]:
        out = []
        active = self.active_id()
        for e in self._entries:
            resolved = self._resolved(e)
            if provider and resolved["provider"] != provider:
                continue
            out.append(self.public(resolved, active))
        return out

    def public(self, entry: Dict[str, Any], active: Optional[str] = None) -> Dict[str, Any]:
        """对外输出：抹掉 API Key 明文，只保留是否设置过。"""
        r = self._resolved(entry)
        return {
            "id": r["id"],
            "label": r["label"],
            "provider": r["provider"],
            "provider_id": str(r.get("provider_id", "") or ""),
            "provider_name": str(r.get("provider_name", "") or ""),
            "model": r["model"],
            "api_base": r["api_base"],
            "has_key": bool(r.get("api_key")),
            "enabled": bool(r.get("enabled", True)),
            "active": r["id"] == (self.active_id() if active is None else active),
            "context_window": _safe_int(r.get("context_window"), 0),
            "max_output": _safe_int(r.get("max_output"), 0),
            "input_types": r.get("input_types"),
            "tool_use": bool(r.get("tool_use", True)),
            "thinking": r.get("thinking"),
            "effort": str(r.get("effort") or ""),
            "reasoning_key": str(r.get("reasoning_key") or ""),
            "user_overrides": list(r.get("user_overrides") or []),
            "cost": r.get("cost"),
        }

    def raw(self, mid: str) -> Optional[Dict[str, Any]]:
        """返回未合并供应商字段的存储态副本（供编辑弹窗回显模型自身参数）。"""
        e = self._stored(str(mid or ""))
        return dict(e) if e else None

    def catalog(self) -> Dict[str, Any]:
        """给界面的完整快照。"""
        cur = self.active_id()
        models = [self.public(e, cur) for e in self._entries]
        return {
            "active_model": cur,
            "models": models,
            "providers": self.list_providers(),
            "count": len(models),
            "config_path": self.config_path,
        }

    # ── 写操作 ────────────────────────────────────────────────
    def _flush(self) -> None:
        """只写回模型目录本身。

        顶层四个标量代表「当前生效模型」，只在 active 真正变化时才同步，
        否则编辑/停用一条非当前模型会误改正在用的配置。
        """
        self.cfg.set("models", self.entries())
        self._sync_model_overrides()

    def _sync_scalars(self) -> None:
        """把当前生效模型同步到顶层标量，保持 CLI/环境变量等旧路径可用。"""
        cur = self.active()
        if cur:
            for k in ("provider", "model", "api_base", "api_key"):
                self.cfg.set(k, cur.get(k, ""))
            self.cfg.set("active_model", cur["id"])
            eff = str(cur.get("effort") or "").strip()
            if eff:
                self.cfg.set("reasoning_effort", eff)
        self._sync_model_overrides()

    def set_active(self, mid: str) -> Dict[str, Any]:
        entry = self.get(mid)
        if not entry:
            return {"ok": False, "message": "没有这个模型：%s" % mid}
        if not entry.get("enabled", True):
            return {"ok": False, "message": "这个模型已停用，先启用再切换"}
        # 切到新模型时，若它有独立思考记忆则恢复；否则校验当前全局档位是否被支持
        eff = str(entry.get("effort") or "").strip()
        if eff:
            self.cfg.set("reasoning_effort", eff)
        else:
            t = entry.get("thinking")
            if isinstance(t, dict) and t.get("supported"):
                allowed = list(t.get("efforts") or [])
                cur_eff = str(self.cfg.get("reasoning_effort", "") or "").strip().lower()
                if cur_eff == "off":
                    cur_eff = "none"
                if cur_eff and allowed and cur_eff not in allowed:
                    # none 对可关闭模型合法（即使不在 allowed 列表里），但对强制思考模型要回退默认档。
                    if cur_eff == "none" and not t.get("always"):
                        pass
                    else:
                        fallback = t.get("default_effort") or allowed[0]
                        self.cfg.set("reasoning_effort", fallback)
        self.cfg.set("active_model", mid)
        self._flush()
        self._sync_scalars()
        self.cfg.save(self.config_path)
        return {"ok": True, "message": "已切换到 %s（%s）" % (entry["label"], entry["model"]),
                "catalog": self.catalog()}

    def _store_norm(self, norm: Dict[str, Any]) -> None:
        for i, e in enumerate(self._entries):
            if e["id"] == norm["id"]:
                self._entries[i] = norm
                self._entries.sort(key=lambda x: x["id"])
                return
        self._entries.append(norm)
        self._entries.sort(key=lambda x: x["id"])

    def _build_upsert_norm(self, item: Dict[str, Any], user_edit: bool) -> Optional[Dict[str, Any]]:
        raw_item = item if isinstance(item, dict) else {}
        existing = self._stored(str(raw_item.get("id", "") or "").strip())
        merged = dict(existing) if existing else {}
        merged.update(raw_item)
        norm = self._normalize(merged)
        if not norm:
            return None
        if (existing and not norm.get("provider_id") and "api_base" not in raw_item
                and existing.get("provider") == norm.get("provider")):
            norm["api_base"] = existing.get("api_base", "")
        if existing and not norm.get("provider_id") and not str(raw_item.get("api_key") or "").strip():
            if key_needs_reentry(existing.get("api_base"), norm["api_base"], existing.get("api_key"), ""):
                return None
            norm["api_key"] = existing.get("api_key", "")
        if "user_overrides" in raw_item:
            overrides = list(norm.get("user_overrides") or [])
        else:
            overrides = list(existing.get("user_overrides") or []) if existing else []
        if user_edit and "user_overrides" not in raw_item:
            for f in OVERRIDABLE_FIELDS:
                if f in raw_item and (not existing or existing.get(f) != norm.get(f)):
                    if f not in overrides:
                        overrides.append(f)
        norm["user_overrides"] = overrides
        return norm

    def upsert(self, item: Dict[str, Any], user_edit: bool = False) -> Dict[str, Any]:
        """新增或修改一条模型。api_key 留空表示「不修改已保存的 Key」。

        user_edit=True（编辑弹窗手动保存）时，改动过的能力字段会记入 user_overrides，
        之后自动刷新目录元数据不会覆盖它们。
        """
        raw_item = item if isinstance(item, dict) else {}
        norm = self._build_upsert_norm(raw_item, user_edit)
        if not norm:
            existing = self._stored(str(raw_item.get("id", "") or "").strip())
            if existing and key_needs_reentry(existing.get("api_base"), str(raw_item.get("api_base", existing.get("api_base")) or ""), existing.get("api_key"), ""):
                return {"ok": False, "message": "服务地址已改变，请重新填写 API Key。"}
            return {"ok": False, "message": "模型信息不完整：需要合法的 id、provider 和模型名"}
        self._store_norm(norm)
        self._flush()
        # 编辑的正是当前生效模型时，把改动同步到顶层标量
        if norm["id"] == self.active_id():
            self._sync_scalars()
        self.cfg.save(self.config_path)
        return {"ok": True, "message": "已保存模型 %s" % norm["label"],
                "catalog": self.catalog()}

    def make_model_id(self, provider_id: str, model_name: str) -> str:
        slug = re.sub(r"[^A-Za-z0-9._-]", "-", str(model_name or ""))[:24].strip("-") or "m"
        base = ((str(provider_id or "m") + "-" + slug) if provider_id else slug)[:46]
        mid = base
        existing = set(self.ids())
        suffix = 2
        while mid in existing:
            tail = "-%d" % suffix
            mid = base[:48 - len(tail)] + tail
            suffix += 1
        return mid

    def upsert_many(self, items: List[Dict[str, Any]]) -> Dict[str, Any]:
        """批量导入新模型：同供应商下已有相同 model ID 的跳过，全程只落盘一次。"""
        by_pair = {}
        for e in self._entries:
            pid = str(e.get("provider_id") or "")
            if pid:
                by_pair[(pid, e.get("model"))] = e
        added_ids: List[str] = []
        skipped = 0
        for item in items or []:
            if not isinstance(item, dict):
                continue
            pid = str(item.get("provider_id") or "").strip()
            model = str(item.get("model") or "").strip()
            if pid and (pid, model) in by_pair:
                skipped += 1
                continue
            data = dict(item)
            existing_by_id = self._stored(str(data.get("id") or "").strip()) if data.get("id") else None
            if existing_by_id is not None and (
                    str(existing_by_id.get("provider_id") or "") != pid
                    or existing_by_id.get("model") != model):
                # 显式 id 撞到其它模型时生成新 id，绝不静默替换别人的模型。
                data["id"] = self.make_model_id(pid, model)
            if not data.get("id"):
                data["id"] = self.make_model_id(pid, model)
            norm = self._build_upsert_norm(data, False)
            if not norm:
                continue
            self._store_norm(norm)
            added_ids.append(norm["id"])
            if pid:
                by_pair[(pid, model)] = norm
        self._flush()
        self.cfg.save(self.config_path)
        return {"ok": True, "count": len(added_ids), "skipped": skipped,
                "ids": added_ids, "catalog": self.catalog()}

    def apply_metadata(self, provider_id: str, info_list: List[Dict[str, Any]]) -> int:
        """用目录/接口的最新元数据刷新已有模型：跳过 user_overrides 里用户手改过的字段。"""
        want_pid = str(provider_id or "").strip()
        info_map = {str(i.get("model") or i.get("id")): i for i in (info_list or [])
                    if isinstance(i, dict) and (i.get("model") or i.get("id"))}
        updated = 0
        for idx, e in enumerate(self._entries):
            if str(e.get("provider_id") or "") != want_pid:
                continue
            info = info_map.get(e.get("model"))
            if not info or info.get("meta_source") == "默认参数":
                continue
            item = dict(e)
            locked = set(e.get("user_overrides") or [])
            changed = False
            for field in OVERRIDABLE_FIELDS:
                if field in locked or field not in info or info[field] is None:
                    continue
                if field in ("context_window", "max_output") and _safe_int(info[field], 0) <= 0:
                    continue
                if field == "input_types" and isinstance(info[field], list) and not info[field]:
                    continue
                new_item = dict(item)
                new_item[field] = info[field]
                candidate = self._model_extra(new_item)
                if candidate.get(field) != item.get(field):
                    item[field] = candidate.get(field)
                    changed = True
            if changed:
                self._entries[idx] = item
                updated += 1
        self._flush()
        self.cfg.save(self.config_path)
        return updated

    def set_effort(self, mid: str, code: str) -> Dict[str, Any]:
        want = str(mid or "").strip() or self.active_id()
        raw_code = str(code or "").strip().lower()
        eff = norm_effort(code)
        if not eff and raw_code not in ("", "off"):
            return {"ok": False, "message": "不支持的思考档位：%s" % code}
        for e in self._entries:
            if e["id"] == want:
                e["effort"] = eff
                if want == self.active_id():
                    self.cfg.set("reasoning_effort", eff or "")
                self._flush()
                self.cfg.save(self.config_path)
                return {"ok": True, "effort": eff}
        return {"ok": False, "message": "没有这个模型：%s" % want}

    def set_max_output(self, mid: str, value: Any) -> Dict[str, Any]:
        """同步当前模型的最大输出上限（供 update_config 修改 max_tokens 时一起更新）。"""
        want = str(mid or "").strip() or self.active_id()
        mo = _safe_int(value, 0)
        for e in self._entries:
            if e["id"] == want:
                e["max_output"] = mo
                self._flush()
                self.cfg.save(self.config_path)
                return {"ok": True, "max_output": mo}
        return {"ok": False, "message": "没有这个模型：%s" % want}

    def clear_overrides(self, mid: str) -> Dict[str, Any]:
        for e in self._entries:
            if e["id"] == mid:
                e["user_overrides"] = []
                self._flush()
                self.cfg.save(self.config_path)
                return {"ok": True}
        return {"ok": False, "message": "没有这个模型"}

    def remove(self, mid: str) -> Dict[str, Any]:
        if not self.get(mid):
            return {"ok": False, "message": "没有这个模型：%s" % mid}
        if len(self._entries) <= 1:
            return {"ok": False, "message": "至少保留一个模型"}
        was_active = (self.active_id() == mid)
        self._entries = [e for e in self._entries if e["id"] != mid]
        if was_active:
            self.cfg.set("active_model", "")
        self._flush()
        self._sync_scalars()
        self.cfg.save(self.config_path)
        return {"ok": True, "message": "已删除模型 %s" % mid,
                "catalog": self.catalog()}

    def toggle(self, mid: str, enabled: bool) -> Dict[str, Any]:
        entry = self.get(mid)
        if not entry:
            return {"ok": False, "message": "没有这个模型：%s" % mid}
        was_active = (self.active_id() == mid)
        for e in self._entries:
            if e["id"] == mid:
                e["enabled"] = bool(enabled)
        if not enabled and was_active:
            self.cfg.set("active_model", "")
        self._flush()
        self._sync_scalars()
        self.cfg.save(self.config_path)
        return {"ok": True, "message": "已%s %s" % ("启用" if enabled else "停用", mid),
                "catalog": self.catalog()}

    def refresh(self) -> None:
        self._reload()


_PROVIDER_LABELS = {
    "mock": "演示模式（不联网）",
    "ollama": "本地模型（Ollama）",
    "openai_compat": "云端 / 兼容接口",
    "anthropic": "Anthropic（Claude）",
}
