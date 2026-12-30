"""输入框内的命令补全。列表不抢键盘焦点，选择技能只改变本会话。"""
import re
import tkinter as tk
from tkinter import ttk

from . import ui_theme as ui


class SlashMenu:
    def __init__(self, app):
        self.app = app
        self.input = field = app.input
        self.items = []
        self.prefix = ""
        self.chips = {}
        self.frame = tk.Frame(app.root, bg=ui.CARD, highlightthickness=1,
                              highlightbackground=ui.LINE)
        self.header = tk.Label(self.frame, bg=ui.FIELD_BG, fg=ui.MUTED, anchor="w",
                               padx=10, pady=5, font=("Microsoft YaHei UI", 9))
        self.header.pack(fill="x")
        self.box = box = tk.Listbox(self.frame, borderwidth=0, highlightthickness=0,
                                    activestyle="none", exportselection=False, takefocus=False,
                                    font=("Microsoft YaHei UI", 11), fg=ui.INK,
                                    selectbackground=ui.BLUE_BG, selectforeground=ui.BLUE,
                                    bg=ui.CARD, highlightbackground=ui.LINE, cursor="hand2")
        scroll = ttk.Scrollbar(self.frame, command=box.yview, takefocus=False)
        scroll.pack(side="right", fill="y")
        box.config(yscrollcommand=scroll.set)
        box.pack(fill="both", expand=True, padx=5, pady=5)
        box.bind("<Motion>", self.hover)
        box.bind("<ButtonPress-1>", self.click)
        field.bind("<<Modified>>", self.changed, add="+")
        field.edit_modified(False)
        for key, delta in (("Up", -1), ("Down", 1)):
            field.bind("<%s>" % key, lambda e, n=delta: self.move(n))
        field.bind("<Tab>", lambda e: self.accept())
        field.bind("<Escape>", lambda e: self.hide())
        field.bind("<FocusOut>", lambda e: self.hide(), add="+")
        field.bind("<Configure>", lambda e: self.position(), add="+")
        app.root.bind("<ButtonPress-1>", self.outside, add="+")

    def outside(self, event):
        if self.items and not str(event.widget).startswith(str(self.frame) + "."):
            self.hide()

    def hide(self):
        if self.items:
            self.items = []
            self.frame.place_forget()
            return "break"

    def commands(self):
        a = self.app
        yield "new", "新建对话", a.new_chat
        yield "model", "切换模型（选择其它供应商或模型）", a.open_model_switcher
        yield "provider", "管理模型供应商", lambda: a.open_settings(page="model")
        yield "cron", "定时任务与提醒", lambda: a.scheduler.open()
        yield "skills", "管理、导入或创建技能", a.open_skills
        yield "context", "查看上下文与用量", a.open_context
        yield "compact", "一键压缩上下文（自动整理摘要）", self.compact
        yield "plan", ("关闭" if a.plan_mode.get() else "开启") + "先看计划再执行", lambda: a.plan_mode.set(not a.plan_mode.get())
        yield "attach", "添加图片或文档", a.choose_attachments
        yield "files", "引用本地文件", a.choose_files
        yield "settings", "通用、模型服务与技能管理", a.open_settings
        for name in a.rt.skills.names():
            skill = a.rt.skills.get(name)
            mark = "已选 · 再选取消" if name in a.rt.memory.chosen else "技能"
            yield "skill:" + name, mark + "  " + skill.description, lambda n=name: self.choose(n)

    def compact(self):
        from .context_panel import compact_now
        compact_now(self.app)

    def choose(self, name, toggle=True):
        if not self.app.rt.skills.get(name):
            return
        chosen = self.app.rt.memory.chosen
        if name not in chosen:
            chosen.append(name)
        elif toggle:
            chosen.remove(name)
        self.app.save_skill_choices()
        self.app.refresh_context()

    def sync_chips(self, chosen):
        field = self.input
        for name, chip in list(self.chips.items()):
            if not chip.winfo_exists():
                del self.chips[name]
            elif name not in chosen:
                field.delete(field.index(chip))
                del self.chips[name]
        for name in chosen:
            if name in self.chips:
                continue
            chip = tk.Frame(field, bg=ui.BLUE_BG, cursor="hand2")
            title = name if len(name) <= 30 else name[:27] + "…"
            label = tk.Label(chip, text="/" + title, bg=ui.BLUE_BG, fg=ui.BLUE,
                             font=("Microsoft YaHei UI", 9, "bold"), padx=6, pady=2)
            label.pack(side="left")
            label.bind("<Button-1>", lambda e: self.app.open_skills())
            close = tk.Button(chip, text="×", command=lambda n=name: self.remove(n),
                              font=("Microsoft YaHei UI", 10), relief="flat", bd=0,
                              bg=ui.BLUE_BG, activebackground=ui.FIELD_BG, activeforeground=ui.BLUE,
                              fg=ui.BLUE, takefocus=False, padx=4, pady=0, cursor="hand2")
            close.pack(side="left")
            self.chips[name] = chip
            field.window_create("insert", window=chip, padx=2, pady=1, align="center")
            field.see("insert")

    def remove(self, name):
        if self.app.busy:
            self.app._set_status("任务结束后可移除技能")
            return
        if name in self.app.rt.memory.chosen:
            self.choose(name)
            self.input.focus_set()

    def token(self):
        # 只匹配光标前的命令，避免吞掉后面的正文。
        before = self.input.get("1.0", "insert")
        if "/" not in before:
            return ""
        found = re.search(r"(?:^|\s)(/[^\s/\\]*)$", before)
        if not found:
            return ""
        token = found.group(1)
        start = self.input.index("insert - %d chars" % len(token))
        return token if self.input.get(start, "insert") == token else ""

    def changed(self, event=None):
        if not self.input.edit_modified():
            return
        self.input.edit_modified(False)
        # 退格、Delete 和选区删除都会销毁 Text 内嵌控件。
        removed = [n for n, chip in self.chips.items() if not chip.winfo_exists()]
        if removed:
            chosen = self.app.rt.memory.chosen
            if not self.app.busy:
                chosen[:] = [n for n in chosen if n not in removed]
                self.app.save_skill_choices()
            self.app.refresh_context()
        self.update()

    def update(self):
        text = self.token()
        if self.app.busy or not text:
            self.hide()
            return
        self.prefix = text
        query = text[1:].casefold()
        matches = []
        embedded = self.input.get("1.0", "end-1c") != text
        for key, desc, action in self.commands():
            if embedded and not key.startswith("skill:"):
                continue
            alias = key.split(":", 1)[-1].casefold()
            key_lower = key.casefold()
            if query in key_lower or query in alias or query in desc.casefold():
                rank = 0 if query in (key_lower, alias) else 1 if alias.startswith(query) or key_lower.startswith(query) else 2
                matches.append((rank, key, desc, action))
        if not matches:
            self.hide()
            return
        self.items = sorted(matches, key=lambda row: row[0])
        self.box.delete(0, "end")
        for _, key, desc, _ in self.items:
            self.box.insert("end", "  /%s    %s" % (key, " ".join(desc.split())[:55]))
        self.header.config(text="快捷操作与技能  ·  %d 项        ↑ ↓ 选择    Enter / Tab 确认    Esc 收起" % len(self.items))
        self.box.config(height=min(10, len(self.items)))
        self.select(0)
        self.position()

    def position(self):
        if not self.items:
            return
        field, root = self.input, self.app.root
        x = field.winfo_rootx() - root.winfo_rootx()
        y = field.winfo_rooty() - root.winfo_rooty() - 6
        self.frame.place(x=x, y=y, anchor="sw", width=min(560, field.winfo_width()),
                         height=min(max(1, y - 5), self.frame.winfo_reqheight()))
        self.frame.lift()
        # 行数变化后，等 Tk 完成布局再取高度。
        self.frame.after_idle(self.fit)

    def fit(self):
        if self.items:
            y = self.input.winfo_rooty() - self.app.root.winfo_rooty() - 6
            self.frame.place_configure(height=min(max(1, y - 5), self.frame.winfo_reqheight()))

    def select(self, index):
        self.box.selection_clear(0, "end")
        self.box.selection_set(index)
        self.box.see(index)

    def move(self, delta):
        if self.items:
            self.select(((self.box.curselection() or (0,))[0] + delta) % len(self.items))
            return "break"

    def hover(self, event):
        if self.items:
            self.select(self.box.nearest(event.y))

    def click(self, event):
        self.hover(event)
        self.accept()
        return "break"

    def accept(self):
        if not self.items or self.app.busy or self.token() != self.prefix:
            return
        action = self.items[(self.box.curselection() or (0,))[0]][3]
        self.hide()
        self.input.delete("insert - %d chars" % len(self.prefix), "insert")
        self.input.focus_set()
        action()
        return "break"

    def inline(self, text):
        # 粘贴完整指令也可使用，保留普通路径、网址及未知斜杠文本。
        match = re.fullmatch(r"/([^\s/]+)\s+(.+)", text, re.S)
        if match:
            name, prompt = match.groups()
            if name.startswith("skill:"):
                name = name[6:]
            if self.app.rt.skills.get(name):
                self.choose(name, toggle=False)
                return prompt
        return text
