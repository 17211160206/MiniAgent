"""桌面对话的进度约定。计划只用于展示，不授予任何操作权限。"""

import threading


class Steering:
    """每轮独立，取走一批之后新到的文字留给下一次请求。"""

    def __init__(self):
        self.lock = threading.Lock()
        self.notes = []

    def put(self, text):
        with self.lock:
            self.notes.append(text)

    def pending(self):
        with self.lock:
            return bool(self.notes)

    def drain(self):
        with self.lock:
            notes, self.notes = self.notes, []
            return notes


PROMPT = """简单问题直接回答。多阶段任务开始时用一句话说明打算，在同一次回复中调用工具。
用 update_plan 维护简短清单，阶段切换时提交完整清单。遇到重要发现、阻碍或改变方案时，
在工具调用前用正文向用户说清已确认的结果和下一步。不要逐个工具播报、编造进度或展示内部推理。
收到中途补充时按最新要求调整，先核对已完成的操作，不重复执行。最后单独给出结论和未完成项。"""

STATES = {"pending": "待处理", "in_progress": "进行中", "completed": "已完成"}
SCHEMA = {"type": "function", "function": {
    "name": "update_plan", "description": "更新展示给用户的完整任务清单，不执行具体操作。",
    "parameters": {"type": "object", "required": ["steps"], "properties": {
        "steps": {"type": "array", "items": {
            "type": "object", "required": ["step", "status"], "properties": {
                "step": {"type": "string", "description": "简短的中文步骤"},
                "status": {"type": "string", "enum": list(STATES)}
            }}}}}}}


def parse_plan(args):
    steps = args.get("steps") if isinstance(args, dict) else None
    if not isinstance(steps, list) or not 1 <= len(steps) <= 12:
        raise ValueError("请提供 1 到 12 个步骤")
    rows = []
    for item in steps:
        if not isinstance(item, dict) or not isinstance(item.get("step"), str):
            raise ValueError("步骤需要文字说明")
        label = " ".join(item["step"].split())
        state = str(item.get("status"))
        if not label or len(label) > 80 or state not in STATES:
            raise ValueError("请使用有效状态和 1 到 80 字的步骤说明")
        rows.append((state, label))
    if sum(state == "in_progress" for state, _ in rows) > 1:
        raise ValueError("同时只能有一个进行中的步骤")
    return rows


def status_text(action, elapsed, quiet):
    if action == "等待模型回复":
        if quiet >= 60:
            action = "已等待模型 %d 秒，可继续等待或停止" % quiet
        elif quiet >= 30:
            action = "模型响应较慢，已等待 %d 秒" % quiet
        elif quiet >= 10:
            action += " %d 秒" % quiet
    elif quiet >= 30:
        action += " · %d 秒无新反馈" % quiet
    return "●  %s    ·    已用时 %02d:%02d" % (action, elapsed // 60, elapsed % 60)
