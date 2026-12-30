# -*- coding: utf-8 -*-
"""LLM 适配层：统一消息格式 + 四种后端（OpenAI 兼容 / Anthropic / Ollama 原生 / Mock）。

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

from .util import LOG, api_request, truncate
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


class OutputLimit(LLMError):
    """仅在服务端明确报告长度上限时保留正文，永不传递半截工具参数。"""
    def __init__(self, text="", reasoning=None, has_tools=False):
        super().__init__("模型回复被截断，已达到单次输出上限")
        self.text = text if isinstance(text, str) else ""
        self.reasoning = reasoning
        self.has_tools = has_tools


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

    def _output_limit(self, messages, tools, anthropic=False):
        manual = int(self.cfg.get("max_tokens") or 0)
        if manual > 0:
            return manual
        from .context import capacity, estimate
        model = str(self.model).lower()
        window = capacity(self.cfg)
        # 兼容网关可能给同名模型设置不同额度，交给网关决定。
        if anthropic:
            # Messages 接口必须传额度。未知型号保守回退。
            maximum = 4096
            if urllib.parse.urlsplit(self.base).hostname == "api.anthropic.com":
                if model.startswith(("claude-haiku-4-5", "claude-sonnet-4-6")):
                    maximum, window = 64000, window or 200000
                elif model.startswith(("claude-opus-4-6", "claude-opus-4-7", "claude-opus-5-6",
                                       "claude-sonnet-5-6", "claude-haiku-5-5")):
                    maximum, window = 128000, window or 1000000
        elif self._direct_host(self.base) and model in ("deepseek-flash", "deepseek-v4-flash", "deepseek-v4-pro"):
            maximum = 384 * 1024
        else:
            return None
        # 输入和输出共享窗口，给消息格式及本地估算误差留出余量。
        if window:
            remaining = window - sum(estimate(m) for m in messages) - estimate(tools)
            maximum = min(maximum, max(1, int(remaining * 0.9)))
        return maximum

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
            req = api_request(url, data=data, headers=headers, method="POST")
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
        # 全局 OpenAI 密钥只用于官方地址，不能自动交给自定义供应商。
        self.api_key = cfg.get("api_key") or ""
        if not self.api_key and base == "https://api.openai.com/v1":
            self.api_key = os.environ.get("OPENAI_API_KEY", "")

    def _headers(self) -> Dict[str, str]:
        h = {"Content-Type": "application/json"}
        if self.api_key:
            h["Authorization"] = "Bearer " + self.api_key
        return h

    def chat(self, messages, tools=None, stream=False, on_delta=None, on_reasoning=None,
             title: bool = False, concise_retry=False) -> LLMResponse:
        if not self.base:
            raise LLMError("未配置 api_base")
        payload: Dict[str, Any] = {
            "model": self.model,
            "messages": messages,
            "temperature": float(self.cfg.get("temperature", 0.3)),
            "stream": bool(stream),
        }
        mt = self._output_limit(messages, tools)
        if mt:
            payload["max_tokens"] = int(mt)
        # DeepSeek 官方取值：reasoning_effort = none(关闭) / low / high / max；
        # 不传时服务端默认开启思考且强度为 high。旧的 "off" 也兼容成 none。
        effort = str(self.cfg.get("reasoning_effort", "") or "").strip().lower()
        if effort == "off":
            effort = "none"
        if concise_retry and self._direct_host(self.base) and effort in ("", "high", "max"):
            # 只调整本次补救请求，给正文留空间，不改用户设置和输出额度。
            effort = "low"
        try:
            host = (urllib.parse.urlsplit(self.base).hostname or "").lower()
        except Exception:
            host = ""
        if host == "api.openai.com":
            # OpenAI 官方只认 low / medium / high；内网网关和 DeepSeek 兼容服务保持原样透传。
            if effort in ("low", "medium", "high"):
                payload["reasoning_effort"] = effort
        elif effort in ("none", "low", "high", "max"):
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
        if finish == "length":
            raise OutputLimit("".join(content_parts), "".join(reasoning), bool(calls))
        if finish == "content_filter":
            raise LLMError("模型服务触发内容过滤，已停止生成")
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
        msg = choices[0].get("message") or {}
        if choices[0].get("finish_reason") == "length":
            raise OutputLimit(msg.get("content"), msg.get("reasoning_content"), bool(msg.get("tool_calls")))
        if choices[0].get("finish_reason") == "content_filter":
            raise LLMError("模型服务触发内容过滤，已停止生成")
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
            req = api_request(self.base + "/models", headers=self._headers())
            with urllib.request.urlopen(req, timeout=min(self.timeout, 20)) as resp:
                body = json.loads(resp.read().decode("utf-8", "replace"))
            return [m.get("id", "") for m in body.get("data", [])]
        except Exception as exc:
            LOG.warning("拉取模型列表失败: %s", exc)
            return []


class AnthropicLLM(BaseLLM):
    """Anthropic Messages API（Claude 系列）。"""

    name = "anthropic"

    def __init__(self, cfg):
        BaseLLM.__init__(self, cfg)
        base = str(cfg.get("api_base", "") or "https://api.anthropic.com").rstrip("/")
        # 允许只填域名，自动补 /v1（与 OpenAICompatLLM 一致）
        if base and not base.endswith("/v1") and "/v1" not in base:
            base = base + "/v1"
        self.base = base
        self.api_key = cfg.get("api_key") or ""

    def _headers(self) -> Dict[str, str]:
        return {
            "Content-Type": "application/json",
            "x-api-key": self.api_key,
            "anthropic-version": "2023-06-01",
        }

    @staticmethod
    def _image_block(url: str) -> Dict[str, Any]:
        url = str(url or "")
        if url.startswith("data:") and "," in url:
            header, data = url.split(",", 1)
            media_type = header[5:].split(";")[0].strip() or "image/png"
            return {"type": "image",
                    "source": {"type": "base64", "media_type": media_type, "data": data}}
        return {"type": "image", "source": {"type": "url", "url": url}}

    @classmethod
    def _content_blocks(cls, content: Any) -> List[Dict[str, Any]]:
        if isinstance(content, list):
            blocks: List[Dict[str, Any]] = []
            for part in content:
                if not isinstance(part, dict):
                    if isinstance(part, str) and part:
                        blocks.append({"type": "text", "text": part})
                    continue
                ptype = part.get("type")
                if ptype == "text":
                    text = part.get("text")
                    text = "" if text is None else str(text)
                    if text:
                        blocks.append({"type": "text", "text": text})
                elif ptype == "image_url":
                    image_url = part.get("image_url")
                    url = (image_url.get("url", "") if isinstance(image_url, dict)
                           else str(image_url or ""))
                    if url:
                        blocks.append(cls._image_block(url))
                elif ptype == "image" and isinstance(part.get("source"), dict):
                    blocks.append({"type": "image", "source": dict(part["source"])})
            return blocks
        text = "" if content is None else str(content)
        if not text:
            return []
        return [{"type": "text", "text": text}]

    @classmethod
    def _convert_messages(cls, messages: List[Dict[str, Any]]):
        """OpenAI 风格消息 → (system_text, anthropic_messages)。"""
        system_parts: List[str] = []
        out: List[Dict[str, Any]] = []
        generated = [0]

        def append_msg(role: str, blocks: List[Dict[str, Any]]) -> None:
            if not blocks:
                return
            if out and out[-1]["role"] == role:
                out[-1]["content"].extend(blocks)
            else:
                out.append({"role": role, "content": list(blocks)})

        for m in messages or []:
            if not isinstance(m, dict):
                continue
            role = str(m.get("role", "user") or "user")
            content = m.get("content")
            if role == "system":
                if isinstance(content, list):
                    chunks = []
                    for part in content:
                        if isinstance(part, dict) and part.get("type") == "text":
                            piece = part.get("text")
                            if piece is not None and str(piece):
                                chunks.append(str(piece))
                    text = "\n".join(chunks)
                else:
                    text = "" if content is None else str(content)
                if text:
                    system_parts.append(text)
                continue
            if role == "tool":
                block = {
                    "type": "tool_result",
                    "tool_use_id": str(m.get("tool_call_id", "") or ""),
                    "content": str(content if content is not None else ""),
                }
                append_msg("user", [block])
                continue
            blocks = cls._content_blocks(content)
            if role == "assistant":
                for tc in m.get("tool_calls") or []:
                    if not isinstance(tc, dict):
                        continue
                    fn = tc.get("function") if isinstance(tc.get("function"), dict) else {}
                    name = str(fn.get("name") or tc.get("name") or "")
                    if not name:
                        continue
                    raw_args = fn.get("arguments")
                    if isinstance(raw_args, dict):
                        args = raw_args
                    elif isinstance(raw_args, str):
                        s = raw_args.strip()
                        if not s:
                            args = {}
                        else:
                            try:
                                parsed = json.loads(s)
                            except ValueError:
                                parsed = {}
                            args = parsed if isinstance(parsed, dict) else {}
                    else:
                        args = {}
                    tc_id = str(tc.get("id", "") or "").strip()
                    if not tc_id:
                        generated[0] += 1
                        tc_id = "toolu_local_%d" % generated[0]
                    blocks.append({"type": "tool_use", "id": tc_id,
                                   "name": name, "input": args})
            if not blocks:
                continue
            append_msg("assistant" if role == "assistant" else "user", blocks)
        if out and out[0]["role"] != "user":
            out.insert(0, {"role": "user",
                           "content": [{"type": "text", "text": "（继续）"}]})
        return "\n".join(system_parts), out

    @staticmethod
    def _convert_tool(t: Dict[str, Any]) -> Dict[str, Any]:
        fn = t.get("function") if isinstance(t.get("function"), dict) else t
        return {
            "name": fn.get("name", ""),
            "description": fn.get("description", "") or "",
            "input_schema": fn.get("parameters") or {"type": "object", "properties": {}},
        }

    @staticmethod
    def _usage_to_openai(usage: Any) -> Optional[Dict[str, Any]]:
        if not isinstance(usage, dict):
            return None
        out: Dict[str, Any] = {
            "prompt_tokens": sum(usage.get(k) or 0 for k in
                                 ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens"))
                             if usage.get("input_tokens") is not None else None,
            "completion_tokens": usage.get("output_tokens"),
        }
        if usage.get("cache_read_input_tokens") is not None:
            out["prompt_cache_hit_tokens"] = usage.get("cache_read_input_tokens")
        return out

    def chat(self, messages, tools=None, stream=False, on_delta=None, on_reasoning=None,
             title: bool = False) -> LLMResponse:
        if not self.base:
            raise LLMError("未配置 api_base")
        system_text, anth_messages = self._convert_messages(messages)
        payload: Dict[str, Any] = {
            "model": self.model,
            "max_tokens": self._output_limit(messages, tools, anthropic=True),
            "messages": anth_messages,
            "temperature": float(self.cfg.get("temperature", 0.3)),
            "stream": bool(stream),
        }
        if system_text:
            payload["system"] = system_text
        if tools:
            payload["tools"] = [self._convert_tool(t) for t in tools]
        url = self.base + "/messages"
        if stream:
            return self._stream(url, payload, on_delta, on_reasoning)
        meter = RequestMeter()
        resp = self._post_json(url, payload, self._headers())
        try:
            body = json.loads(resp.read().decode("utf-8", "replace"))
        finally:
            try:
                resp.close()
            except Exception:
                pass
        meter.finish(self._usage_to_openai(body.get("usage") if isinstance(body, dict) else None))
        return self._parse(body)

    def _stream(self, url: str, payload: Dict[str, Any], on_delta, on_reasoning=None) -> LLMResponse:
        meter = RequestMeter()
        resp = self._post_json(url, payload, self._headers(), stream=True)
        content_parts: List[str] = []
        reasoning: List[str] = []
        calls: Dict[int, Dict[str, Any]] = {}
        usage: Dict[str, Any] = {}
        done = False
        stop_reason = ""
        try:
            for raw_line in resp:
                line = raw_line.decode("utf-8", "replace").strip()
                if not line:
                    continue
                if line.startswith("event:") or line.startswith(":"):
                    continue
                if not line.startswith("data:"):
                    continue
                data = line[5:].strip()
                if not data:
                    continue
                try:
                    chunk = json.loads(data)
                except ValueError as exc:
                    raise LLMError("模型数据格式损坏，本次响应已中止") from exc
                if not isinstance(chunk, dict):
                    continue
                etype = str(chunk.get("type") or "")
                if etype == "error" or chunk.get("error"):
                    err = chunk.get("error", chunk)
                    if isinstance(err, dict):
                        err = err.get("message") or err.get("type") or err
                    raise LLMError("模型服务返回错误：%s" % truncate(str(err), 300))
                if etype == "message_start":
                    msg = chunk.get("message") or {}
                    u = msg.get("usage") or {}
                    for key in ("input_tokens", "output_tokens", "cache_read_input_tokens", "cache_creation_input_tokens"):
                        if u.get(key) is not None:
                            usage[key] = u.get(key)
                elif etype == "content_block_start":
                    idx = chunk.get("index", 0)
                    block = chunk.get("content_block") or {}
                    btype = block.get("type")
                    if btype == "tool_use":
                        calls[idx] = {"id": block.get("id"), "name": block.get("name") or "",
                                      "parts": []}
                    elif btype == "text":
                        piece = block.get("text")
                        if isinstance(piece, str) and piece:
                            content_parts.append(piece)
                            meter.delta({"content": piece})
                            if on_delta:
                                on_delta(piece)
                    elif btype == "thinking":
                        piece = block.get("thinking")
                        if isinstance(piece, str) and piece:
                            reasoning.append(piece)
                            if on_reasoning:
                                on_reasoning(piece)
                elif etype == "content_block_delta":
                    idx = chunk.get("index", 0)
                    delta = chunk.get("delta") or {}
                    dtype = delta.get("type")
                    if dtype == "text_delta":
                        piece = delta.get("text") or ""
                        if piece:
                            content_parts.append(piece)
                            meter.delta({"content": piece})
                            if on_delta:
                                on_delta(piece)
                    elif dtype == "input_json_delta":
                        piece = delta.get("partial_json") or ""
                        slot = calls.setdefault(idx, {"id": None, "name": "", "parts": []})
                        if piece:
                            slot["parts"].append(piece)
                            meter.delta({"tool_calls": True})
                    elif dtype == "thinking_delta":
                        piece = delta.get("thinking") or ""
                        if piece:
                            reasoning.append(piece)
                            if on_reasoning:
                                on_reasoning(piece)
                elif etype == "message_delta":
                    delta = chunk.get("delta") or {}
                    if delta.get("stop_reason"):
                        stop_reason = delta.get("stop_reason")
                    u = chunk.get("usage") or {}
                    if u.get("output_tokens") is not None:
                        usage["output_tokens"] = u.get("output_tokens")
                    if u.get("input_tokens") is not None and "input_tokens" not in usage:
                        usage["input_tokens"] = u.get("input_tokens")
                elif etype == "message_stop":
                    done = True
                    break
        except LLMError:
            raise
        except (urllib.error.URLError, http.client.HTTPException, OSError) as exc:
            raise LLMError("连接中断，模型回复不完整，请重试") from exc
        finally:
            try:
                resp.close()
            except Exception:
                pass
        if not done:
            raise LLMError("连接中断，模型回复不完整，请重试")
        meter.finish(self._usage_to_openai(usage))
        if stop_reason == "max_tokens":
            raise OutputLimit("".join(content_parts), "".join(reasoning), bool(calls))
        tool_calls: List[ToolCall] = []
        for idx in sorted(calls.keys()):
            slot = calls[idx]
            raw = "".join(slot.get("parts") or [])
            try:
                args = json.loads(raw) if raw.strip() else {}
            except ValueError as exc:
                raise LLMError("工具参数不完整，已取消执行") from exc
            if not slot.get("name") or not isinstance(args, dict):
                raise LLMError("工具名称或参数格式错误，已取消执行")
            call = ToolCall(slot["name"], args, slot.get("id"))
            call.raw_arguments = raw
            tool_calls.append(call)
        return LLMResponse("".join(content_parts), tool_calls,
                           finish_reason=stop_reason or "",
                           reasoning_content="".join(reasoning) if reasoning else None)

    @staticmethod
    def _parse(body: Dict[str, Any]) -> LLMResponse:
        if not isinstance(body, dict):
            raise LLMError("响应格式错误: %s" % truncate(body, 300))
        if body.get("type") == "error" or body.get("error"):
            err = body.get("error", body)
            if isinstance(err, dict):
                err = err.get("message") or err.get("type") or err
            raise LLMError("模型服务返回错误：%s" % truncate(str(err), 300))
        stop_reason = str(body.get("stop_reason") or "")
        if stop_reason == "max_tokens":
            blocks = [b for b in body.get("content") or [] if isinstance(b, dict)]
            raise OutputLimit("".join(str(b.get("text") or "") for b in blocks if b.get("type") == "text"),
                              has_tools=any(b.get("type") == "tool_use" for b in blocks))
        texts: List[str] = []
        calls: List[ToolCall] = []
        for block in body.get("content") or []:
            if not isinstance(block, dict):
                continue
            btype = block.get("type")
            if btype == "text":
                texts.append(str(block.get("text") or ""))
            elif btype == "tool_use":
                raw = block.get("input")
                if isinstance(raw, dict):
                    args = raw
                    raw_str = json.dumps(raw, ensure_ascii=False)
                elif isinstance(raw, str):
                    raw_str = raw
                    try:
                        args = json.loads(raw) if raw.strip() else {}
                    except ValueError as exc:
                        raise LLMError("工具参数不完整，已取消执行") from exc
                    if not isinstance(args, dict):
                        raise LLMError("工具参数不完整，已取消执行")
                elif raw is None:
                    args = {}
                    raw_str = ""
                else:
                    raise LLMError("工具参数不完整，已取消执行")
                name = str(block.get("name") or "")
                if not name:
                    raise LLMError("工具名称或参数格式错误，已取消执行")
                call = ToolCall(name, args, block.get("id"))
                call.raw_arguments = raw_str
                calls.append(call)
        return LLMResponse("".join(texts), calls, raw=body,
                           finish_reason=stop_reason)

    def list_models(self) -> List[str]:
        try:
            req = api_request(self.base + "/models", headers=self._headers())
            with urllib.request.urlopen(req, timeout=min(self.timeout, 20)) as resp:
                body = json.loads(resp.read().decode("utf-8", "replace"))
            return [m.get("id", "") for m in body.get("data", []) if isinstance(m, dict)]
        except Exception as exc:
            LOG.warning("Anthropic 拉取模型列表失败: %s", exc)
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
        if self.cfg.get("max_tokens"):
            payload["options"]["num_predict"] = int(self.cfg.get("max_tokens"))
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
                    if chunk.get("done_reason") == "length":
                        raise OutputLimit("".join(parts), "".join(thinking), bool(calls))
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
        if body.get("done_reason") == "length":
            raise OutputLimit(msg.get("content"), msg.get("thinking"), bool(msg.get("tool_calls")))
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
    if provider in ("anthropic", "claude"):
        return AnthropicLLM(cfg)
    if provider in ("ollama", "ollama_native"):
        return OllamaLLM(cfg)
    if provider == "mock":
        return MockLLM(cfg, script=script)
    raise LLMError("未知 provider: %s（可选 openai_compat / anthropic / ollama / mock）" % provider)
