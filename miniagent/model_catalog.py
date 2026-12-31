# -*- coding: utf-8 -*-
"""模型目录与元数据补全：合并「供应商接口返回 + models.dev 目录 + 本地家族规则」。

原则：
  1. 只读缓存（跟随 home 目录），不污染用户 config.json。
  2. 字段级合并：原生接口实报优先，models.dev 补空白，家族规则再兜底，最后给保守默认值。
  3. 用户手动改过的字段由 ModelRegistry 的 user_overrides 保护，本模块只负责算出「建议元数据」。
"""

from __future__ import annotations

import json
import os
import ssl
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Callable, Dict, List, Optional

from .config import DEFAULT_HOME
from .models import EFFORT_LEVELS, INPUT_TYPES, norm_effort, norm_input_types, norm_thinking
from .util import LOG, api_request, ensure_parent

CATALOG_URL = "https://models.dev/api.json"
CATALOG_SHARD_URL = "https://models.dev/experimental/v2.0/providers/%s.json"
CACHE_TTL = 6 * 3600  # 6 小时内优先用本地缓存

# 内存缓存：{cache_key: (fetched_at, normalized_models_dict)}
_MEM_CACHE: Dict[str, Any] = {}

# 添加供应商时的常用平台预设（catalog_id 对应 models.dev 的 provider id）
PROVIDER_PRESETS = [
    {"catalog_id": "deepseek", "name": "DeepSeek", "type": "openai",
     "api_base": "https://api.deepseek.com/v1"},
    {"catalog_id": "moonshotai-cn", "name": "Kimi（月之暗面）", "type": "openai",
     "api_base": "https://api.moonshot.cn/v1"},
    {"catalog_id": "alibaba-cn", "name": "阿里云百炼", "type": "openai",
     "api_base": "https://dashscope.aliyuncs.com/compatible-mode/v1"},
    {"catalog_id": "zhipuai", "name": "智谱 GLM", "type": "openai",
     "api_base": "https://open.bigmodel.cn/api/paas/v4"},
    {"catalog_id": "openai", "name": "OpenAI", "type": "openai",
     "api_base": "https://api.openai.com/v1"},
    {"catalog_id": "anthropic", "name": "Anthropic（Claude）", "type": "anthropic",
     "api_base": "https://api.anthropic.com"},
    {"catalog_id": "openrouter", "name": "OpenRouter（聚合平台）", "type": "openai",
     "api_base": "https://openrouter.ai/api/v1"},
    {"catalog_id": "siliconflow", "name": "硅基流动 SiliconFlow", "type": "openai",
     "api_base": "https://api.siliconflow.cn/v1"},
]

# 非对话模型关键词：拉列表时不混进聊天模型选择框
_NON_CHAT_HINTS = (
    "embed", "rerank", "bge-", "gte-", "m3e-", "text-embedding", "whisper",
    "tts", "speech", "transcribe", "dall-e", "stable-diffusion", "flux-", "sdxl",
    "-t2i", "-i2i", "-t2v", "-i2v", "wanx", "cogview",
)


def is_chat_model(model_id: str) -> bool:
    low = str(model_id or "").lower()
    if not low:
        return False
    return not any(h in low for h in _NON_CHAT_HINTS)


def _to_int(value: Any) -> int:
    try:
        n = int(value)
        return n if n > 0 else 0
    except (TypeError, ValueError):
        return 0


def _cap_bool(cap: Any) -> bool:
    if isinstance(cap, bool):
        return cap
    if isinstance(cap, dict):
        return bool(cap.get("supported", True))
    return False


def _norm_modalities(raw: Any) -> Optional[List[str]]:
    """把 text/image/png、application/pdf 或 image 等不同写法统一成 text/image/..."""
    if not isinstance(raw, list) or not raw:
        return None
    out: List[str] = []
    mapping = {"image": "image", "video": "video", "audio": "audio",
               "pdf": "pdf", "file": "pdf"}
    for item in raw:
        s = str(item or "").lower().split("/", 1)[0]
        if "pdf" in str(item).lower():
            key = "pdf"
        elif s in mapping:
            key = mapping[s]
        else:
            key = ""
        if key and key not in out:
            out.append(key)
    if not out:
        return None
    if "text" not in out:
        out.insert(0, "text")
    ordered = [k for k in INPUT_TYPES if k in out]
    return ordered


def _norm_effort_list(raw: Any) -> List[str]:
    out: List[str] = []
    if isinstance(raw, list):
        for v in raw:
            if isinstance(v, dict):
                v = v.get("value") or v.get("id") or v.get("type")
            e = norm_effort(v)
            if e and e != "none" and e not in out:
                out.append(e)
    # 按标准档位顺序排列，菜单显示更整齐
    return [e for e in EFFORT_LEVELS if e in out]


def _thinking_dict(supported: bool, efforts: Optional[List[str]] = None,
                   default_effort: str = "", toggle: bool = True,
                   budget: Any = None) -> Dict[str, Any]:
    effs = _norm_effort_list(efforts)
    if not supported:
        return {"supported": False, "always": False, "efforts": [], "default_effort": ""}
    always = not toggle
    default = default_effort if default_effort in effs else ""
    if not default and effs:
        default = "high" if "high" in effs else effs[0]
    out = {"supported": True, "always": always, "efforts": effs, "default_effort": default}
    if isinstance(budget, dict) and (budget.get("min") or budget.get("max")):
        out["budget"] = {"min": _to_int(budget.get("min")),
                         "max": _to_int(budget.get("max"))}
    return out


def parse_v1_catalog_model(m: Dict[str, Any]) -> Dict[str, Any]:
    """models.dev v1 api.json 模型 → 内部标准元数据。"""
    limit = m.get("limit") if isinstance(m.get("limit"), dict) else {}
    modalities = m.get("modalities") if isinstance(m.get("modalities"), dict) else {}
    thinking = None
    if m.get("reasoning"):
        efforts: List[str] = []
        ro = m.get("reasoning_options")
        if isinstance(ro, list):
            for opt in ro:
                if isinstance(opt, dict):
                    vals = opt.get("values") or opt.get("efforts") or []
                    for v in vals if isinstance(vals, list) else []:
                        e = norm_effort(v if not isinstance(v, dict) else v.get("value"))
                        if e and e != "none" and e not in efforts:
                            efforts.append(e)
        thinking = _thinking_dict(True, efforts)
    cost = None
    if isinstance(m.get("cost"), dict):
        c = {k: m["cost"][k] for k in ("input", "output", "cache_read", "cache_write")
             if isinstance(m["cost"].get(k), (int, float))}
        cost = c or None
    status = str(m.get("status") or "")
    return {
        "name": str(m.get("name") or ""),
        "context_window": _to_int(limit.get("context")),
        "max_output": _to_int(limit.get("output")),
        "input_types": _norm_modalities(modalities.get("input")),
        "thinking": thinking,
        "tool_use": bool(m.get("tool_call", True)),
        "cost": cost,
        "status": status,
    }


def parse_v2_catalog_model(m: Dict[str, Any]) -> Dict[str, Any]:
    """models.dev v2 providers/{id}.json 模型 → 内部标准元数据。"""
    limit = m.get("limit") if isinstance(m.get("limit"), dict) else {}
    modalities = m.get("modalities") if isinstance(m.get("modalities"), dict) else {}
    caps = m.get("capabilities") if isinstance(m.get("capabilities"), dict) else {}
    thinking = None
    r = caps.get("reasoning")
    if isinstance(r, dict) and r.get("supported"):
        efforts = r.get("effort") if isinstance(r.get("effort"), list) else []
        default = r.get("default")
        default_val = default.get("value") if isinstance(default, dict) and default.get("type") == "effort" else ""
        thinking = _thinking_dict(True, efforts, str(default_val or ""),
                                  toggle=bool(r.get("toggle", True)), budget=r.get("budget"))
    elif isinstance(r, bool) and r:
        thinking = _thinking_dict(True)
    cost = None
    tcost = m.get("cost", {}).get("text", {}) if isinstance(m.get("cost"), dict) else {}
    if isinstance(tcost, dict):
        def _price(v: Any) -> Any:
            return v.get("price") if isinstance(v, dict) else v
        c = {}
        if isinstance(_price(tcost.get("input")), (int, float)):
            c["input"] = _price(tcost.get("input"))
        if isinstance(_price(tcost.get("output")), (int, float)):
            c["output"] = _price(tcost.get("output"))
        cost = c or None
    tools_cap = caps.get("tools")
    tool_use = bool(tools_cap.get("supported", True)) if isinstance(tools_cap, dict) else (True if tools_cap is None else bool(tools_cap))
    return {
        "name": str(m.get("name") or ""),
        "context_window": _to_int(limit.get("context")),
        "max_output": _to_int(limit.get("output")),
        "input_types": _norm_modalities(modalities.get("input")),
        "thinking": thinking,
        "tool_use": tool_use,
        "cost": cost,
        "status": str(m.get("status") or ""),
    }


# ── 本地家族规则推断（models.dev 未收录时的兜底） ──────────────────
def guess_by_name(model_id: str) -> Dict[str, Any]:
    m = str(model_id or "").lower()
    base = m.split("/", 1)[1] if "/" in m else m  # 中转站常带 vendor/ 前缀，取后半段识别
    out = {"name": "", "context_window": 0, "max_output": 0, "input_types": None,
           "thinking": None, "tool_use": None, "cost": None, "status": ""}

    if base.startswith("claude"):
        out["context_window"] = 1000000 if any(x in base for x in ("4-6", "4-7", "5-")) else 200000
        out["max_output"] = 64000
        out["input_types"] = ["text", "image", "pdf"]
        if not any(x in base for x in ("haiku-3-5", "3-haiku", "3-5-haiku")):
            if any(x in base for x in ("3-7", "sonnet-4", "opus-4", "claude-4", "haiku-4", "5-")):
                out["thinking"] = _thinking_dict(True, ["low", "medium", "high", "max"], "high")
        return out

    if base.startswith(("gpt-", "o1", "o3", "o4")):
        out["input_types"] = ["text", "image"]
        if base.startswith("gpt-4.1"):
            out["context_window"] = 1047576
        elif base.startswith(("gpt-5", "gpt-6")):
            out["context_window"] = 400000
        else:
            out["context_window"] = 128000
        if base.startswith(("o1", "o3", "o4")):
            out["thinking"] = _thinking_dict(True, ["low", "medium", "high"], "medium", toggle=False)
        elif base.startswith(("gpt-5", "gpt-6")):
            efforts = ["minimal", "low", "medium", "high"]
            out["thinking"] = _thinking_dict(True, efforts, "medium", toggle=("gpt-5.1" in base or "gpt-5.2" in base))
        return out

    if "deepseek" in base:
        if any(k in base for k in ("deepseek-flash", "v4-flash", "v4-pro")):
            out["context_window"] = 1000000
        else:
            out["context_window"] = 128000
        out["max_output"] = 8192
        out["input_types"] = ["text"]
        if "reasoner" in base or any(k in base for k in ("deepseek-flash", "v3.1", "v3.2", "v4")):
            out["thinking"] = _thinking_dict(True, ["low", "high", "max"], "high", toggle=True)
        return out

    if "qwen" in base:
        out["context_window"] = 262144 if "qwen3" in base else 131072
        out["max_output"] = 16384
        is_vl = any(k in base for k in ("vl", "omni"))
        out["input_types"] = ["text", "image"] if is_vl else ["text"]
        if "qwen3" in base and not ("instruct" in base and "thinking" not in base):
            out["thinking"] = _thinking_dict(True, [], toggle=True)
        return out

    if base.startswith("glm"):
        out["context_window"] = 200000 if any(x in base for x in ("4.6", "4.7", "5")) else 131072
        out["input_types"] = ["text", "image"] if "v" in base.split("-")[0] or "-v" in base else ["text"]
        if any(x in base for x in ("4.5", "4.6", "4.7", "glm-5")) and "flash" not in base:
            out["thinking"] = _thinking_dict(True, ["low", "high"], "high", toggle=True)
        return out

    if "kimi" in base or "moonshot" in base:
        out["context_window"] = 262144
        if any(x in base for x in ("k2.5", "k3")):
            out["input_types"] = ["text", "image"]
            out["thinking"] = _thinking_dict(True, ["low", "high", "max"] if "k3" in base else [],
                                              "high" if "k3" in base else "", toggle=True)
        else:
            out["input_types"] = ["text"]
        return out

    if "gemini" in base:
        out["context_window"] = 1048576
        out["input_types"] = ["text", "image", "audio", "video", "pdf"]
        if any(x in base for x in ("2.5", "3")):
            out["thinking"] = _thinking_dict(True, ["low", "medium", "high"], "medium")
        return out

    return out


# ── 供应商原生 /models 返回字段解析 ─────────────────────────────
def parse_api_model(raw: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    mid = str(raw.get("id") or raw.get("name") or "").strip()
    if mid.startswith("models/"):
        mid = mid[len("models/"):]
    if not mid:
        return None
    limit = raw.get("limit") if isinstance(raw.get("limit"), dict) else {}
    ctx = (_to_int(raw.get("context_window")) or _to_int(raw.get("context_length"))
           or _to_int(raw.get("max_input_tokens")) or _to_int(raw.get("inputTokenLimit"))
           or _to_int(limit.get("context")))
    max_out = (_to_int(raw.get("max_output_tokens")) or _to_int(raw.get("max_tokens"))
               or _to_int(raw.get("outputTokenLimit")) or _to_int(limit.get("output")))
    top_prov = raw.get("top_provider") if isinstance(raw.get("top_provider"), dict) else {}
    if not max_out:
        max_out = _to_int(top_prov.get("max_completion_tokens"))

    arch = raw.get("architecture") if isinstance(raw.get("architecture"), dict) else {}
    input_types = _norm_modalities(arch.get("input_modalities") or raw.get("input_modalities"))
    caps = raw.get("capabilities") if isinstance(raw.get("capabilities"), dict) else {}
    if input_types is None and caps:
        types = ["text"]
        if _cap_bool(caps.get("image_input")) or _cap_bool(caps.get("vision")):
            types.append("image")
        if _cap_bool(caps.get("video_input")):
            types.append("video")
        if _cap_bool(caps.get("pdf_input")):
            types.append("pdf")
        input_types = types
    if input_types is None and ("supports_image_in" in raw or "supports_video_in" in raw):
        input_types = ["text"]
        if raw.get("supports_image_in"):
            input_types.append("image")
        if raw.get("supports_video_in"):
            input_types.append("video")

    thinking = None
    eff_obj = raw.get("effort") if isinstance(raw.get("effort"), dict) else {}
    if eff_obj:
        levels = eff_obj.get("supported_levels") or eff_obj.get("levels") or []
        thinking = _thinking_dict(True, levels, str(eff_obj.get("default_level") or ""))
    if thinking is None and "supports_reasoning" in raw:
        thinking = _thinking_dict(bool(raw.get("supports_reasoning")), toggle=True)
    if thinking is None and isinstance(raw.get("thinking"), bool):
        thinking = _thinking_dict(bool(raw.get("thinking")), toggle=True)
    if thinking is None and isinstance(caps.get("reasoning"), dict):
        r = caps["reasoning"]
        thinking = _thinking_dict(bool(r.get("supported", True)), r.get("effort") or [],
                                  str(r.get("default_effort") or ""), toggle=bool(r.get("toggle", True)))
    if thinking is None and (caps.get("thinking") is not None or caps.get("effort") is not None):
        t_cap = caps.get("thinking")
        t_supported = _cap_bool(t_cap) if t_cap is not None else False
        e_cap = caps.get("effort") if isinstance(caps.get("effort"), dict) else {}
        effs = [k for k in ("minimal", "low", "medium", "high", "xhigh", "max") if _cap_bool(e_cap.get(k))] if e_cap.get("supported") else []
        if e_cap.get("supported"):
            t_supported = True
        if t_supported:
            thinking = _thinking_dict(True, effs)
    sp = raw.get("supported_parameters")
    if thinking is None and isinstance(sp, list) and "reasoning" in sp:
        thinking = _thinking_dict(True)

    tool_use = None
    if isinstance(sp, list):
        tool_use = "tools" in sp or "tool_choice" in sp
    elif "tool_use" in caps:
        tool_use = _cap_bool(caps.get("tool_use"))

    name = str(raw.get("display_name") or raw.get("name") or "")
    if name == mid:
        name = ""

    return {
        "id": mid,
        "name": name,
        "context_window": ctx,
        "max_output": max_out,
        "input_types": input_types,
        "thinking": thinking,
        "tool_use": tool_use,
        "cost": None,
        "status": str(raw.get("status") or ""),
    }


def merge_metadata(model_id: str, api_info: Optional[Dict[str, Any]],
                   cat_info: Optional[Dict[str, Any]],
                   rule_info: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """字段级三路合并：原生接口 > models.dev 目录 > 本地家族规则 > 保守默认。"""
    layers = [x for x in (api_info, cat_info, rule_info) if isinstance(x, dict)]
    # 未知字段保持空/0，不用 131072 等保守假值冒充实测值，避免覆盖模型已有的真实元数据。
    out: Dict[str, Any] = {"id": model_id, "label": "", "context_window": 0,
                          "max_output": 0, "input_types": None, "thinking": None,
                          "tool_use": None, "cost": None, "meta_source": "默认参数"}

    for key in ("context_window", "max_output"):
        for layer in layers:
            val = _to_int(layer.get(key))
            if val > 0:
                out[key] = val
                break

    for layer in layers:
        it = layer.get("input_types")
        if isinstance(it, list) and it:
            out["input_types"] = norm_input_types(it)
            break

    # 思考能力单独合并：档位列表为空时可由下一层补档位，但「是否支持/是否强制」以先到者为准
    merged_thinking = None
    for layer in layers:
        t = layer.get("thinking")
        if isinstance(t, dict):
            if not t.get("supported"):
                merged_thinking = norm_thinking(t)
                break
            t2 = dict(t)
            # 接口可能只报告支持思考，档位和预算需要分别从目录补齐。
            for lower in layers[layers.index(layer) + 1:]:
                lt = lower.get("thinking")
                if not isinstance(lt, dict) or not lt.get("supported"):
                    continue
                if not t2.get("budget") and lt.get("budget"):
                    t2["budget"] = lt["budget"]
                if not t2.get("efforts") and lt.get("efforts"):
                    t2["efforts"] = lt["efforts"]
                    t2["default_effort"] = t2.get("default_effort") or lt.get("default_effort")
            merged_thinking = norm_thinking(t2)
            break
    out["thinking"] = merged_thinking

    for layer in layers:
        if layer.get("tool_use") is not None:
            out["tool_use"] = bool(layer.get("tool_use"))
            break

    for layer in layers:
        if layer.get("cost"):
            out["cost"] = layer["cost"]
            break

    for layer in layers:
        if layer.get("name"):
            out["label"] = str(layer["name"])
            break

    if api_info and (api_info.get("context_window") or api_info.get("thinking") or api_info.get("input_types")):
        out["meta_source"] = "接口实报" + ("+目录" if cat_info else "")
    elif cat_info and (cat_info.get("context_window") or cat_info.get("thinking")):
        out["meta_source"] = "models.dev"
    elif rule_info and (rule_info.get("context_window") or rule_info.get("thinking")):
        out["meta_source"] = "规则推断"
    return out


# ── models.dev 缓存读写与在线拉取 ──────────────────────────────
def _cache_file(home: str) -> str:
    return os.path.join(home or DEFAULT_HOME, "cache", "models_dev.json")


def _load_disk_cache(home: str) -> Dict[str, Any]:
    path = _cache_file(home)
    try:
        if os.path.isfile(path):
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict) and isinstance(data.get("providers"), dict):
                return data
    except Exception as exc:
        LOG.debug("读取模型目录缓存失败: %s", exc)
    return {"version": 1, "providers": {}}


def _save_disk_cache(home: str, data: Dict[str, Any]) -> None:
    try:
        path = _cache_file(home)
        ensure_parent(path)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False)
    except Exception as exc:
        LOG.debug("写入模型目录缓存失败: %s", exc)


def _fetch_url_json(url: str, timeout: int = 10) -> Any:
    req = api_request(url, headers={"User-Agent": "MiniAgent/1.0"})
    ctx = ssl.create_default_context()
    with urllib.request.urlopen(req, timeout=timeout, context=ctx) as resp:
        return json.loads(resp.read().decode("utf-8", "replace"))


def lookup_catalog_models(catalog_id: str, home: str,
                          allow_network: bool = True) -> Dict[str, Dict[str, Any]]:
    """获取某供应商在 models.dev 上的模型元数据表（内存 → 磁盘缓存 → 在线分片/全量）。

    返回 {model_id: 标准元数据 dict}，附带内部键 _fetched_at。
    """
    pid = str(catalog_id or "").strip()
    if not pid:
        return {}
    cache_key = (os.path.normcase(os.path.abspath(home or DEFAULT_HOME)), pid)
    now = time.time()
    mem = _MEM_CACHE.get(cache_key)
    if mem and now - mem[0] < CACHE_TTL:
        return dict(mem[1])

    disk = _load_disk_cache(home)
    disk_entry = disk["providers"].get(pid)
    if not isinstance(disk_entry, dict):
        disk_entry = {}
    disk_models = disk_entry.get("models") if isinstance(disk_entry.get("models"), dict) else {}
    try:
        fetched_at = float(disk_entry.get("fetched_at") or 0)
    except (TypeError, ValueError):
        fetched_at = 0.0

    fresh_disk = bool(disk_models) and (now - fetched_at < CACHE_TTL)
    if not allow_network or fresh_disk:
        out = dict(disk_models) if disk_models else (dict(mem[1]) if mem else {})
        if out:
            _MEM_CACHE[cache_key] = (now, out)
        return out

    parsed_models: Dict[str, Dict[str, Any]] = {}
    # 先试轻量单供应商分片（v2），失败再退全量 api.json（v1）
    try:
        shard = _fetch_url_json(CATALOG_SHARD_URL % urllib.parse.quote(pid), timeout=10)
        raw_models = shard.get("models") if isinstance(shard, dict) else None
        if isinstance(raw_models, dict):
            for mid, m in raw_models.items():
                if isinstance(m, dict):
                    info = parse_v2_catalog_model(m)
                    if info.get("status") in ("deprecated", "alpha"):
                        continue
                    parsed_models[str(mid)] = info
        elif isinstance(raw_models, list):
            for m in raw_models:
                if isinstance(m, dict) and m.get("id"):
                    info = parse_v2_catalog_model(m)
                    parsed_models[str(m["id"])] = info
    except Exception as exc:
        LOG.debug("models.dev 分片拉取失败(%s)，尝试全量接口: %s", pid, exc)

    if not parsed_models:
        try:
            full = _fetch_url_json(CATALOG_URL, timeout=15)
            entry = full.get(pid) if isinstance(full, dict) else None
            raw_models = entry.get("models") if isinstance(entry, dict) else None
            if isinstance(raw_models, dict):
                for mid, m in raw_models.items():
                    if isinstance(m, dict):
                        info = parse_v1_catalog_model(m)
                        if info.get("status") in ("deprecated", "alpha"):
                            continue
                        parsed_models[str(mid)] = info
        except Exception as exc:
            LOG.debug("models.dev 全量拉取失败(%s): %s", pid, exc)

    if parsed_models:
        disk["providers"][pid] = {"fetched_at": now, "models": parsed_models}
        _save_disk_cache(home, disk)
        _MEM_CACHE[cache_key] = (now, parsed_models)
        return dict(parsed_models)

    # 在线失败时用磁盘旧缓存兜底；不写入新时间戳，下次查询可立即重新联网尝试。
    return dict(disk_models) if disk_models else (dict(mem[1]) if mem else {})


def _lookup_in_catalog(cat_models: Dict[str, Dict[str, Any]], model_id: str,
                       catalog_id: str = "") -> Optional[Dict[str, Any]]:
    if not cat_models:
        return None
    if model_id in cat_models:
        return cat_models[model_id]
    # 中转站常见 "vendor/model" 形式：去掉前缀再查
    short = model_id.split("/", 1)[1] if "/" in model_id else model_id
    if short in cat_models:
        return cat_models[short]
    return None


def infer_catalog_id(provider: Dict[str, Any]) -> str:
    cid = str(provider.get("catalog_id") or "").strip()
    if cid:
        return cid
    host = (urllib.parse.urlsplit(str(provider.get("api_base") or "")).hostname or "").lower()
    for domain, cid_guess in (
        ("deepseek.com", "deepseek"), ("moonshot.cn", "moonshotai-cn"),
        ("moonshot.ai", "moonshotai"), ("openai.com", "openai"),
        ("anthropic.com", "anthropic"), ("openrouter.ai", "openrouter"),
        ("bigmodel.cn", "zhipuai"), ("dashscope.aliyuncs.com", "alibaba-cn"),
        ("siliconflow.cn", "siliconflow"),
    ):
        if host == domain or host.endswith("." + domain):
            return cid_guess
    return ""


def _default_remote_fetcher(provider: Dict[str, Any]) -> List[Dict[str, Any]]:
    from .llm import create_llm
    ptype = provider.get("type", "openai")
    probe_cfg = {
        "provider": "anthropic" if ptype == "anthropic" else "openai_compat",
        "api_base": provider.get("api_base", ""),
        "api_key": provider.get("api_key", ""),
        "custom_headers": provider.get("custom_headers") or {},
        "model": "list-models",
        "timeout": 20,
    }
    llm = create_llm(probe_cfg)
    if hasattr(llm, "fetch_models_raw"):
        return llm.fetch_models_raw()
    return [{"id": m} for m in llm.list_models()]


def fetch_remote_models(provider: Dict[str, Any], home: Optional[str] = None,
                        fetcher: Optional[Callable[[Dict[str, Any]], List[Dict[str, Any]]]] = None,
                        allow_catalog_network: bool = True) -> Dict[str, Any]:
    """从供应商拉取模型列表并补全元数据。

    返回 {"ok": True, "models": [...], "meta_source": "..."} 或 {"ok": False, "message": str}。
    """
    home = home or DEFAULT_HOME
    fetcher = fetcher or _default_remote_fetcher
    try:
        raw_list = fetcher(provider)
    except urllib.error.HTTPError as exc:
        # 网关拒绝列表请求时，对话接口仍可能可用。
        hint = {401: "请检查 API Key 和鉴权方式。",
                403: "网关拒绝访问，请检查密钥的模型列表权限、IP 限制和自定义请求头。",
                404: "请检查服务地址和协议，部分平台只提供对话接口。",
                429: "请求受限，请稍后重试或检查额度。"}.get(exc.code, "请检查服务地址或稍后重试。")
        return {"ok": False, "message": f"模型列表接口返回 HTTP {exc.code}。{hint}"}
    except Exception as exc:
        msg = "拉取模型列表失败：%s" % exc
        if "404" in str(exc) and provider.get("type") == "anthropic":
            msg += "（部分 Anthropic 兼容接口只开放对话、不提供模型列表，可直接点「手动添加模型」填写模型 ID）"
        return {"ok": False, "message": msg}
    if raw_list is None:
        raw_list = []

    cid = infer_catalog_id(provider)
    try:
        cat_models = lookup_catalog_models(cid, home, allow_network=allow_catalog_network) if cid else {}
    except Exception as exc:
        LOG.debug("目录元数据查询失败(%s)，降级本地规则: %s", cid, exc)
        cat_models = {}
    ptype = provider.get("type", "openai")
    out: List[Dict[str, Any]] = []
    seen = set()
    for raw in raw_list:
        if isinstance(raw, str):
            api_info = parse_api_model({"id": raw})
        elif isinstance(raw, dict):
            api_info = parse_api_model(raw)
        else:
            api_info = None
        if not api_info:
            continue
        mid = api_info["id"]
        if mid in seen or not is_chat_model(mid):
            continue
        seen.add(mid)
        cat_info = _lookup_in_catalog(cat_models, mid, cid)
        rule_info = guess_by_name(mid)
        merged = merge_metadata(mid, api_info, cat_info, rule_info)
        out.append(merged)
    out.sort(key=lambda x: x["id"].lower())
    return {"ok": True, "models": out,
            "meta_source": "接口 + models.dev 目录" if cat_models else "接口 + 本地规则"}


def describe_entry_metadata(entry: Dict[str, Any], home: str = "",
                            allow_network: bool = False) -> Dict[str, Any]:
    """给已保存的模型重算一份「自动推断建议值」（供「恢复自动推断」预览或回填）。"""
    model_id = str(entry.get("model") or "")
    home = home or DEFAULT_HOME
    cid = str(entry.get("catalog_id") or "")
    cat_models = lookup_catalog_models(cid, home, allow_network=allow_network) if cid else {}
    cat_info = _lookup_in_catalog(cat_models, model_id, cid)
    rule_info = guess_by_name(model_id)
    return merge_metadata(model_id, None, cat_info, rule_info)
