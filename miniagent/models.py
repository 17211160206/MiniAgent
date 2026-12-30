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

# 一条模型允许出现的字段白名单（防写入任意配置键）
MODEL_FIELDS = ("id", "label", "provider", "model", "api_base", "api_key", "enabled",
                "provider_id")
PROVIDER_FIELDS = ("id", "name", "type", "api_base", "api_key", "enabled")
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


class ModelConfigView(object):
    """把某条模型覆盖到基础配置上的只读视图，可直接传给 create_llm。

    只覆盖模型相关字段，其余（temperature / timeout / max_tokens ...）沿用基础配置。
    """

    _OVERLAY = ("provider", "model", "api_base", "api_key")

    def __init__(self, cfg: Any, entry: Dict[str, Any]):
        self._cfg = cfg
        self._entry = entry

    def get(self, key: str, default: Any = None) -> Any:
        if key in self._OVERLAY and key in self._entry:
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
        if provider_id:
            # 挂在供应商下的模型：连接参数由供应商提供，模型本身不落 Key。
            if not label:
                label = model
            return {
                "id": mid,
                "label": label,
                "provider": provider or "",
                "model": model,
                "api_base": base,
                "api_key": "",
                "enabled": bool(item.get("enabled", True)),
                "provider_id": provider_id,
            }
        out = {
            "id": mid,
            "label": label or mid,
            "provider": provider or "openai_compat",
            "model": model,
            "api_base": base,
            "api_key": str(item.get("api_key", "") or ""),
            "enabled": bool(item.get("enabled", True)),
        }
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
        return {
            "id": pid,
            "name": name,
            "type": ptype,
            "api_base": base,
            "api_key": str(item.get("api_key", "") or ""),
            "enabled": bool(item.get("enabled", True)),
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
            else:
                ptype = "anthropic" if out.get("provider") == "anthropic" else "openai"
                out["provider"] = "anthropic" if ptype == "anthropic" else "openai_compat"
                out["api_base"] = ""
                out["api_key"] = ""
                out["provider_name"] = ""
            out["provider_type"] = ptype
            return out
        provider = str(out.get("provider", "") or "")
        out["provider_name"] = self._infer_provider_name(provider, out.get("api_base", ""))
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
        norm = {
            "id": pid,
            "name": name,
            "type": ptype,
            "api_base": base,
            "api_key": key,
            "enabled": enabled,
        }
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
        for e in self._entries:
            resolved = self._resolved(e)
            p = resolved["provider"]
            if p not in groups:
                groups[p] = {"provider": p, "label": _PROVIDER_LABELS.get(p, p),
                             "models": []}
            groups[p]["models"].append(self.public(resolved))
        return [groups[k] for k in sorted(groups.keys())]

    def list_models(self, provider: Optional[str] = None) -> List[Dict[str, Any]]:
        out = []
        for e in self._entries:
            resolved = self._resolved(e)
            if provider and resolved["provider"] != provider:
                continue
            out.append(self.public(resolved))
        return out

    def public(self, entry: Dict[str, Any]) -> Dict[str, Any]:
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
            "active": False,  # 由 catalog() 填
        }

    def catalog(self) -> Dict[str, Any]:
        """给界面的完整快照。"""
        cur = self.active_id()
        models = []
        for e in self._entries:
            p = self.public(e)
            p["active"] = (e["id"] == cur)
            models.append(p)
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

    def _sync_scalars(self) -> None:
        """把当前生效模型同步到顶层标量，保持 CLI/环境变量等旧路径可用。"""
        cur = self.active()
        if cur:
            for k in ("provider", "model", "api_base", "api_key"):
                self.cfg.set(k, cur.get(k, ""))
            self.cfg.set("active_model", cur["id"])

    def set_active(self, mid: str) -> Dict[str, Any]:
        entry = self.get(mid)
        if not entry:
            return {"ok": False, "message": "没有这个模型：%s" % mid}
        if not entry.get("enabled", True):
            return {"ok": False, "message": "这个模型已停用，先启用再切换"}
        self.cfg.set("active_model", mid)
        self._flush()
        self._sync_scalars()
        self.cfg.save(self.config_path)
        return {"ok": True, "message": "已切换到 %s（%s）" % (entry["label"], entry["model"]),
                "catalog": self.catalog()}

    def upsert(self, item: Dict[str, Any]) -> Dict[str, Any]:
        """新增或修改一条模型。api_key 留空表示「不修改已保存的 Key」。"""
        norm = self._normalize(item)
        if not norm:
            return {"ok": False, "message": "模型信息不完整：需要合法的 id、provider 和模型名"}
        existing = self._stored(norm["id"])
        if (existing and not norm.get("provider_id") and "api_base" not in item
                and existing.get("provider") == norm.get("provider")):
            norm["api_base"] = existing.get("api_base", "")
        if existing and not norm.get("provider_id") and not norm.get("api_key"):
            if key_needs_reentry(existing.get("api_base"), norm["api_base"], existing.get("api_key"), ""):
                return {"ok": False, "message": "服务地址已改变，请重新填写 API Key。"}
            norm["api_key"] = existing.get("api_key", "")
        replaced = False
        for i, e in enumerate(self._entries):
            if e["id"] == norm["id"]:
                self._entries[i] = norm
                replaced = True
                break
        if not replaced:
            self._entries.append(norm)
        self._entries.sort(key=lambda e: e["id"])
        self._flush()
        # 编辑的正是当前生效模型时，把改动同步到顶层标量
        if norm["id"] == self.active_id():
            self._sync_scalars()
        self.cfg.save(self.config_path)
        return {"ok": True, "message": "已保存模型 %s" % norm["label"],
                "catalog": self.catalog()}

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
