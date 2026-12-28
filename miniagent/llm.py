# -*- coding: utf-8 -*-
"""LLM 适配层：统一消息格式 + 三种后端（OpenAI 兼容 / Ollama 原生 / Mock）。

只用标准库 urllib，Win7 上不需要额外 DLL。
"""

from __future__ import annotations

import http.client
import json
import os
import re
import socket
import ssl
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Callable, Dict, List, Optional

from .util import LOG, truncate
from .usage import RequestMeter


class ToolCall(object):
    def __init__(self, name: str, arguments: Dict[str, Any], call_id: Optional[str] = None):
        self.name = name
        self.arguments = arguments or {}
        self.raw_arguments = None
        self.id = call_id or ("call_%s" % id(self))

    def __repr__(self) -> str:  # pragma: no cover
        return "<ToolCall %s %s>" % (self.name, truncate(self.arguments, 80))


class LLMResponse(object):
    def __init__(self, content: str = "", tool_calls: Optional[List[ToolCall]] = None,
                 raw: Any = None, finish_reason: str = "", reasoning_content: Optional[str] = None,
                 title: Optional[str] = None):
        self.content = content or ""
        self.tool_calls = tool_calls or []
        self.raw = raw
        self.reasoning_content = reasoning_content
        self.finish_reason = finish_reason
        self.title = title

    @property
    def has_tool_calls(self) -> bool:
        return bool(self.tool_calls)


class LLMError(Exception):
    pass


class BaseLLM(object):
    name = "base"

    def __init__(self, cfg):
        self.cfg = cfg
        self.model = cfg.get("model")
        self.timeout = int(cfg.get("timeout", 120))

    # 子类实现
    def chat(self, messages: List[Dict[str, Any]], tools: Optional[List[Dict[str, Any]]] = None,
             stream: bool = False, on_delta: Optional[Callable[[str], None]] = None,
             on_reasoning: Optional[Callable[[str], None]] = None,
             title: bool = False) -> LLMResponse:
        raise NotImplementedError

    def list_models(self) -> List[str]:
        return []

    # ── 公共 HTTP ──
    @staticmethod
    def _direct_host(url: str) -> bool:
        """国内可直连的域名不走系统代理，避免代理节点抖动把连接掐断。"""
        try:
            host = (urllib.parse.urlsplit(url).hostname or "").lower()
        except Exception:
            return False
        return host == "deepseek.com" or host.endswith(".deepseek.com")

    def _open(self, req: urllib.request.Request, url: str, ctx: Any):
        if self._direct_host(url):
            opener = urllib.request.build_opener(
                urllib.request.ProxyHandler({}),
                urllib.request.HTTPSHandler(context=ctx))
            return opener.open(req, timeout=self.timeout)
        return urllib.request.urlopen(req, timeout=self.timeout, context=ctx)

    def _post_json(self, url: str, payload: Dict[str, Any], headers: Dict[str, str],
                   stream: bool = False):
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        ctx = ssl.create_default_context()
        try:
            ctx.check_hostname = True
        except Exception:
            pass
        attempts = 3
        last = None
        timed_out = False
        for attempt in range(attempts):
            req = urllib.request.Request(url, data=data, headers=headers, method="POST")
            try:
                return self._open(req, url, ctx)
            except urllib.error.HTTPError as exc:
                body = ""
                try:
                    body = exc.read().decode("utf-8", "replace")
                except Exception:
                    pass
                raise LLMError("HTTP %s: %s" % (exc.code, truncate(body, 500)))
            except (urllib.error.URLError, http.client.HTTPException, OSError) as exc:
                reason = getattr(exc, "reason", None)
                timed_out = (isinstance(exc, (TimeoutError, socket.timeout))
                             or isinstance(reason, (TimeoutError, socket.timeout)))
                last = exc
                if timed_out or attempt >= attempts - 1:
                    break
                # 本地代理或服务端偶尔在返回响应前直接断开连接，稍等后重新连接。
                LOG.warning("连接被对方中断，准备重试（%d/%d）：%s", attempt + 1, attempts, exc)
                time.sleep(0.6 * (attempt + 1))
        if timed_out:
            raise LLMError("请求超时，请检查网络或稍后重试（URL=%s）" % url)
        if isinstance(last, urllib.error.URLError):
            raise LLMError("网络错误: %s（URL=%s）" % (last.reason, url))
        raise LLMError("连接被对方中断（%s），请检查网络或代理后重试"
                       % type(last).__name__)


class OpenAICompatLLM(BaseLLM):
    """DeepSeek / OpenAI / Moonshot / 智谱 / vLLM / Ollama 的 OpenAI 端点，通吃。"""

    name = "openai_compat"

    def __init__(self, cfg):
        BaseLLM.__init__(self, cfg)
        base = str(cfg.get("api_base", "")).rstrip("/")
        # 允许只填域名，自动补 /v1
        if base and not base.endswith("/v1") and "/v1" not in base:
            base = base + "/v1"
        self.base = base
        self.api_key = cfg.get("api_key") or os.environ.get("OPENAI_API_KEY", "")

    def _headers(self) -> Dict[str, str]:
        h = {"Content-Type": "application/json"}
        if self.api_key:
            h["Authorization"] = "Bearer " + self.api_key
        return h

    def chat(self, messages, tools=None, stream=False, on_delta=None, on_reasoning=None,
             title: bool = False) -> LLMResponse:
        if not self.base:
            raise LLMError("未配置 api_base")
        payload: Dict[str, Any] = {
            "model": self.model,
            "messages": messages,
            "temperature": float(self.cfg.get("temperature", 0.3)),
            "stream": bool(stream),
        }
        mt = self.cfg.get("max_tokens")
        if mt:
            payload["max_tokens"] = int(mt)
        # DeepSeek 官方取值：reasoning_effort = none(关闭) / low / high / max；
        # 不传时服务端默认开启思考且强度为 high。旧的 "off" 也兼容成 none。
        effort = str(self.cfg.get("reasoning_effort", "") or "").strip().lower()
        if effort == "off":
            effort = "none"
        if effort in ("none", "low", "high", "max"):
            payload["reasoning_effort"] = effort
        if tools:
            payload["tools"] = tools
            payload["tool_choice"] = "auto"
        # 自动会话标题（DeepSeek 扩展字段，其他服务不认这个参数）
        if title and self._direct_host(self.base):
            payload["title"] = {"enabled": True}
        url = self.base + "/chat/completions"
        if stream:
            if self._direct_host(self.base) or self.cfg.get("stream_include_usage", False):
                payload["stream_options"] = {"include_usage": True}
            return self._stream(url, payload, on_delta, on_reasoning)
        meter = RequestMeter()
        resp = self._post_json(url, payload, self._headers())
        body = json.loads(resp.read().decode("utf-8", "replace"))
        meter.finish(body.get("usage"))
        return self._parse(body)

    def _stream(self, url: str, payload: Dict[str, Any], on_delta, on_reasoning=None) -> LLMResponse:
        meter = RequestMeter()
        usage = None
        resp = self._post_json(url, payload, self._headers(), stream=True)
        content_parts: List[str] = []
        calls: Dict[int, Dict[str, Any]] = {}
        reasoning = []
        title_parts: List[str] = []
        done = False
        finish = ""
        try:
            for raw_line in resp:
                line = raw_line.decode("utf-8", "replace").strip()
                if not line:
                    continue
                if line.startswith(":"):
                    continue
                if not line.startswith("data:"):
                    continue
                data = line[5:].strip()
                if data == "[DONE]":
                    done = True
                    break
                try:
                    chunk = json.loads(data)
                except ValueError as exc:
                    raise LLMError("模型数据格式损坏，本次响应已中止") from exc
                if chunk.get("error"):
                    raise LLMError("模型服务返回错误：%s" % truncate(chunk["error"], 300))
                # DeepSeek 放在结束块，其他服务可能另发一个 choices 为空的块。
                if chunk.get("usage"):
                    usage = chunk["usage"]
                choices = chunk.get("choices") or []
                if not choices:
                    continue
                delta = choices[0].get("delta") or {}
                meter.delta(delta)
                finish = choices[0].get("finish_reason") or finish
                title_piece = delta.get("title")
                if isinstance(title_piece, str) and title_piece:
                    title_parts.append(title_piece)
                thought_piece = delta.get("reasoning_content")
                if isinstance(thought_piece, str):
                    reasoning.append(thought_piece)
                    if thought_piece and on_reasoning:
                        on_reasoning(thought_piece)
                piece = delta.get("content")
                if piece:
                    content_parts.append(piece)
                    if on_delta:
                        on_delta(piece)
                for tc in delta.get("tool_calls") or []:
                    idx = tc.get("index", 0)
                    slot = calls.setdefault(idx, {"id": None, "name": "", "args": ""})
                    if tc.get("id"):
                        slot["id"] = tc["id"]
                    fn = tc.get("function") or {}
                    if fn.get("name"):
                        slot["name"] += fn["name"]
                    if fn.get("arguments"):
                        slot["args"] += fn["arguments"]
        except (urllib.error.URLError, http.client.HTTPException, OSError) as exc:
            raise LLMError("连接中断，模型回复不完整，请重试") from exc
        finally:
            try:
                resp.close()
            except Exception:
                pass
        # 断线时即使收到一段语法完整的工具参数，也不能据此执行。
        if not done and not finish:
            raise LLMError("连接中断，模型回复不完整，请重试")
        meter.finish(usage)
        if finish in ("length", "content_filter"):
            raise LLMError("模型回复被截断，请缩小任务范围后重试")
        tool_calls = []
        for idx in sorted(calls.keys()):
            slot = calls[idx]
            try:
                args = json.loads(slot["args"]) if slot["args"].strip() else {}
            except ValueError as exc:
                raise LLMError("工具参数不完整，已取消执行") from exc
            if not slot["name"] or not isinstance(args, dict):
                raise LLMError("工具名称或参数格式错误，已取消执行")
            tool_calls.append(ToolCall(slot["name"], args, slot["id"]))
            tool_calls[-1].raw_arguments = slot["args"]
        return LLMResponse("".join(content_parts), tool_calls, finish_reason=finish,
                           reasoning_content="".join(reasoning) if reasoning else None,
                           title=("".join(title_parts) or None))

    @staticmethod
    def _parse(body: Dict[str, Any]) -> LLMResponse:
        choices = body.get("choices") or []
        if not choices:
            raise LLMError("响应中没有 choices: %s" % truncate(body, 300))
        if choices[0].get("finish_reason") in ("length", "content_filter"):
            raise LLMError("模型回复被截断，请缩小任务范围后重试")
        msg = choices[0].get("message") or {}
        calls = []
        for tc in msg.get("tool_calls") or []:
            fn = tc.get("function") or {}
            raw_args = fn.get("arguments") or "{}"
            try:
                args = json.loads(raw_args) if isinstance(raw_args, str) else raw_args
            except ValueError as exc:
                raise LLMError("工具参数不完整，已取消执行") from exc
            if not fn.get("name") or not isinstance(args, dict):
                raise LLMError("工具名称或参数格式错误，已取消执行")
            calls.append(ToolCall(fn["name"], args, tc.get("id")))
            if isinstance(raw_args, str):
                calls[-1].raw_arguments = raw_args
        return LLMResponse(msg.get("content") or "", calls, raw=body,
                           reasoning_content=msg.get("reasoning_content"),
                           finish_reason=choices[0].get("finish_reason", ""),
                           title=msg.get("title") or None)

    def list_models(self) -> List[str]:
        try:
            req = urllib.request.Request(self.base + "/models", headers=self._headers())
            with urllib.request.urlopen(req, timeout=min(self.timeout, 20)) as resp:
                body = json.loads(resp.read().decode("utf-8", "replace"))
            return [m.get("id", "") for m in body.get("data", [])]
        except Exception as exc:
            LOG.warning("拉取模型列表失败: %s", exc)
            return []


class OllamaLLM(BaseLLM):
    """Ollama 原生 /api/chat（支持 tools 的 qwen / llama3 系列）。"""

    name = "ollama"

    def __init__(self, cfg):
        BaseLLM.__init__(self, cfg)
        base = str(cfg.get("api_base") or "http://127.0.0.1:11434")
        self.base = base.replace("/v1", "").rstrip("/")

    def chat(self, messages, tools=None, stream=False, on_delta=None, on_reasoning=None,
             title: bool = False) -> LLMResponse:
        payload: Dict[str, Any] = {
            "model": self.model,
            "messages": _to_ollama_messages(messages),
            "stream": bool(stream),
            "options": {"temperature": float(self.cfg.get("temperature", 0.3))},
        }
        if tools:
            payload["tools"] = [_to_ollama_tool(t) for t in tools]
        url = self.base + "/api/chat"
        if stream:
            return self._stream(url, payload, on_delta, on_reasoning)
        meter = RequestMeter()
        resp = self._post_json(url, payload, {"Content-Type": "application/json"})
        body = json.loads(resp.read().decode("utf-8", "replace"))
        meter.finish(body)
        return self._parse(body)

    def _stream(self, url, payload, on_delta, on_reasoning=None) -> LLMResponse:
        meter = RequestMeter()
        resp = self._post_json(url, payload, {"Content-Type": "application/json"}, stream=True)
        parts: List[str] = []
        thinking: List[str] = []
        calls: List[ToolCall] = []
        try:
            for raw_line in resp:
                line = raw_line.decode("utf-8", "replace").strip()
                if not line:
                    continue
                try:
                    chunk = json.loads(line)
                except Exception:
                    continue
                msg = chunk.get("message") or {}
                meter.delta(msg)
                thought_piece = msg.get("thinking")
                if isinstance(thought_piece, str) and thought_piece:
                    thinking.append(thought_piece)
                    if on_reasoning:
                        on_reasoning(thought_piece)
                piece = msg.get("content")
                if piece:
                    parts.append(piece)
                    if on_delta:
                        on_delta(piece)
                for tc in msg.get("tool_calls") or []:
                    fn = tc.get("function") or {}
                    args = fn.get("arguments")
                    if isinstance(args, str):
                        try:
                            args = json.loads(args or "{}")
                        except Exception:
                            args = {"_raw": args}
                    calls.append(ToolCall(fn.get("name", ""), args or {}))
                if chunk.get("done"):
                    meter.finish(chunk)
                    break
        finally:
            try:
                resp.close()
            except Exception:
                pass
        return LLMResponse("".join(parts), calls, finish_reason="stop",
                           reasoning_content="".join(thinking) if thinking else None)

    @staticmethod
    def _parse(body: Dict[str, Any]) -> LLMResponse:
        msg = body.get("message") or {}
        calls = []
        for tc in msg.get("tool_calls") or []:
            fn = tc.get("function") or {}
            args = fn.get("arguments")
            if isinstance(args, str):
                try:
                    args = json.loads(args or "{}")
                except Exception:
                    args = {"_raw": args}
            calls.append(ToolCall(fn.get("name", ""), args or {}))
        thinking = msg.get("thinking")
        return LLMResponse(msg.get("content") or "", calls, raw=body,
                           reasoning_content=thinking if isinstance(thinking, str) and thinking else None)

    def list_models(self) -> List[str]:
        try:
            with urllib.request.urlopen(self.base + "/api/tags", timeout=min(self.timeout, 20)) as resp:
                body = json.loads(resp.read().decode("utf-8", "replace"))
            return [m.get("name", "") for m in body.get("models", [])]
        except Exception as exc:
            LOG.warning("Ollama 拉取模型失败: %s", exc)
            return []


def _to_ollama_tool(t: Dict[str, Any]) -> Dict[str, Any]:
    fn = t.get("function") if t.get("type") == "function" else t
    return {"type": "function", "function": fn}


def _to_ollama_messages(messages: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """OpenAI 多模态内容数组 → Ollama 的 content + images 字段。"""
    out = []
    for m in messages:
        content = m.get("content")
        if not isinstance(content, list):
            out.append(m)
            continue
        texts, images = [], []
        for part in content:
            if not isinstance(part, dict):
                continue
            if part.get("type") == "text":
                texts.append(str(part.get("text", "") or ""))
            elif part.get("type") == "image_url":
                url = (part.get("image_url") or {}).get("url", "")
                if isinstance(url, str) and url.startswith("data:") and "," in url:
                    images.append(url.split(",", 1)[1])
        item = {"role": m.get("role", "user"), "content": "\n".join(texts)}
        if images:
            item["images"] = images
        out.append(item)
    return out


class MockLLM(BaseLLM):
    """离线后端：按脚本队列返回，用于冒烟测试与无网络演示。"""

    name = "mock"

    def __init__(self, cfg, script=None):
        BaseLLM.__init__(self, cfg)
        self.script: List[LLMResponse] = list(script or [])
        self.seen_messages: List[Dict[str, Any]] = []

    def chat(self, messages, tools=None, stream=False, on_delta=None, on_reasoning=None,
             title: bool = False) -> LLMResponse:
        self.seen_messages = list(messages)
        if self.script:
            resp = self.script.pop(0)
        else:
            resp = self._demo_reply(messages)
        if stream and on_reasoning and resp.reasoning_content:
            for i in range(0, len(resp.reasoning_content), 12):
                on_reasoning(resp.reasoning_content[i:i + 12])
        if stream and on_delta and resp.content:
            for i in range(0, len(resp.content), 12):
                on_delta(resp.content[i:i + 12])
        return resp

    def _demo_reply(self, messages) -> LLMResponse:
        """无脚本时的内置演示：按对话进度返回固定的两步工具调用 + 总结。

        让未配置模型的用户（含线上试玩版）也能体验完整的工具调用流程。
        """
        q = ""
        for m in messages:
            if m.get("role") == "user":
                q = str(m.get("content", ""))
        done_tools = 0
        for m in reversed(messages):
            if m.get("role") == "user":
                break
            if m.get("role") == "tool":
                done_tools += 1
        if "时间" in q or "日期" in q or "几点" in q:
            if done_tools == 0:
                return LLMResponse("好的，我查一下当前时间。",
                                   tool_calls=[ToolCall("get_time", {}, "demo_t1")])
            return LLMResponse("以上就是当前时间（离线演示后端）。"
                               "完整功能请下载 Windows 安装包，配置任意 OpenAI 兼容模型即可使用。")
        m = re.search(u"[「\\\"']([^」\\\"']+)[」\\\"']", q)
        payload = m.group(1) if m else "MiniAgent 演示"
        fm = re.search(u"[A-Za-z0-9_\\-]+\\.(?:txt|md|json|py|csv)", q)
        fname = fm.group(0) if fm else "demo.txt"
        if done_tools == 0:
            return LLMResponse("好的，我用 write_file 把内容写入文件。",
                               tool_calls=[ToolCall("write_file",
                                                    {"path": fname, "content": payload},
                                                    "demo_1")])
        if done_tools == 1:
            return LLMResponse("已写入，再用 read_file 读回来核对。",
                               tool_calls=[ToolCall("read_file", {"path": fname}, "demo_2")])
        return LLMResponse(u"完成！已把「%s」写入 %s 并读回确认，内容一致。"
                           u"\n（当前是离线演示后端；完整功能请下载 Windows 安装包，"
                           u"配置任意 OpenAI 兼容 / Ollama 模型即可使用。）" % (payload, fname))


def create_llm(cfg, script=None):
    provider = str(cfg.get("provider", "openai_compat")).lower()
    if provider in ("openai_compat", "openai", "deepseek", "compat"):
        return OpenAICompatLLM(cfg)
    if provider in ("ollama", "ollama_native"):
        return OllamaLLM(cfg)
    if provider == "mock":
        return MockLLM(cfg, script=script)
    raise LLMError("未知 provider: %s（可选 openai_compat / ollama / mock）" % provider)
