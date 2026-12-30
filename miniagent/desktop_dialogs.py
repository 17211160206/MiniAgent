"""工具授权与交互提问对话框。"""
from __future__ import annotations

import time
import tkinter as tk
from tkinter import ttk
from typing import Any, Dict, List, Optional

from . import ui_theme
from .window_style import _apply_window_icon

CONFIRM_TIMEOUT = 90


# ── 危险操作确认框（主线程）───────────────────────────────────
class ConfirmDialog(tk.Toplevel):
    """允许 / 拒绝；超时自动拒绝。默认按钮是「拒绝」。"""

    def __init__(self, parent: Any, rec: Dict[str, Any], text: str,
                 on_done: Any, timeout: int = CONFIRM_TIMEOUT):
        tk.Toplevel.__init__(self, parent)
        self.rec = rec
        self.on_done = on_done
        self.deadline = time.time() + timeout
        self.after_id: Any = None
        self.done = False

        title = str(rec.get("title", "需要你确认") or "需要你确认")
        self.title("MiniAgent · " + title)
        self.resizable(False, False)
        self.transient(parent)
        self.configure(bg=ui_theme.CARD)
        _apply_window_icon(self)

        head = tk.Frame(self, bg=ui_theme.CARD, padx=24, pady=14)
        head.pack(fill="x", pady=(8, 0))
        badge = tk.Frame(head, bg=ui_theme.AMBER_BG, width=42, height=42, highlightthickness=1,
                         highlightbackground=ui_theme.LINE)
        badge.pack_propagate(False)
        badge.pack(side="left")
        shield = ui_theme.icon_image("shield", "#D97706", 22)
        bicon = tk.Label(badge, image=shield, bg=ui_theme.AMBER_BG, bd=0)
        bicon.image = shield
        bicon.place(relx=0.5, rely=0.5, anchor="center")
        titles = tk.Frame(head, bg=ui_theme.CARD)
        titles.pack(side="left", fill="x", expand=True, padx=(14, 0))
        tk.Label(titles, text=title, font=("Microsoft YaHei UI", 14, "bold"), bg=ui_theme.CARD, fg=ui_theme.INK,
                 anchor="w").pack(fill="x")
        tk.Label(titles, text="这一步会改动电脑或发送内容，核对无误后再允许。",
                 font=ui_theme.FONT_SMALL, bg=ui_theme.CARD, fg=ui_theme.MUTED, anchor="w").pack(fill="x", pady=(4, 0))

        body = tk.Frame(self, bg=ui_theme.CARD, padx=24)
        body.pack(fill="both", expand=True)

        lines = str(text or "").splitlines()
        summary = ""
        rest = lines
        if lines and (lines[0].startswith("正在") or lines[0].startswith("新建文件")):
            summary = lines[0]
            rest = lines[1:]
            if lines[0].startswith("新建文件") and rest and rest[0].strip():
                summary = lines[0] + "  " + rest[0].strip()
                rest = rest[1:]
        if summary:
            tk.Label(body, text=summary, font=("Microsoft YaHei UI", 11, "bold"), bg=ui_theme.CARD, fg=ui_theme.INK, anchor="w",
                     justify="left", wraplength=540).pack(fill="x", pady=(2, 10))
        while rest and not rest[0].strip():
            rest.pop(0)
        detail_text = "\n".join(rest).strip("\n")

        if detail_text:
            card = tk.Frame(body, bg=ui_theme.FIELD_BG, highlightthickness=1, highlightbackground=ui_theme.LINE)
            card.pack(fill="both", expand=True)
            card.columnconfigure(0, weight=1)
            card.rowconfigure(0, weight=1)
            line_count = detail_text.count("\n") + 1
            detail = tk.Text(card, width=64, height=5, wrap="word",
                             font=ui_theme.FONT, bg=ui_theme.FIELD_BG, fg=ui_theme.INK, relief="flat", bd=0,
                             highlightthickness=0, padx=14, pady=10, spacing1=2, spacing3=2)
            scroll = ttk.Scrollbar(card, orient="vertical", command=detail.yview)
            detail.grid(row=0, column=0, sticky="nsew")
            scroll.grid(row=0, column=1, sticky="ns", padx=(0, 2))
            self._fill_detail(detail, detail_text)
            self._detail_line_count = line_count
            def update_scroll(first, last):
                scroll.set(first, last)
                if float(first) == 0 and float(last) == 1:
                    scroll.grid_remove()
                else:
                    scroll.grid()
            detail.configure(yscrollcommand=update_scroll)
            detail.configure(state="disabled")
            self._detail = detail

        self.remember = tk.BooleanVar(value=False)
        if rec.get("can_remember"):
            tk.Checkbutton(body, text="本次对话内允许相同的联网请求", variable=self.remember,
                           bg=ui_theme.CARD, fg=ui_theme.INK, activebackground=ui_theme.CARD, activeforeground=ui_theme.INK,
                           selectcolor=ui_theme.BLUE_BG, font=ui_theme.FONT_SMALL, highlightthickness=0, bd=0,
                           cursor="hand2").pack(anchor="w", pady=(12, 0))

        notice = str(rec.get("notice",
                             "写文件、执行命令、运行代码可能会改动你的电脑。不确定就选拒绝。") or "")
        if notice:
            strip = tk.Frame(body, bg=ui_theme.AMBER_BG, highlightthickness=1,
                             highlightbackground=ui_theme.LINE)
            strip.pack(fill="x", pady=(12, 0))
            tk.Label(strip, text=notice, font=ui_theme.FONT_SMALL, bg=ui_theme.AMBER_BG, fg=ui_theme.AMBER,
                     anchor="w", justify="left", wraplength=530, padx=12, pady=8).pack(fill="x")

        foot = tk.Frame(self, bg=ui_theme.CARD, padx=24, pady=18)
        foot.pack(fill="x")
        self.decline = str(rec.get("decline", "拒绝") or "拒绝")
        self.count_var = tk.StringVar()
        self.count_label = tk.Label(foot, textvariable=self.count_var, font=ui_theme.FONT_SMALL,
                                    bg=ui_theme.CARD, fg=ui_theme.AMBER, anchor="w")
        self.count_label.pack(side="left")

        row = tk.Frame(foot, bg=ui_theme.CARD)
        row.pack(side="right")
        self.decline_btn = self._make_button(row, self.decline, False,
                                             lambda: self._finish(False))
        self.decline_btn.pack(side="left", padx=(0, 10))
        self.accept_btn = self._make_button(row, str(rec.get("accept", "允许一次") or "允许一次"),
                                            True, lambda: self._finish(True))
        self.accept_btn.pack(side="left")
        ui_theme.auto_round(self)

        self.protocol("WM_DELETE_WINDOW", lambda: self._finish(False))
        self.bind("<Escape>", lambda e: self._finish(False))
        self.bind("<Return>", lambda e: self._finish(False))
        self._center(parent)
        self.after_idle(self._fit_detail_height)
        try:
            self.focus_set()
        except Exception:
            pass
        try:
            self.grab_set()
        except Exception:
            pass
        self._tick()

    def _fit_detail_height(self) -> None:
        if not hasattr(self, "_detail") or self.done:
            return
        try:
            if not self.winfo_exists():
                return
            self.update_idletasks()
            detail = self._detail
            counted = detail.count("1.0", "end lineend", "update", "displaylines")
            disp_lines = counted[0] if isinstance(counted, (tuple, list)) else counted
            detail.configure(height=max(3, min(12, int(disp_lines or 6) + 1)))
            self.update_idletasks()
            self._center(self.master)
        except Exception:
            pass

    @staticmethod
    def _make_button(parent: Any, text: str, primary: bool, command: Any) -> Any:
        if primary:
            return ui_theme.flat_button(parent, text, command, bg=ui_theme.BLUE, fg="#FFFFFF",
                                        hover_bg=ui_theme.BLUE_HOVER, font=ui_theme.FONT_BOLD,
                                        padx=20, pady=7)
        return ui_theme.flat_button(parent, text, command, bg=ui_theme.CARD, fg=ui_theme.INK,
                                    hover_bg=ui_theme.FIELD_BG, border=ui_theme.LINE, font=ui_theme.FONT,
                                    padx=20, pady=7)

    @staticmethod
    def _fill_detail(widget: Any, text: str) -> None:
        widget.tag_config("meta", font=ui_theme.FONT_SMALL, foreground=ui_theme.MUTED)
        widget.tag_config("code", font=("Consolas", 10), foreground=ui_theme.BLUE,
                          background="")
        widget.tag_config("note", font=ui_theme.FONT_SMALL, foreground="#B45309")
        depth = 0
        lines = text.split("\n")
        for idx, line in enumerate(lines):
            stripped = line.strip()
            opens = line.count("{") + line.count("[")
            closes = line.count("}") + line.count("]")
            tags = ()
            if opens or closes:
                tags = ("code",)
                depth = max(0, depth + opens - closes)
            elif depth > 0:
                tags = ("code",)
            elif stripped.startswith(("工具：", "工作目录：", "内容预览")):
                tags = ("meta",)
            elif "可能随对话发送" in line or stripped.startswith(("（", "(")):
                tags = ("note",)
            widget.insert("end", line, tags)
            if idx < len(lines) - 1:
                widget.insert("end", "\n", tags)

    def _center(self, parent: Any) -> None:
        try:
            self.update_idletasks()
            width = self.winfo_reqwidth()
            height = self.winfo_reqheight()
            try:
                px, py = parent.winfo_rootx(), parent.winfo_rooty()
                pw, ph = parent.winfo_width(), parent.winfo_height()
            except Exception:
                px = py = pw = ph = 0
            if pw > 1 and ph > 1:
                x = max(0, px + (pw - width) // 2)
                y = max(0, py + (ph - height) // 3)
            else:
                x = max(0, (self.winfo_screenwidth() - width) // 2)
                y = max(0, (self.winfo_screenheight() - height) // 3)
            self.geometry("+%d+%d" % (x, y))
        except Exception:
            pass

    def _tick(self) -> None:
        if self.done:
            return
        left = int(self.deadline - time.time() + 0.999)
        if left <= 0:
            self._finish(False)
            return
        self.count_var.set("%d 秒后自动%s" % (left, self.decline))
        try:
            self.count_label.configure(fg=ui_theme.RED if left <= 10 else ui_theme.AMBER)
        except Exception:
            pass
        self.after_id = self.after(1000, self._tick)

    def _finish(self, allow: bool) -> None:
        if self.done:
            return
        self.done = True
        self.rec["remember"] = bool(allow and self.remember.get())
        self.rec["allow"] = bool(allow)
        self.rec["event"].set()
        if self.after_id is not None:
            try:
                self.after_cancel(self.after_id)
            except Exception:
                pass
        try:
            self.grab_release()
        except Exception:
            pass
        try:
            self.destroy()
        except Exception:
            pass
        if self.on_done:
            try:
                self.on_done(self.rec)
            except Exception:
                pass


class AskUserDialog(tk.Toplevel):
    """模型通过 ask_user_question 工具发起的选项提问；支持多问题、多选与自由输入。"""

    def __init__(self, parent: Any, rec: Dict[str, Any], questions: List[Dict[str, Any]],
                 on_done: Any, timeout: int = 300):
        tk.Toplevel.__init__(self, parent)
        self.rec = rec
        self.questions = questions
        self.on_done = on_done
        self.deadline = time.time() + timeout
        self.after_id = None
        self.done = False
        self._blocks = []

        self.title("MiniAgent · 需要你的意见")
        self.resizable(False, False)
        self.transient(parent)
        self.configure(bg=ui_theme.CARD)
        _apply_window_icon(self)

        head = tk.Frame(self, bg=ui_theme.CARD, padx=22, pady=14)
        head.pack(fill="x")
        icon = ui_theme.icon_image("sparkle", ui_theme.BLUE, 20)
        il = tk.Label(head, image=icon, bg=ui_theme.CARD)
        il.image = icon
        il.pack(side="left", anchor="n", pady=2)
        ht = tk.Frame(head, bg=ui_theme.CARD)
        ht.pack(side="left", fill="x", padx=(10, 0))
        tk.Label(ht, text="AI 想听听你的想法", font=("Microsoft YaHei UI", 13, "bold"),
                 bg=ui_theme.CARD, fg=ui_theme.INK).pack(anchor="w")
        tk.Label(ht, text="选择一个选项，或直接填写你的想法，提交后它会接着干活。",
                 font=ui_theme.FONT_SMALL, bg=ui_theme.CARD, fg=ui_theme.MUTED).pack(anchor="w", pady=(3, 0))

        wrap = tk.Frame(self, bg=ui_theme.CARD)
        wrap.pack(fill="both", expand=True)
        self._cv = tk.Canvas(wrap, bg=ui_theme.CARD, highlightthickness=0, bd=0, width=560)
        sb = ttk.Scrollbar(wrap, orient="vertical", command=self._cv.yview)
        self._cv.configure(yscrollcommand=sb.set)
        self._cv.pack(side="left", fill="both", expand=True, padx=(22, 4))
        sb.pack(side="right", fill="y", padx=(0, 16))
        body = tk.Frame(self._cv, bg=ui_theme.CARD)
        self._body = body
        win_id = self._cv.create_window((0, 0), window=body, anchor="nw")
        body.bind("<Configure>", lambda e: self._sync_scroll(), add="+")
        self._cv.bind("<Configure>", lambda e: self._cv.itemconfigure(win_id, width=self._cv.winfo_width()), add="+")

        for q in questions:
            self._build_question(body, q)

        foot = tk.Frame(self, bg=ui_theme.CARD, padx=22, pady=14)
        foot.pack(fill="x")
        self.count_var = tk.StringVar()
        tk.Label(foot, textvariable=self.count_var, font=ui_theme.FONT_SMALL, bg=ui_theme.CARD, fg=ui_theme.AMBER).pack(side="left")
        ui_theme.settings_button(foot, "提交回答", self._submit, True).pack(side="right")
        ui_theme.flat_button(foot, "跳过", self._dismiss, bg=ui_theme.CARD, fg=ui_theme.MUTED, border=ui_theme.LINE,
                             hover_bg=ui_theme.FIELD_BG, font=ui_theme.FONT_SMALL, padx=14, pady=6).pack(side="right", padx=(0, 8))
        ui_theme.auto_round(self._body)
        ui_theme.auto_round(self._cv)

        self.protocol("WM_DELETE_WINDOW", self._dismiss)
        self.bind("<Escape>", lambda e: self._dismiss())
        self.bind("<Return>", lambda e: self._submit())
        self._center(parent)
        self.update_idletasks()
        self._cv.configure(height=min(max(280, min(580, int(self.winfo_screenheight() * 0.62))), max(80, self._body.winfo_reqheight())))
        self.geometry("%dx%d" % (self.winfo_reqwidth(), self.winfo_reqheight()))
        self._center(parent)
        self._tick()

    def _sync_scroll(self):
        self._cv.configure(scrollregion=self._cv.bbox("all"))
        try:
            self._cv.configure(height=min(max(280, min(580, int(self.winfo_screenheight() * 0.62))), max(80, self._body.winfo_reqheight())))
        except Exception:
            pass

    def _center(self, parent: Any):
        try:
            self.update_idletasks()
            w, h = self.winfo_reqwidth(), self.winfo_reqheight()
            w = min(w, self.winfo_screenwidth() - 40)
            h = min(h, self.winfo_screenheight() - 60)
            px, py = parent.winfo_rootx(), parent.winfo_rooty()
            pw, ph = parent.winfo_width(), parent.winfo_height()
            x = px + max(0, (pw - w) // 2) if pw > 10 else max(0, (self.winfo_screenwidth() - w) // 2)
            y = py + max(0, (ph - h) // 3) if ph > 10 else max(0, (self.winfo_screenheight() - h) // 3)
            self.geometry("%dx%d+%d+%d" % (w, h, x, y))
        except Exception:
            pass

    def _build_question(self, parent: Any, q: Dict[str, Any]):
        card = tk.Frame(parent, bg=ui_theme.CARD, highlightthickness=1, highlightbackground=ui_theme.LINE,
                        padx=14, pady=10)
        card.pack(fill="x", pady=(0, 10))
        head = tk.Frame(card, bg=ui_theme.CARD)
        head.pack(fill="x", pady=(0, 6))
        header = str(q.get("header", "") or "").strip()
        if header:
            tk.Label(head, text=" " + header + " ", font=("Microsoft YaHei UI", 8, "bold"),
                     bg=ui_theme.BLUE_BG, fg=ui_theme.BLUE, padx=4, pady=1).pack(side="left")
        tk.Label(head, text=q.get("question", ""), font=ui_theme.FONT_BOLD, bg=ui_theme.CARD, fg=ui_theme.INK,
                 wraplength=480 if not header else 420, justify="left", anchor="w").pack(
            side="left", fill="x", expand=True, padx=(8 if header else 0, 0))
        if q.get("multi_select"):
            tk.Label(card, text="可多选", font=ui_theme.FONT_SMALL, bg=ui_theme.CARD, fg=ui_theme.MUTED).pack(anchor="w")

        block = {"q": q.get("question", ""), "multi": bool(q.get("multi_select")), "items": [], "entry_var": None}
        for opt in q.get("options", []):
            label = str(opt.get("label", "") or "")
            desc = str(opt.get("description", "") or "")
            row = tk.Frame(card, bg=ui_theme.FIELD_BG, highlightthickness=1, highlightbackground=ui_theme.LINE,
                           cursor="hand2", padx=10, pady=6)
            row.pack(fill="x", pady=(4, 0))
            text_wrap = tk.Frame(row, bg=ui_theme.FIELD_BG, cursor="hand2")
            text_wrap.pack(side="left", fill="x", expand=True)
            name_lbl = tk.Label(text_wrap, text=label, font=ui_theme.FONT_SMALL_BOLD, bg=ui_theme.FIELD_BG, fg=ui_theme.INK,
                                anchor="w", justify="left", wraplength=460)
            name_lbl.pack(anchor="w")
            desc_lbl = None
            if desc:
                desc_lbl = tk.Label(text_wrap, text=desc, font=ui_theme.FONT_SMALL, bg=ui_theme.FIELD_BG, fg=ui_theme.MUTED,
                                    anchor="w", justify="left", wraplength=460)
                desc_lbl.pack(anchor="w", pady=(2, 0))
            st = {"selected": False, "label": label, "frame": row, "name_lbl": name_lbl,
                  "desc_lbl": desc_lbl, "text_wrap": text_wrap}
            block["items"].append(st)
            for w in (row, text_wrap, name_lbl) + ((desc_lbl,) if desc_lbl is not None else ()):
                w.bind("<Button-1>", lambda e, b=block, s=st: self._toggle(b, s))

        e_var = tk.StringVar()
        block["entry_var"] = e_var
        e_wrap = tk.Frame(card, bg=ui_theme.CARD)
        e_wrap.pack(fill="x", pady=(8, 0))
        tk.Label(e_wrap, text="其它想法", font=ui_theme.FONT_SMALL, bg=ui_theme.CARD, fg=ui_theme.MUTED).pack(side="left")
        entry = tk.Entry(e_wrap, textvariable=e_var, font=ui_theme.FONT_SMALL, bg=ui_theme.FIELD_BG, fg=ui_theme.INK,
                         insertbackground=ui_theme.BLUE, relief="flat", bd=4,
                         highlightthickness=1, highlightbackground=ui_theme.LINE, highlightcolor=ui_theme.BLUE)
        entry.pack(side="left", fill="x", expand=True, padx=(8, 0))
        self._blocks.append(block)

    def _paint_item(self, st: Dict[str, Any]):
        bg = ui_theme.BLUE_BG if st["selected"] else ui_theme.FIELD_BG
        fg = ui_theme.BLUE if st["selected"] else ui_theme.INK
        st["frame"].configure(bg=bg, highlightbackground=ui_theme.BLUE if st["selected"] else ui_theme.LINE)
        st["text_wrap"].configure(bg=bg)
        st["name_lbl"].configure(bg=bg, fg=fg, text=("✓ " if st["selected"] else "") + st["label"])
        if st["desc_lbl"] is not None:
            st["desc_lbl"].configure(bg=bg)

    def _toggle(self, block: Dict[str, Any], target: Dict[str, Any]):
        if not block["multi"]:
            for st in block["items"]:
                st["selected"] = (st is target)
                self._paint_item(st)
        else:
            target["selected"] = not target["selected"]
            self._paint_item(target)

    def _collect(self) -> Dict[str, str]:
        answers = {}
        for b in self._blocks:
            custom = b["entry_var"].get().strip()
            if custom:
                answers[b["q"]] = custom
            else:
                picked = [st["label"] for st in b["items"] if st["selected"]]
                if picked:
                    answers[b["q"]] = ", ".join(picked)
        return answers

    def _submit(self):
        answers = self._collect()
        self._finish(answers)

    def _dismiss(self):
        self._finish({})

    def _finish(self, answers: Dict[str, str]):
        if self.done:
            return
        self.done = True
        if not self.rec["event"].is_set():
            self.rec["answers"] = answers
            self.rec["allow"] = bool(answers)
            self.rec["event"].set()
        if self.after_id is not None:
            try:
                self.after_cancel(self.after_id)
            except Exception:
                pass
        try:
            self.grab_release()
        except Exception:
            pass
        try:
            self.destroy()
        except Exception:
            pass
        if self.on_done:
            try:
                self.on_done(self.rec)
            except Exception:
                pass

    def _tick(self):
        if self.done:
            return
        if self.rec["event"].is_set():
            self._finish({})
            return
        left = int(self.deadline - time.time() + 0.999)
        if left <= 0:
            self._dismiss()
            return
        self.count_var.set("%d 秒后自动跳过" % left)
        self.after_id = self.after(1000, self._tick)
