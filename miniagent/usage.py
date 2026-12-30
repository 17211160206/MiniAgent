"""按会话统计模型实际返回的用量。只记录数字，不记录请求正文。"""
from contextlib import contextmanager
from contextvars import ContextVar
from time import monotonic

_target = ContextVar("usage_target", default=None)
_bill = ContextVar("task_bill", default=None)


@contextmanager
def bill_to(callback):
    token = _bill.set(callback)
    try:
        yield
    finally:
        _bill.reset(token)


@contextmanager
def track(events, sid):
    # 绑定到当前工作线程，模型重建、摘要并行生成时也不会串会话。
    token = _target.set((events, sid))
    try:
        yield
    finally:
        _target.reset(token)


def count(value):
    return value if type(value) is int and value >= 0 else None


class RequestMeter:
    def __init__(self):
        self.start = monotonic()
        self.first = None
        self.target = _target.get()

    def delta(self, data):
        if self.first is None and any(data.get(k) for k in
                                      ("reasoning_content", "thinking", "content", "tool_calls")):
            self.first = monotonic() - self.start

    def finish(self, data):
        charge = _bill.get()
        if not self.target and not charge:
            return
        elapsed = monotonic() - self.start
        data = data if isinstance(data, dict) else {}
        details = data.get("prompt_tokens_details")
        hit = count(data.get("prompt_cache_hit_tokens"))
        if hit is None and isinstance(details, dict):
            hit = count(details.get("cached_tokens"))
        prompt = count(data.get("prompt_tokens", data.get("prompt_eval_count")))
        miss = count(data.get("prompt_cache_miss_tokens"))
        if prompt is None and hit is not None and miss is not None:
            prompt = hit + miss
        if prompt is None or (hit is not None and hit > prompt):
            hit = None
        output = count(data.get("completion_tokens", data.get("eval_count")))
        if charge:
            charge(prompt, hit, output)
        if not self.target:
            return
        events, sid = self.target
        events.put(("model_usage", (sid, dict(prompt=prompt, output=output, hit=hit,
                                              elapsed=elapsed, first=self.first))))


def accumulate(total, sample):
    total["last"] = sample
    total["requests"] = total.get("requests", 0) + 1
    for field in ("prompt", "output", "hit"):
        value = sample[field]
        if value is not None:
            total[field] = total.get(field, 0) + value
            key = field + "_reports"
            total[key] = total.get(key, 0) + 1
    if sample["hit"] is not None:
        total["eligible"] = total.get("eligible", 0) + sample["prompt"]
    if sample["output"] is not None:
        total["seconds"] = total.get("seconds", 0) + sample["elapsed"]
    return total


def compact(n):
    if n is None:
        return "—"
    for scale, unit in ((10**9, "B"), (10**6, "M"), (1000, "k")):
        if n >= scale:
            return ("%.1f" % (n / scale)).rstrip("0").rstrip(".") + unit
    return str(n)


def percent(hit, prompt):
    if hit is None or not prompt:
        return "—"
    return "%.1f%%" % (100 * hit / prompt)


def display(total):
    last = total.get("last", {})
    elapsed = total.get("seconds")
    speed = "%.1f tok/s" % (total["output"] / elapsed) if elapsed else "—"
    first = last.get("first")
    values = (compact(total.get("output")), percent(total.get("hit"), total.get("eligible")),
              compact(total.get("prompt")), speed)
    tip = ["本会话 · %d 次模型请求" % total.get("requests", 0)]
    for key, label in (("prompt", "输入"), ("output", "输出")):
        if key in total:
            tip.append("%s  %s token（%d 次上报）" %
                       (label, format(total[key], ","), total[key + "_reports"]))
    if "hit" in total:
        tip.append("命中  %s / %s token（%d 次上报）" %
                   (format(total["hit"], ","), format(total["eligible"], ","), total["hit_reports"]))
    if last:
        tip.append("最近一次命中  " + percent(last.get("hit"), last.get("prompt")))
    tip.extend(["速度 = 累计输出 ÷ 模型请求耗时（含等待）", "TTFT 为最近一次流式首个输出的等待时间，含思考和工具调用。",
                "仅统计接口上报的数据，— 表示暂无数据。"])
    return values, ("速度" if first is None else "速度  TTFT %.1fs" % first), "\n".join(tip)
