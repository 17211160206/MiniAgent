"""桌面技能库。生成草稿与安装分开，模型不能直接写技能目录。"""
import os
import queue
import re
import tempfile
import threading
import tkinter as tk
from tkinter import ttk, filedialog, messagebox
from pathlib import Path

from .skills import parse_skill

CREATOR = "skill-creator"


def draft(llm, creator, request):
    result = llm.chat([{"role": "system", "content": creator.body},
                       {"role": "user", "content": request}])
    text = result.content.strip()
    if text.startswith(chr(96) * 3) and text.endswith(chr(96) * 3):
        text = text.partition("\n")[2][:-3].strip()
    validate(text)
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


def manager(app, frame):
    lib = app.rt.skills
    chosen = app.rt.memory.chosen
    win = frame.winfo_toplevel()
    tk.Label(frame, text="启用后助手可按需调用。输入 / 可在对话里指定技能。", bg="white",
             fg="#617382", anchor="w", font=("Microsoft YaHei UI", 9)).pack(fill="x", pady=(0, 14))
    top = tk.Frame(frame, bg="white")
    top.pack(fill="x")
    query = tk.StringVar(win)
    tk.Label(top, text="搜索", bg="white", fg="#52677A").pack(side="left", padx=(0, 5))
    ttk.Entry(top, textvariable=query, width=16).pack(side="left", fill="x", expand=True, padx=(0, 8))
    foot = tk.Frame(frame, bg="white")
    foot.pack(side="bottom", fill="x", pady=(8, 0))
    hint = tk.StringVar(win)
    tk.Label(frame, textvariable=hint, bg="white", fg="#52677A", anchor="w",
             font=("Microsoft YaHei UI", 9), wraplength=595).pack(side="bottom", fill="x")
    listing = tk.Listbox(frame, width=21, exportselection=False, relief="flat",
                         bg="#F5F7F8", fg="#243745", highlightthickness=0, activestyle="none",
                         selectforeground="#006F69", selectbackground="#DBF2ED", font=("Microsoft YaHei UI", 10))
    listing.pack(side="left", fill="y", pady=12)
    view = tk.Text(frame, wrap="word", relief="flat", padx=12, pady=10, fg="#243745",
                   highlightthickness=1, highlightbackground="#DCE5E7",
                   font=("Microsoft YaHei UI", 10), width=32, height=10)
    scroll = ttk.Scrollbar(frame, command=view.yview)
    scroll.pack(side="right", fill="y", pady=12)
    view.config(yscrollcommand=scroll.set)
    view.pack(fill="both", expand=True, padx=(10, 0), pady=12)
    names = []

    def current():
        index = listing.curselection()
        return lib._skills.get(names[index[0]]) if index and names else None

    def preview(event=None):
        item = current()
        view.config(state="normal")
        view.delete("1.0", "end")
        for btn in (select, toggle, folder, edit, remove):
            btn.config(state="normal" if item else "disabled")
        if not item:
            view.insert("end", "没有匹配的技能" if query.get() else "导入或创建第一个技能")
        if item:
            view.insert("end", item.name + "\n" + item.description + "\n\n" + item.body)
            select.config(text="取消选择" if item.name in chosen else "本会话使用",
                          state="normal" if lib.get(item.name) else "disabled")
            toggle.config(text="禁用" if lib.get(item.name) else "启用")
            personal = lib.user_dir in Path(item.path).parents
            remove.config(state="normal" if personal else "disabled")
            edit.config(state="normal" if personal else "disabled")
        view.config(state="disabled")

    def refresh(name=None):
        for selection in app.skill_choices.values():
            selection[:] = [n for n in selection if lib.get(n)]
        app.save_skill_choices()
        app.refresh_context()
        listing.delete(0, "end")
        names[:] = sorted(n for n, s in lib._skills.items()
                          if query.get().lower() in (n + " " + s.description).lower())
        for n in names:
            listing.insert("end", ("✓ " if n in chosen else "  ") + n +
                           ("  · 已禁用" if not lib.get(n) else ""))
        index = names.index(name) if name in names else 0
        listing.selection_set(index)
        listing.see(index)
        hint.set("本会话使用  " + ("、".join(chosen) or "未指定，助手可按需调用已启用技能"))
        preview()

    def action(kind):
        item = current()
        if not item:
            return
        name = item.name
        if kind == "select":
            if lib.get(name):
                chosen.remove(name) if name in chosen else chosen.append(name)
        elif kind == "toggle":
            lib.toggle(name)
        elif kind == "remove":
            if not messagebox.askyesno("移除技能", "将 %s 移到个人技能归档目录？" % name, parent=win):
                return
            import uuid
            source = Path(item.path)
            if lib.user_dir not in source.parents:
                return
            if source.parent != lib.user_dir:
                source = source.parent
            archive = lib.user_dir.parent / "skills-archive" / uuid.uuid4().hex
            archive.mkdir(parents=True)
            source.rename(archive / source.name)
            lib.load()
        elif kind == "open":
            os.startfile(str(Path(item.path).parent))
        elif kind == "edit":
            return editor(item)
        refresh(name)

    def import_file(directory):
        path = filedialog.askdirectory(parent=win) if directory else filedialog.askopenfilename(
            parent=win, filetypes=[("技能文件", "*.zip *.md *.markdown")])
        if path and messagebox.askyesno("导入并启用", "技能可以引导助手调用工具。请只导入可信来源。\n" + path, parent=win):
            name = lib.install(path)
            query.set("")
            refresh(name)

    def editor(item=None):
        modal = tk.Toplevel(win)
        modal.title("编辑技能" if item else "创建技能")
        modal.transient(win)
        modal.grab_set()
        def close():
            modal.destroy()
            win.grab_set()
        modal.protocol("WM_DELETE_WINDOW", close)
        ttk.Label(modal, text="描述希望重复完成的工作，或直接编辑下方 SKILL.md").pack(pady=6)
        request = tk.Text(modal, width=65, height=3, wrap="word")
        request.pack(fill="x", padx=12)
        body = tk.Text(modal, width=65, height=16, wrap="word", undo=True)
        body.insert("1.0", Path(item.path).read_text("utf-8-sig") if item else
                    "---\nname: \ndescription: \n---\n\n")
        def generate():
            creator = lib.get(CREATOR)
            prompt = request.get("1.0", "end").strip()
            if not creator or not prompt:
                return messagebox.showinfo("创建技能", "请启用 skill-creator 并填写需求", parent=modal)
            if not messagebox.askyesno("生成草稿", "将需求及当前草稿发给已配置模型，可能产生费用。生成后会替换编辑框内容。", parent=modal):
                return
            prompt += "\n当前草稿\n" + body.get("1.0", "end")
            results = queue.Queue()
            def worker():
                try:
                    results.put(draft(app.rt.agent.llm, creator, prompt))
                except Exception as exc:
                    results.put(exc)
            def poll():
                if results.empty():
                    modal.after(100, poll)
                    return
                result = results.get()
                for widget in (ai, submit, body):
                    widget.config(state="normal")
                ai.config(text="用 AI 生成草稿")
                if isinstance(result, Exception):
                    return messagebox.showerror("生成失败", str(result), parent=modal)
                body.delete("1.0", "end")
                body.insert("1.0", result)
            ai.config(text="正在生成…")
            for widget in (ai, submit, body):
                widget.config(state="disabled")
            threading.Thread(target=worker, daemon=True).start()
            poll()
        ai = ttk.Button(modal, text="用 AI 生成草稿", command=generate)
        ai.pack(pady=5)
        body.pack(fill="both", expand=True, padx=12)
        def commit():
            try:
                name = save(lib, body.get("1.0", "end").strip(), item)
            except Exception as exc:
                return messagebox.showerror("保存失败", str(exc), parent=modal)
            close()
            query.set("")
            refresh(name)
        submit = ttk.Button(modal, text="确认保存", command=commit)
        submit.pack(pady=8)

    def button(row, text, callback):
        def run():
            try:
                callback()
            except Exception as exc:
                messagebox.showerror("技能管理", str(exc), parent=win)
        primary = text in ("创建技能", "本会话使用")
        btn = tk.Button(row, text=text, command=run, font=("Microsoft YaHei UI", 9),
                        relief="flat", bd=0, padx=10, pady=5, cursor="hand2",
                        bg="#006F69" if primary else "#F0F4F5",
                        fg="white" if primary else "#243745", activebackground="#DDF3EE")
        btn.pack(side="left", padx=2)
        return btn
    button(top, "导入文件", lambda: import_file(False))
    button(top, "导入目录", lambda: import_file(True))
    button(top, "创建技能", editor)
    def reload_all():
        lib.load()
        refresh()
        if lib.errors:
            messagebox.showwarning("部分技能未加载", "\n".join(lib.errors[:5]), parent=win)
    button(top, "刷新", reload_all)
    select = button(foot, "本会话使用", lambda: action("select"))
    toggle = button(foot, "禁用", lambda: action("toggle"))
    edit = button(foot, "编辑", lambda: action("edit"))
    folder = button(foot, "打开目录", lambda: action("open"))
    remove = button(foot, "移除", lambda: action("remove"))
    button(foot, "完成", win._close)
    listing.bind("<<ListboxSelect>>", preview)
    listing.bind("<Double-Button-1>", lambda event: action("select"))
    query.trace_add("write", lambda *args: refresh())
    refresh()
    return frame
