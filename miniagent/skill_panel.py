"""桌面技能库。生成草稿与安装分开，模型不能直接写技能目录。"""
import os
from datetime import date
import re
import tempfile
import tkinter as tk
from tkinter import ttk, filedialog, messagebox, font
from pathlib import Path

from . import ui_theme as ui
from . import skill_transfer as transfer
from .mdblocks import parse_markdown, plain_inline
from .skills import parse_skill
from .window_style import _apply_window_icon

CREATOR = "skill-creator"


def reply_draft(content):
    """只给完整的技能正文提供保存入口，兼容模型额外包的一层代码围栏。"""
    text = content.strip()
    if text.startswith(chr(96) * 3) and text.endswith(chr(96) * 3):
        text = text.partition("\n")[2][:-3].strip()
    if not text.startswith("---"):
        return None
    try:
        validate(text)
    except ValueError:
        return None
    return text


def validate(text):
    skill = parse_skill(text, "SKILL.md")
    if not re.fullmatch("[a-z0-9]+(-[a-z0-9]+)*", skill.name) or len(skill.name) > 64:
        raise ValueError("name 需为小写字母、数字和单连字符，最长 64 字符")
    if len(skill.description) > 1024:
        raise ValueError("description 最长 1024 字符")
    return skill


def save(library, text, previous=None):
    skill = validate(text)
    if previous:
        if skill.name != previous.name:
            raise ValueError("编辑时请保留原名称，或新建技能")
        file = Path(previous.path)
        if library.user_dir not in file.parents:
            raise ValueError("内置技能只读")
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf8", dir=str(file.parent),
                                         delete=False) as temp:
            temp.write(text)
        os.replace(temp.name, str(file))
        library.load()
        return skill.name
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / skill.name
        path.mkdir()
        (path / "SKILL.md").write_text(text, "utf8")
        return library.install(path)


def scrolling(widget):
    scroll = ttk.Scrollbar(widget.master, command=widget.yview)
    def update(first, last):
        if float(first) <= 0 and float(last) >= 1:
            scroll.pack_forget()
        elif not scroll.winfo_manager() and widget.winfo_manager():
            scroll.pack(side="right", fill="y", before=widget)
        scroll.set(first, last)
    widget.configure(yscrollcommand=update)


def row(parent, side="top", pady=0):
    bar = tk.Frame(parent, bg=ui.CARD)
    bar.pack(side=side, fill="x", pady=pady)
    return bar


def label(parent, text, font=ui.FONT_SMALL, color=None):
    return tk.Label(parent, text=text, font=font, fg=color or ui.MUTED, bg=ui.CARD,
                    anchor="w", justify="left", bd=0, padx=0)


def text_box(parent, height, expand=False):
    box = tk.Frame(parent, bg=ui.CARD, highlightthickness=1,
                   highlightbackground=ui.LINE, highlightcolor=ui.BLUE)
    box.pack(fill="both" if expand else "x", expand=expand, pady=(6, 10))
    field = tk.Text(box, width=1, height=height, wrap="char", padx=10, pady=8,
                    relief="flat", font=ui.FONT_SMALL, undo=True, fg=ui.INK, bg=ui.CARD)
    field.pack(fill="both", expand=True)
    scrolling(field)
    return field


def render(view, item):
    view.tag_configure("heading", font=ui.FONT_BOLD, spacing1=6, spacing3=4)
    view.tag_configure("code", font=("Consolas", 10), background=ui.FIELD_BG)
    view.tag_configure("quote", foreground=ui.MUTED, lmargin1=10, lmargin2=10)
    for block in parse_markdown(item.body):
        kind = block["type"]
        text = block.get("text", "")
        if kind == "list":
            text = "\n".join("  " * i["level"] + (str(i["number"]) + ". " if i["ordered"] else "• ")
                             + i["text"] for i in block["items"])
        elif kind == "quote":
            text = "\n".join(i["text"] for i in block["lines"])
        elif kind == "table":
            text = "\n".join("    ".join(cells) for cells in [block["header"]] + block["rows"])
        if text:
            view.insert("end", (text if kind == "code" else plain_inline(text)) + "\n\n", kind)


class SkillPanel:
    def __init__(self, app, frame):
        self.app, self.frame = app, frame
        self.win = frame.winfo_toplevel()
        self.lib = app.rt.skills
        self.query = tk.StringVar(frame)
        self.small = font.Font(root=frame, font=ui.FONT_SMALL)
        self.mode = 0
        self.offset = 0
        self.dirty = lambda: False
        self.lib.load()
        self.sync()
        self.listing()

    def clear(self):
        for child in self.frame.winfo_children():
            child.destroy()
        self.dirty = lambda: False

    def sync(self):
        # 仅在库或选择变化时同步，搜索时不访问数据库。
        for selection in self.app.skill_choices.values():
            selection[:] = [n for n in selection if self.lib.get(n)]
        self.app.save_skill_choices()
        self.app.refresh_context()

    def run(self, callback):
        try:
            callback()
        except Exception as exc:
            messagebox.showerror("技能管理", str(exc), parent=self.win)

    def menu(self, parent, entries, title=""):
        def popup():
            menu = ui.ActionMenu(btn, [(None, text, "", lambda fn=fn: self.run(fn))
                                       for text, fn in entries])
            menu.open(btn.winfo_rootx() + btn.winfo_width() - 158,
                      btn.winfo_rooty() + btn.winfo_height(), min_width=158)
        btn = (ui.settings_button(parent, title, popup) if title else
               ui.flat_button(parent, "", popup, icon=ui.icon_image("dots", ui.MUTED), padx=6))
        btn.pack(side="right", padx=(6, 0))

    def personal(self, item):
        return self.lib.user_dir in Path(item.path).parents

    def more(self, parent, item):
        options = [("打开目录", lambda: os.startfile(str(Path(item.path).parent)))]
        if self.personal(item):
            options.insert(0, ("编辑技能", lambda: self.editor(item)))
            options.insert(1, ("导出技能", lambda: self.export_skills(item)))
            options.append(("移除技能", lambda: self.remove(item)))
        self.menu(parent, options)

    def remove(self, item):
        hint = "移除后将恢复内置版本。" if item.name in self.lib.overrides else ""
        if not self.personal(item) or not messagebox.askyesno(
                "移除技能", "将 %s 移到个人技能归档目录？%s" % (item.name, hint), parent=self.win):
            return
        import uuid
        source = Path(item.path)
        if source.parent != self.lib.user_dir:
            source = source.parent
        archive = self.lib.user_dir.parent / "skills-archive" / uuid.uuid4().hex
        archive.mkdir(parents=True)
        source.rename(archive / source.name)
        self.lib.load()
        self.sync()
        self.listing()

    def installed(self, name):
        self.mode = self.offset = 0
        self.query.set("")
        self.sync()
        self.detail(self.lib._skills[name])

    def transfer_dialog(self, items, importing=False):
        win = tk.Toplevel(self.win)
        win.withdraw()
        win.title("导入预览" if importing else "导出技能")
        win.transient(self.win)
        _apply_window_icon(win)
        win.configure(bg=ui.CARD, padx=20, pady=16)
        title = "确认要导入的技能" if importing else "选择要备份的个人技能"
        label(win, title, ui.SETTINGS_TITLE, ui.INK).pack(fill="x")
        note = ("仅导入可信备份。勾选同名项将替换本机版本，旧个人版本自动归档。"
                if importing else "保留正文、配套文件和启停状态。分享前请检查是否包含密码或私人资料。")
        label(win, note).pack(fill="x", pady=(6, 12))
        foot = row(win, "bottom", (12, 0))
        info = label(foot, "", ui.FONT_SMALL_BOLD, ui.BLUE)
        info.pack(side="left")
        selected = []
        choices = []
        master = tk.IntVar(win, 1)

        def update():
            total = sum(v.get() for _, v in choices)
            if importing:
                added = sum(v.get() for item, v in choices if item.status == "新增")
                info.configure(text=f"新增 {added}   替换 {total-added}   跳过 {len(items)-total}")
            else:
                master.set(1 if total == len(items) else 2 if total else 0)
                info.configure(text=f"已选 {total} / {len(items)} 项")
            state = "normal" if total else "disabled"
            if accept.cget("state") != state:
                accept.configure(state=state)

        def confirm():
            chosen = [item for item, v in choices if v.get()]
            if importing and any(i.status != "新增" for i in chosen):
                if not messagebox.askokcancel("替换同名技能", "确认替换勾选的同名技能并采用备份中的启停状态？", parent=win):
                    return
            selected.extend(chosen)
            win.destroy()

        accept = ui.settings_button(foot, "确认导入" if importing else "导出所选", confirm, True)
        accept.pack(side="right")
        ui.settings_button(foot, "取消", win.destroy).pack(side="right", padx=8)
        if not importing:
            def toggle_all():
                for _, v in choices:
                    v.set(master.get())
                update()
            ui.settings_check(win, "全选个人技能", master, toggle_all, bold=True).pack(fill="x")
        else:
            label(win, "同名项默认保留本机版本，相同项自动跳过。").pack(fill="x")
        box = tk.Frame(win, bg=ui.CARD)
        box.pack(fill="both", expand=True, pady=(8, 0))
        canvas = tk.Canvas(box, bg=ui.CARD, width=1, height=1, highlightthickness=0)
        canvas.pack(fill="both", expand=True)
        scrolling(canvas)
        rows = tk.Frame(canvas, bg=ui.CARD)
        window = canvas.create_window(0, 0, anchor="nw", window=rows)
        canvas.bind("<Configure>", lambda e: canvas.itemconfigure(window, width=e.width))
        rows.bind("<Configure>", lambda e: canvas.configure(scrollregion=canvas.bbox("all")))
        def wheel(event):
            if rows.winfo_height() > canvas.winfo_height():
                canvas.yview_scroll(-1 if event.delta > 0 else 1, "units")
        win.bind("<MouseWheel>", wheel)
        for item in items:
            enabled = item.enabled if importing else item.name not in self.lib.disabled
            external = item.external if importing else transfer.external_paths(item)
            status = item.status if importing else ""
            var = tk.BooleanVar(win, not importing or status == "新增")
            choices.append((item, var))
            tk.Frame(rows, height=1, bg=ui.LINE_SOFT).pack(fill="x")
            line = row(rows, pady=6)
            label(line, "已启用" if enabled else "已停用").pack(side="right", padx=6)
            if importing:
                label(line, "勾选替换 · " + status if "同名" in status else status,
                      color=ui.BLUE if status == "新增" else ui.MUTED).pack(side="right", padx=8)
            check = ui.settings_check(line, item.name, var, update)
            check.pack(side="left", fill="x", expand=True)
            check.bind("<Configure>", lambda e: e.widget.configure(wraplength=max(50, e.width-36)))
            if status == "相同跳过":
                check.configure(state="disabled", cursor="arrow")
            if external:
                label(rows, "可能引用本机路径，换机后请检查。外部文件不会随包迁移。").pack(anchor="w", padx=24)
        update()
        win.bind("<Escape>", lambda e: win.destroy())
        win.update_idletasks()
        width = min(win.winfo_screenwidth()-40, max(600, win.winfo_reqwidth()+16))
        height = min(win.winfo_screenheight()-90, win.winfo_reqheight()+min(360, rows.winfo_reqheight()+12))
        x = max(0, self.win.winfo_rootx() + (self.win.winfo_width()-width)//2)
        y = max(0, self.win.winfo_rooty() + (self.win.winfo_height()-height)//2)
        win.geometry(f"{width}x{height}+{x}+{y}")
        previous = self.win.grab_current()
        win.deiconify()
        win.grab_set()
        win.wait_window()
        if previous and previous.winfo_exists():
            previous.grab_set()
        return selected

    def export_skills(self, item=None):
        if self.lib.errors:
            messagebox.showwarning("部分技能未加载", "\n".join(self.lib.errors[:5]), parent=self.win)
        items = transfer.personal(self.lib)
        if not items:
            return messagebox.showinfo("导出技能", "还没有个人技能。内置技能由软件提供。", parent=self.win)
        if item:
            hint = "分享前请检查技能正文和配套文件中的密码、个人信息等内容。"
            if transfer.external_paths(item):
                hint += "\n可能引用本机路径，外部文件不会随包迁移。"
            if not messagebox.askokcancel("导出技能", hint, parent=self.win):
                return
            chosen = [item]
            entry = Path(item.path)
            filename = entry.name if entry.parent == self.lib.user_dir else entry.parent.name + ".zip"
        else:
            chosen = self.transfer_dialog(items)
            filename = f"MiniAgent-我的技能-{date.today()}.zip"
        if not chosen:
            return
        ext = Path(filename).suffix
        path = filedialog.asksaveasfilename(parent=self.win, title="保存技能", initialfile=filename,
                                            defaultextension=ext, filetypes=[("技能文件", "*" + ext)])
        if not path:
            return
        transfer.export(self.lib, [s.name for s in chosen], path, single=bool(item))
        if messagebox.askyesno("导出完成", f"已导出 {len(chosen)} 个技能到\n{path}\n\n打开所在文件夹？", parent=self.win):
            os.startfile(str(Path(path).parent))

    def import_backup(self, path):
        with transfer.preview(self.lib, path) as items:
            chosen = self.transfer_dialog(items, importing=True)
            if not chosen:
                return
            transfer.restore(self.lib, chosen)
        self.mode = self.offset = 0
        self.query.set("")
        self.sync()
        self.listing()
        active = sum(i.enabled for i in chosen)
        messagebox.showinfo("导入完成", f"已导入 {len(chosen)} 个技能，{active} 个已启用，"
                            f"{len(chosen)-active} 个已停用。", parent=self.win)

    def import_file(self, directory):
        path = filedialog.askdirectory(parent=self.win) if directory else filedialog.askopenfilename(
            parent=self.win, filetypes=[("技能文件", "*.zip *.md *.markdown")])
        if path and not directory and transfer.is_backup(path):
            return self.import_backup(path)
        if path and messagebox.askyesno("导入并启用", "技能可以引导助手调用工具。请只导入可信来源。\n" + path, parent=self.win):
            def confirm(name, personal):
                hint = "原个人版本将归档，可手动恢复。" if personal else "保留内置版本，优先使用新导入的个人版本。"
                return messagebox.askokcancel("更新同名技能", "更新「%s」？\n%s" % (name, hint), parent=self.win)
            name = self.lib.install(path, confirm)
            if name:
                self.installed(name)

    def switch(self, parent, item, detail=False):
        def toggle():
            self.lib.toggle(item.name)
            self.sync()
            if detail:
                self.detail(item)
            else:
                self.populate()
        enabled = bool(self.lib.get(item.name))
        btn = ui.settings_switch(parent, enabled, lambda: self.run(toggle))
        btn.configure(text="已启用" if enabled else "已停用")
        btn.pack(side="right" if detail else "left", padx=(4, 12))

    def listing(self):
        self.clear()
        top = row(self.frame)
        label(top, "技能管理", ui.SETTINGS_TITLE, ui.INK).pack(side="left")
        ui.settings_button(top, "创建技能", lambda: self.run(self.create_chat), True).pack(side="right", padx=(6, 0))
        ui.settings_button(top, "导出", lambda: self.run(self.export_skills)).pack(side="right", padx=(6, 0))
        self.menu(top, [("导入文件", lambda: self.import_file(False)),
                        ("导入目录", lambda: self.import_file(True))], "导入 ▾")
        bar = row(self.frame, pady=(14, 12))
        self.filters = tk.Frame(bar, bg=ui.FIELD_BG, padx=2, pady=2)
        self.filters.pack(side="right")
        field = ui.BorderedField(bar, self.query, width=12, font=ui.FONT_SMALL)
        field.frame.pack(side="left", fill="x", expand=True, padx=(0, 16))
        hint = label(field.frame, "搜索名称或说明")
        hint.bind("<Button-1>", lambda e: field.entry.focus_set())

        def placeholder(event=None):
            if not self.query.get() and self.win.focus_get() != field.entry:
                hint.place(x=10, rely=.5, anchor="w")
            else:
                hint.place_forget()
        field.entry.bind("<FocusIn>", lambda e: hint.place_forget(), add="+")
        field.entry.bind("<FocusOut>", placeholder, add="+")
        placeholder()
        trace = self.query.trace_add("write", lambda *a: self.populate(reset=True))
        field.entry.bind("<Destroy>", lambda e: self.query.trace_remove("write", trace))
        foot = row(self.frame, "bottom", (8, 0))
        self.status = label(foot, "")
        self.status.pack(side="left")
        def refresh():
            self.lib.load()
            self.sync()
            self.populate()
            if self.lib.errors:
                messagebox.showwarning("部分技能未加载", "\n".join(self.lib.errors[:5]), parent=self.win)
        self.menu(foot, [("手动编写技能", self.editor), ("刷新技能库", refresh)])
        self.canvas = tk.Canvas(self.frame, bg=ui.CARD, highlightthickness=0, height=1)
        self.canvas.pack(fill="both", expand=True)
        scrolling(self.canvas)
        self.rows = tk.Frame(self.canvas, bg=ui.CARD)
        window = self.canvas.create_window(0, 0, anchor="nw", window=self.rows)
        self.canvas.bind("<Configure>", lambda e: self.canvas.itemconfigure(window, width=e.width))
        self.rows.bind("<Configure>", lambda e: self.canvas.configure(scrollregion=self.canvas.bbox("all")))
        self.populate()
        self.canvas.after_idle(self.canvas.yview_moveto, self.offset)

    def populate(self, reset=False):
        for container in (self.filters, self.rows):
            for child in container.winfo_children():
                child.destroy()
        if reset:
            self.canvas.yview_moveto(0)
        query = self.query.get().strip().lower()
        items = [s for n, s in sorted(self.lib._skills.items()) if query in
                 (n + " " + s.description + (" 技能创建助手" if n == CREATOR else "")).lower()]
        enabled = sum(bool(self.lib.get(s.name)) for s in items)
        def filter_by(index):
            self.mode = index
            self.populate(True)
        for i, (title, count) in enumerate(zip(("全部", "已启用", "已停用"),
                                               (len(items), enabled, len(items) - enabled))):
            active = i == self.mode
            ui.flat_button(self.filters, "%s %d" % (title, count), lambda i=i: filter_by(i),
                           bg=ui.NAV_ACTIVE if active else ui.FIELD_BG, fg=ui.BLUE if active else ui.MUTED,
                           hover_bg=ui.BLUE_BG).pack(side="left")
        items = [s for s in items if not self.mode or bool(self.lib.get(s.name)) == (self.mode == 1)]
        self.status.config(text=("显示 %d 个技能    ·    在聊天框输入 / 指定技能" % len(items)) +
                           ("    ·    部分技能未加载" if self.lib.errors else ""))
        if not items:
            label(self.rows, "没有匹配的技能" if self.lib._skills else "暂无技能，点击右上角创建或导入").pack(pady=45)
        def wheel(event):
            if self.rows.winfo_height() > self.canvas.winfo_height():
                self.canvas.yview_scroll(-1 if event.delta > 0 else 1, "units")
            return "break"
        def bind_scroll(widget):
            widget.bind("<MouseWheel>", wheel)
            for child in widget.winfo_children():
                bind_scroll(child)
        for item in items:
            self.skill_row(item)
        bind_scroll(self.rows)

    def skill_row(self, item):
        tk.Frame(self.rows, bg=ui.LINE_SOFT, height=1).pack(fill="x")
        line = row(self.rows, pady=7)
        self.switch(line, item)
        self.more(line, item)
        badge = label(line, "个人优先" if item.name in self.lib.overrides else
                      "个人" if self.personal(item) else "内置")
        badge.config(bg=ui.FIELD_BG, padx=7, pady=2)
        badge.pack(side="right", padx=6)
        info = tk.Frame(line, bg=ui.CARD, cursor="hand2", takefocus=True)
        info.pack(side="left", fill="x", expand=True)
        name = "技能创建助手" if item.name == CREATOR else item.name
        if item.name in self.app.rt.memory.chosen:
            name += "   ·   待发送"
        title = label(info, name, ui.FONT_SMALL_BOLD, ui.INK)
        title.pack(fill="x")
        description = " ".join(item.description.split())
        desc = label(info, description)
        desc.pack(fill="x", pady=(3, 0))
        def fit(event):
            width = event.width - 4
            left, right = 0, len(description)
            if self.small.measure(description) <= width:
                desc.config(text=description)
                return
            while left < right:
                mid = (left + right + 1) // 2
                if self.small.measure(description[:mid] + "…") <= width:
                    left = mid
                else:
                    right = mid - 1
            desc.config(text=description[:left] + "…")
        desc.bind("<Configure>", fit)

        def show(event):
            self.offset = self.canvas.yview()[0]
            self.detail(item)
        def hover(color):
            for w in (info, title, desc):
                w.configure(bg=color)
        for widget in (info, title, desc):
            widget.bind("<Button-1>", show)
        info.bind("<Return>", show)
        info.bind("<Enter>", lambda e: hover(ui.FIELD_BG))
        info.bind("<Leave>", lambda e: hover(ui.CARD))

    def detail(self, item):
        self.clear()
        top = row(self.frame)
        ui.flat_button(top, "← 返回", self.listing, fg=ui.BLUE).pack(side="left", padx=(0, 8))
        self.more(top, item)
        self.switch(top, item, True)
        label(top, "技能创建助手" if item.name == CREATOR else item.name,
              ui.SETTINGS_TITLE, ui.INK).pack(side="left", fill="x", expand=True)
        actions = row(self.frame, "bottom")
        chosen = self.app.rt.memory.chosen
        def select():
            if not self.lib.get(item.name):
                return
            if item.name in chosen:
                chosen.remove(item.name)
            else:
                chosen.append(item.name)
            self.sync()
            self.detail(item)
        if self.lib.get(item.name):
            title = "从输入框移除" if item.name in chosen else "添加到下一条消息"
            ui.settings_button(actions, title, select, True).pack(side="right")
        else:
            label(actions, "启用后可在会话中使用").pack(side="right")
        if self.personal(item):
            ui.settings_button(actions, "编辑技能", lambda: self.run(lambda: self.editor(item))).pack(
                side="right", padx=8)
        tabs = row(self.frame, pady=(14, 4))
        view = text_box(self.frame, 4, True)
        view.tag_configure("title", font=ui.FONT_BOLD, spacing3=6)
        view.tag_configure("sample", background=ui.BLUE_BG, foreground=ui.BLUE, spacing1=6, spacing3=6)
        def display(mode):
            for child in tabs.winfo_children():
                child.destroy()
            for key in ("示例", "说明", "原始指令"):
                text = ("收起原始指令" if mode == key else "展开原始指令") if key == "原始指令" else key
                target = "说明" if mode == key == "原始指令" else key
                ui.flat_button(tabs, text, lambda k=target: self.run(lambda: display(k)),
                               bg=ui.BLUE_BG if mode == key else ui.CARD,
                               fg=ui.BLUE if mode == key else ui.MUTED).pack(
                                   side="right" if key == "原始指令" else "left")
            raw = mode == "原始指令"
            view.configure(state="normal", font=("Consolas", 10) if raw else ui.FONT,
                           bg=ui.FIELD_BG if raw else ui.CARD)
            view.delete("1.0", "end")
            if raw:
                view.insert("end", Path(item.path).read_text("utf-8-sig"))
            elif mode == "说明":
                render(view, item)
            else:
                view.insert("end", "适用场景\n", "title")
                view.insert("end", item.description + "\n\n")
                view.insert("end", "使用示例\n", "title")
                example = {CREATOR: "帮我创建一个根据工作记录整理周报的技能。",
                           "代码审查": "帮我检查这段 Python 代码，优先列出可能导致数据丢失的问题。",
                           "Win7 兼容性检查": "帮我检查这个脚本能否在 Windows 7 上运行。"}
                view.insert("end", "/" + item.name + "  " + example.get(item.name, "请按这个技能处理以下内容……"), "sample")
                view.insert("end", "\n\n在聊天框输入 / 选择技能，再补充具体要求。")
            view.configure(state="disabled")
            view.yview_moveto(0)
        display("示例")

    def create_chat(self):
        app = self.app
        if app.busy:
            return messagebox.showinfo("创建技能", "请等待当前任务结束。", parent=self.win)
        if CREATOR not in self.lib._skills:
            return messagebox.showwarning("创建技能", "未找到技能创建助手，请检查内置技能或在下方更多菜单中手动编写。", parent=self.win)
        if app.attachments or app.doc_attachments:
            if not messagebox.askokcancel("创建技能", "新建对话会清除当前未发送的附件，文字草稿会保留。继续吗？", parent=self.win):
                return
        if not self.lib.get(CREATOR):
            if not messagebox.askyesno("创建技能", "技能创建助手已停用，要启用并新建对话吗？", parent=self.win):
                return
            self.lib.toggle(CREATOR)
            self.sync()
        # 新会话创建失败时，不碰原会话的草稿和技能。
        previous = app.current_sid
        app.new_chat()
        if not app.current_sid or app.current_sid == previous:
            return
        self.win._close()
        app.plan_mode.set(False)
        app.slash_menu.choose(CREATOR, toggle=False)
        app.input.insert("1.0", "请帮我创建一个可以反复使用的技能，我想让它帮我")
        app.input.mark_set("insert", "end-1c")
        app._focus_input()

    def editor(self, item=None, draft=None):
        original = Path(item.path).read_text("utf-8-sig") if item else draft or "---\nname: \ndescription: \n---\n\n"
        self.clear()
        top = row(self.frame)
        def back():
            if not self.dirty():
                self.detail(item) if item else self.listing()
        ui.flat_button(top, "← 返回", back, fg=ui.BLUE).pack(side="left", padx=(0, 8))
        label(top, "编辑技能" if item else "保存为技能", ui.SETTINGS_TITLE, ui.INK).pack(side="left")
        actions = row(self.frame, "bottom")
        hint = "请核对技能名称、用途和执行步骤，确认后再启用。" if draft else "名称使用小写英文、数字和连字符。description 填写用途，分隔线下填写执行步骤。"
        label(self.frame, hint).pack(anchor="w", pady=(12, 0))
        body = text_box(self.frame, 3, True)
        body.insert("1.0", original)
        body.edit_reset()
        body.focus_set()

        def source():
            return body.get("1.0", "end-1c")

        self.dirty = lambda: source() != original and not messagebox.askyesno(
            "放弃草稿", "尚未保存，确定放弃这份草稿？", parent=self.win)

        def commit():
            if item and Path(item.path).read_text("utf-8-sig") != original:
                raise ValueError("文件已在外部修改，请返回后重新打开。")
            self.installed(save(self.lib, source().strip(), item))

        ui.settings_button(actions, "保存修改" if item else "保存并启用",
                           lambda: self.run(commit), True).pack(side="right")
