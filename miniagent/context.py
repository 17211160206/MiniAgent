"""离线估算请求构成。云端附件解析量无法从文件 ID 推断。"""
import json
from . import attachments


def estimate(value):
    if not value:
        return 0
    if not isinstance(value, str):
        value = json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    ascii_count = len(value.encode("ascii", "ignore"))
    return len(value) - ascii_count + (ascii_count + 3) // 4


def capacity(cfg):
    model = str(cfg.get("model", "")).lower()
    try:
        configured = int(cfg.get("context_window") or 0)
        if configured > 0:
            return configured
    except (ValueError, TypeError):
        pass
    return 1000000 if model in ("deepseek-flash", "deepseek-v4-flash", "deepseek-v4-pro") else 0


def breakdown(agent, messages=None, tools=None):
    from .agent import FALLBACK_INSTRUCTION
    if messages is None:
        messages = agent.build_messages("", replay_images=False)
        tools = agent.chat_tools() if getattr(agent, "live_progress", False) is True else agent.registry.schemas()
        if tools and agent.fallback_enabled:
            messages[0]["content"] += "\n\n" + FALLBACK_INSTRUCTION
    mem = agent.memory
    summary = estimate(getattr(mem, "summary", ""))
    skill = estimate(agent.skills.catalog()) if agent.skills else 0
    selected = getattr(mem, "turn_skills", getattr(mem, "chosen", []))
    skill += max(0, estimate(agent.extra_context()) - summary) if selected else 0
    values = [0, estimate(tools), 0, summary, 0, 0, 0, skill]
    for message in messages:
        role = message["role"]
        content = message.get("content", "")
        if isinstance(content, list):
            content = "".join(part.get("text", "") for part in content)
        size = estimate(content) + estimate(message.get("tool_calls")) + estimate(message.get("reasoning_content"))
        if role == "system":
            values[0] += max(0, size - skill - summary)
        elif role == "tool":
            values[7 if message.get("name") in ("use_skill", "skill_reference") else 6] += size
        else:
            values[{"user": 2, "assistant": 5}.get(role, 4)] += size
    return values


def excerpt(previous, rows):
    # 每条保留首尾，避免直接丢掉早期要求与末尾结论。
    lines = []
    for _, role, text in rows:
        text, docs = attachments.split_doc_markers(text)
        text, images = attachments.split_markers(text)
        text = " ".join(text.split()) + "".join(" [附件 %s]" % name for _, name in docs)
        if images:
            text += " [图片 %d 张]" % len(images)
        lines.append(("问 " if role == "user" else "答 ") + text)
    if previous:
        lines.insert(0, previous)
    budget = min(4000, sum(map(len, lines)) // 2)
    if not lines or budget < 24:
        return ""
    quota = max(6, budget // len(lines))
    def clip(s):
        if len(s) <= quota:
            return s
        return s[:quota - quota // 3 - 1] + "…" + s[-(quota // 3):]
    return "\n".join(clip(line) for line in lines)
