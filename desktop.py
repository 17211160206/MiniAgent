# -*- coding: utf-8 -*-
"""MiniAgent 桌面窗口（默认界面）。

用 tkinter 标准库实现，零第三方依赖，语法兼容 Python 3.7 / 3.8。

设计要点：
1. 对话在后台线程跑，worker 只往 queue 里丢事件，主线程用 after 轮询刷新，界面不卡；
2. 危险工具的确认在工作线程发起，用 threading.Event + 队列交给主线程弹窗，
   默认拒绝、90 秒超时自动拒绝，绝不静默放行；
3. pythonw.exe 没有 stdout/stderr，所有异常写 ~/.miniagent/desktop.log 并弹窗提示；
4. PyInstaller 冻结后 __file__ 指向临时解压目录，启动时把工作目录切到 exe 所在目录，
   否则 config / skills / plugins 这些相对路径会找不到；
5. 绝不调用 cfg.save()（无参保存会写进项目目录），设置一律走 apply_setup()。
"""

from __future__ import annotations

import os
import json
import queue
import shutil
import sys
import tempfile
import threading
import time
import traceback
import webbrowser
from typing import Any, Dict, List, Optional

# 与 run.py 保持一致：允许用绝对路径 / 从别的工作目录启动 desktop.py
_PROJECT_DIR = os.path.dirname(os.path.abspath(__file__))
if _PROJECT_DIR not in sys.path:
    sys.path.insert(0, _PROJECT_DIR)

# 便携版 Python 3.7 自带 tcl/tk 库在 python/tcl/ 下。必须在 import tkinter 之前
# 显式指路，否则 Win7 上 Tk 可能找不到脚本库导致 import 失败。
try:
    if sys.version_info < (3, 8):
        _py_dir = os.path.dirname(os.path.abspath(sys.executable))
        for _tcl in (os.path.join(_py_dir, "tcl"),
                     os.path.join(os.path.dirname(_py_dir), "tcl"),
                     os.path.join(_PROJECT_DIR, "tcl")):
            if os.path.isdir(os.path.join(_tcl, "tcl8.6")):
                os.environ.setdefault("TCL_LIBRARY", os.path.join(_tcl, "tcl8.6"))
                os.environ.setdefault("TK_LIBRARY", os.path.join(_tcl, "tk8.6"))
                break
except Exception:
    pass

try:
    import tkinter as tk
    from tkinter import filedialog, messagebox, ttk
    from tkinter import font as tkfont
except ImportError as exc:
    # 桌面入口不自动启动浏览器或监听端口。
    reason = "无法加载桌面组件 Tk。请完整解压便携包，检查 python 下的 DLLs 和 tcl 目录。\n\n%s" % exc
    if os.name == "nt" and not os.environ.get("MINIAGENT_SELFTEST"):
        import ctypes
        ctypes.windll.user32.MessageBoxW(None, reason, "MiniAgent", 0x10)
    elif sys.stderr:
        print(reason, file=sys.stderr)
    sys.exit(1)

import re

from miniagent.config import Config
from miniagent.planner import REPORT_PROMPT
from miniagent.util import is_within
from miniagent.onboarding import (PRESETS, apply_setup, check_setup,
                                 friendly_tool, humanize_error, setup_tips,
                                 test_connection)
from miniagent.runtime import Runtime
from miniagent import autostart
from miniagent import db, usage
from miniagent import attachments
from miniagent import deepseek_api

# ── 外观：DSH 风格（深色侧栏 + 浅色聊天区 + 圆润气泡），无 emoji ──
APP_TITLE = "MiniAgent"
WIN_W = 1080
WIN_H = 720
SIDE_W = 248
SIDE_BG = "#1B1E22"
SIDE_CARD = "#262B31"
SIDE_HOVER = "#272C32"
SIDE_ACTIVE = "#2D343B"
SIDE_INK = "#ECF0F3"
SIDE_DIM = "#A4AEB8"
SIDE_FAINT = "#6F7985"
SIDE_LINE = "#2B3037"
SIDE_ACCENT = "#3ECFBB"
GROUP_PAGE_SIZE = 5
BG = "#FFFFFF"
CARD = "#FFFFFF"
INK = "#162E38"
MUTED = "#586F79"
BLUE = "#006F69"
BLUE_BG = "#E4F5F1"
ME_BUBBLE = "#DEF2ED"
ME_INK = "#133D3C"
AGENT_BUBBLE = BG
RED = "#D64541"
RED_BG = "#FDECEA"
LINE = "#CEDDDF"
FONT = ("Microsoft YaHei", 10)
FONT_BOLD = ("Microsoft YaHei", 10, "bold")
FONT_TITLE = ("Microsoft YaHei", 14, "bold")
FONT_SMALL = ("Microsoft YaHei", 9)
FONT_LOGO = ("Microsoft YaHei", 16, "bold")
CONFIRM_TIMEOUT = 90
POLL_MS = 80
PAGE_SIZE = 32
LOG_NAME = "desktop.log"
# 顶栏「思考」下拉：显示文字对应配置里的 reasoning_effort 取值。
EFFORT_CHOICES = [("思考·低", "low"), ("思考·高（默认）", "high"),
                  ("思考·最强", "max"), ("思考·关闭", "none")]
# 权限确认模式（参考 Kimi Code）：每次询问 / 必要时询问 / 完全自动
PERMISSION_MODES = [("每次询问", "ask"), ("必要时询问", "auto"), ("完全自动", "never")]
_READ_ONLY_TOOLS = ("read_file", "list_dir", "search_files", "grep_text", "get_time", "recall")
_DANGEROUS_COMMAND_PATTERNS = [
    r"\brm\s+-[a-z]*[rf]", r"\bdel\s+/", r"\brd\s+/s\b", r"\brmdir\s+/s\b",
    r"\bformat\b", r"\bdiskpart\b", r"\breg\s+(add|delete|import)\b",
    r"\btaskkill\b", r"\bnet\s+user\b", r"\bicacls\b", r"\btakeown\b",
    r"\bmkfs\b", r">\s*[a-z]:\\",
]


# ── 日志与启动引导 ────────────────────────────────────────────
def _home_dir() -> str:
    return os.path.join(os.path.expanduser("~"), ".miniagent")


def _log_path() -> str:
    return os.path.join(_home_dir(), LOG_NAME)


def _rel_time(ts: Any) -> str:
    """侧栏会话右侧的简短相对时间，模仿 Kimi Code。"""
    try:
        diff = max(0, time.time() - float(ts or 0))
    except Exception:
        return ""
    if diff < 60:
        return "刚刚"
    if diff < 3600:
        return "%d分" % max(1, int(diff // 60))
    if diff < 86400:
        return "%d时" % int(diff // 3600)
    if diff < 30 * 86400:
        return "%d天" % int(diff // 86400)
    try:
        return time.strftime("%m-%d", time.localtime(float(ts)))
    except Exception:
        return ""


def _ellipsize_px(text: str, font_obj: Any, max_px: int) -> str:
    text = " ".join(str(text or "").split())
    if max_px <= 0:
        return ""
    if font_obj.measure(text) <= max_px:
        return text
    ell = "…"
    lo, hi = 0, len(text)
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if font_obj.measure(text[:mid] + ell) <= max_px:
            lo = mid
        else:
            hi = mid - 1
    return (text[:lo].rstrip() or text[:lo]) + ell if lo > 0 else ell


def _pointer_in(widget: Any) -> bool:
    try:
        under = widget.winfo_containing(widget.winfo_pointerx(), widget.winfo_pointery())
        while under is not None:
            if under == widget:
                return True
            under = under.master
    except Exception:
        return False
    return False


def _draw_project_icon(cv: Any, bg: str, color: str, collapsed: bool) -> None:
    cv.delete("all")
    cv.configure(bg=bg)
    if collapsed:
        cv.create_line(3, 4, 6.5, 8, 3, 12, fill=SIDE_FAINT, width=1.4,
                       capstyle="round", joinstyle="round")
    else:
        cv.create_line(2, 5.5, 4.8, 9.5, 7.5, 5.5, fill=SIDE_FAINT, width=1.4,
                       capstyle="round", joinstyle="round")
    pts = (12, 5, 16, 5, 18, 6.8, 26, 6.8, 26, 16, 12, 16)
    cv.create_polygon(pts, fill=bg, outline=color, width=1.3, joinstyle="round")
    cv.create_line(12, 8.5, 26, 8.5, fill=color, width=1.0)


class _Tooltip(object):
    """轻量悬停提示：只读文字，鼠标离开或按下立刻消失。"""

    def __init__(self, widget: Any, text: str):
        self.widget = widget
        self.text = text
        self.tw = None
        self.timer = None
        widget.bind("<Enter>", self._schedule, add="+")
        widget.bind("<Leave>", self.hide, add="+")
        widget.bind("<ButtonPress>", self.hide, add="+")
        widget.bind("<Destroy>", self._on_destroy, add="+")

    def _schedule(self, event: Any = None) -> None:
        self._cancel_timer()
        try:
            self.timer = self.widget.after(450, self.show)
        except Exception:
            self.timer = None

    def _cancel_timer(self) -> None:
        if self.timer is not None:
            try:
                self.widget.after_cancel(self.timer)
            except Exception:
                pass
            self.timer = None

    def show(self) -> None:
        self.timer = None
        if self.tw is not None:
            return
        try:
            if not self.widget.winfo_exists():
                return
            tw = tk.Toplevel(self.widget)
            tw.wm_overrideredirect(True)
            try:
                tw.attributes("-topmost", True)
            except Exception:
                pass
            tk.Label(tw, text=self.text, font=FONT_SMALL, bg="#323840", fg="#F0F3F5",
                     padx=8, pady=4, wraplength=320, justify="left").pack()
            x = self.widget.winfo_rootx()
            y = self.widget.winfo_rooty() + self.widget.winfo_height() + 4
            tw.update_idletasks()
            if y + tw.winfo_reqheight() > self.widget.winfo_screenheight() - 48:
                y = max(0, self.widget.winfo_rooty() - tw.winfo_reqheight() - 4)
            tw.geometry("+%d+%d" % (x, y))
            self.tw = tw
        except Exception:
            self.tw = None

    def hide(self, event: Any = None) -> None:
        self._cancel_timer()
        if self.tw is not None:
            try:
                self.tw.destroy()
            except Exception:
                pass
            self.tw = None

    def _on_destroy(self, event: Any = None) -> None:
        self.hide()


class _PromptDialog(object):
    """和主界面同色系的单行输入小弹窗，替代系统自带的灰框。"""

    def __init__(self, parent: Any, title: str, prompt: str, initial: str = ""):
        self.value: Optional[str] = None
        win = self.win = tk.Toplevel(parent)
        win.title(title)
        win.configure(bg=BG)
        win.transient(parent)
        win.resizable(False, False)
        body = tk.Frame(win, bg=BG, padx=22, pady=18)
        body.pack(fill="both", expand=True)
        tk.Label(body, text=title, font=FONT_BOLD, bg=BG, fg=INK, anchor="w").pack(fill="x")
        tk.Label(body, text=prompt, font=FONT_SMALL, bg=BG, fg=MUTED, anchor="w",
                 justify="left", wraplength=360).pack(fill="x", pady=(6, 12))
        var = self.var = tk.StringVar(value=initial)
        entry = tk.Entry(body, textvariable=var, font=FONT, bg=CARD, fg=INK,
                         relief="flat", highlightthickness=1,
                         highlightbackground=LINE, highlightcolor=BLUE)
        entry.pack(fill="x", ipady=6)
        entry.selection_range(0, "end")
        entry.focus_set()
        btns = tk.Frame(body, bg=BG)
        btns.pack(fill="x", pady=(16, 0))
        tk.Button(btns, text="取消", font=FONT_SMALL, bg="#F0F4F5", fg=MUTED,
                  activebackground="#E4ECEE", relief="flat", bd=0, padx=16, pady=6,
                  cursor="hand2", command=self._cancel).pack(side="right", padx=(8, 0))
        ok_btn = tk.Button(btns, text="确定", font=FONT_SMALL, bg=BLUE, fg="#FFFFFF",
                           activebackground="#075E58", activeforeground="#FFFFFF",
                           relief="flat", bd=0, padx=16, pady=6,
                           cursor="hand2", command=self._ok)
        ok_btn.pack(side="right")
        win.bind("<Return>", lambda e: self._ok())
        win.bind("<Escape>", lambda e: self._cancel())
        win.protocol("WM_DELETE_WINDOW", self._cancel)
        try:
            win.grab_set()
            win.update_idletasks()
            px = parent.winfo_rootx() + max(0, (parent.winfo_width() - win.winfo_width()) // 2)
            py = parent.winfo_rooty() + max(0, (parent.winfo_height() - win.winfo_height()) // 2)
            win.geometry("+%d+%d" % (max(0, px), max(0, py)))
        except Exception:
            pass

    def _ok(self) -> None:
        self.value = self.var.get()
        self.win.destroy()

    def _cancel(self) -> None:
        self.value = None
        self.win.destroy()

    @classmethod
    def ask(cls, parent: Any, title: str, prompt: str, initial: str = "") -> Optional[str]:
        dlg = cls(parent, title, prompt, initial)
        dlg.win.wait_window()
        return dlg.value


def write_log(text: str) -> None:
    """pythonw.exe 下唯一可靠的输出口；任何情况下都不能因为日志失败而崩。"""
    try:
        d = _home_dir()
        if not os.path.isdir(d):
            os.makedirs(d)
        with open(_log_path(), "a", encoding="utf-8") as fh:
            fh.write("[%s] %s\n" % (time.strftime("%Y-%m-%d %H:%M:%S"), text))
    except Exception:
        pass


def _fatal(title: str, detail: str) -> None:
    write_log("%s: %s" % (title, detail))
    try:
        messagebox.showerror(APP_TITLE, "%s\n\n%s\n\n日志：%s"
                             % (title, detail, _log_path()))
    except Exception:
        pass


def _bootstrap() -> str:
    """把工作目录、标准输出、全局异常钩子准备好。返回程序所在目录。"""
    frozen = bool(getattr(sys, "frozen", False)) or hasattr(sys, "_MEIPASS")
    if frozen:
        # sys.executable 是用户双击的 MiniAgent.exe；_MEIPASS 只是临时解压目录，
        # 数据文件（config/skills/plugins）要按 exe 所在的安装目录来找。
        base_dir = os.path.dirname(os.path.abspath(sys.executable))
    else:
        base_dir = _PROJECT_DIR
    try:
        os.chdir(base_dir)
    except OSError as exc:
        write_log("无法切换工作目录：%s" % exc)
    if base_dir not in sys.path:
        sys.path.insert(0, base_dir)

    try:
        d = _home_dir()
        if not os.path.isdir(d):
            os.makedirs(d)
        fh = open(_log_path(), "a", encoding="utf-8", buffering=1)
        sys.stdout = fh
        sys.stderr = fh
    except Exception as exc:
        write_log("无法重定向 stdout/stderr：%s" % exc)

    def _hook(etype: Any, value: Any, tb: Any) -> None:
        write_log("未捕获异常：\n" + "".join(traceback.format_exception(etype, value, tb)))
        try:
            messagebox.showerror(APP_TITLE, "程序出错：%s\n\n详情见 %s"
                                 % (value, _log_path()))
        except Exception:
            pass

    sys.excepthook = _hook
    write_log("启动 desktop.py | frozen=%s | base=%s | python=%s"
              % (frozen, base_dir, sys.version.split()[0]))
    return base_dir


def _make_runtime(base_dir: str, frozen: bool, home: Optional[str] = None) -> Runtime:
    """装配运行时；冻结时把扩展目录指向安装目录（而不是临时解压目录）。"""
    cfg = Config.load()
    if frozen:
        for key, folder in (("skills_dir", "skills"), ("plugins_dir", "plugins")):
            target = os.path.join(base_dir, folder)
            if os.path.isdir(target):
                cfg.set(key, target)
    # 桌面端固定使用标准模式，不再提供顶部模式切换。
    cfg.set("mode", "standard")
    rt = Runtime(cfg, home=home, session=None)
    rt.build()
    return rt


class _ProbeConfig(object):
    """临时配置：允许用向导里「还没保存」的值试连，不改动真实配置。"""

    def __init__(self, base: Config, overrides: Dict[str, Any]):
        self.base = base
        self.overrides = dict(overrides or {})

    def get(self, key: str, default: Any = None) -> Any:
        k = str(key)
        if k in self.overrides:
            return self.overrides[k]
        return self.base.get(k, default)


def _preset(preset_id: str) -> Dict[str, Any]:
    for item in PRESETS:
        if item["id"] == preset_id:
            return item
    return PRESETS[0]


def _preset_ids() -> List[str]:
    return [str(p["id"]) for p in PRESETS]


def _brief(text: Any, limit: int = 150) -> str:
    """折叠空白并截断，避免把一大段原始工具输出糊到界面上。"""
    s = " ".join(str(text or "").split())
    if len(s) > limit:
        return s[:limit] + " ..."
    return s


def _provider_label(provider: str) -> str:
    return {"mock": "演示模式", "ollama": "本地模型",
            "openai_compat": "云端模型"}.get(provider, provider or "未设置")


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
        self.configure(bg=CARD)

        # 顶部色条 + 标题区
        tk.Frame(self, bg=BLUE, height=4).pack(fill="x")
        head = tk.Frame(self, bg=CARD, padx=22, pady=16)
        head.pack(fill="x")
        badge = tk.Canvas(head, width=40, height=40, bg=CARD, highlightthickness=0)
        badge.create_oval(2, 2, 38, 38, fill=BLUE_BG, outline="")
        badge.create_text(20, 20, text="!", fill=BLUE, font=("Microsoft YaHei", 15, "bold"))
        badge.pack(side="left")
        titles = tk.Frame(head, bg=CARD)
        titles.pack(side="left", fill="x", expand=True, padx=(12, 0))
        tk.Label(titles, text=title, font=("Microsoft YaHei", 13, "bold"), bg=CARD, fg=INK,
                 anchor="w").pack(fill="x")
        tk.Label(titles, text="请核对下面的内容，这一步需要你点头才会执行。",
                 font=FONT_SMALL, bg=CARD, fg=MUTED, anchor="w").pack(fill="x", pady=(2, 0))

        body = tk.Frame(self, bg=CARD, padx=22)
        body.pack(fill="both", expand=True)

        # 工具确认的第一行是动作摘要，单独放大；计划/授权列表整体进正文框。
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
            tk.Label(body, text=summary, font=FONT_BOLD, bg=CARD, fg=INK, anchor="w",
                     justify="left", wraplength=520).pack(fill="x", pady=(0, 10))
        while rest and not rest[0].strip():
            rest.pop(0)
        detail_text = "\n".join(rest).strip("\n")

        if detail_text:
            card = tk.Frame(body, bg="#FAFCFD", highlightthickness=1, highlightbackground=LINE)
            card.pack(fill="both", expand=True)
            card.columnconfigure(0, weight=1)
            card.rowconfigure(0, weight=1)
            line_count = detail_text.count("\n") + 1
            detail = tk.Text(card, width=60, height=max(3, min(12, line_count)), wrap="word",
                             font=FONT, bg="#FAFCFD", fg=INK, relief="flat", bd=0,
                             highlightthickness=0, padx=12, pady=10, spacing1=2, spacing3=2)
            scroll = ttk.Scrollbar(card, orient="vertical", command=detail.yview)
            detail.grid(row=0, column=0, sticky="nsew")
            scroll.grid(row=0, column=1, sticky="ns")
            self._fill_detail(detail, detail_text)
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
                           bg=CARD, fg=INK, activebackground=CARD, activeforeground=INK,
                           selectcolor=CARD, font=FONT_SMALL, highlightthickness=0, bd=0,
                           cursor="hand2").pack(anchor="w", pady=(10, 0))

        notice = str(rec.get("notice",
                             "写文件、执行命令、运行代码可能会改动你的电脑。不确定就选拒绝。") or "")
        if notice:
            strip = tk.Frame(body, bg="#FFF6E3", highlightthickness=1,
                             highlightbackground="#F2DFB5")
            strip.pack(fill="x", pady=(10, 0))
            tk.Label(strip, text=notice, font=FONT_SMALL, bg="#FFF6E3", fg="#7A5514",
                     anchor="w", justify="left", wraplength=520, padx=10, pady=7).pack(fill="x")

        foot = tk.Frame(self, bg=CARD, padx=22, pady=16)
        foot.pack(fill="x")
        self.decline = str(rec.get("decline", "拒绝") or "拒绝")
        self.count_var = tk.StringVar()
        self.count_label = tk.Label(foot, textvariable=self.count_var, font=FONT_SMALL,
                                    bg=CARD, fg="#A56A18", anchor="w")
        self.count_label.pack(side="left")

        row = tk.Frame(foot, bg=CARD)
        row.pack(side="right")
        self.decline_btn = self._make_button(row, self.decline, False,
                                             lambda: self._finish(False))
        self.decline_btn.pack(side="left", padx=(0, 10))
        self.accept_btn = self._make_button(row, str(rec.get("accept", "允许一次") or "允许一次"),
                                            True, lambda: self._finish(True))
        self.accept_btn.pack(side="left")

        self.protocol("WM_DELETE_WINDOW", lambda: self._finish(False))
        self.bind("<Escape>", lambda e: self._finish(False))
        self.bind("<Return>", lambda e: self._finish(False))
        self._center(parent)
        try:
            self.decline_btn.focus_set()
        except Exception:
            pass
        try:
            self.grab_set()
        except Exception:
            pass
        self._tick()

    @staticmethod
    def _make_button(parent: Any, text: str, primary: bool, command: Any) -> Any:
        if primary:
            btn = tk.Button(parent, text=text, font=FONT_BOLD, bg=BLUE, fg="#FFFFFF",
                            activebackground="#005A55", activeforeground="#FFFFFF",
                            relief="flat", bd=0, cursor="hand2", padx=16, pady=8, width=10,
                            command=command)
            btn.bind("<Enter>", lambda e: btn.configure(bg="#005A55"))
            btn.bind("<Leave>", lambda e: btn.configure(bg=BLUE))
        else:
            btn = tk.Button(parent, text=text, font=FONT, bg="#FFFFFF", fg=INK,
                            activebackground="#EDF4F5", activeforeground=INK,
                            relief="flat", bd=0, cursor="hand2", padx=16, pady=8, width=10,
                            highlightthickness=1, highlightbackground=LINE, command=command)
            btn.bind("<Enter>", lambda e: btn.configure(bg="#F1F6F7"))
            btn.bind("<Leave>", lambda e: btn.configure(bg="#FFFFFF"))
        return btn

    @staticmethod
    def _fill_detail(widget: Any, text: str) -> None:
        widget.tag_config("meta", font=FONT_SMALL, foreground=MUTED)
        widget.tag_config("code", font=("Consolas", 10), foreground="#173452",
                          background="#F1F6F8")
        widget.tag_config("note", font=FONT_SMALL, foreground="#8A5A00")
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
            self.count_label.configure(fg=RED if left <= 10 else "#A56A18")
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


# ── 设置向导（首次打开 / 右上角「设置」）───────────────────────
class SetupWizard(tk.Toplevel):
    """首次启动直接配置模型，日常设置按需创建各分栏。"""

    def __init__(self, parent: Any, app: "DesktopApp", first_run: bool = False):
        tk.Toplevel.__init__(self, parent)
        self.app = app
        self.first_run = first_run
        self.test_result: Optional[Dict[str, Any]] = None
        cfg = app.rt.cfg
        state = check_setup(cfg)

        self.preset_var = tk.StringVar(value="cloud")
        self.model_var = tk.StringVar(value=str(cfg.get("model", "") or ""))
        self.base_var = tk.StringVar(value=str(cfg.get("api_base", "") or ""))
        self.key_var = tk.StringVar(value="")
        self.tips_var = tk.StringVar()

        self.title("设置 · MiniAgent")
        self.transient(parent)
        self.configure(bg=BG)

        self.pages = {}
        self.nav = {}
        self.active_page = ""
        if not first_run:
            self._build_navigation()
        outer = tk.Frame(self, bg=BG, padx=22, pady=18)
        self.pages["model"] = outer
        outer.pack(fill="both", expand=True)
        tk.Label(outer, text="配置 DeepSeek 模型" if first_run else "模型服务", font=FONT_TITLE, bg=BG, fg=INK,
                 anchor="w").pack(fill="x")
        tk.Label(outer, text="填入 DeepSeek API Key 即可开始。" if first_run else "配置对话使用的模型和服务地址。保存后生效。",
                 font=FONT_SMALL, bg=BG, fg=MUTED, anchor="w",
                 justify="left").pack(fill="x", pady=(2, 10))

        card = tk.Frame(outer, bg="#F3F8F8", padx=14, pady=10, highlightthickness=1,
                        highlightbackground=LINE)
        card.pack(fill="x", pady=(0, 8))
        tk.Label(card, text="云端模型 · DeepSeek", font=FONT_BOLD, bg="#F3F8F8", fg=INK,
                 anchor="w").pack(fill="x")
        tk.Label(card, text="使用 DeepSeek 官方接口，默认模型 deepseek-flash（配置可在下方修改）。",
                 font=FONT_SMALL, bg="#F3F8F8", fg=MUTED, anchor="w").pack(fill="x", pady=(2, 0))

        detail = tk.LabelFrame(outer, text="详细设置", bg=BG, fg=INK, font=FONT,
                               padx=10, pady=8)
        detail.pack(fill="x", pady=(4, 6))
        detail.columnconfigure(1, weight=1)

        tk.Label(detail, text="模型名", font=FONT, bg=BG, fg=INK, anchor="w").grid(
            row=0, column=0, sticky="w", pady=3)
        tk.Entry(detail, textvariable=self.model_var, font=FONT, relief="solid",
                 bd=1).grid(row=0, column=1, sticky="ew", pady=3)

        tk.Label(detail, text="服务地址", font=FONT, bg=BG, fg=INK, anchor="w").grid(
            row=1, column=0, sticky="w", pady=3)
        tk.Entry(detail, textvariable=self.base_var, font=FONT, relief="solid",
                 bd=1).grid(row=1, column=1, sticky="ew", pady=3)

        tk.Label(detail, text="API Key", font=FONT, bg=BG, fg=INK, anchor="w").grid(
            row=2, column=0, sticky="w", pady=3)
        self.key_entry = tk.Entry(detail, textvariable=self.key_var, font=FONT,
                                  show="*", relief="solid", bd=1)
        self.key_entry.grid(row=2, column=1, sticky="ew", pady=3)
        self.key_hint = tk.StringVar()
        if state.get("api_key_set"):
            self.key_hint.set("已经保存过 Key，留空就表示不修改，界面不会显示完整内容。")
        else:
            self.key_hint.set("Key 只保存在你自己的用户目录里，不会写进项目文件夹。"
                              "可在 platform.deepseek.com 申请。")
        tk.Label(detail, textvariable=self.key_hint, font=FONT_SMALL, bg=BG,
                 fg=MUTED, anchor="w", justify="left", wraplength=380).grid(
            row=3, column=0, columnspan=2, sticky="w")

        buttons = tk.Frame(outer, bg=BG)
        buttons.pack(fill="x", side="bottom", pady=(8, 0))
        self.test_btn = tk.Button(buttons, text="测试连接", width=11, font=FONT,
                                  bg=CARD, fg=INK, relief="solid", bd=1,
                                  command=self._on_test)
        self.test_btn.pack(side="left")
        tk.Button(buttons, text="保存并开始" if first_run else "保存设置", width=12, font=FONT_BOLD, bg=BLUE_BG,
                  fg=BLUE, relief="solid", bd=1,
                  command=self._on_save).pack(side="right")

        tk.Label(outer, textvariable=self.tips_var, font=FONT_SMALL, bg=BG,
                 fg=BLUE, anchor="w", justify="left", wraplength=510).pack(
            fill="x", pady=(2, 8))

        # 首次打开（或从没设置过）直接填好 DeepSeek 默认值；老用户保留当前模型设置。
        never = not bool(cfg.get("onboarding.done", False))
        self._apply_preset_fields(reset=bool(first_run or never))

        # 按实际内容定高，避免不同电脑字体/缩放下把底部按钮裁掉
        self.update_idletasks()
        width = min(self.winfo_screenwidth() - 24, max(560 if first_run else 886, self.winfo_reqwidth()))
        height = max(0 if first_run else 530, self.winfo_reqheight())
        try:
            screen_h = self.winfo_screenheight()
            if height > screen_h - 80:
                height = max(320, screen_h - 80)
        except Exception:
            pass
        try:
            px = parent.winfo_rootx()
            py = parent.winfo_rooty()
            pw = parent.winfo_width()
            ph = parent.winfo_height()
            if pw > 1 and ph > 1:
                x = px + max(0, (pw - width) // 2)
                y = py + max(0, (ph - height) // 2)
                self.geometry("%dx%d+%d+%d" % (width, height, max(0, x), max(0, y)))
            else:
                self.geometry("%dx%d" % (width, height))
        except Exception:
            self.geometry("%dx%d" % (width, height))
        self.minsize(min(width, 810) if not first_run else width, height)
        self.resizable(True, True)

        self.protocol("WM_DELETE_WINDOW", self._close)
        try:
            self.grab_set()
        except Exception:
            pass
        self.lift()
        self.focus_force()

    def _build_navigation(self):
        rail = tk.Frame(self, bg="#F2F5F6", width=156)
        rail.pack(side="left", fill="y")
        rail.pack_propagate(False)
        tk.Frame(self, width=1, bg=LINE).pack(side="left", fill="y")
        tk.Label(rail, text="设置", font=FONT_TITLE, bg=rail["bg"], fg=INK,
                 anchor="w").pack(fill="x", padx=19, pady=(21, 18))
        for key, title in (("general", "通用"), ("model", "模型服务"), ("skills", "技能管理")):
            if key == "skills":
                tk.Frame(rail, height=1, bg=LINE).pack(fill="x", padx=16, pady=10)
                tk.Label(rail, text="扩展", font=FONT_SMALL, bg=rail["bg"], fg=MUTED,
                         anchor="w").pack(fill="x", padx=20, pady=(2, 5))
            btn = tk.Button(rail, text=title, anchor="w", font=FONT, relief="flat",
                            bd=0, padx=11, pady=7, cursor="hand2", activebackground=BLUE_BG,
                            activeforeground=BLUE, command=lambda k=key: self.select_page(k))
            btn.pack(fill="x", padx=9, pady=2)
            self.nav[key] = btn
        tk.Button(rail, text="关闭设置", command=self._close, font=FONT_SMALL,
                  relief="flat", bg=rail["bg"], fg=MUTED, cursor="hand2").pack(
                      side="bottom", fill="x", padx=10, pady=14)

    def select_page(self, key):
        if self.first_run or key not in self.nav:
            return
        if key == "skills" and self.app.busy:
            messagebox.showinfo("技能管理", "请等待当前任务结束后管理技能。", parent=self)
            return
        if key not in self.pages:
            page = tk.Frame(self, bg=CARD, padx=20, pady=18)
            tk.Label(page, text=self.nav[key]["text"], font=FONT_TITLE, fg=INK, bg=CARD,
                     anchor="w").pack(fill="x", pady=(0, 8))
            if key == "skills":
                from miniagent.skill_panel import manager
                manager(self.app, page)
            else:
                self._general(page)
            self.pages[key] = page
        for name, page in self.pages.items():
            if name != key:
                page.pack_forget()
        self.pages[key].pack(fill="both", expand=True)
        self.active_page = key
        for name, button in self.nav.items():
            button.configure(bg=BLUE_BG if name == key else "#F2F5F6",
                             fg=BLUE if name == key else INK,
                             font=FONT_BOLD if name == key else FONT)

    def _general(self, page):
        row = tk.Frame(page, bg=CARD)
        row.pack(fill="x", pady=(12, 20))
        tk.Label(row, text="登录 Windows 后自动启动", bg=CARD, fg=INK, font=FONT).pack(side="left")
        def update_label():
            try:
                button.config(text="开机自启：开" if autostart.is_enabled() else "开机自启：关")
            except Exception:
                button.config(text="状态未知")

        def toggle():
            try:
                autostart.toggle()
            except Exception as exc:
                messagebox.showerror("切换开机自启失败", str(exc), parent=self)
            update_label()

        button = tk.Button(row, command=toggle, bg=BLUE_BG, fg=BLUE, font=FONT,
                           relief="flat", padx=12, pady=4, cursor="hand2")
        button.pack(side="right")
        update_label()
        tk.Frame(page, height=1, bg=LINE).pack(fill="x")
        tk.Label(page, text="快捷键", bg=CARD, fg=INK, font=FONT_BOLD).pack(anchor="w", pady=(18, 6))
        for text, shortcut in (("快捷操作与技能", "/"), ("发送消息", "Enter"),
                               ("输入换行", "Shift + Enter"), ("新建对话", "Ctrl + N"),
                               ("搜索对话", "Ctrl + F"), ("粘贴图片", "Ctrl + V")):
            line = tk.Frame(page, bg=CARD)
            line.pack(fill="x", pady=5)
            tk.Label(line, text=text, bg=CARD, fg=INK, font=FONT).pack(side="left")
            tk.Label(line, text=shortcut, bg="#F2F5F6", padx=9, pady=2, fg=MUTED,
                     font=FONT_SMALL).pack(side="right")

    # ── 表单 ──
    def _apply_preset_fields(self, reset: bool) -> None:
        item = _preset("cloud")
        conf = item["config"]
        if reset:
            self.model_var.set(str(conf.get("model", "") or ""))
            self.base_var.set(str(conf.get("api_base", "") or ""))
            self.key_var.set("")
        self.key_entry.configure(state="normal")
        self.tips_var.set(setup_tips(str(conf.get("provider", "") or "")))

    def _payload(self) -> Dict[str, str]:
        return {
            "preset": "cloud",
            "model": self.model_var.get().strip(),
            "api_base": self.base_var.get().strip(),
            "api_key": self.key_var.get().strip(),
        }

    def _probe_payload(self) -> Dict[str, str]:
        data = self._payload()
        data["provider"] = "openai_compat"
        return data

    # ── 按钮 ──
    def _on_test(self) -> None:
        probe = _ProbeConfig(self.app.rt.cfg, self._probe_payload())
        self.test_result = None
        self.test_btn.configure(state="disabled", text="测试中…")

        def work() -> None:
            try:
                self.test_result = test_connection(probe, timeout=5)
            except Exception as exc:
                self.test_result = {"ok": False, "message": str(exc)}

        threading.Thread(target=work, daemon=True).start()
        self.after(120, self._poll_test)

    def _poll_test(self) -> None:
        if not self.winfo_exists():
            return
        if self.test_result is None:
            self.after(120, self._poll_test)
            return
        result = self.test_result
        self.test_btn.configure(state="normal", text="测试连接")
        title = "连上了" if result.get("ok") else "没连上"
        messagebox.showinfo(title, str(result.get("message", "") or ""), parent=self)

    def _on_save(self) -> None:
        result = apply_setup(self.app.rt.cfg, self._payload())
        if not result.get("ok"):
            messagebox.showerror("设置没保存", str(result.get("message", "") or ""),
                                 parent=self)
            return
        self.app.after_setup(result)
        self._close()

    def _close(self) -> None:
        if getattr(self, "first_run", False) and not check_setup(self.app.rt.cfg).get("configured"):
            try:
                self.app._append_hint("还没有保存 API Key，点左下角「设置」可以继续配置。")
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
        self.app.on_wizard_closed()


# ── 主窗口 ──────────────────────────────────────────────────
class DesktopApp(object):
    def __init__(self, root: Any, rt: Runtime, base_dir: str, frozen: bool):
        self.root = root
        self.rt = rt
        self.base_dir = base_dir
        self.frozen = frozen
        self.events: "queue.Queue" = queue.Queue()
        self.pending_confirms: List[Dict[str, Any]] = []
        self.confirm_dialog: Any = None
        self.wizard: Any = None
        self.busy = False
        self.closing = False
        self.stop_requested = threading.Event()
        self.session_grants = set()
        self.skill_choices = {}
        self.last_usage = None
        self.context_values = []
        self.drafts = {}
        self.attachments: List[Dict[str, Any]] = []
        self.doc_attachments: List[Dict[str, Any]] = []
        self.doc_uploading = 0
        self._photos: List[Any] = []
        self._link_targets: Dict[str, str] = {}
        self._link_by_url: Dict[str, str] = {}
        self._user_bubbles: List[Any] = []
        self._diagram_bodies: List[Any] = []
        self._thought_open = False
        self._thought_block: Optional[Dict[str, Any]] = None
        self._thought_count = 0
        self._thought_blocks: List[Dict[str, Any]] = []
        self._pending_tools: List[Dict[str, Any]] = []
        self._tool_cards: List[Dict[str, Any]] = []
        self._tool_wraps: List[Any] = []
        self._full_title = "新的对话"
        self._top_width = 0
        self.page_index = self.page_count = 0
        self.rendering_page = False
        self.search_timer = None
        self.last_reply = ""
        self.answer_buf: List[str] = []
        self.answer_started = False
        self.error_shown = False
        self.current_step = 0
        self.step_max = 0
        self.status_var = tk.StringVar()
        self.balance_var = tk.StringVar(value="")
        saved_perm = str(self.rt.cfg.get("permission_mode", "ask") or "ask")
        self.permission_mode = saved_perm if saved_perm in ("ask", "auto", "never") else "ask"

        root.title(APP_TITLE)
        root.geometry("%dx%d" % (WIN_W, WIN_H))
        root.minsize(880, 600)
        root.configure(bg=BG)
        self._session_items = {}
        self._project_items = {}
        self._extra_rows: List[Any] = []
        self._group_limits: Dict[str, int] = {}
        self._group_lookup: Dict[str, Dict[str, Any]] = {}
        self._sidebar_mode = "grouped"
        self._menu_open_key: Optional[str] = None
        self._section_title_var = tk.StringVar(value="项目")
        self._side_measure_font = tkfont.Font(root=root, font=FONT)
        # ── 多会话：启动时确保至少一个会话，记住当前会话 ID ──
        db.init_db()
        db.backfill_workspaces(self._default_workspace())
        _sessions = db.list_sessions()
        self.current_sid: Optional[str] = (
            _sessions[0]["id"] if _sessions else db.create_session("新的对话"))
        self._build_ui()
        self._load_session(self.current_sid, silent=True)
        self._wire_agent()
        self._set_status("")
        root.protocol("WM_DELETE_WINDOW", self.on_close)
        root.after(POLL_MS, self._poll)
        root.after(700, self.refresh_balance)

    # ── 布局（DSH 风格：左会话栏 + 右主区；全 grid，避免 pack 挤压 1x1）──
    def _build_ui(self) -> None:
        root = self.root
        root.columnconfigure(0, weight=0, minsize=SIDE_W)
        root.columnconfigure(1, weight=1)
        root.rowconfigure(0, weight=1)

        # ===== 左侧项目与对话栏（参考 Kimi Code 侧栏：扁平操作 + 项目分组 + 底部账号区）=====
        side = tk.Frame(root, bg=SIDE_BG, width=SIDE_W, highlightthickness=0)
        side.grid(row=0, column=0, sticky="nsew")
        side.grid_propagate(False)
        side.columnconfigure(0, weight=1)
        side.rowconfigure(3, weight=1)

        logo = tk.Frame(side, bg=SIDE_BG)
        logo.grid(row=0, column=0, sticky="ew", padx=14, pady=(13, 8))
        mark = tk.Canvas(logo, bg=SIDE_BG, width=22, height=22, highlightthickness=0, bd=0)
        mark.pack(side="left", padx=(0, 8))
        mark.create_oval(0.5, 0.5, 21.5, 21.5, fill=SIDE_ACCENT, outline="")
        mark.create_line(5.5, 14.5, 5.5, 7.5, 11, 11.5, 16.5, 7.5, 16.5, 14.5,
                         fill=SIDE_BG, width=2, joinstyle="round", capstyle="round")
        tk.Label(logo, text="MiniAgent", font=("Microsoft YaHei", 11, "bold"),
                 bg=SIDE_BG, fg=SIDE_INK, anchor="w").pack(side="left")

        actions = tk.Frame(side, bg=SIDE_BG)
        actions.grid(row=1, column=0, sticky="ew", padx=6, pady=(0, 2))
        new_btn = tk.Button(actions, text="＋  新建会话", font=FONT, bg=SIDE_BG, fg=SIDE_INK,
                            activebackground=SIDE_HOVER, activeforeground=SIDE_INK,
                            relief="flat", bd=0, highlightthickness=0, cursor="hand2",
                            padx=10, pady=6, anchor="w", command=lambda: self.new_chat())
        new_btn.pack(fill="x", pady=(0, 3))
        self._bind_side_btn_hover(new_btn, SIDE_BG)
        _Tooltip(new_btn, "在当前项目新建会话（Ctrl+N）")

        search = tk.Frame(actions, bg=SIDE_CARD, padx=8, pady=4, cursor="xterm",
                          highlightthickness=1, highlightbackground=SIDE_CARD)
        search.pack(fill="x", padx=2)
        glass = tk.Canvas(search, width=14, height=14, bg=SIDE_CARD,
                          highlightthickness=0, bd=0)
        glass.pack(side="left")
        glass.create_oval(1, 1, 9.5, 9.5, outline=SIDE_DIM, width=1.4)
        glass.create_line(9.5, 9.5, 13, 13, fill=SIDE_DIM, width=1.5, capstyle="round")
        self.session_filter = tk.StringVar()
        field = tk.Entry(search, textvariable=self.session_filter, font=FONT_SMALL, width=10,
                         relief="flat", bd=0, highlightthickness=0,
                         bg=SIDE_CARD, fg=SIDE_INK, insertbackground=SIDE_ACCENT, insertwidth=2)
        field.pack(side="left", fill="x", expand=True, padx=(6, 0))
        ph_lbl = tk.Label(field, text="搜索会话", font=FONT_SMALL, bg=SIDE_CARD,
                          fg=SIDE_FAINT, bd=0)

        # 空输入框获得焦点时也要让出光标位置。
        focused = False

        def _sync_ph(*args: Any) -> None:
            if focused or self.session_filter.get():
                ph_lbl.place_forget()
            else:
                ph_lbl.place(x=0, y=1)

        self.session_filter.trace_add("write", _sync_ph)
        def search_focus(active: bool) -> None:
            nonlocal focused
            focused = active
            search.configure(highlightbackground=SIDE_ACCENT if active else SIDE_CARD)
            _sync_ph()

        field.bind("<FocusIn>", lambda event: search_focus(True))
        field.bind("<FocusOut>", lambda event: search_focus(False))
        for target in (search, glass, ph_lbl):
            target.bind("<Button-1>", lambda event: field.focus_set())
        _sync_ph()
        clear_btn = tk.Button(search, text="×", font=FONT_SMALL, relief="flat", bd=0,
                              highlightthickness=0, bg=SIDE_CARD, fg=SIDE_DIM,
                              activebackground=SIDE_CARD, activeforeground=SIDE_INK,
                              cursor="hand2", padx=2, pady=0,
                              command=lambda: (self.session_filter.set(""), field.focus_set()))
        clear_btn.pack(side="right")
        self.session_filter.trace_add("write", self._filter_changed)
        field.bind("<Escape>", lambda event: self.session_filter.set(""))
        root.bind("<Control-f>", lambda event: field.focus_set())
        root.bind("<Control-k>", lambda event: (field.focus_set(), "break")[1])
        root.bind("<Control-n>", self._shortcut_new_chat)

        sec_bar = tk.Frame(side, bg=SIDE_BG)
        sec_bar.grid(row=2, column=0, sticky="ew", padx=(14, 8), pady=(10, 3))
        tk.Label(sec_bar, textvariable=self._section_title_var, font=FONT_SMALL,
                 bg=SIDE_BG, fg=SIDE_FAINT, anchor="w").pack(side="left")
        add_proj_btn = tk.Button(sec_bar, text="＋", font=FONT, bg=SIDE_BG, fg=SIDE_DIM,
                                 activebackground=SIDE_HOVER, activeforeground=SIDE_INK,
                                 relief="flat", bd=0, highlightthickness=0, cursor="hand2",
                                 padx=5, pady=0, command=self.choose_project)
        add_proj_btn.pack(side="right")
        self._bind_side_btn_hover(add_proj_btn, SIDE_BG)
        _Tooltip(add_proj_btn, "添加项目文件夹")
        view_btn = tk.Button(sec_bar, text="≡", font=FONT, bg=SIDE_BG, fg=SIDE_DIM,
                             activebackground=SIDE_HOVER, activeforeground=SIDE_INK,
                             relief="flat", bd=0, highlightthickness=0, cursor="hand2",
                             padx=4, pady=0, command=lambda: self._show_view_menu(view_btn))
        view_btn.pack(side="right")
        self._bind_side_btn_hover(view_btn, SIDE_BG)
        _Tooltip(view_btn, "分组方式 / 全部展开或折叠")

        sess = tk.Frame(side, bg=SIDE_BG)
        sess.grid(row=3, column=0, sticky="nsew", padx=(2, 2))
        sess.columnconfigure(0, weight=1)
        sess.rowconfigure(0, weight=1)
        self._sess_canvas = tk.Canvas(sess, bg=SIDE_BG, highlightthickness=0, bd=0)
        self._sess_canvas.grid(row=0, column=0, sticky="nsew")
        self._sess_inner = tk.Frame(self._sess_canvas, bg=SIDE_BG)
        self.title_var = tk.StringVar(value="新对话")
        self._sess_inner.columnconfigure(0, weight=1)
        self.empty_sessions = tk.Label(self._sess_inner, text="还没有会话", font=FONT_SMALL,
                                       bg=SIDE_BG, fg=SIDE_FAINT, anchor="w", padx=14, pady=10,
                                       justify="left", wraplength=SIDE_W - 36)
        self._sess_win = self._sess_canvas.create_window(
            (0, 0), window=self._sess_inner, anchor="nw")
        self._sess_canvas.bind("<Configure>", self._on_sess_resize)
        self._sess_canvas.bind("<MouseWheel>", self._on_sess_wheel)
        self._sess_canvas.bind("<Button-4>", self._on_sess_wheel)
        self._sess_canvas.bind("<Button-5>", self._on_sess_wheel)
        self._sess_inner.bind("<Configure>", self._on_inner_configure)
        self._refresh_sessions()

        foot = tk.Frame(side, bg=SIDE_BG)
        foot.grid(row=4, column=0, sticky="ew", padx=12, pady=(6, 10))
        tk.Frame(foot, height=1, bg=SIDE_LINE).pack(fill="x", pady=(0, 8))
        def footer_card_btn(text: str, cmd: Any) -> Any:
            wrap = tk.Frame(foot, bg=SIDE_CARD, bd=0, cursor="hand2",
                            highlightthickness=1, highlightbackground=SIDE_LINE)
            wrap.pack(fill="x", pady=(0, 6))
            btn = tk.Button(wrap, text=text, font=FONT_SMALL, bg=SIDE_CARD, fg=SIDE_INK,
                            activebackground=SIDE_HOVER, activeforeground=SIDE_INK,
                            relief="flat", bd=0, highlightthickness=0, cursor="hand2",
                            padx=6, pady=5, command=cmd)
            btn.pack(fill="both", expand=True)
            btn._wrap = wrap

            def on_enter(event: Any = None) -> None:
                for w in (wrap, btn):
                    w.configure(bg=SIDE_HOVER)
                wrap.configure(highlightbackground=SIDE_ACCENT)

            def on_leave(event: Any = None) -> None:
                try:
                    self.root.after(30, lambda: check_leave())
                except Exception:
                    pass

            def check_leave() -> None:
                try:
                    if not wrap.winfo_exists() or _pointer_in(wrap):
                        return
                except Exception:
                    return
                for w in (wrap, btn):
                    w.configure(bg=SIDE_CARD)
                wrap.configure(highlightbackground=SIDE_LINE)

            for w in (wrap, btn):
                w.bind("<Enter>", on_enter)
                w.bind("<Leave>", on_leave)
            wrap.bind("<Button-1>", lambda event: cmd())
            return btn

        self._build_usage(foot)
        set_btn = footer_card_btn("设置", self.open_settings)
        _Tooltip(set_btn, "通用、模型服务与技能管理")
        self.balance_label = tk.Label(foot, textvariable=self.balance_var, font=FONT_SMALL,
                                      bg=SIDE_BG, fg=SIDE_DIM, anchor="w", cursor="hand2")
        self.balance_label.pack(fill="x", anchor="w", pady=(4, 0))
        self.balance_label.bind("<Button-1>", lambda event: self.refresh_balance(manual=True))
        _Tooltip(self.balance_label, "点击刷新账户余额")
        tk.Label(foot, textvariable=self.status_var, font=FONT_SMALL, bg=SIDE_BG,
                 fg=SIDE_DIM, anchor="w", justify="left", wraplength=SIDE_W - 28).pack(
                     fill="x", anchor="w", pady=(2, 0))
        tk.Frame(side, width=1, bg=SIDE_LINE).place(relx=1.0, x=-1, rely=0, relheight=1.0)

        # ===== 右侧主区 =====
        main = tk.Frame(root, bg=BG)
        main.grid(row=0, column=1, sticky="nsew")
        main.columnconfigure(0, weight=1)
        main.rowconfigure(0, weight=0)
        main.rowconfigure(1, weight=1)
        main.rowconfigure(2, weight=0)

        # 顶栏
        top = tk.Frame(main, bg=CARD, padx=18, pady=11)
        top.grid(row=0, column=0, sticky="ew")
        self.top_bar = top
        self._title_font = tkfont.Font(root=root, font=FONT_BOLD)
        self._bubble_font = tkfont.Font(root=root, font=("Microsoft YaHei", 11))
        self.title_label = tk.Label(top, textvariable=self.title_var, font=FONT_BOLD, bg=CARD,
                                    fg=INK, anchor="w")
        self.title_label.pack(side="left")
        self.effort_var = tk.StringVar()
        self.effort_box = ttk.Combobox(top, textvariable=self.effort_var, state="readonly",
                                       width=14, font=FONT_SMALL)
        self.effort_box.pack(side="right", padx=(8, 0))
        self.effort_box.bind("<<ComboboxSelected>>", self._on_effort_pick)
        self.model_var = tk.StringVar()
        self.model_box = ttk.Combobox(top, textvariable=self.model_var, state="readonly",
                                      width=20, font=FONT_SMALL)
        self.model_box.pack(side="right", padx=(8, 0))
        self.model_box.bind("<<ComboboxSelected>>", self._on_model_pick)
        top.bind("<Configure>", self._on_top_resize)
        self._refresh_pickers()
        tk.Frame(main, height=1, bg=LINE).grid(row=0, column=0, sticky="sew")

        # 底部输入区（先建先放；消息区拿 weight，输入区固定高度，不会被压 1x1）
        bottom = tk.Frame(main, bg=BG, padx=18, pady=12)
        bottom.grid(row=2, column=0, sticky="ew")
        files = tk.Frame(bottom, bg=BG)
        files.pack(fill="x", pady=(0, 7))
        tk.Button(files, text="＋  添加附件", font=FONT_BOLD, bg=BLUE_BG, fg="#12665F",
                  relief="flat", cursor="hand2", padx=10, command=self.choose_attachments).pack(side="left")
        tk.Button(files, text="切换目录", command=self.choose_workspace, font=FONT_SMALL,
                  bg=BG, fg=BLUE, relief="flat", cursor="hand2").pack(side="right")
        tk.Button(files, text="导出回复为 Word", font=FONT_SMALL, bg=BG, fg="#12665F",
                  relief="flat", cursor="hand2", command=self.export_reply).pack(side="right", padx=5)
        tk.Button(files, text="引用工作区文件", font=FONT_SMALL, bg=BG, fg="#12665F",
                  relief="flat", cursor="hand2", command=self.choose_files).pack(side="right", padx=(0, 5))
        self.workspace_var = tk.StringVar()
        tk.Label(files, textvariable=self.workspace_var, anchor="w", font=FONT_SMALL,
                 bg=BG, fg="#53627A").pack(side="left", fill="x", expand=True, padx=10)
        self.attach_bar = tk.Frame(bottom, bg=BG)
        self.attach_bar.pack(side="top", fill="x")
        inp_wrap = tk.Frame(bottom, bg=CARD, highlightbackground=LINE,
                            highlightthickness=1)
        inp_wrap.pack(side="top", fill="x")
        inp_wrap.configure(highlightthickness=1, highlightbackground=LINE, bd=0)
        self.input = tk.Text(inp_wrap, width=1, height=3, wrap="word", font=FONT,
                             relief="flat", bd=0, bg=CARD, fg=INK, padx=10, pady=8)
        self.input.bind("<Return>", self._on_return)
        self.input.bind("<Control-v>", self._paste_image)
        self.input.bind("<Control-V>", self._paste_image)
        self.input.bind("<FocusIn>", lambda e: inp_wrap.configure(highlightbackground=BLUE))
        self.input.bind("<FocusOut>", lambda e: inp_wrap.configure(highlightbackground=LINE))
        self.send_button = tk.Button(inp_wrap, text="发送", width=8, font=FONT_BOLD, bg=BLUE,
                  fg="#FFFFFF", activebackground="#075E58", activeforeground="#FFFFFF",
                  relief="flat", bd=0, cursor="hand2", command=self.send)
        self.send_button.pack(side="right", padx=(6, 8), pady=8, fill="y")
        # 先给发送和停止按钮留位，再让输入框占满余下宽度。
        self.input.pack(side="left", fill="x", expand=True)
        hint_row = tk.Frame(bottom, bg=BG)
        hint_row.pack(side="top", fill="x", pady=(6, 0))
        tk.Label(hint_row, text="权限", font=FONT_SMALL, bg=BG, fg=MUTED).pack(
            side="left", padx=(0, 4))
        self.perm_var = tk.StringVar()
        self.perm_box = ttk.Combobox(hint_row, textvariable=self.perm_var, state="readonly",
                                     width=10, font=FONT_SMALL,
                                     values=[label for label, _ in PERMISSION_MODES])
        self.perm_box.pack(side="left", padx=(0, 10))
        self.perm_box.bind("<<ComboboxSelected>>", self._on_permission_pick)
        self._set_permission_ui()
        self.plan_mode = tk.BooleanVar(value=False)
        tk.Checkbutton(hint_row, text="先看计划再执行", variable=self.plan_mode,
                       bg=BG, fg=INK, activebackground=BG, font=FONT).pack(side="left", padx=(0, 12))
        self.context_button = tk.Button(hint_row, text="上下文", command=self.open_context,
                                        relief="flat", bg=BG, fg=BLUE, font=FONT_SMALL, cursor="hand2")
        self.context_button.pack(side="right", padx=3)
        from miniagent import context_panel
        context_panel.attach(self)
        from miniagent.slash_menu import SlashMenu
        self.slash_menu = SlashMenu(self)

        tk.Button(hint_row, text="清空", font=FONT_SMALL, bg=BG, fg=MUTED,
                  relief="flat", bd=0, cursor="hand2", command=self.clear_chat).pack(side="right")

        tk.Label(hint_row, text="/ 快捷操作 · Shift+Enter 换行", font=FONT_SMALL,
                 bg=BG, fg=MUTED, anchor="w").pack(side="left")
        # 中间消息区：grid + weight=1 吃掉全部弹性空间
        middle = tk.Frame(main, bg=BG, padx=18, pady=10)
        middle.grid(row=1, column=0, sticky="nsew")
        middle.columnconfigure(0, weight=1)
        middle.rowconfigure(0, weight=1)
        self.text = tk.Text(middle, height=10, wrap="word", state="disabled", bg=BG,
                            fg=INK, font=FONT, relief="flat", bd=0,
                            padx=4, pady=4, spacing1=3, spacing3=3)
        scroll = ttk.Scrollbar(middle, orient="vertical", command=self.text.yview)
        def on_scroll(first, last):
            scroll.set(first, last)
            if float(first) == 0 and float(last) == 1:
                scroll.grid_remove()
            else:
                scroll.grid()
        self.text.configure(yscrollcommand=on_scroll)
        scroll.grid(row=0, column=1, sticky="ns")
        self.text.grid(row=0, column=0, sticky="nsew")
        self.text.bind("<Configure>", self._resize_reports)
        # 点正文时把键盘焦点交给文字区，Ctrl+C / Ctrl+A 才会作用于选中的文字。
        self.text.bind("<Button-1>", self._focus_text, add="+")
        self.text.bind("<Button-3>", self._text_menu, add="+")
        self.text.bind("<Control-c>", self._copy_selection)
        self.text.bind("<Control-C>", self._copy_selection)
        self.text.bind("<Control-a>", self._select_all)
        self.text.bind("<Control-A>", self._select_all)
        self._build_text_menu()
        self.history_bar = tk.Frame(middle, bg=BG)
        self.history_bar.grid(row=1, column=0, sticky="ew")
        def nav(text, callback, side="left"):
            button = tk.Button(self.history_bar, text=text, command=callback, font=FONT_SMALL,
                               relief="flat", bg=BG, fg=BLUE)
            button.pack(side=side)
            return button
        self.older = nav("更早的消息", lambda: self._turn_page(1))
        self.newer = nav("较新的消息", lambda: self._turn_page(-1))
        nav("回到最新 ↓", self._latest, "right")
        self.history_bar.grid_remove()
        self._configure_tags()
        self._build_welcome()

        # withdraw 期间 focus_set 无效；等窗口真正 map 后再把光标放进输入框。
        self.root.bind("<Map>", self._on_map_focus, add="+")

    def _on_map_focus(self, event: Any) -> None:
        # 子控件也会冒泡 Map 事件，不能在刷新列表时打断用户搜索。
        if event.widget is self.root and self.root.focus_get() is None:
            self._focus_input()

    def _focus_input(self) -> None:
        if not self.closing:
            self.input.focus_set()

    def _configure_tags(self) -> None:
        t = self.text
        t.tag_config("me_label", foreground=MUTED, font=FONT_SMALL, justify="right",
                     rmargin=18, spacing1=10, spacing3=2)
        # 旧版整行色带的样式保留定义（历史兼容），现在用户消息用内嵌气泡显示。
        t.tag_config("me", foreground=ME_INK, background=ME_BUBBLE, justify="left",
                     font=("Microsoft YaHei", 11), lmargin1=56, lmargin2=56,
                     rmargin=16, spacing1=5, spacing2=4, spacing3=6)
        t.tag_config("me_row", justify="right", rmargin=18, spacing3=4)
        t.tag_config("agent_label", foreground=BLUE, font=FONT_BOLD, lmargin1=16,
                     spacing1=16, spacing3=3)
        t.tag_config("agent", foreground=INK, background=AGENT_BUBBLE,
                     font=("Microsoft YaHei", 11), lmargin1=16, lmargin2=16, rmargin=30,
                     spacing1=2, spacing2=4, spacing3=3)
        # 用同一个文本控件排版，长会话不用给每条消息建窗口。
        t.tag_config("heading", font=FONT_TITLE, spacing1=10, spacing3=5)
        t.tag_config("strong", font=FONT_BOLD)
        t.tag_config("code", background="#EAF0F6", foreground="#173452",
                     font=("Consolas", 11), wrap="char")
        t.tag_config("quote", foreground="#47627C", lmargin1=30, lmargin2=30)
        t.tag_config("hint", foreground=MUTED, background=BG,
                     font=FONT_SMALL, lmargin1=18, lmargin2=18, rmargin=18,
                     spacing1=1, spacing3=1)
        t.tag_config("error_title", foreground=RED, background=RED_BG,
                     font=FONT_BOLD, lmargin1=16, lmargin2=16, rmargin=60,
                     spacing1=6, spacing3=2)
        t.tag_config("error_body", foreground=RED, background=RED_BG,
                     font=FONT, lmargin1=16, lmargin2=16, rmargin=60, spacing3=8)
        # 富文本渲染：标题层级、行内字体组合、代码块与语法配色。
        t.tag_config("h1", font=("Microsoft YaHei", 16, "bold"), foreground="#143D4E",
                     lmargin1=16, lmargin2=16, rmargin=30, spacing1=12, spacing3=4)
        t.tag_config("h2", font=("Microsoft YaHei", 14, "bold"), foreground="#143D4E",
                     lmargin1=16, lmargin2=16, rmargin=30, spacing1=10, spacing3=3)
        t.tag_config("h3", font=("Microsoft YaHei", 12, "bold"), foreground="#1D4C5C",
                     lmargin1=16, lmargin2=16, rmargin=30, spacing1=8, spacing3=3)
        t.tag_config("h4", font=("Microsoft YaHei", 11, "bold"), foreground="#1D4C5C",
                     lmargin1=16, lmargin2=16, rmargin=30, spacing1=6, spacing3=2)
        t.tag_config("h5", font=("Microsoft YaHei", 11, "bold"), foreground="#47627C",
                     lmargin1=16, lmargin2=16, rmargin=30, spacing1=4, spacing3=2)
        t.tag_config("h6", font=("Microsoft YaHei", 10, "bold"), foreground=MUTED,
                     lmargin1=16, lmargin2=16, rmargin=30, spacing1=4, spacing3=2)
        t.tag_config("f_b", font=FONT_BOLD)
        t.tag_config("f_i", font=("Microsoft YaHei", 11, "italic"))
        t.tag_config("f_bi", font=("Microsoft YaHei", 11, "bold italic"))
        t.tag_config("f_code", font=("Consolas", 10), background="#EAF0F6", foreground="#173452")
        t.tag_config("f_math", font=("Cambria Math", 11), background="#FFF8E1", foreground="#6B4E00")
        t.tag_config("f_sup", font=("Microsoft YaHei", 8), offset=4, foreground="#1177AA")
        t.tag_config("strike", overstrike=True)
        t.tag_config("codeblock", font=("Consolas", 10), background="#F4F6F9",
                     foreground="#1D2B36", lmargin1=30, lmargin2=30, rmargin=30,
                     spacing1=1, spacing3=1)
        t.tag_config("code_label", font=FONT_SMALL, background="#E8EEF3", foreground=MUTED,
                     lmargin1=30, lmargin2=30, rmargin=30, spacing1=6)
        t.tag_config("tok_keyword", foreground="#8A2F9E")
        t.tag_config("tok_string", foreground="#1B7F4B")
        t.tag_config("tok_comment", foreground="#7A8B93")
        t.tag_config("tok_number", foreground="#B35C00")
        t.tag_config("hr", foreground=LINE, font=("Consolas", 10), lmargin1=16, lmargin2=16,
                     rmargin=30)
        t.tag_config("footnote", font=FONT_SMALL, foreground=MUTED, lmargin1=16,
                     lmargin2=24, rmargin=30)
        t.tag_config("qbar", foreground="#9DB4C0")
        for lv in range(6):
            t.tag_config("li_%d" % lv, lmargin1=26 + lv * 18, lmargin2=44 + lv * 18, rmargin=30)
        # 模型思考块（灰色小字，可点击标题折叠）
        t.tag_config("think_head", font=FONT_SMALL, foreground=MUTED, lmargin1=16,
                     lmargin2=16, rmargin=30, spacing1=8, spacing3=1)
        t.tag_config("think", font=("Microsoft YaHei", 10), foreground="#5E747E",
                     background="#F6F9FA", lmargin1=28, lmargin2=28, rmargin=30,
                     spacing1=1, spacing3=1)
        # 选中高亮必须压在所有带背景色的标签之上，否则选中的字看起来没反应。
        t.tag_config("sel", background="#A9D8D0", foreground="#0B2B2A")
        t.tag_raise("sel")

    # ── 多项目与多会话管理（参考 Kimi Code 侧栏）──
    def _default_workspace(self) -> str:
        return db.normalize_workspace(self.rt.cfg.as_dict().get("workspace") or ".")

    @staticmethod
    def _project_name(path: str) -> str:
        return os.path.basename(os.path.normpath(path)) or path

    def _project_path(self, key: str) -> str:
        g = self._group_lookup.get(key)
        if g:
            return g["path"]
        for w in db.list_workspaces():
            if w["key"] == key:
                return db.normalize_workspace(w["path"])
        return key

    def _on_sess_resize(self, event: Any) -> None:
        try:
            self._sess_canvas.itemconfigure(self._sess_win, width=event.width)
            self._relayout_sidebar_texts()
        except Exception:
            pass

    def _on_inner_configure(self, event: Any) -> None:
        try:
            self._sess_canvas.configure(scrollregion=self._sess_canvas.bbox("all"))
        except Exception:
            pass

    def _on_sess_wheel(self, event: Any) -> str:
        try:
            step = -1 if (event.num == 4 or event.delta > 0) else 1
            self._sess_canvas.yview_scroll(step, "units")
        except Exception:
            pass
        return "break"

    def _bind_side_wheel(self, widget: Any) -> None:
        widget.bind("<MouseWheel>", self._on_sess_wheel)
        widget.bind("<Button-4>", self._on_sess_wheel)
        widget.bind("<Button-5>", self._on_sess_wheel)
        for child in widget.winfo_children():
            self._bind_side_wheel(child)

    @staticmethod
    def _bind_side_btn_hover(btn: Any, base_bg: str, base_fg: Optional[str] = None,
                             hover_fg: Optional[str] = None) -> None:
        def on_enter(event: Any) -> None:
            btn.configure(bg=SIDE_HOVER, **({"fg": hover_fg} if hover_fg else {}))

        def on_leave(event: Any) -> None:
            opts = {"bg": base_bg}
            if base_fg is not None:
                opts["fg"] = base_fg
            btn.configure(**opts)

        btn.bind("<Enter>", on_enter, add="+")
        btn.bind("<Leave>", on_leave, add="+")

    def _shortcut_new_chat(self, event: Any = None) -> str:
        self.new_chat()
        return "break"

    def _filter_changed(self, *args) -> None:
        if self.search_timer is not None:
            self.root.after_cancel(self.search_timer)
        self.search_timer = self.root.after(180, self._apply_filter)

    def _apply_filter(self) -> None:
        self.search_timer = None
        self._refresh_sessions()
        self._sess_canvas.yview_moveto(0)

    def _session_row(self, sid: str):
        item = tk.Frame(self._sess_inner, bg=SIDE_BG)
        item.sid = sid
        item._hover = False
        item._full_title_text = ""
        bar = tk.Frame(item, bg=SIDE_BG, width=3)
        bar.pack(side="left", fill="y")
        right = tk.Frame(item, width=34, height=24, bg=SIDE_BG)
        # 必须先 pack 右侧时间/菜单槽位，再让标题按钮吃剩余宽度，否则右侧被挤重叠。
        right.pack(side="right", padx=(0, 6))
        right.pack_propagate(False)
        select = tk.Button(item, font=FONT, pady=5, anchor="w", padx=8,
                           relief="flat", bd=0, highlightthickness=0, cursor="hand2",
                           bg=SIDE_BG, fg="#C3CBD3",
                           activebackground=SIDE_ACTIVE, activeforeground=SIDE_INK,
                           command=lambda s=sid: self._load_session(s))
        select.pack(side="left", fill="x", expand=True)
        time_lbl = tk.Label(right, text="", font=FONT_SMALL, bg=SIDE_BG, fg=SIDE_FAINT)
        time_lbl.place(relx=0.5, rely=0.5, anchor="center")
        more = tk.Button(right, text="···", font=FONT_SMALL, bg=SIDE_BG, fg=SIDE_INK,
                         activebackground=SIDE_HOVER, activeforeground=SIDE_INK,
                         relief="flat", bd=0, highlightthickness=0, cursor="hand2",
                         padx=0, pady=0, command=lambda s=sid: self._popup_session_menu(s))
        more.place(x=0, y=0, relwidth=1, relheight=1)
        time_lbl.tkraise()
        item.bar = bar
        item.select = select
        item.right = right
        item.time_lbl = time_lbl
        item.more = more
        widgets = (item, bar, select, right, time_lbl, more)
        for w in widgets:
            w.bind("<Enter>", lambda e, it=item: self._set_session_hover(it, True), add="+")
            w.bind("<Leave>", lambda e, it=item: self._schedule_session_leave(it), add="+")
            w.bind("<Button-3>", lambda e, s=sid: self._popup_session_menu(
                s, e.x_root, e.y_root), add="+")
            w.bind("<MouseWheel>", self._on_sess_wheel)
            w.bind("<Button-4>", self._on_sess_wheel)
            w.bind("<Button-5>", self._on_sess_wheel)
        item.bind("<Configure>", lambda e, it=item: self._fit_session_title(it), add="+")
        return item, select, more

    def _schedule_session_leave(self, item: Any) -> None:
        try:
            self.root.after(30, lambda: self._check_session_leave(item))
        except Exception:
            pass

    def _check_session_leave(self, item: Any) -> None:
        try:
            if not item.winfo_exists() or _pointer_in(item):
                return
        except Exception:
            return
        self._set_session_hover(item, False)

    def _set_session_hover(self, item: Any, hover: bool) -> None:
        try:
            if not item.winfo_exists():
                return
            item._hover = hover
            active = (item.sid == self.current_sid)
            bg = SIDE_ACTIVE if active else (SIDE_HOVER if hover else SIDE_BG)
            for w in (item, item.select, item.right, item.time_lbl, item.more):
                w.configure(bg=bg)
            item.bar.configure(bg=SIDE_ACCENT if active else bg)
            item.more.configure(bg=bg, fg=SIDE_INK if hover else SIDE_DIM)
            if hover:
                item.more.tkraise()
            else:
                item.time_lbl.tkraise()
        except Exception:
            pass

    def _fit_session_title(self, item: Any) -> None:
        try:
            select = None
            for child in item.winfo_children():
                if isinstance(child, tk.Button):
                    select = child
                    break
            if select is None:
                return
            w = item.winfo_width()
            if w < 80:
                w = SIDE_W - 34
            active = (item.sid == self.current_sid)
            text = _ellipsize_px(item._full_title_text, self._side_measure_font,
                                 max(40, w - 58))
            select.configure(text=text, fg=SIDE_INK if (active or item._hover) else "#C3CBD3",
                             bg=SIDE_ACTIVE if active else (SIDE_HOVER if item._hover else SIDE_BG))
        except Exception:
            pass

    def _project_row(self, key: str) -> Any:
        frame = tk.Frame(self._sess_inner, bg=SIDE_BG, cursor="hand2")
        frame.ws_key = key
        frame._hover = False
        frame._collapsed = False
        frame._has_current = False
        frame._full_name = ""
        icon_cv = tk.Canvas(frame, width=28, height=22, bg=SIDE_BG, highlightthickness=0, bd=0)
        icon_cv.pack(side="left", padx=(8, 2), pady=2)
        name_lbl = tk.Label(frame, text="", font=FONT, bg=SIDE_BG, fg=SIDE_INK,
                            anchor="w", cursor="hand2")
        name_lbl.pack(side="left", fill="x", expand=True)
        acts = tk.Frame(frame, bg=SIDE_BG)
        more_btn = tk.Button(acts, text="···", font=FONT_SMALL, bg=SIDE_BG, fg=SIDE_DIM,
                             activebackground=SIDE_HOVER, activeforeground=SIDE_INK,
                             relief="flat", bd=0, highlightthickness=0, cursor="hand2",
                             padx=5, pady=0, command=lambda k=key: self._popup_project_menu(k))
        more_btn.pack(side="left", padx=(0, 2))
        add_btn = tk.Button(acts, text="＋", font=FONT, bg=SIDE_BG, fg=SIDE_DIM,
                            activebackground=SIDE_HOVER, activeforeground=SIDE_INK,
                            relief="flat", bd=0, highlightthickness=0, cursor="hand2",
                            padx=4, pady=0, command=lambda k=key: self._new_chat_in_project(k))
        add_btn.pack(side="left")
        _Tooltip(add_btn, "在这个项目里新建会话")
        frame.icon_cv = icon_cv
        frame.name_lbl = name_lbl
        frame.acts = acts
        frame.more_btn = more_btn
        for w in (frame, icon_cv, name_lbl):
            w.bind("<Button-1>", lambda e, k=key: self._toggle_project(k), add="+")
            w.bind("<Button-3>", lambda e, k=key: self._popup_project_menu(
                k, e.x_root, e.y_root), add="+")
            w.bind("<Enter>", lambda e, f=frame: self._set_project_hover(f, True), add="+")
            w.bind("<Leave>", lambda e, f=frame: self.root.after(30, lambda: self._check_project_leave(f)), add="+")
        for w in (acts, more_btn, add_btn):
            w.bind("<Enter>", lambda e, f=frame: self._set_project_hover(f, True), add="+")
            w.bind("<Leave>", lambda e, f=frame: self.root.after(30, lambda: self._check_project_leave(f)), add="+")
        frame.bind("<Configure>", lambda e, f=frame: self._fit_project_name(f), add="+")
        self._bind_side_wheel(frame)
        return frame

    def _check_project_leave(self, frame: Any) -> None:
        try:
            if not frame.winfo_exists() or _pointer_in(frame):
                return
            if self._menu_open_key == frame.ws_key:
                return
        except Exception:
            return
        self._set_project_hover(frame, False)

    def _set_project_hover(self, frame: Any, hover: bool) -> None:
        try:
            if not frame.winfo_exists():
                return
            hover = bool(hover or self._menu_open_key == frame.ws_key)
            frame._hover = hover
            bg = SIDE_HOVER if hover else SIDE_BG
            frame.configure(bg=bg)
            frame.name_lbl.configure(bg=bg)
            frame.acts.configure(bg=bg)
            folder_color = SIDE_ACCENT if frame._has_current else SIDE_DIM
            _draw_project_icon(frame.icon_cv, bg, folder_color, frame._collapsed)
            for b in frame.acts.winfo_children():
                b.configure(bg=bg, activebackground=bg)
            if hover:
                frame.acts.place(relx=1.0, x=-4, rely=0.5, anchor="e")
                frame.acts.lift()
            else:
                frame.acts.place_forget()
            self._fit_project_name(frame)
        except Exception:
            pass

    def _fit_project_name(self, frame: Any) -> None:
        try:
            w = frame.winfo_width()
            if w < 80:
                w = SIDE_W - 10
            hover = frame._hover or self._menu_open_key == frame.ws_key
            reserve = 104 if hover else 44
            text = _ellipsize_px(frame._full_name, self._side_measure_font,
                                 max(36, w - reserve))
            frame.name_lbl.configure(text=text)
        except Exception:
            pass

    def _relayout_sidebar_texts(self) -> None:
        for f in list(self._project_items.values()):
            self._fit_project_name(f)
        for entry in list(self._session_items.values()):
            self._fit_session_title(entry[0])

    def _toggle_project(self, key: str) -> None:
        g = self._group_lookup.get(key)
        path = g["path"] if g else self._project_path(key)
        current_collapsed = bool(g.get("collapsed")) if g else False
        db.set_workspace_collapsed(path, not current_collapsed)
        if current_collapsed:
            self._group_limits.pop(key, None)
        self._refresh_sessions()

    def _new_chat_in_project(self, key: str) -> None:
        path = self._project_path(key)
        db.ensure_workspace(path, unhide=True, expand=True)
        self._group_limits.pop(key, None)
        self.new_chat(workspace=path)

    def _new_chat_in_project_ws(self, path: str) -> None:
        full = db.normalize_workspace(path)
        db.ensure_workspace(full, unhide=True, expand=True)
        self._group_limits.pop(db.workspace_key(full), None)
        self.new_chat(workspace=full)

    def choose_project(self) -> None:
        if self.busy:
            self._set_status("任务结束后可添加项目")
            return
        path = filedialog.askdirectory(
            parent=self.root, title="添加项目：选择一个文件夹",
            initialdir=self.rt.cfg.get("workspace") or self._default_workspace(), mustexist=True)
        if path:
            self._sidebar_mode = "grouped"
            self._new_chat_in_project_ws(path)

    def _menu(self) -> Any:
        return tk.Menu(self.root, tearoff=0, bg="#FFFFFF", fg=INK,
                       activebackground=BLUE_BG, activeforeground=INK,
                       font=FONT_SMALL, relief="solid", bd=1)

    def _show_view_menu(self, widget: Any) -> None:
        menu = self._menu()
        grouped = self._sidebar_mode == "grouped"
        menu.add_command(label=("✓  " if grouped else "    ") + "按项目分组",
                         command=lambda: self._set_sidebar_mode("grouped"))
        menu.add_command(label=("    " if grouped else "✓  ") + "平铺列表",
                         command=lambda: self._set_sidebar_mode("flat"))
        menu.add_separator()
        menu.add_command(label="全部展开", command=lambda: self._collapse_all(False))
        menu.add_command(label="全部折叠", command=lambda: self._collapse_all(True))
        try:
            menu.post(widget.winfo_rootx(), widget.winfo_rooty() + widget.winfo_height() + 2)
        finally:
            try:
                menu.grab_release()
            except Exception:
                pass

    def _set_sidebar_mode(self, mode: str) -> None:
        self._sidebar_mode = mode if mode in ("grouped", "flat") else "grouped"
        self._section_title_var.set("项目" if self._sidebar_mode == "grouped" else "会话")
        self._refresh_sessions()

    def _collapse_all(self, collapsed: bool) -> None:
        paths = {self._project_path(k) for k in self._group_lookup}
        for path in paths:
            db.set_workspace_collapsed(path, collapsed)
        self._group_limits.clear()
        self._refresh_sessions()

    def _popup_project_menu(self, key: str, x: Optional[int] = None,
                            y: Optional[int] = None, anchor_widget: Any = None) -> None:
        g = self._group_lookup.get(key)
        if g is None:
            for w in db.list_workspaces():
                if w["key"] == key:
                    g = dict(w)
                    g["sessions"] = []
                    break
        if not g:
            return
        path = g["path"]
        pinned = bool(g.get("pinned"))
        menu = self._menu()
        menu.add_command(label="在此项目新建会话",
                         command=lambda: self._new_chat_in_project_ws(path))
        menu.add_command(label="在资源管理器中打开", command=lambda: self._open_folder(path))
        menu.add_command(label="复制路径", command=lambda: self._copy_text(path))
        menu.add_command(label="重命名项目（显示名）",
                         command=lambda: self._rename_project_prompt(key))
        menu.add_command(label="取消置顶" if pinned else "置顶项目",
                         command=lambda: (db.set_workspace_pinned(path, not pinned),
                                          self._refresh_sessions()))
        menu.add_separator()
        menu.add_command(label="从列表移除项目…", command=lambda: self._remove_project(key))
        self._menu_open_key = key
        frame = self._project_items.get(key)
        if frame is not None:
            self._set_project_hover(frame, True)
        try:
            if x is None or y is None:
                w = anchor_widget or frame
                if w is None:
                    return
                x = w.winfo_rootx() + max(0, w.winfo_width() - 160)
                y = w.winfo_rooty() + w.winfo_height()
            menu.post(int(x), int(y))
        finally:
            self._menu_open_key = None
            if frame is not None:
                self._set_project_hover(frame, False)

    def _open_folder(self, path: str) -> None:
        if not os.path.isdir(path):
            messagebox.showinfo(APP_TITLE, "这个文件夹已经不在原位置了：\n" + path, parent=self.root)
            return
        try:
            opener = getattr(os, "startfile", None)
            if opener is not None:
                opener(path)
            else:
                webbrowser.open("file://" + path)
        except Exception as exc:
            messagebox.showerror(APP_TITLE, "打开文件夹失败：%s" % exc, parent=self.root)

    def _copy_text(self, text: str) -> None:
        try:
            self.root.clipboard_clear()
            self.root.clipboard_append(text)
        except Exception:
            pass

    def _rename_project_prompt(self, key: str) -> None:
        path = self._project_path(key)
        cur_alias = ""
        cur_name = self._project_name(path)
        for w in db.list_workspaces():
            if w["key"] == key:
                cur_alias = w["name"]
                break
        val = _PromptDialog.ask(
            self.root, "重命名项目",
            "只改侧栏显示的名字，不会改磁盘文件夹名。留空则恢复文件夹原名「%s」。" % cur_name,
            initial=cur_alias or cur_name)
        if val is not None:
            alias = val.strip()
            db.rename_workspace(path, "" if alias == cur_name else alias)
            self._refresh_sessions()

    def _remove_project(self, key: str) -> None:
        if self.busy:
            messagebox.showinfo(APP_TITLE, "正在回复中，等这一句说完再移除项目。", parent=self.root)
            return
        path = self._project_path(key)
        g = self._group_lookup.get(key) or {}
        name = g.get("name") or self._project_name(path)
        count = len(g.get("sessions") or [])
        if not count:
            if messagebox.askyesno(APP_TITLE, "把项目「%s」从列表移除吗？\n\n只移除列表入口，不会删除磁盘上的文件夹。"
                                  % name, parent=self.root):
                db.hide_workspace(path)
                self._refresh_sessions()
            return
        choice = messagebox.askyesnocancel(
            APP_TITLE,
            "项目「%s」下有 %d 条历史会话。\n\n"
            "点「是」：移除项目，并删除这些历史会话（不可恢复）\n"
            "点「否」：只从列表隐藏项目，保留历史会话（搜索标题仍能找到）\n"
            "点「取消」：不操作\n\n"
            "磁盘上的文件夹本身不会被删除。" % (name, count),
            parent=self.root)
        if choice is None:
            return
        if not choice:
            db.hide_workspace(path)
            self._refresh_sessions()
            return
        deleted = set(db.delete_sessions_in_workspace(path, self._default_workspace(), self._release_docs))
        db.hide_workspace(path)
        for sid in deleted:
            self.drafts.pop(sid, None)
        if self.current_sid in deleted:
            remaining = [r["id"] for r in db.list_sessions(limit=50) if r["id"] not in deleted]
            self.current_sid = None
            next_sid = remaining[0] if remaining else db.create_session(
                "新的对话", workspace=self._default_workspace())
            self._load_session(next_sid)
        else:
            self._refresh_sessions()

    def _popup_session_menu(self, sid: str, x: Optional[int] = None,
                            y: Optional[int] = None) -> None:
        if sid not in self._session_items:
            return
        entry = self._session_items[sid]
        item = entry[0]
        more = item.more
        menu = self._menu()
        menu.add_command(label="重命名", command=lambda s=sid: self._rename_session_prompt(s))
        menu.add_command(label="删除", command=lambda s=sid: self._delete_session(s))
        try:
            if x is None or y is None:
                x = more.winfo_rootx()
                y = more.winfo_rooty() + more.winfo_height() + 2
            menu.post(int(x), int(y))
        finally:
            try:
                menu.grab_release()
            except Exception:
                pass
            self._check_session_leave(item)

    def _rename_session_prompt(self, sid: str) -> None:
        cur_title = ""
        for r in db.list_sessions(limit=1000):
            if r["id"] == sid:
                cur_title = r["title"]
                break
        val = _PromptDialog.ask(self.root, "重命名会话", "给这段对话起个好找的名字。",
                                initial=cur_title)
        if val is not None and val.strip():
            db.rename_session(sid, val.strip())
            if sid == self.current_sid:
                self._full_title = val.strip()[:80]
                self._fit_title()
            self._refresh_sessions()

    def _refresh_sessions(self) -> None:
        if not hasattr(self, "_sess_inner"):
            return
        query = self.session_filter.get().strip()
        default_ws = self._default_workspace()
        rows = db.list_sessions(limit=1000, query=query)
        ws_rows = db.list_workspaces()
        ws_map = {w["key"]: w for w in ws_rows}
        groups: Dict[str, Dict[str, Any]] = {}
        for w in ws_rows:
            if w["hidden"] and not query:
                continue
            p = db.normalize_workspace(w["path"])
            groups[w["key"]] = {
                "key": w["key"], "path": p, "name": w["name"] or self._project_name(p),
                "pinned": w["pinned"], "collapsed": w["collapsed"], "hidden": w["hidden"],
                "position": w["position"], "latest": 0, "ws_ts": w["updated_at"],
                "sessions": [],
            }
        for r in rows:
            eff = db.normalize_workspace(r.get("workspace")) if (r.get("workspace") or "").strip() else default_ws
            key = db.workspace_key(eff)
            g = groups.get(key)
            if g is None:
                w = ws_map.get(key)
                g = {"key": key, "path": eff,
                     "name": (w["name"] if w and w["name"] else self._project_name(eff)),
                     "pinned": bool(w and w["pinned"]),
                     "collapsed": bool(w and w["collapsed"]),
                     "hidden": bool(w and w["hidden"]),
                     "position": w["position"] if w else 0,
                     "latest": 0, "ws_ts": (w["updated_at"] if w else 0), "sessions": []}
                groups[key] = g
            g["sessions"].append(r)
            ts = r.get("updated_at") or 0
            if ts > g["latest"]:
                g["latest"] = ts

        cur_key = None
        if self.current_sid:
            cur_ws = db.session_workspace(self.current_sid)
            eff_cur = db.normalize_workspace(cur_ws) if cur_ws.strip() else default_ws
            cur_key = db.workspace_key(eff_cur)

        visible_groups = []
        for g in groups.values():
            if query and not g["sessions"]:
                continue
            if not query and g["hidden"] and cur_key != g["key"]:
                continue
            visible_groups.append(g)
        visible_groups.sort(key=lambda g: (-int(g["pinned"]), -int(bool(g["sessions"])),
                                           -float(g["latest"] or g.get("ws_ts") or 0),
                                           int(g["position"]), g["key"]))
        self._group_lookup = {g["key"]: g for g in visible_groups}
        self._section_title_var.set("项目" if self._sidebar_mode == "grouped" else "会话")

        layout: List[Any] = []
        if self._sidebar_mode == "grouped":
            for g in visible_groups:
                collapsed = False if query else bool(g["collapsed"])
                layout.append(("group", g, collapsed))
                if collapsed:
                    continue
                if not g["sessions"]:
                    layout.append(("group_empty", g["key"], g))
                else:
                    lim = self._group_limits.get(g["key"], GROUP_PAGE_SIZE)
                    for s in g["sessions"][:lim]:
                        layout.append(("session", s, False))
                    if not query and (len(g["sessions"]) > lim or lim > GROUP_PAGE_SIZE):
                        layout.append(("more", g, False))
        else:
            vis_keys = {g["key"] for g in visible_groups}
            for r in rows:
                raw = (r.get("workspace") or "").strip()
                eff = db.normalize_workspace(raw) if raw else default_ws
                if db.workspace_key(eff) in vis_keys:
                    layout.append(("session", r, False))

        desired_sids = {e[1]["id"] for e in layout if e[0] == "session"}
        for sid in list(self._session_items.keys()):
            if sid not in desired_sids:
                self._session_items.pop(sid)[0].destroy()
        desired_keys = {e[1]["key"] for e in layout if e[0] == "group"}
        for key in list(self._project_items.keys()):
            if key not in desired_keys:
                self._project_items.pop(key).destroy()
        for w in self._extra_rows:
            try:
                w.destroy()
            except Exception:
                pass
        self._extra_rows = []

        for i, (kind, payload, collapsed) in enumerate(layout):
            if kind == "group":
                g = payload
                frame = self._project_items.get(g["key"])
                if frame is None:
                    frame = self._project_row(g["key"])
                    self._project_items[g["key"]] = frame
                frame._full_name = g["name"]
                frame._collapsed = collapsed
                frame._has_current = any(s["id"] == self.current_sid for s in g["sessions"])
                self._set_project_hover(frame, getattr(frame, "_hover", False))
                frame.grid(row=i, column=0, sticky="ew", padx=(4, 4), pady=(5 if i else 0, 1))
            elif kind == "session":
                s = payload
                sid = s["id"]
                active = sid == self.current_sid
                if active:
                    self._full_title = s["title"]
                    self._fit_title()
                if sid not in self._session_items:
                    self._session_items[sid] = self._session_row(sid)
                item, select, more = self._session_items[sid]
                item._full_title_text = s["title"] or "新的对话"
                item.time_lbl.configure(text=_rel_time(s.get("updated_at")))
                self._set_session_hover(item, getattr(item, "_hover", False))
                self._fit_session_title(item)
                item.grid(row=i, column=0, sticky="ew",
                          padx=(20, 4) if self._sidebar_mode == "grouped" else (6, 4), pady=1)
            elif kind == "more":
                self._build_more_row(payload, collapsed, i)
            elif kind == "group_empty":
                lbl = tk.Label(self._sess_inner, text="暂无会话 · 点右侧 ＋ 新建", font=FONT_SMALL,
                               bg=SIDE_BG, fg=SIDE_FAINT, anchor="w")
                lbl.grid(row=i, column=0, sticky="ew", padx=(36, 8), pady=(1, 2))
                lbl.bind("<MouseWheel>", self._on_sess_wheel)
                self._extra_rows.append(lbl)

        if not layout:
            empty_text = "没有找到匹配的会话" if query else "还没有项目\n点击上方「＋」添加一个文件夹开始"
            self.empty_sessions.configure(text=empty_text)
            self.empty_sessions.grid(row=0, column=0, sticky="ew")
        else:
            self.empty_sessions.grid_remove()
        self._on_inner_configure(None)

    def _build_more_row(self, g: Dict[str, Any], collapsed: bool, row_i: int) -> None:
        key = g["key"]
        lim = self._group_limits.get(key, GROUP_PAGE_SIZE)
        total = len(g["sessions"])
        wrap = tk.Frame(self._sess_inner, bg=SIDE_BG)
        if lim < total:
            b_more = tk.Button(wrap, text="展开更多", font=FONT_SMALL, bg=SIDE_BG, fg=SIDE_DIM,
                               activebackground=SIDE_HOVER, activeforeground=SIDE_INK,
                               relief="flat", bd=0, highlightthickness=0, cursor="hand2",
                               padx=4, pady=2,
                               command=lambda k=key, n=total: self._set_group_limit(k, n))
            b_more.pack(side="left")
            self._bind_side_btn_hover(b_more, SIDE_BG, SIDE_DIM, SIDE_INK)
        if lim > GROUP_PAGE_SIZE:
            if lim < total:
                sep = tk.Label(wrap, text="·", font=FONT_SMALL, bg=SIDE_BG, fg=SIDE_FAINT, padx=4)
                sep.pack(side="left")
            b_less = tk.Button(wrap, text="收起", font=FONT_SMALL, bg=SIDE_BG, fg=SIDE_DIM,
                               activebackground=SIDE_HOVER, activeforeground=SIDE_INK,
                               relief="flat", bd=0, highlightthickness=0, cursor="hand2",
                               padx=4, pady=2,
                               command=lambda k=key: self._set_group_limit(k, GROUP_PAGE_SIZE))
            b_less.pack(side="left")
            self._bind_side_btn_hover(b_less, SIDE_BG, SIDE_DIM, SIDE_INK)
        wrap.grid(row=row_i, column=0, sticky="w", padx=(28, 8), pady=(0, 2))
        self._bind_side_wheel(wrap)
        self._extra_rows.append(wrap)

    def _set_group_limit(self, key: str, limit: int) -> None:
        self._group_limits[key] = limit
        self._refresh_sessions()

    def open_skills(self):
        if self.busy:
            return self._set_status("请等待当前任务结束后管理技能")
        return self.open_settings(page="skills")

    def open_context(self):
        from miniagent.context_panel import show, dismiss
        if self.context_popup:
            return dismiss(self)
        return show(self, self.busy and bool(self.last_usage))

    def _build_usage(self, foot):
        panel = tk.Frame(foot, bg=SIDE_BG)
        panel.pack(fill="x", pady=(0, 7))
        self.usage_values = []
        self.usage_tips = []
        for i, caption in enumerate(("输出", "缓存命中", "输入", "速度")):
            row, col = divmod(i, 2)
            panel.columnconfigure(col, weight=1, uniform="metrics")
            label = tk.Label(panel, text=caption, bg=SIDE_BG, fg=SIDE_DIM,
                             font=("Microsoft YaHei", 8), anchor="w", pady=0)
            label.grid(row=row * 2, column=col, sticky="ew", pady=(3 if row else 0, 0))
            if i == 3:
                self.speed_label = label
            value = tk.Label(panel, text="—", bg=SIDE_BG, anchor="w", pady=0,
                             font=("Consolas", 11, "bold"), fg=SIDE_ACCENT if i == 1 else SIDE_INK)
            value.grid(row=row * 2 + 1, column=col, sticky="ew")
            self.usage_values.append(value)
            self.usage_tips.extend([_Tooltip(label, ""), _Tooltip(value, "")])

    def _refresh_usage(self, sid, sample=None):
        try:
            total = db.session_usage(sid, sample)
        except Exception as exc:
            write_log("用量统计失败：%s" % exc)
            total = {}
        if sid != self.current_sid:
            return
        values, caption, hint = usage.display(total)
        self.speed_label.config(text=caption)
        for label, value in zip(self.usage_values, values):
            label.config(text=value)
        for tip in self.usage_tips:
            tip.text = hint

    def save_skill_choices(self):
        if self.current_sid:
            try:
                db.session_skills(self.current_sid, self.rt.memory.chosen)
            except Exception as exc:
                messagebox.showerror(APP_TITLE, "技能选择未保存。%s" % exc, parent=self.root)

    def refresh_context(self):
        from miniagent.context import breakdown, capacity
        from miniagent.context_panel import fmt, dismiss
        dismiss(self)
        if not self.rt.agent:
            return
        self.context_values = breakdown(self.rt.agent)
        chosen = getattr(self.rt.memory, "chosen", [])
        self.slash_menu.sync_chips(chosen)
        cap = capacity(self.rt.cfg)
        used = sum(self.context_values)
        self.context_button.config(text="上下文 ≈ " + ("%.1f%%" % (100 * used / cap) if cap else fmt(used)))

    def _sync_memory(self, sid: str) -> None:
        """把 Agent 的短期记忆切到指定会话，避免跨会话串话。"""
        try:
            mem = self.rt.memory
            self.last_usage = None
            mem.track_context = True
            mem.summary = ""
            mem._messages = []
            mem.sqlite_only = True
            if sid not in self.skill_choices:
                self.skill_choices[sid] = db.session_skills(sid)
            mem.chosen = self.skill_choices[sid]
            mem.chosen[:] = [n for n in mem.chosen if self.rt.skills.get(n)]
            mem.summary, rows = db.active_context(sid, mem.max_history, detailed=True)
            mem.name = sid
            mem.path = os.path.join(mem.session_dir, sid + ".jsonl")
            for _, role, content, raw in rows:
                meta = json.loads(raw) if raw else {}
                if role == "user" and "[[img:" in content:
                    content, names = attachments.split_markers(content)
                    content = content or "请看图片"
                    meta.setdefault("images", names)
                mem._messages.append(dict(meta, role=role, content=content))
            self.refresh_context()
        except Exception as exc:
            write_log("切换会话记忆失败：%s" % exc)

    def _load_session(self, sid: Optional[str], silent: bool = False) -> None:
        if not sid:
            return
        if self.busy and not silent:
            messagebox.showinfo(APP_TITLE, "正在回复中，等这一句说完再切换。",
                                parent=self.root)
            return
        try:
            workspace = db.session_workspace(sid)
        except Exception as exc:
            messagebox.showerror(APP_TITLE, "无法读取会话目录：%s" % exc, parent=self.root)
            return
        if self.current_sid and self.current_sid != sid:
            draft = self.input.get("1.0", "end-1c")
            if draft:
                self.drafts[self.current_sid] = draft
        if self.current_sid != sid:
            self.input.delete("1.0", "end")
            self.input.insert("1.0", self.drafts.pop(sid, ""))
        self.rt.cfg.session_workspace = workspace
        path = self.rt.cfg.get("workspace", ".")
        parts = [p for p in os.path.normpath(path).split(os.sep) if p]
        tail = os.path.join(*parts[-2:]) if len(parts) >= 2 else (parts[-1] if parts else path)
        short = ("…" + os.sep + tail) if len(parts) >= 3 else tail
        self.workspace_var.set("目录  " + (short if len(short) < 38 else "…" + short[-36:]))
        self.session_grants.clear()
        self.current_sid = sid
        self._release_docs([d["file_id"] for d in self.doc_attachments])
        self.attachments = []
        self.doc_attachments = []
        self._refresh_attachments()
        self._sync_memory(sid)
        self._refresh_usage(sid)
        self.latest_size = PAGE_SIZE
        self._show_page(0)
        self._refresh_sessions()
        if not silent:
            self._set_status("")
            self._focus_input()

    def _turn_page(self, delta: int) -> None:
        if not self.busy and self.current_sid:
            self._show_page(max(0, self.page_index + delta))

    def _latest(self) -> None:
        if self.page_index:
            self._show_page(0)
        self.text.see("end")

    def _show_page(self, page: int) -> None:
        # 只替换可见历史，不动模型上下文、会话权限和输入草稿。
        size = PAGE_SIZE if page else self.latest_size
        offset = self.latest_size + (page - 1) * PAGE_SIZE if page else 0
        rows = db.recent_messages(self.current_sid, size + 1, offset)
        if page and not rows:
            return
        more = len(rows) > size
        rows = rows[-size:]
        self.page_index, self.page_count = page, len(rows)
        self.older.configure(state="normal" if more else "disabled")
        self.newer.configure(state="normal" if page else "disabled")
        if more or page:
            self.history_bar.grid()
        else:
            self.history_bar.grid_remove()
        if not page:
            self.last_reply = next((m["content"] for m in reversed(rows) if m["role"] == "assistant"), "")
        self.rendering_page = True
        try:
            self._clear_view()
            if not rows:
                self._build_welcome()
            for row in rows:
                if row["role"] == "user":
                    self._append_user(row["content"])
                elif row["role"] == "assistant":
                    self._insert("MiniAgent\n", "agent_label")
                    self._rich_answer(row["content"])
        finally:
            self.rendering_page = False
        self.text.see("1.0" if page else "end")

    def choose_workspace(self) -> None:
        if self.busy:
            self._set_status("任务结束后可切换目录")
            return
        path = filedialog.askdirectory(parent=self.root, title="为新对话选择工作目录",
                                       initialdir=self.rt.cfg.get("workspace"), mustexist=True)
        if path:
            self.new_chat(os.path.abspath(path))

    def choose_files(self) -> Optional[bool]:
        if self.busy:
            self._set_status("任务结束后可选择文件")
            return
        workspace = self.rt.cfg.get("workspace", ".")
        paths = filedialog.askopenfilenames(parent=self.root, initialdir=workspace,
                                            title="引用文件，读取内容前会再次确认")
        if not paths:
            return
        paths = [os.path.abspath(p) for p in paths]
        if not all(is_within(workspace, p) for p in paths):
            folder = os.path.dirname(paths[0])
            if not all(os.path.dirname(p) == folder for p in paths):
                messagebox.showinfo(APP_TITLE, "请从同一个目录选择文件。", parent=self.root)
                return
            if not messagebox.askyesno("切换工作目录", "所选文件在当前目录之外。\n要在以下目录新建对话吗？\n\n" + folder,
                                       parent=self.root):
                return
            self.new_chat(folder)
            workspace = self.rt.cfg.get("workspace")
            if workspace != folder:
                return
        # 只在输入框放入相对路径，用户发送之前不读取文件内容。
        names = [os.path.relpath(p, workspace) for p in paths]
        self.input.insert("end", "\n引用文件：" + json.dumps(names, ensure_ascii=False) + "\n")
        self.input.see("end")
        self._focus_input()
        return True

    # ── 附件：图片保存在会话里，文档上传 DeepSeek 解析 ────────
    def choose_attachments(self) -> None:
        if self.busy:
            self._set_status("任务结束后可添加附件")
            return
        if not self.current_sid:
            return
        img_pats = " ".join("*" + ext for ext in attachments.IMAGE_EXTS)
        doc_pats = " ".join("*" + ext for ext in deepseek_api.SUPPORTED_DOC_EXTS)
        all_pats = " ".join(sorted({"*" + ext for ext in list(attachments.IMAGE_EXTS) + list(deepseek_api.SUPPORTED_DOC_EXTS)}))
        paths = filedialog.askopenfilenames(
            parent=self.root,
            title="添加附件（图片最多 %d 张，文档最多 %d 个）" % (
                attachments.MAX_IMAGES, deepseek_api.MAX_DOCS_PER_MESSAGE),
            filetypes=[("图片和文档", all_pats), ("图片", img_pats),
                       ("文档", doc_pats), ("所有文件", "*.*")])
        if not paths:
            return
        images: List[str] = []
        docs: List[str] = []
        for item in paths:
            ext = os.path.splitext(item)[1].lower()
            if ext in attachments.IMAGE_EXTS:
                images.append(item)
            elif ext in deepseek_api.SUPPORTED_DOC_EXTS:
                docs.append(item)
            else:
                messagebox.showerror("不支持的附件", "%s：暂不支持这种文件类型" % os.path.basename(item),
                                     parent=self.root)
        if images:
            self._attach_images(images)
        if docs:
            self._attach_documents(docs)

    def choose_documents(self) -> None:
        if self.busy:
            self._set_status("任务结束后可添加文档")
            return
        if not self.current_sid:
            return
        if not deepseek_api.deepseek_root(self.rt.cfg):
            messagebox.showinfo(APP_TITLE, "添加文档需要先在左下角「设置」里填好 DeepSeek API Key。",
                                parent=self.root)
            return
        pats = " ".join("*" + ext for ext in deepseek_api.SUPPORTED_DOC_EXTS)
        paths = filedialog.askopenfilenames(
            parent=self.root, title="添加文档（最多 %d 个，上传后自动解析）" % deepseek_api.MAX_DOCS_PER_MESSAGE,
            filetypes=[("文档", pats), ("所有文件", "*.*")])
        if paths:
            self._attach_documents(list(paths))

    def _attach_documents(self, paths: List[str]) -> None:
        if not deepseek_api.deepseek_root(self.rt.cfg):
            messagebox.showinfo(APP_TITLE, "添加文档需要先在左下角「设置」里填好 DeepSeek API Key。",
                                parent=self.root)
            return
        room = max(0, deepseek_api.MAX_DOCS_PER_MESSAGE - len(self.doc_attachments) - self.doc_uploading)
        if room <= 0:
            messagebox.showinfo(APP_TITLE, "一条消息最多添加 %d 个文档。" % deepseek_api.MAX_DOCS_PER_MESSAGE,
                                parent=self.root)
            return
        if len(paths) > room:
            messagebox.showinfo(APP_TITLE, "一次最多 %d 个文档，多出的已忽略。" % room, parent=self.root)
        for path in paths[:room]:
            path = os.path.abspath(path)
            try:
                deepseek_api.purpose_for(path)
            except deepseek_api.DeepSeekError as exc:
                messagebox.showerror("添加文档失败", "%s\n%s" % (os.path.basename(path), exc), parent=self.root)
                continue
            self.doc_uploading += 1
            threading.Thread(target=self._upload_doc_worker, args=(path, self.current_sid),
                             daemon=True).start()
        if self.doc_uploading:
            self._set_status("正在上传并解析文档…")

    def _upload_doc_worker(self, path: str, sid: Optional[str] = None) -> None:
        try:
            info = deepseek_api.upload_file(self.rt.cfg, path)
            self.events.put(("doc_ready", {"path": path, "info": info, "sid": sid}))
        except Exception as exc:
            self.events.put(("doc_error", {"path": path, "message": str(exc), "sid": sid}))
        finally:
            self.events.put(("doc_upload_done", None))

    def _release_docs(self, ids):
        if not ids:
            return
        cfg = self.rt.cfg

        def cleanup():
            for fid in ids:
                try:
                    if not deepseek_api.delete_file(cfg, fid):
                        write_log("云端文档未删除，将等待自动过期")
                except Exception as exc:
                    write_log("云端文档清理失败：%s" % type(exc).__name__)

        threading.Thread(target=cleanup, daemon=True).start()

    def remove_document(self, index: int) -> None:
        if self.doc_uploading:
            messagebox.showinfo(APP_TITLE, "文档还在上传解析，稍等一下。", parent=self.root)
            return
        if 0 <= index < len(self.doc_attachments):
            self._release_docs([self.doc_attachments.pop(index)["file_id"]])
            self._refresh_attachments()

    def choose_images(self) -> None:
        if self.busy:
            self._set_status("任务结束后可添加图片")
            return
        if not self.current_sid:
            return
        paths = filedialog.askopenfilenames(
            parent=self.root, title="添加图片（最多 %d 张）" % attachments.MAX_IMAGES,
            filetypes=[("图片", "*.png *.jpg *.jpeg *.gif *.bmp *.webp"), ("所有文件", "*.*")])
        if paths:
            self._attach_images(list(paths))

    def _attach_images(self, paths: List[str]) -> None:
        room = attachments.MAX_IMAGES - len(self.attachments)
        if room <= 0:
            messagebox.showinfo(APP_TITLE, "一条消息最多添加 %d 张图片。" % attachments.MAX_IMAGES,
                                parent=self.root)
            return
        if len(paths) > room:
            messagebox.showinfo(APP_TITLE, "一次最多 %d 张，多出的已忽略。" % attachments.MAX_IMAGES,
                                parent=self.root)
        for p in paths[:room]:
            try:
                self.attachments.append(attachments.save_image(self.current_sid, os.path.abspath(p)))
            except Exception as exc:
                messagebox.showerror("添加图片失败", "%s\n%s" % (os.path.basename(p), exc),
                                     parent=self.root)
        self._refresh_attachments()
        self._focus_input()

    def _refresh_attachments(self) -> None:
        bar = self.attach_bar
        for child in bar.winfo_children():
            child.destroy()
        for i, item in enumerate(self.attachments):
            chip = tk.Frame(bar, bg="#F3F8F8", highlightthickness=1, highlightbackground=LINE)
            chip.pack(side="left", padx=(0, 8), pady=(0, 6))
            thumb = item.get("thumb")
            path = (os.path.join(attachments.session_images_dir(self.current_sid or ""), thumb)
                    if thumb else "")
            photo = None
            if path and os.path.isfile(path):
                try:
                    photo = tk.PhotoImage(file=path)
                except Exception:
                    photo = None
            if photo is not None:
                item["photo"] = photo
                tk.Label(chip, image=photo, bg="#F3F8F8").pack(side="left", padx=(6, 4), pady=4)
            tk.Label(chip, text=(item.get("label") or item.get("name") or "图片")[:18],
                     font=FONT_SMALL, bg="#F3F8F8", fg=INK).pack(side="left", padx=(6, 0))
            tk.Button(chip, text="×", font=FONT_SMALL, bg="#F3F8F8", fg=MUTED, relief="flat",
                      bd=0, cursor="hand2", padx=4,
                      command=lambda idx=i: self.remove_attachment(idx)).pack(side="left")
        for i, item in enumerate(self.doc_attachments):
            chip = tk.Frame(bar, bg="#EEF6F8", highlightthickness=1, highlightbackground=LINE)
            chip.pack(side="left", padx=(0, 8), pady=(0, 6))
            tk.Label(chip, text="文档", font=FONT_SMALL, bg=BLUE_BG, fg=BLUE,
                     padx=5, pady=2).pack(side="left", padx=(6, 0), pady=4)
            name = item.get("name") or "文档"
            label = name[:20] + ("…" if len(name) > 20 else "")
            tk.Label(chip, text=label, font=FONT_SMALL, bg="#EEF6F8", fg=INK).pack(
                side="left", padx=(6, 0))
            tk.Button(chip, text="×", font=FONT_SMALL, bg="#EEF6F8", fg=MUTED, relief="flat",
                      bd=0, cursor="hand2", padx=4,
                      command=lambda idx=i: self.remove_document(idx)).pack(side="left")

    def remove_attachment(self, index: int) -> None:
        if index < 0 or index >= len(self.attachments):
            return
        item = self.attachments.pop(index)
        for name in (item.get("name"), item.get("thumb")):
            if name:
                try:
                    os.remove(attachments.image_path(self.current_sid or "", name))
                except OSError:
                    pass
        self._refresh_attachments()

    def new_chat(self, workspace: Optional[str] = None) -> None:
        if self.busy:
            messagebox.showinfo(APP_TITLE, "正在回复中，等这一句说完再新建。",
                                parent=self.root)
            return
        target_ws = (db.normalize_workspace(workspace) if workspace
                     else db.normalize_workspace(self.rt.cfg.get("workspace", ".")))
        if target_ws:
            db.ensure_workspace(target_ws, unhide=True, expand=True)
        sid = db.create_session("新的对话", workspace=target_ws)
        if not sid:
            messagebox.showerror(APP_TITLE, "创建会话失败，请看桌面日志。",
                                 parent=self.root)
            return
        self._load_session(sid)

    def _delete_session(self, sid: str) -> None:
        if self.busy:
            messagebox.showinfo(APP_TITLE, "正在回复中，等这一句说完再删除。",
                                parent=self.root)
            return
        if not messagebox.askyesno(APP_TITLE, "确定删除这个会话？不可恢复。",
                                   parent=self.root):
            return
        self._release_docs(db.delete_session(sid))
        self.drafts.pop(sid, None)
        if sid == self.current_sid:
            self.input.delete("1.0", "end")
        rows = db.list_sessions()
        if sid == self.current_sid:
            if rows:
                self._load_session(rows[0]["id"])
            else:
                self._load_session(db.create_session("新的对话"))
        else:
            self._refresh_sessions()

    def _build_welcome(self) -> None:
        """示例只填入输入框，方便先改任务或添加文件。"""
        frame = tk.Frame(self.text, bg=BG, padx=10, pady=14)
        frame.place(relx=.5, rely=.47, anchor="center")
        tk.Label(frame, text="今天想做点什么？", font=("Microsoft YaHei", 19, "bold"),
                 bg=BG, fg=INK).pack()
        tk.Label(frame, text="选择一个任务，或直接在下方输入需求", font=FONT,
                 bg=BG, fg=MUTED).pack(pady=(5, 16))
        grid = tk.Frame(frame, bg=BG)
        grid.pack(fill="x")
        ideas = [
            ("浏览目录", "列出文件并按类型归类", "请按文件类型介绍当前目录的内容，只查看，不修改。"),
            ("整理照片", "先看按月份整理的方案", "查看当前目录中的照片，给出按月份整理的计划，不移动文件。"),
            ("汇总报告", "选文件并生成 Word 报告", REPORT_PROMPT),
            ("查找资料", "联网搜索并附上来源", "请帮我查找以下内容，并列出信息来源："),
        ]
        def fill(prompt: str) -> None:
            if prompt == REPORT_PROMPT:
                if "引用文件：" not in self.input.get("1.0", "end") and not self.choose_files():
                    return
                self.plan_mode.set(True)
            if self.input.get("1.0", "end-1c").strip():
                self.input.insert("end", "\n")
            self.input.insert("end", prompt)
            self._focus_input()
        for i, (title, detail, prompt) in enumerate(ideas):
            card = tk.Frame(grid, bg="#F3F8F8", padx=14, pady=10, cursor="hand2",
                            takefocus=True, highlightthickness=1, highlightbackground="#E5EEEE",
                            highlightcolor=BLUE)
            card.grid(row=i // 2, column=i % 2, sticky="nsew", padx=5, pady=5)
            tk.Label(card, text=title, anchor="w", font=FONT_BOLD, fg=BLUE,
                     bg=card["bg"], width=19).pack(fill="x")
            tk.Label(card, text=detail, anchor="w", font=FONT_SMALL, fg=MUTED,
                     bg=card["bg"]).pack(fill="x", pady=(3, 0))
            def tint(color, tile=card):
                for child in [tile] + tile.winfo_children():
                    child.configure(bg=color)
            card.bind("<Enter>", lambda e, f=tint: f(BLUE_BG))
            card.bind("<Leave>", lambda e, f=tint: f("#F3F8F8"))
            card.bind("<Return>", lambda e, p=prompt: fill(p))
            for child in [card] + card.winfo_children():
                child.bind("<Button-1>", lambda e, p=prompt: fill(p))

    # ── 文本插入（Text 平时是 disabled，避免用户改到历史记录）──
    def _on_top_resize(self, event: Any) -> None:
        if getattr(event, "width", 0) != self._top_width:
            self._top_width = event.width
            self._fit_title()

    def _fit_title(self) -> None:
        """按顶栏实际可用宽度截断会话标题，尽量多显示字。"""
        text = self._full_title or "新的对话"
        try:
            width = self.top_bar.winfo_width()
            if width <= 1:
                shown = text[:24] + ("…" if len(text) > 24 else "")
            else:
                fixed = (self.effort_box.winfo_reqwidth() + self.model_box.winfo_reqwidth()
                         + 72)
                avail = max(80, width - fixed)
                shown = text
                if self._title_font.measure(shown) > avail:
                    while shown and self._title_font.measure(shown + "…") > avail:
                        shown = shown[:-1]
                    shown = (shown + "…") if shown else "…"
            self.title_var.set(shown)
        except Exception:
            self.title_var.set(text[:18] + ("…" if len(text) > 18 else ""))

    def _clear_view(self) -> None:
        if hasattr(self, "_reply_texts"):
            self._reply_texts.clear()
        self._photos = []
        self._user_bubbles = []
        self._diagram_bodies = []
        self._thought_open = False
        self._thought_block = None
        self._thought_blocks = []
        self._pending_tools = []
        self._tool_cards = []
        self._tool_wraps = []
        self.text.configure(cursor="xterm")
        # 显式释放内嵌表格和工具卡片的 Python 回调。
        for child in self.text.winfo_children():
            child.destroy()
        self.text.configure(state="normal")
        self.text.delete("1.0", "end")
        self.text.configure(state="disabled")

    def _insert(self, content: str, tag: str = "agent") -> None:
        follow = not self.rendering_page and self.text.yview()[1] >= 0.99
        self.text.configure(state="normal")
        self.text.insert("end", content, tag)
        self.text.configure(state="disabled")
        if follow:
            self.text.see("end")

    def _embed(self, widget: Any) -> None:
        follow = self.text.yview()[1] >= 0.99
        state = self.text.cget("state")
        self.text.configure(state="normal")
        self.text.window_create("end", window=widget)
        self.text.insert("end", "\n", "hint")
        self.text.configure(state=state)
        if follow:
            self.text.see("end")

    def _append_user(self, content: str) -> None:
        self._insert("我\n", "me_label")
        text, names = attachments.split_markers(content)
        text, docs = attachments.split_doc_markers(text)
        if docs:
            labels = "、".join(name for _fid, name in docs)
            text = (text + "\n" if text else "") + "文档：" + labels
        if text:
            self._append_user_text(text)
        for name in names:
            self._append_user_image(name)

    def _bubble_wrap(self, width: Optional[int] = None) -> int:
        if width is None:
            width = self.text.winfo_width()
        if width <= 1:
            width = 760
        return max(160, int(width * 0.72) - 30)

    def _embed_user_widget(self, widget: Any) -> None:
        t = self.text
        follow = not self.rendering_page and t.yview()[1] >= 0.99
        t.configure(state="normal")
        # 右对齐行需要一个普通字符占位，嵌入的气泡才会被推到右侧。
        t.insert("end", " \n", "me_row")
        t.window_create("end-2c", window=widget)
        t.configure(state="disabled")
        if follow:
            t.see("end")

    def _wrap_bubble_lines(self, text: str, limit: int) -> List[str]:
        font = self._bubble_font
        cache: Dict[str, int] = {}

        def cw(ch: str) -> int:
            if ch not in cache:
                cache[ch] = font.measure(ch)
            return cache[ch]

        lines: List[str] = []
        for para in text.split("\n"):
            if not para:
                lines.append("")
                continue
            cur = ""
            cur_w = 0
            space_at = -1
            for ch in para:
                w = cw(ch)
                if cur and cur_w + w > limit:
                    if space_at > 0:
                        lines.append(cur[:space_at])
                        cur = cur[space_at + 1:] + ch
                        cur_w = font.measure(cur)
                    else:
                        lines.append(cur)
                        cur = ch
                        cur_w = w
                    space_at = cur.rfind(" ")
                else:
                    if ch == " ":
                        space_at = len(cur)
                    cur += ch
                    cur_w += w
            lines.append(cur)
        return lines

    def _bubble_metrics(self, text: str, max_text_width: int) -> Any:
        font = self._bubble_font
        paras = text.split("\n")
        natural = max(font.measure(p) for p in paras)
        if natural <= max_text_width:
            lines = paras
            text_w = natural
        else:
            text_w = max_text_width
            lines = self._wrap_bubble_lines(text, max_text_width)
        line_h = font.metrics("linespace")
        return text_w + 30, max(1, len(lines)) * line_h + 20

    def _size_bubble(self, item: Dict[str, Any], max_text_width: int) -> None:
        width, height = self._bubble_metrics(item["text"], max_text_width)
        try:
            if item["frame"].winfo_exists():
                item["frame"].configure(width=max(60, width), height=height)
        except Exception:
            pass

    def _append_user_text(self, text: str) -> None:
        # 气泡用只读 Text 实现：既保持气泡外观，又能拖动选中、Ctrl+C 复制。
        frame = tk.Frame(self.text, bg=ME_BUBBLE, bd=0, highlightthickness=1,
                         highlightbackground="#BFE3DB")
        frame.pack_propagate(False)
        view = tk.Text(frame, width=1, height=1, wrap="word", font=("Microsoft YaHei", 11),
                       bg=ME_BUBBLE, fg=ME_INK, relief="flat", bd=0, highlightthickness=0,
                       padx=14, pady=8, cursor="xterm", insertwidth=0)
        view.insert("1.0", text)
        view.configure(state="disabled")
        view.tag_config("sel", background="#8FC7BC", foreground="#06231F")
        view.tag_raise("sel")
        view.bind("<Button-1>", lambda e, v=view: v.focus_set(), add="+")
        view.bind("<Control-c>", lambda e, v=view: self._copy_from_widget(v))
        view.bind("<Control-C>", lambda e, v=view: self._copy_from_widget(v))
        view.bind("<Control-a>", lambda e, v=view: self._select_widget(v))
        view.bind("<Control-A>", lambda e, v=view: self._select_widget(v))
        view.bind("<Button-3>", lambda e, v=view, c=text: self._bubble_menu(e, c, v))
        view.pack(fill="both", expand=True)
        item: Dict[str, Any] = {"frame": frame, "view": view, "text": text}
        self._size_bubble(item, self._bubble_wrap())
        self._user_bubbles.append(item)
        self._embed_user_widget(frame)

    def _bubble_menu(self, event: Any, text: str, widget: Any = None) -> None:
        menu = tk.Menu(self.root, tearoff=0)
        if widget is not None:
            has_sel = bool(widget.tag_ranges("sel"))
            menu.add_command(label="复制选中文字", state="normal" if has_sel else "disabled",
                             command=lambda: self._copy_from_widget(widget))
            menu.add_separator()
        def copy_bubble() -> None:
            self.root.clipboard_clear()
            self.root.clipboard_append(text)
        menu.add_command(label="复制这条消息", command=copy_bubble)
        try:
            menu.tk_popup(event.x_root, event.y_root)
        finally:
            try:
                menu.grab_release()
            except Exception:
                pass

    def _append_user_image(self, name: str) -> None:
        path = attachments.display_image(self.current_sid or "", name)
        photo = None
        if path:
            try:
                photo = tk.PhotoImage(file=path)
            except Exception:
                photo = None
        if photo is None:
            self._append_user_text("[图片] " + name)
            return
        self._photos.append(photo)
        label = tk.Label(self.text, image=photo, bg=BG, cursor="hand2", padx=4, pady=4,
                         highlightthickness=1, highlightbackground=LINE)
        original = attachments.image_path(self.current_sid or "", name)
        if os.path.isfile(original):
            label.bind("<Button-1>", lambda e, p=original: self._open_file(p))
        self._embed_user_widget(label)

    def _open_file(self, path: str) -> None:
        try:
            os.startfile(path)
        except Exception as exc:
            messagebox.showerror("无法打开文件", str(exc), parent=self.root)

    # ── 文字选中 / 复制 ─────────────────────────────────────
    def _focus_text(self, event: Any = None) -> None:
        try:
            self.text.focus_set()
        except Exception:
            pass

    def _build_text_menu(self) -> None:
        menu = tk.Menu(self.root, tearoff=0)
        menu.add_command(label="复制选中文字", command=self._copy_selection)
        menu.add_command(label="全选本页文字", command=self._select_all)
        self._text_menu_widget = menu

    def _text_menu(self, event: Any) -> None:
        menu = getattr(self, "_text_menu_widget", None)
        if menu is None:
            self._build_text_menu()
            menu = self._text_menu_widget
        has_sel = bool(self.text.tag_ranges("sel"))
        try:
            menu.entryconfigure(0, state="normal" if has_sel else "disabled")
        except Exception:
            pass
        try:
            menu.tk_popup(event.x_root, event.y_root)
        finally:
            try:
                menu.grab_release()
            except Exception:
                pass

    def _copy_from_widget(self, widget: Any) -> str:
        try:
            selected = widget.get("sel.first", "sel.last")
        except tk.TclError:
            selected = ""
        if selected:
            self.root.clipboard_clear()
            self.root.clipboard_append(selected)
        return "break"

    def _copy_selection(self, event: Any = None) -> str:
        return self._copy_from_widget(self.text)

    def _select_widget(self, widget: Any) -> str:
        widget.tag_add("sel", "1.0", "end-1c")
        try:
            widget.focus_set()
        except Exception:
            pass
        return "break"

    def _select_all(self, event: Any = None) -> str:
        return self._select_widget(self.text)

    def _append_hint(self, content: str) -> None:
        self._insert(content + "\n", "hint")

    def export_reply(self) -> None:
        if self.busy or not self.last_reply:
            messagebox.showinfo(APP_TITLE, "收到完整回复后即可导出。", parent=self.root)
            return
        self._export(".docx", self.last_reply)

    def _export(self, ext: str, content: str) -> None:
        from miniagent.office import create_office
        label = "Excel 表格" if ext == ".xlsx" else "Word 文档"
        path = filedialog.asksaveasfilename(
            parent=self.root, title="导出" + label + "（请使用新文件名）",
            initialdir=self.rt.cfg.get("workspace", "."), defaultextension=ext,
            filetypes=[(label, "*" + ext)], confirmoverwrite=False)
        if not path:
            return
        if not path.lower().endswith(ext):
            messagebox.showerror(APP_TITLE, "文件名应以 %s 结尾。" % ext, parent=self.root)
            return
        try:
            create_office(path, content)
        except Exception as exc:
            messagebox.showerror("导出失败", str(exc), parent=self.root)
            return
        messagebox.showinfo("导出成功", "已保存到\n" + path, parent=self.root)

    def _resize_reports(self, event: Any) -> None:
        # 启动时历史表格可能先于窗口布局，等实际宽度确定后再对齐。
        for child in self.text.winfo_children():
            if getattr(child, "report_table", False):
                child.configure(width=max(240, event.width - 60))
        wrap = self._bubble_wrap(event.width)
        for item in self._user_bubbles:
            self._size_bubble(item, wrap)
        for body in self._diagram_bodies:
            try:
                if body.winfo_exists():
                    body.configure(wraplength=max(220, event.width - 140))
            except Exception:
                pass
        for label in self._tool_wraps:
            try:
                if label.winfo_exists():
                    label.configure(wraplength=max(240, event.width - 150))
            except Exception:
                pass

    def _table(self, rows: List[List[str]], aligns: Optional[List[str]] = None) -> None:
        from miniagent.mdblocks import plain_inline
        # 宽表只滚动表格，不把整个对话窗口撑宽。
        rows = [[plain_inline(cell) for cell in row] for row in rows if row]
        if not rows:
            return
        columns_count = len(rows[0])
        rows = [row + [""] * (columns_count - len(row)) if len(row) < columns_count
                else row[:columns_count] for row in rows]
        frame = tk.Frame(self.text, bg=CARD)
        width = max(240, self.text.winfo_width() - 60)
        columns = ["col%d" % n for n in range(columns_count)]
        style = ttk.Style(self.root)
        style.configure("Report.Treeview", rowheight=28, font=FONT, foreground=INK,
                        background=CARD, fieldbackground=CARD, borderwidth=0)
        style.configure("Report.Treeview.Heading", font=FONT_BOLD, foreground=BLUE)
        grid = ttk.Treeview(frame, columns=columns, show="headings", style="Report.Treeview",
                            height=min(7, len(rows)-1), selectmode="browse")
        for n, col in enumerate(columns):
            align = aligns[n] if aligns and n < len(aligns) else None
            anchor = {"center": "center", "right": "e"}.get(align, "w")
            grid.heading(col, text="  " + rows[0][n], anchor=anchor)
            units = max(sum(2 if ord(c) > 127 else 1 for c in row[n][:40]) for row in rows)
            size = max(92, min(320, 20 + units * 8))
            grid.column(col, width=size, minwidth=size, stretch=True, anchor=anchor)
        grid.tag_configure("stripe", background="#F2F8F7")
        for idx, row in enumerate(rows[1:]):
            grid.insert("", "end", values=row, tags=("stripe",) if idx % 2 else ())
        grid.grid(row=0, column=0, sticky="nsew")
        for side, axis, view in (("horizontal", "x", grid.xview), ("vertical", "y", grid.yview)):
            bar = ttk.Scrollbar(frame, orient=side, command=view)
            bar.grid(row=int(axis == "x"), column=int(axis == "y"),
                     sticky="ew" if axis == "x" else "ns")
            def update_scroll(first, last, widget=bar):
                widget.set(first, last)
                if float(first) == 0 and float(last) == 1:
                    widget.grid_remove()
                else:
                    widget.grid()
            grid.configure(**{axis + "scrollcommand": update_scroll})
        frame.columnconfigure(0, weight=1)
        frame.rowconfigure(0, weight=1)
        frame.grid_propagate(False)
        frame.configure(width=width, height=78 + min(7, len(rows)-1)*28)
        frame.report_table = True
        def copy_table() -> None:
            self.root.clipboard_clear()
            self.root.clipboard_append("\n".join("\t".join(row) for row in rows))
        def export_table() -> None:
            import csv
            import io
            buf = io.StringIO(newline="")
            csv.writer(buf, delimiter="\t").writerows(rows)
            self._export(".xlsx", buf.getvalue())
        actions = tk.Frame(frame, bg=CARD)
        actions.grid(row=2, column=0, sticky="w")
        for label, action in (("复制表格", copy_table), ("导出 Excel", export_table)):
            tk.Button(actions, text=label, command=action, relief="flat",
                      font=FONT_SMALL, bg=BLUE_BG, fg=INK).pack(side="left", padx=3)
        self.text.window_create("end", window=frame)
        self.text.insert("end", "\n", "agent")

    def _reply_actions(self, content: str) -> None:
        # 所有消息共用几组点击事件，翻页时只需释放当前页的原文。
        t = self.text
        if not hasattr(self, "_reply_texts"):
            self._reply_texts = []
            for action in ("copy", "quote", "word", "web"):
                t.tag_configure(action, font=FONT_SMALL, foreground=MUTED, spacing3=8)
                t.tag_bind(action, "<Enter>", lambda e: t.configure(cursor="hand2"))
                t.tag_bind(action, "<Leave>", lambda e: t.configure(cursor="xterm"))
                t.tag_bind(action, "<Button-1>", lambda e, key=action: self._reply_click(e, key))
            t.tag_raise("sel")
        ref = "reply_%d" % len(self._reply_texts)
        self._reply_texts.append(content)
        for action, label in (("copy", "复制回复"), ("quote", "引用"),
                              ("word", "保存为 Word"), ("web", "网页预览")):
            t.insert("end", "  ", "hint")
            t.insert("end", label, ("hint", action, ref))
        t.insert("end", "\n", "hint")

    def _reply_click(self, event: Any, action: str) -> str:
        tags = self.text.tag_names("@%d,%d" % (event.x, event.y))
        ref = next((name for name in tags if name.startswith("reply_")), None)
        if not ref:
            return "break"
        content = self._reply_texts[int(ref[6:])]
        if action == "copy":
            self.root.clipboard_clear()
            self.root.clipboard_append(content)
        elif action == "quote":
            quoted = "\n".join("> " + line for line in content.splitlines())
            self.input.insert("end", "\n" + quoted + "\n")
            self.input.see("end")
            self._focus_input()
        elif action == "word":
            self._export(".docx", content)
        elif action == "web":
            self.open_preview(content)
        return "break"

    # ── Markdown 富文本渲染 ─────────────────────────────────
    def _rich_answer(self, content: str, follow: Optional[bool] = None) -> None:
        """把 Markdown 解析成标签和控件；模型输出始终当纯文本处理。"""
        from miniagent.mdblocks import parse_markdown
        t = self.text
        if follow is None:
            follow = not getattr(self, "rendering_page", False) and t.yview()[1] >= 0.99
        t.configure(state="normal")
        try:
            for block in parse_markdown(content):
                self._render_block(block, content)
            if content.strip():
                self._reply_actions(content)
        finally:
            t.configure(state="disabled")
        if follow:
            t.see("end")

    def _render_block(self, block: Dict[str, Any], source: str) -> None:
        from miniagent.mdblocks import plain_inline
        t = self.text
        kind = block.get("type")
        if kind == "heading":
            level = max(1, min(6, int(block.get("level", 1))))
            t.insert("end", plain_inline(block.get("text", "")) + "\n", "h%d" % level)
        elif kind == "paragraph":
            for line in block.get("text", "").split("\n"):
                self._render_inline(line)
                t.insert("end", "\n", "agent")
        elif kind == "code":
            lang = block.get("lang", "")
            text = block.get("text", "")
            if lang == "mermaid":
                self._diagram_card("Mermaid 图表", text, source)
            else:
                self._code_block(lang, text)
        elif kind == "math":
            self._diagram_card("数学公式", block.get("text", ""), source)
        elif kind == "table":
            self._table([block["header"]] + list(block.get("rows") or []), block.get("aligns"))
        elif kind == "list":
            for item in block.get("items") or []:
                level = max(0, min(5, int(item.get("level", 0))))
                li = "li_%d" % level
                if item.get("task") is not None:
                    marker = "☑ " if item["task"] else "☐ "
                elif item.get("ordered"):
                    marker = "%s. " % (item.get("number") or 1)
                else:
                    marker = "• " if level == 0 else "◦ "
                t.insert("end", marker, ("agent", li))
                self._render_inline(item.get("text", ""), ("agent", li))
                t.insert("end", "\n", ("agent", li))
        elif kind == "quote":
            for line in block.get("lines") or []:
                depth = max(1, int(line.get("depth", 1)))
                t.insert("end", "▎ " * depth, ("agent", "quote", "qbar"))
                self._render_inline(line.get("text", ""), ("agent", "quote"))
                t.insert("end", "\n", ("agent", "quote"))
        elif kind == "hr":
            t.insert("end", "─" * 46 + "\n", ("agent", "hr"))
        elif kind == "footnotes":
            t.insert("end", "────────────\n", ("agent", "footnote"))
            for item in block.get("items") or []:
                t.insert("end", "[%s] " % item.get("label", ""), ("agent", "footnote", "f_sup"))
                self._render_inline(item.get("text", ""), ("agent", "footnote"))
                t.insert("end", "\n", ("agent", "footnote"))

    def _render_inline(self, text: str, tags: Any = ("agent",)) -> None:
        from miniagent.mdblocks import parse_inline
        t = self.text
        base = tuple(tags)
        for token in parse_inline(text or ""):
            kind = token[0]
            if kind == "text":
                t.insert("end", token[1], base)
            elif kind == "strong":
                t.insert("end", token[1], base + ("f_b",))
            elif kind == "em":
                t.insert("end", token[1], base + ("f_i",))
            elif kind == "strong_em":
                t.insert("end", token[1], base + ("f_bi",))
            elif kind == "strike":
                t.insert("end", token[1], base + ("strike",))
            elif kind == "code":
                t.insert("end", token[1], base + ("f_code",))
            elif kind == "math":
                t.insert("end", "$" + token[1] + "$", base + ("f_math",))
            elif kind == "link":
                url = token[2]
                label = token[1] or url
                if self._is_web_url(url):
                    t.insert("end", label, base + (self._link_tag(url),))
                else:
                    t.insert("end", label, base)
            elif kind == "autolink":
                t.insert("end", token[1], base + (self._link_tag(token[1]),))
            elif kind == "image":
                label = "［图片：%s］" % (token[1] or "查看")
                if self._is_web_url(token[2]):
                    t.insert("end", label, base + (self._link_tag(token[2]),))
                else:
                    t.insert("end", label, base)
            elif kind == "footnote":
                t.insert("end", "[%s]" % token[1], base + ("f_sup",))

    def _code_block(self, lang: str, text: str) -> None:
        from miniagent.mdblocks import highlight_code_line
        t = self.text
        lines = text.split("\n")
        limit = 400
        if lang:
            t.insert("end", " " + lang.upper() + "\n", "code_label")
        for line in lines[:limit]:
            if lang:
                for piece, kind in highlight_code_line(line, lang):
                    tags = ("agent", "codeblock")
                    if kind != "plain":
                        tags += ("tok_" + kind,)
                    t.insert("end", piece, tags)
            else:
                t.insert("end", line, ("agent", "codeblock"))
            t.insert("end", "\n", ("agent", "codeblock"))
        if len(lines) > limit:
            t.insert("end", "… 其余 %d 行省略，可复制或在网页预览里查看\n"
                     % (len(lines) - limit), "code_label")
        t.insert("end", "\n", "agent")

    def _diagram_card(self, title: str, text: str, source: str) -> None:
        panel = tk.Frame(self.text, bg="#F3F8F8", highlightthickness=1, highlightbackground=LINE)
        head = tk.Frame(panel, bg="#F3F8F8")
        head.pack(fill="x")
        tk.Label(head, text=title, font=FONT_SMALL, bg="#F3F8F8", fg=BLUE).pack(
            side="left", padx=8, pady=4)
        tk.Button(head, text="浏览器预览", font=FONT_SMALL, bg=BLUE_BG, fg=INK, relief="flat",
                  cursor="hand2", padx=8,
                  command=lambda: self.open_preview(source)).pack(side="right", padx=6, pady=3)
        def copy_src() -> None:
            self.root.clipboard_clear()
            self.root.clipboard_append(text)
        tk.Button(head, text="复制源码", font=FONT_SMALL, bg="#F3F8F8", fg=MUTED, relief="flat",
                  cursor="hand2", padx=6, command=copy_src).pack(side="right", pady=3)
        body = tk.Label(panel, text=(text[:1200] + ("…" if len(text) > 1200 else "")),
                        justify="left", anchor="w", font=("Consolas", 10),
                        bg="#F4F6F9", fg="#1D2B36", padx=8, pady=6,
                        wraplength=max(300, self.text.winfo_width() - 140))
        body.pack(fill="x", padx=8, pady=(0, 8))
        self._diagram_bodies.append(body)
        self._embed(panel)

    @staticmethod
    def _is_web_url(url: str) -> bool:
        return str(url or "").strip().lower().startswith(("http://", "https://", "mailto:"))

    def _link_tag(self, url: str) -> str:
        tag = self._link_by_url.get(url)
        if tag is None:
            tag = "lnk_%d" % len(self._link_by_url)
            self._link_by_url[url] = tag
            self._link_targets[tag] = url
            t = self.text
            t.tag_configure(tag, foreground="#1177AA", underline=True)
            t.tag_bind(tag, "<Enter>", lambda e: t.configure(cursor="hand2"))
            t.tag_bind(tag, "<Leave>", lambda e: t.configure(cursor="xterm"))
            t.tag_bind(tag, "<Button-1>", lambda e, u=url: self._open_url(u))
            t.tag_raise("sel")
        return tag

    def _open_url(self, url: str) -> str:
        try:
            webbrowser.open(url)
        except Exception as exc:
            write_log("打开链接失败：%s" % exc)
        return "break"

    def open_preview(self, content: str) -> None:
        try:
            from miniagent import mdpreview
            path = mdpreview.write_preview_file(content)
        except Exception as exc:
            write_log("生成预览失败：\n" + traceback.format_exc())
            messagebox.showerror("预览失败", str(exc), parent=self.root)
            return
        try:
            os.startfile(path)
        except Exception:
            webbrowser.open("file:///" + path.replace("\\", "/"))

    # ── 模型思考块（Kimi Code 风格：流式输出 + 可折叠）──
    def _thought_status(self, block: Dict[str, Any], collapsed: bool) -> str:
        if not block.get("closed"):
            return "正在思考…"
        status = "已思考 %d 字" % block.get("chars", 0)
        if block.get("truncated"):
            status += "（仅显示前 8000 字）"
        if collapsed:
            status += " · 点击展开"
        return status

    def _set_thought_head(self, block: Dict[str, Any], collapsed: bool) -> None:
        arrow = "▸" if collapsed else "▾"
        text = "%s %s" % (arrow, self._thought_status(block, collapsed))
        t = self.text
        state = t.cget("state")
        t.configure(state="normal")
        start = block["head_start"]
        t.delete(start, start + " lineend")
        t.insert(start, text, ("agent", "think_head", block["head_tag"]))
        t.configure(state=state)

    def _start_thought(self) -> None:
        t = self.text
        self._thought_count += 1
        idx = self._thought_count
        head_tag = "thh_%d" % idx
        body_tag = "thc_%d" % idx
        state = t.cget("state")
        t.configure(state="normal")
        start = t.index("end-1c")
        t.insert("end", "▾ 正在思考…\n", ("agent", "think_head", head_tag))
        t.tag_config(body_tag, elide=False)
        t.tag_bind(head_tag, "<Enter>", lambda e: t.configure(cursor="hand2"))
        t.tag_bind(head_tag, "<Leave>", lambda e: t.configure(cursor="xterm"))
        block: Dict[str, Any] = {
            "id": idx, "head_tag": head_tag, "body_tag": body_tag, "head_start": start,
            "chars": 0, "truncated": False, "collapsed": False, "closed": False,
        }
        t.tag_bind(head_tag, "<Button-1>", lambda e, b=block: self._toggle_thought(b))
        t.configure(state=state)
        self._thought_block = block
        self._thought_open = True
        self._thought_blocks.append(block)

    def _append_thought(self, chunk: str) -> None:
        chunk = str(chunk or "")
        if not chunk:
            return
        if not self._thought_open or self._thought_block is None:
            self._start_thought()
        block = self._thought_block
        if block is None or block.get("closed"):
            return
        limit = 8000
        if block["chars"] >= limit:
            block["truncated"] = True
            return
        if block["chars"] + len(chunk) > limit:
            chunk = chunk[:limit - block["chars"]]
            block["truncated"] = True
        if not chunk:
            return
        t = self.text
        follow = not getattr(self, "rendering_page", False) and t.yview()[1] >= 0.99
        state = t.cget("state")
        t.configure(state="normal")
        t.insert("end", chunk, ("agent", "think", block["body_tag"]))
        t.configure(state=state)
        block["chars"] += len(chunk)
        if follow:
            t.see("end")

    def _close_thought(self) -> None:
        if not self._thought_open or self._thought_block is None:
            return
        block = self._thought_block
        self._thought_open = False
        block["closed"] = True
        t = self.text
        state = t.cget("state")
        t.configure(state="normal")
        if block["chars"]:
            try:
                tail = t.get("end-2c", "end-1c")
            except Exception:
                tail = "\n"
            if tail != "\n":
                t.insert("end", "\n", ("agent", "think", block["body_tag"]))
        t.configure(state=state)
        # 思考结束后默认折叠，点标题再展开看完整内容。
        block["collapsed"] = True
        try:
            t.tag_configure(block["body_tag"], elide=True)
        except Exception:
            pass
        self._set_thought_head(block, True)

    def _toggle_thought(self, block: Dict[str, Any]) -> str:
        if not block.get("closed"):
            return "break"
        collapsed = not block.get("collapsed")
        block["collapsed"] = collapsed
        try:
            self.text.tag_configure(block["body_tag"], elide=collapsed)
            self._set_thought_head(block, collapsed)
        except Exception:
            pass
        return "break"

    # ── 工具调用卡片（Kimi Code 风格：动作标题 + 命令预览 + 可展开输出）──
    @staticmethod
    def _tool_title(name: str, arguments: Any) -> str:
        text = friendly_tool(name, arguments)
        return text[2:] if text.startswith("正在") else text

    @staticmethod
    def _tool_preview(name: str, arguments: Any) -> str:
        if not isinstance(arguments, dict):
            return ""
        if name == "run_command":
            command = str(arguments.get("command") or "")
            return ("$ " + command) if command else ""
        if name == "python_eval":
            return str(arguments.get("code") or "")
        if name in ("write_file", "create_document"):
            path = str(arguments.get("path") or "")
            content = str(arguments.get("content") or "")
            return (path + ("\n" + content if content else "")).strip()
        if name in ("fetch_url", "web_search"):
            return str(arguments.get("url") or arguments.get("query") or "")
        return ""

    def _tool_card(self, name: str, arguments: Any, risky: bool) -> None:
        wrap = max(240, self.text.winfo_width() - 150)
        card = tk.Frame(self.text, bg="#F7FAFB", highlightthickness=1, highlightbackground=LINE)
        head = tk.Frame(card, bg="#F7FAFB")
        head.pack(fill="x", padx=10, pady=(6, 3))
        status = tk.Label(head, text="◌", font=("Microsoft YaHei", 11, "bold"),
                          bg="#F7FAFB", fg=BLUE)
        status.pack(side="left")
        title = tk.Label(head, text=self._tool_title(name, arguments), font=FONT_BOLD,
                         bg="#F7FAFB", fg=INK, anchor="w", justify="left", wraplength=wrap)
        title.pack(side="left", padx=(6, 8), fill="x", expand=True)
        badge = tk.Label(head, text=name + (" · 需要确认" if risky else ""),
                         font=FONT_SMALL, bg="#F7FAFB", fg=MUTED)
        badge.pack(side="right")
        self._tool_wraps.append(title)
        preview = self._tool_preview(name, arguments)
        if preview:
            if len(preview) > 500:
                preview = preview[:500] + " …"
            cmd = tk.Label(card, text=preview, font=("Consolas", 9), bg="#EEF4F6",
                           fg="#173452", anchor="w", justify="left", padx=8, pady=4,
                           wraplength=wrap)
            cmd.pack(fill="x", padx=10, pady=(0, 5))
            self._tool_wraps.append(cmd)
        item: Dict[str, Any] = {"name": name, "frame": card, "status": status,
                                "title": title, "badge": badge, "done": False}
        self._pending_tools.append(item)
        self._tool_cards.append(item)
        self._embed(card)

    def _finish_tool_card(self, info: Dict[str, Any]) -> bool:
        name = str(info.get("name", "") or "")
        item = None
        for idx, pending in enumerate(self._pending_tools):
            if pending.get("name") == name:
                item = self._pending_tools.pop(idx)
                break
        if item is None:
            return False
        output = str(info.get("output") or "无输出")
        cancelled = output.startswith("用户取消")
        failed = (not cancelled) and (
            output.startswith(("错误：", "异常：", "执行失败", "执行超时", "命令超时",
                               "抓取失败", "搜索失败"))
            or (output.startswith("[退出码 ") and not output.startswith("[退出码 0]")))
        if cancelled:
            item["status"].configure(text="–", fg=MUTED)
            item["title"].configure(text=item["title"].cget("text") + " · 已取消", fg=MUTED)
        elif failed:
            item["status"].configure(text="✗", fg=RED)
        else:
            item["status"].configure(text="✓", fg="#1B7F4B")
        badge_text = name
        if "seconds" in info:
            badge_text += " · %s 秒" % info["seconds"]
        item["badge"].configure(text=badge_text)
        item["done"] = True
        frame = item["frame"]
        bar = tk.Frame(frame, bg="#F7FAFB")
        bar.pack(fill="x", padx=10, pady=(0, 6))
        details = tk.Text(frame, width=56,
                          height=min(10, max(2, 2 + output.count("\n") + len(output) // 60)),
                          wrap="word", font=("Consolas", 9), relief="flat", bd=0,
                          bg="#EDF3F5", fg="#173452", padx=8, pady=5, highlightthickness=0)
        details.insert("end", output[:32000])
        if len(output) > 32000:
            details.insert("end", "\n… 仅展示前 32000 个字符")
        details.configure(state="disabled")

        def toggle() -> None:
            if details.winfo_manager():
                details.pack_forget()
                toggle_btn.configure(text="查看输出 · %d 字符" % len(output))
            else:
                details.pack(fill="x", padx=10, pady=(0, 8))
                toggle_btn.configure(text="收起输出")

        toggle_btn = tk.Button(bar, text="查看输出 · %d 字符" % len(output), font=FONT_SMALL,
                               bg="#E8F1F3", fg="#12665F", relief="flat", cursor="hand2",
                               padx=8, pady=2, command=toggle)
        toggle_btn.pack(side="left")
        path = info.get("document")
        if path and os.path.splitext(path)[1].lower() in (".docx", ".xlsx"):
            def reveal() -> None:
                try:
                    os.startfile(os.path.dirname(path))
                except OSError as exc:
                    messagebox.showerror("无法打开目录", str(exc), parent=self.root)
            tk.Button(bar, text="打开所在目录", command=reveal, relief="flat", cursor="hand2",
                      bg="#E8F1F3", fg=BLUE, font=FONT_SMALL, padx=8, pady=2).pack(
                          side="left", padx=(6, 0))
        item["result_frame"] = bar
        item["details"] = details
        item["toggle"] = toggle_btn
        if not self.rendering_page and self.text.yview()[1] >= 0.99:
            self.text.see("end")
        return True

    def _cancel_pending_tools(self) -> None:
        for item in self._pending_tools:
            try:
                if not item.get("done"):
                    item["status"].configure(text="–", fg=MUTED)
                    item["badge"].configure(text=item["name"] + " · 未完成")
            except Exception:
                pass
        self._pending_tools = []

    def _close_answer(self, final: str = "") -> None:
        if self.answer_started:
            # 流式期间只追加，结束时一次性排版当前段，避免逐字重绘历史。
            t = self.text
            follow = t.yview()[1] >= 0.99
            raw = t.get("reply_start", "end-1c")
            t.configure(state="normal")
            t.delete("reply_start", "end-1c")
            t.mark_unset("reply_start")
            t.configure(state="disabled")
            self.answer_started = False
            self._rich_answer(final or raw, follow)

    def _tool_result(self, info: Dict[str, Any]) -> None:
        output = str(info.get("output") or "无输出")
        title = "查看结果 · " + _brief(output, 44)
        if "seconds" in info:
            title += "   %s 秒" % info["seconds"]
        panel = tk.Frame(self.text, bg=BLUE_BG)
        def toggle() -> None:
            if details.winfo_manager():
                details.pack_forget()
                button.configure(text="＋ " + title)
            else:
                if not details.get("1.0", "end-1c"):
                    details.configure(state="normal")
                    details.insert("end", output[:32000])
                    if len(output) > 32000:
                        details.insert("end", "\n仅展示前 32000 个字符")
                    details.configure(state="disabled")
                details.pack(fill="x", padx=6, pady=5)
                button.configure(text="－ 收起结果")
        button = tk.Button(panel, text="＋ " + title, command=toggle, font=FONT_SMALL,
                           anchor="w", relief="flat", bg=BLUE_BG, fg="#12665F",
                           padx=10, pady=5, wraplength=max(260, self.text.winfo_width()-90))
        button.pack(fill="x")
        details = tk.Text(panel, height=min(8, 2 + len(output)//55 + output.count("\n")),
                          width=46, wrap="char", font=FONT_SMALL, relief="flat",
                          state="disabled", bg=CARD, fg=INK)
        path = info.get("document")
        if path and os.path.splitext(path)[1].lower() in (".docx", ".xlsx"):
            def reveal() -> None:
                try:
                    os.startfile(os.path.dirname(path))
                except OSError as exc:
                    messagebox.showerror("无法打开目录", str(exc), parent=self.root)
            tk.Button(panel, text="打开所在目录", command=reveal, relief="flat", cursor="hand2",
                      bg=BLUE_BG, fg=BLUE, font=FONT_BOLD).pack(anchor="w")
        self._embed(panel)

    # ── 事件渲染 ──
    def _render(self, kind: str, data: Any) -> None:
        if kind == "model_usage":
            self._refresh_usage(*data)
            return
        if kind == "context_usage":
            self.last_usage = data
            return
        if kind == "doc_ready":
            info = data if isinstance(data, dict) else {}
            item = info.get("info") or {}
            name = os.path.basename(str(info.get("path") or "")) or str(item.get("filename") or "文档")
            fid = str(item.get("id") or "")
            if fid and info.get("sid") == self.current_sid:
                self.doc_attachments.append({
                    "file_id": fid, "name": name, "path": str(info.get("path") or ""),
                    "purpose": str(item.get("purpose") or ""),
                    "expires": item.get("expires_at") or time.time() + 86400,
                })
                self._refresh_attachments()
                self._append_hint("文档已解析好（云端保留 24 小时）：" + name)
            elif fid:
                self._release_docs([fid])
            return
        if kind == "doc_error":
            info = data if isinstance(data, dict) else {}
            name = os.path.basename(str(info.get("path") or "")) or "文档"
            messagebox.showerror("添加文档失败", "%s：%s" % (name, info.get("message", "")),
                                 parent=self.root)
            return
        if kind == "doc_upload_done":
            self.doc_uploading = max(0, self.doc_uploading - 1)
            if not self.doc_uploading and not self.busy:
                self._set_status("")
            return
        if kind == "balance":
            info = data if isinstance(data, dict) else {}
            if info.get("ok"):
                bal = info.get("data") or {}
                symbol = "¥" if bal.get("currency") == "CNY" else "$"
                text = "余额：%s%s" % (symbol, bal.get("total") or "0")
                if not bal.get("is_available"):
                    text += "（余额不足）"
                self.balance_var.set(text)
                self.balance_label.configure(
                    fg=RED if not bal.get("is_available") else SIDE_DIM)
            else:
                msg = str(info.get("message") or "查询失败")
                self.balance_var.set("余额：查询失败，点击重试")
                self.balance_label.configure(fg=SIDE_DIM)
                if info.get("manual"):
                    messagebox.showerror("查询余额失败", msg, parent=self.root)
            return
        if kind == "title":
            title = " ".join(str(data or "").split()).strip()[:40]
            if title and self.current_sid:
                db.rename_session(self.current_sid, title)
                self._refresh_sessions()
        elif kind == "thought_delta":
            self._append_thought(str(data or ""))
        elif kind == "delta":
            chunk = str(data or "")
            if not chunk:
                return
            self._close_thought()
            if not self.answer_started:
                self._insert("MiniAgent\n", "agent_label")
                self.text.mark_set("reply_start", "end-1c")
                self.text.mark_gravity("reply_start", "left")
                self.answer_started = True
            self._insert(chunk, "agent")
            self.answer_buf.append(chunk)
        elif kind == "thought":
            self._append_thought(str(data or ""))
            self._close_thought()
        elif kind == "trajectory":
            self._append_hint("· 思考：" + _brief(data, 200))
        elif kind == "step":
            info = data if isinstance(data, dict) else {}
            self.current_step = int(info.get("step", 1) or 1)
            self.step_max = int(info.get("max", 1) or 1)
            self._set_status("正在处理 · 第 %d / %d 步" % (self.current_step, self.step_max))
        elif kind == "draft":
            self._close_thought()
            self._set_status("正在根据文件生成正文…")
            self._append_hint("正在整理已读取的材料，生成 " + data["path"])
        elif kind == "tool_call":
            info = data if isinstance(data, dict) else {}
            self._close_answer()
            self._close_thought()
            name = str(info.get("name", "") or "")
            self._tool_card(name, info.get("arguments"), bool(info.get("risky")))
        elif kind == "tool_result":
            info = data if isinstance(data, dict) else {}
            if not self._finish_tool_card(info):
                self._tool_result(info)
        elif kind == "error":
            self._close_answer()
            self._close_thought()
            self._cancel_pending_tools()
            provider = str(self.rt.cfg.get("provider", "") or "")
            info = humanize_error(data, provider)
            self._insert("出了问题 · %s\n" % info["title"], "error_title")
            self._insert("%s\n下一步：%s\n"
                         % (info["detail"], _next_action(info.get("action", ""))),
                         "error_body")
            btn = tk.Button(self.text, text="去设置", font=FONT_SMALL, bg=CARD,
                            fg=BLUE, relief="solid", bd=1,
                            command=self.open_settings)
            self._embed(btn)
            self.error_shown = True
            write_log("对话报错：%s | 原始：%s" % (info["title"], info["raw"]))
        elif kind == "stopped":
            self._close_answer()
            self._close_thought()
            self._cancel_pending_tools()
            self.answer_buf = []
            self._append_hint("任务已停止，已完成的操作保留。")
        elif kind == "final":
            self._close_thought()
            # 等同一任务的 worker_done 再解锁，防止旧任务误结束下一轮。
            self.pending_final = str(data or "")
        elif kind == "worker_done":
            self._close_thought()
            self._cancel_pending_tools()
            self._finish_answer(self.pending_final)

    def _finish_answer(self, final: str) -> None:
        if not self.busy:
            return
        self._close_thought()
        if final and not self.error_shown:
            self.last_reply = final
        if self.answer_started:
            self._close_answer(final)
        elif final and not self.error_shown:
            self._insert("MiniAgent\n", "agent_label")
            self._rich_answer(final)
        if self.current_sid and not self.error_shown:
            answer = (final or "").strip() or "".join(self.answer_buf).strip()
            if answer:
                last = self.rt.memory._messages[-1:] or [{}]
                protocol = last[0].get("protocol") if last[0].get("role") == "assistant" else None
                try:
                    db.add_message(self.current_sid, "assistant", answer,
                                   {"protocol": protocol} if protocol else None)
                    self.page_count += 1
                    self._refresh_sessions()
                except Exception as exc:
                    messagebox.showerror(APP_TITLE, "回复未能保存，请复制留存。%s" % exc, parent=self.root)
        if self.page_count > PAGE_SIZE:
            self.latest_size = self.page_count
        if self.current_sid:
            self._sync_memory(self.current_sid)
        self.answer_buf = []
        self.busy = False
        self.model_box.configure(state="readonly")
        self.effort_box.configure(state="readonly")
        self.perm_box.configure(state="readonly")
        self.send_button.configure(text="发送", command=self.send, state="normal", bg=BLUE)
        self._set_status("")

    def _set_status(self, extra: str) -> None:
        cfg = self.rt.cfg
        provider = str(cfg.get("provider", "") or "")
        model = str(cfg.get("model", "") or "未设置")
        text = "当前：%s · %s" % (_provider_label(provider), model)
        if extra:
            text += " · " + extra
        self.status_var.set(extra or ("离线演示 · 未连接模型" if provider == "mock" else text))

    def refresh_balance(self, manual: bool = False) -> None:
        """后台查询 DeepSeek 账户余额；失败不打扰，点击可手动重查。"""
        try:
            configured = bool(deepseek_api.deepseek_root(self.rt.cfg))
        except Exception:
            configured = False
        if not configured:
            self.balance_var.set("余额：未配置 DeepSeek")
            self.balance_label.configure(fg=SIDE_DIM)
            if manual:
                self._set_status("需要先在左下角「设置」里填好 DeepSeek API Key")
            return
        self.balance_var.set("余额：查询中…")

        def work() -> None:
            try:
                data = deepseek_api.get_balance(self.rt.cfg)
                self.events.put(("balance", {"ok": True, "data": data, "manual": manual}))
            except Exception as exc:
                self.events.put(("balance", {"ok": False, "message": str(exc), "manual": manual}))

        threading.Thread(target=work, daemon=True).start()

    # ── 模型目录 / 模式下拉 ──────────────────────────────────
    def _refresh_pickers(self) -> None:
        try:
            cat = self.rt.model_catalog()
            labels = ["离线演示" if m.get("provider") == "mock" else
                      (m["label"] or m["model"]) for m in cat["models"]]
            self.model_box["values"] = labels
            self._model_ids = [m["id"] for m in cat["models"]]
            cur = cat["active_model"]
            if cur in self._model_ids:
                self.model_box.current(self._model_ids.index(cur))
            else:
                self.model_var.set("")
            labels = [label for label, _ in EFFORT_CHOICES]
            codes = [code for _, code in EFFORT_CHOICES]
            self.effort_box["values"] = labels
            cur = str(self.rt.cfg.get("reasoning_effort", "") or "").strip().lower()
            if cur in ("", "default", "medium", "xhigh"):
                cur = "high"
            elif cur == "off":
                cur = "none"
            self.effort_var.set(labels[codes.index(cur)] if cur in codes else labels[1])
        except Exception as exc:
            write_log("刷新模型下拉失败：%s" % exc)

    def _on_model_pick(self, event: Any = None) -> None:
        try:
            idx = self.model_box.current()
            if idx < 0:
                return
            mid = self._model_ids[idx]
        except (ValueError, IndexError, AttributeError):
            return
        result = self.rt.use_model(mid)
        if result.get("ok"):
            self._wire_agent()
            self._set_status("")
            self._append_hint(result["message"])
            self.refresh_balance()
        else:
            messagebox.showwarning("切换失败", str(result.get("message", "")), parent=self.root)
        self._refresh_pickers()

    def _on_effort_pick(self, event: Any = None) -> None:
        try:
            idx = list(self.effort_box["values"]).index(self.effort_var.get())
            code = EFFORT_CHOICES[idx][1]
        except (ValueError, IndexError, AttributeError):
            return
        self.rt.cfg.set("reasoning_effort", code)
        try:
            self.rt.cfg.save(self.rt.config_path)
        except Exception as exc:
            write_log("保存思考等级失败：%s" % exc)
        self._append_hint("思考等级已设为「%s」" % self.effort_var.get().replace("思考·", ""))

    def _set_permission_ui(self) -> None:
        labels = [label for label, _ in PERMISSION_MODES]
        codes = [code for _, code in PERMISSION_MODES]
        self.perm_box["values"] = labels
        cur = getattr(self, "permission_mode", "ask")
        self.perm_var.set(labels[codes.index(cur)] if cur in codes else labels[0])

    def _on_permission_pick(self, event: Any = None) -> None:
        try:
            idx = list(self.perm_box["values"]).index(self.perm_var.get())
            code = PERMISSION_MODES[idx][1]
        except (ValueError, IndexError, AttributeError):
            return
        self.permission_mode = code
        self.rt.cfg.set("permission_mode", code)
        try:
            self.rt.cfg.save(self.rt.config_path)
        except Exception as exc:
            write_log("保存权限模式失败：%s" % exc)

    # ── 输入与后台对话 ──
    def _on_return(self, event: Any) -> Any:
        # Shift+Enter 换行；单独 Enter 发送。
        if getattr(event, "state", 0) & 0x0001:
            return None
        self.send()
        return "break"

    def _paste_image(self, event: Any = None) -> Any:
        """Ctrl+V：剪贴板里有图片就转成附件，否则交给输入框默认粘贴文字。"""
        if not self.current_sid:
            return None
        if self.busy:
            return None
        try:
            from miniagent import winclipboard
            bmp = winclipboard.clipboard_image_bmp()
        except Exception as exc:
            write_log("读取剪贴板图片失败：%s" % exc)
            bmp = None
        if not bmp:
            return None
        if len(self.attachments) >= attachments.MAX_IMAGES:
            messagebox.showinfo(APP_TITLE, "一条消息最多添加 %d 张图片。" % attachments.MAX_IMAGES,
                                parent=self.root)
            return "break"
        try:
            item = attachments.save_bmp_bytes(self.current_sid, bmp, "剪贴板图片")
        except Exception as exc:
            messagebox.showerror("粘贴图片失败", str(exc), parent=self.root)
            return "break"
        self.attachments.append(item)
        self._refresh_attachments()
        return "break"

    def send(self, content: Optional[str] = None) -> None:
        if self.closing:
            return
        if content is None:
            if self.slash_menu.accept():
                return
            content = self.input.get("1.0", "end").strip()
            if not self.busy and not self.doc_uploading:
                content = self.slash_menu.inline(content)
        content = str(content or "").strip()
        pending = list(self.attachments)
        docs = list(self.doc_attachments)
        if not content and not pending and not docs:
            return
        if self.busy:
            messagebox.showinfo(APP_TITLE, "正在回复中，等这一句说完再发。",
                                parent=self.root)
            return
        if self.doc_uploading:
            messagebox.showinfo(APP_TITLE, "文档还在上传解析，等解析完成再发送。", parent=self.root)
            return
        if not os.path.isdir(self.rt.cfg.get("workspace", ".")):
            messagebox.showinfo(APP_TITLE, "工作目录不存在，请切换到可用目录。", parent=self.root)
            return
        if not content:
            content = "请看附件" if (pending or docs) else ""
        from miniagent.context_panel import auto_compact, dismiss
        dismiss(self)
        try:
            auto_compact(self)
        except Exception as exc:
            return messagebox.showerror("上下文整理失败", str(exc), parent=self.root)
        self.slash_menu.hide()
        self.last_usage = None
        names = [item["name"] for item in pending]
        store_text = attachments.add_markers(content, names) if names else content
        if docs:
            store_text = attachments.add_doc_markers(store_text, docs)
        agent_content = attachments.add_doc_markers(content, docs) if docs else content
        if not self.current_sid:
            return messagebox.showerror(APP_TITLE, "无法保存消息，请先创建会话。", parent=self.root)
        if self.page_index or self.page_count >= PAGE_SIZE:
            self.latest_size = PAGE_SIZE
            self._show_page(0)
        meta = {"images": names} if names else {}
        if docs:
            meta["uploads"] = [d["file_id"] for d in docs]
            meta["expires"] = min(d["expires"] for d in docs)
            if meta["expires"] <= time.time():
                return messagebox.showerror(APP_TITLE, "文档已过期，请移除后重新添加。", parent=self.root)
        try:
            db.add_message(self.current_sid, "user", store_text, meta)
        except Exception as exc:
            return messagebox.showerror(APP_TITLE, "消息保存失败，尚未发送。%s" % exc, parent=self.root)
        if not self.page_count:
            self._clear_view()
        self.text.see("end")
        self.input.delete("1.0", "end")
        self.slash_menu.sync_chips(self.rt.memory.chosen)
        self.attachments = []
        self.doc_attachments = []
        self._refresh_attachments()
        self._append_user(store_text)
        first_turn = self.page_count == 0
        if first_turn:
            db.rename_session(self.current_sid, content[:24])
            self._refresh_sessions()
        self.page_count += 1
        self.pending_final = ""
        self.stop_requested.clear()
        self.model_box.configure(state="disabled")
        self.effort_box.configure(state="disabled")
        self.perm_box.configure(state="disabled")
        self.send_button.configure(text="停止", command=self.stop, bg="#AE423C")
        self.busy = True
        self.answer_buf = []
        self.answer_started = False
        self.error_shown = False
        self.current_step = 0
        self.step_max = 0
        plan = self.plan_mode.get()
        if plan and docs:
            plan = False
            self._append_hint("带文档的消息直接执行，不经过计划模式。")
        elif plan and pending:
            plan = False
            self._append_hint("带图片的消息直接执行，不经过计划模式。")
        image_paths = [item["path"] for item in pending]
        self._set_status("正在生成计划…" if plan else "正在回复…")
        threading.Thread(target=self._chat_worker, args=(agent_content, plan, image_paths, first_turn),
                         daemon=True).start()

    def stop(self) -> None:
        # 已启动的外部命令可能仍在写文件，等它返回再结束任务。
        self.stop_requested.set()
        self.send_button.configure(text="停止中", state="disabled")
        self._set_status("正在等待当前操作结束")
        for rec in self.pending_confirms:
            rec["allow"] = False
            rec["event"].set()

    def _chat_worker(self, content: str, plan: bool = False,
                     image_paths: Optional[List[str]] = None,
                     want_title: bool = False) -> None:
        try:
            agent = self.rt.agent
            if agent is None:
                raise RuntimeError("运行时还没准备好")
            with usage.track(self.events, self.current_sid):
                if plan:
                    agent.run_reviewed_plan(
                        content, lambda text: self._ask(text, "plan", plan=True),
                        self.stop_requested.is_set)
                    return
                urls = [attachments.image_data_url(path) for path in (image_paths or [])]
                agent.chat(content, stream=bool(self.rt.cfg.get("stream", True)),
                           cancelled=self.stop_requested.is_set, images=urls or None,
                           want_title=bool(want_title))
        except Exception as exc:
            write_log("对话线程异常：\n" + traceback.format_exc())
            self.events.put(("error", str(exc)))
        finally:
            self.events.put(("worker_done", None))

    def clear_chat(self) -> None:
        if self.busy:
            messagebox.showinfo(APP_TITLE, "正在回复中，等一下再清空。",
                                parent=self.root)
            return
        self.session_grants.clear()
        if self.current_sid:
            self._release_docs(db.clear_messages(self.current_sid))
            self._refresh_usage(self.current_sid)
            self.last_reply = ""
            self._sync_memory(self.current_sid)
        self.page_index = self.page_count = 0
        self.latest_size = PAGE_SIZE
        self.history_bar.grid_remove()
        self._clear_view()
        self._build_welcome()
        self._append_hint("当前会话已清空，可以重新开始。")
        self._refresh_sessions()

    # ── 主线程轮询 ──
    def _poll(self) -> None:
        if self.closing:
            return
        try:
            chunks = []
            for _ in range(300):
                try:
                    item = self.events.get_nowait()
                except queue.Empty:
                    break
                if item[0] == "delta":
                    chunks.append(str(item[1] or ""))
                    continue
                if chunks:
                    self._handle(("delta", "".join(chunks)))
                    chunks.clear()
                self._handle(item)
            if chunks:
                self._handle(("delta", "".join(chunks)))
        except Exception:
            write_log("界面刷新异常：\n" + traceback.format_exc())
        if not self.closing:
            self.root.after(POLL_MS, self._poll)

    def _handle(self, item: Any) -> None:
        if not isinstance(item, tuple) or len(item) != 2:
            return
        kind, data = item
        if kind == "confirm":
            self._open_confirm(data if isinstance(data, dict) else {})
            return
        if self.closing:
            return
        try:
            self._render(str(kind), data)
        except Exception:
            write_log("渲染事件异常：\n" + traceback.format_exc())

    # ── 危险操作确认：worker 只等 Event，绝不默认放行 ──
    def _wire_agent(self) -> None:
        agent = self.rt.agent
        if agent is None:
            raise RuntimeError("运行时没有 Agent")
        self.refresh_context()
        agent.on_event = self._on_event_from_worker
        agent.confirm = self._confirm_from_worker
        self.session_grants.clear()
        agent.permission_check = self._needs_approval
        # 桌面端禁止全局自动放行，只有相同联网请求可以在会话内复用许可。
        agent.auto_confirm = False

    def _on_event_from_worker(self, kind: str, data: Any) -> None:
        self.events.put((str(kind), data))

    def _grant_key(self, tool: Any, arguments: Any) -> str:
        if tool.source != "builtin" or tool.name not in ("fetch_url", "web_search") or tool.risky:
            return ""
        return json.dumps([tool.name, arguments], sort_keys=True, ensure_ascii=False)

    @staticmethod
    def _sensitive_arguments(arguments: Any) -> bool:
        """参数里出现 .env、SSH 私钥、证书私钥等敏感文件（按 Kimi Code 的敏感规则）。"""
        def values(v: Any):
            if isinstance(v, str):
                yield v
            elif isinstance(v, dict):
                for item in v.values():
                    for x in values(item):
                        yield x
            elif isinstance(v, (list, tuple)):
                for item in v:
                    for x in values(item):
                        yield x

        for raw in values(arguments):
            low = raw.replace("\\", "/").lower()
            if re.search(r"(^|[/\s\"'=])\.env(\.|$|[\s\"'/])", low):
                return True
            parts = low.split("/")
            if ".ssh" in parts or "id_rsa" in parts or "id_dsa" in parts or \
                    "id_ecdsa" in parts or "id_ed25519" in parts:
                return True
            if re.search(r"\.(pem|key)(\b|[^a-z0-9])", low):
                return True
            if any(token in parts for token in ("id_rsa", "id_ed25519", "id_dsa", "id_ecdsa")):
                return True
        return False

    @staticmethod
    def _dangerous_command(arguments: Any) -> bool:
        """必要时询问模式下仍要确认的危险命令（内置硬拦截的除外）。"""
        if not isinstance(arguments, dict):
            return False
        low = str(arguments.get("command") or "").lower()
        if not low:
            return False
        from miniagent.builtin import BLOCKED_COMMAND_PATTERNS
        for pat in BLOCKED_COMMAND_PATTERNS:
            if re.search(pat, low):
                return False  # 这些由内置规则直接拦截，不会再执行
        return any(re.search(pat, low) for pat in _DANGEROUS_COMMAND_PATTERNS)

    def _needs_approval(self, tool: Any, arguments: Any, required: bool) -> bool:
        mode = getattr(self, "permission_mode", "ask")
        if mode == "never":
            return False
        if mode == "auto":
            # 必要时询问：普通调用自动放行，敏感文件与危险命令仍要确认。
            if self._sensitive_arguments(arguments):
                return True
            if tool.name == "run_command" and self._dangerous_command(arguments):
                return True
            return False
        # 每次询问：只读操作自动放行，写文件/执行/联网/插件仍需确认。
        if tool.source != "builtin" or required:
            return True
        if tool.name in _READ_ONLY_TOOLS:
            return False
        key = self._grant_key(tool, arguments)
        if key:
            return key not in self.session_grants
        return True

    def _confirm_from_worker(self, tool: Any, arguments: Any) -> bool:
        if self.stop_requested.is_set():
            return False
        key = self._grant_key(tool, arguments)
        if tool.name in self.rt.agent.confirm_tools:
            key = ""
        text = "%s\n工具：%s\n工作目录：%s\n\n%s" % (
            friendly_tool(tool.name, arguments), tool.name, self.rt.cfg.get("workspace", "."),
            json.dumps(arguments, ensure_ascii=False, indent=2))
        if tool.name == "create_document" and tool.source == "builtin":
            path = os.path.abspath(os.path.join(self.rt.cfg.get("workspace", "."), arguments["path"]))
            text = "新建文件（不会覆盖已有文件）\n%s\n\n内容预览\n%s" % (path, arguments["content"])
        if tool.name in ("read_file", "grep_text"):
            text += "\n\n读取的内容可能随对话发送给当前模型。"
        return self._ask(text, tool.name, key)

    def _ask(self, text: str, name: str, key: str = "", plan: bool = False) -> bool:
        rec = {"event": threading.Event(), "allow": False, "can_remember": bool(key)}
        if plan:
            rec.update(title="确认任务计划", accept="执行计划")
        try:
            self.events.put(("confirm", {"record": rec, "text": text, "name": name}))
            answered = rec["event"].wait(CONFIRM_TIMEOUT)
            allowed = answered and not self.stop_requested.is_set() and bool(rec.get("allow"))
            if allowed and key and rec.get("remember"):
                self.session_grants.add(key)
            if not allowed:
                write_log("危险操作被拒绝或超时：%s" % name)
            return allowed
        except Exception:
            write_log("确认回调异常，按拒绝处理：\n" + traceback.format_exc())
            return False

    def _open_confirm(self, data: Dict[str, Any]) -> None:
        rec = data.get("record")
        if not isinstance(rec, dict):
            return
        if self.stop_requested.is_set():
            rec["event"].set()
            return
        self.pending_confirms.append(rec)
        if self._dialog_alive():
            # 同时只允许一个确认框；后来的直接拒绝，避免堆积
            rec["allow"] = False
            rec["event"].set()
            return
        try:
            self.confirm_dialog = ConfirmDialog(
                self.root, rec, str(data.get("text", "") or ""), self._confirm_done)
            self.confirm_dialog.lift()
            self.confirm_dialog.focus_force()
        except Exception:
            write_log("确认框创建失败，按拒绝处理：\n" + traceback.format_exc())
            rec["allow"] = False
            rec["event"].set()

    def _dialog_alive(self) -> bool:
        dlg = self.confirm_dialog
        if dlg is None:
            return False
        try:
            return bool(dlg.winfo_exists())
        except Exception:
            return False

    def _confirm_done(self, rec: Dict[str, Any]) -> None:
        self.confirm_dialog = None
        try:
            self.pending_confirms.remove(rec)
        except ValueError:
            pass

    # ── 插件面板 ──
    def open_plugins(self) -> None:
        try:
            win = tk.Toplevel(self.root)
            win.title("插件面板")
            win.geometry("660x460")
            win.configure(bg=BG)
            tk.Label(win, text="插件", font=FONT_TITLE, bg=BG, fg=INK,
                     anchor="w").pack(fill="x", padx=18, pady=(16, 4))
            tk.Label(win, text="把 .py 放进 plugins/ 目录即可扩展工具；"
                               "点「禁用」可临时停用，重载后生效。",
                     font=FONT_SMALL, bg=BG, fg=MUTED,
                     anchor="w").pack(fill="x", padx=18, pady=(0, 8))

            body = tk.Frame(win, bg=BG)
            body.pack(fill="both", expand=True, padx=18, pady=4)
            scroll = tk.Scrollbar(body, orient="vertical")
            scroll.pack(side="right", fill="y")
            holder = tk.Frame(body, bg=BG)
            holder.pack(side="left", fill="both", expand=True)

            def refresh() -> None:
                for child in holder.winfo_children():
                    child.destroy()
                pm = getattr(self.rt, "plugins", None)
                if pm is None:
                    tk.Label(holder, text="（当前运行时没有插件管理器）",
                             font=FONT_SMALL, bg=BG, fg=MUTED,
                             anchor="w").pack(fill="x", pady=6)
                    return
                items = list(getattr(pm, "loaded", []))
                for p in getattr(pm, "available", []):
                    if p.name not in [x.name for x in items]:
                        items.append(p)
                if not items:
                    tk.Label(holder, text="（没有插件。把 .py 放进 plugins/ 目录即可扩展工具。）",
                             font=FONT_SMALL, bg=BG, fg=MUTED,
                             anchor="w").pack(fill="x", pady=6)
                    return
                for p in items:
                    row = tk.Frame(holder, bg=CARD)
                    row.pack(fill="x", pady=3)
                    off = bool(getattr(pm, "is_disabled", lambda _n: False)(p.name))
                    if off:
                        status, color = "已禁用", MUTED
                    elif p.ok:
                        status, color = "正常", BLUE
                    else:
                        status, color = "失败", RED
                    tk.Label(row, text=p.name, font=FONT_BOLD, bg=CARD, fg=INK,
                             anchor="w", width=16).pack(side="left", padx=(12, 0),
                                                      pady=8)
                    tk.Label(row, text=status, font=FONT_SMALL, bg=CARD, fg=color,
                             anchor="w", width=6).pack(side="left")
                    detail = (", ".join(p.tools) if p.ok else (p.error or ""))[:80]
                    tk.Label(row, text=detail, font=FONT_SMALL, bg=CARD, fg=MUTED,
                             anchor="w").pack(side="left", fill="x", expand=True)
                    tk.Button(row, text="启用" if off else "禁用",
                              font=FONT_SMALL, bg=BG, fg=INK,
                              relief="flat", bd=0, cursor="hand2", padx=10, pady=4,
                              command=lambda n=p.name: self._toggle_plugin(n, refresh)
                              ).pack(side="right", padx=10)

            def do_reload() -> None:
                try:
                    msg = self.rt.reload_extensions()
                except Exception as exc:
                    write_log("重载插件失败：%s" % exc)
                    msg = "重载失败：%s" % exc
                refresh()
                tk.Label(holder, text=msg, font=FONT_SMALL, bg=BG, fg=MUTED,
                         anchor="w").pack(fill="x", pady=(8, 0))

            refresh()
            tk.Button(win, text="重新加载插件", font=FONT_SMALL, bg=BLUE, fg="#FFFFFF",
                      relief="flat", bd=0, cursor="hand2", padx=12, pady=6,
                      command=do_reload).pack(pady=12)
        except Exception:
            _fatal("插件面板打不开", traceback.format_exc())

    def _toggle_plugin(self, name: str, refresh: Any) -> None:
        try:
            pm = getattr(self.rt, "plugins", None)
            if pm is None or not hasattr(pm, "toggle"):
                return
            pm.toggle(name)
            self.rt.reload_extensions()
        except Exception as exc:
            write_log("切换插件失败：%s" % exc)
        try:
            refresh()
        except Exception:
            pass

    # ── Trajectory 轨迹面板 ──
    def open_trajectory(self) -> None:
        if not self.current_sid:
            messagebox.showinfo(APP_TITLE, "还没有会话。", parent=self.root)
            return
        try:
            win = tk.Toplevel(self.root)
            win.title("执行轨迹")
            win.geometry("700x460")
            win.configure(bg=BG)
            tk.Label(win, text="当前会话的执行轨迹", font=FONT_TITLE, bg=BG, fg=INK,
                     anchor="w").pack(fill="x", padx=18, pady=(16, 8))
            frame = tk.Frame(win, bg=BG)
            frame.pack(fill="both", expand=True, padx=18, pady=4)
            text = tk.Text(frame, wrap="word", font=FONT_SMALL, bg=CARD, fg=INK,
                           relief="flat", bd=0, padx=12, pady=10)
            text.pack(side="left", fill="both", expand=True)
            scroll = ttk.Scrollbar(frame, orient="vertical", command=text.yview)
            text.configure(yscrollcommand=scroll.set)
            scroll.pack(side="right", fill="y")
            rows = db.list_trace(self.current_sid)
            labels = {"thought": "思考", "plan": "计划", "action": "动作",
                      "observation": "观察", "final": "回答"}
            lines = []
            for i, r in enumerate(rows, 1):
                lines.append("%d. [%s] %s" %
                             (i, labels.get(r["kind"], r["kind"]), r["detail"]))
            text.insert("1.0", "\n".join(lines) if lines else
                        "（还没有轨迹。发送消息后会记录思考、工具调用和观察。）")
            text.configure(state="disabled")

            def do_export() -> None:
                try:
                    path = filedialog.asksaveasfilename(
                        parent=win, title="导出执行轨迹",
                        defaultextension=".txt",
                        initialfile="trajectory_%s.txt" % str(self.current_sid)[:8],
                        filetypes=[("文本文件", "*.txt"), ("所有文件", "*.*")])
                except Exception:
                    return
                if not path:
                    return
                try:
                    with open(path, "w", encoding="utf-8") as f:
                        for i, r in enumerate(rows, 1):
                            f.write("%d. [%s] %s\n" %
                                    (i, labels.get(r["kind"], r["kind"]), r["detail"]))
                    self._append_hint("轨迹已导出：%s" % path)
                except Exception as exc:
                    write_log("导出轨迹失败：%s" % exc)

            tk.Button(win, text="导出轨迹", font=FONT_SMALL, bg=BLUE, fg="#FFFFFF",
                      relief="flat", bd=0, cursor="hand2", padx=12, pady=6,
                      command=do_export).pack(pady=12)
        except Exception:
            _fatal("轨迹面板打不开", traceback.format_exc())

    # ── 设置 ──
    def open_settings(self, first_run: bool = False, page: str = "model") -> Any:
        if self._wizard_alive():
            try:
                self.wizard.lift()
            except Exception:
                pass
            self.wizard.select_page(page)
            return self.wizard
        try:
            self.wizard = SetupWizard(self.root, self, first_run=first_run)
            self.wizard.select_page(page)
            return self.wizard
        except Exception:
            _fatal("设置窗口打不开", traceback.format_exc())

    def open_first_run_wizard(self) -> None:
        self.open_settings(first_run=True)

    def _wizard_alive(self) -> bool:
        w = self.wizard
        if w is None:
            return False
        try:
            return bool(w.winfo_exists())
        except Exception:
            return False

    def on_wizard_closed(self) -> None:
        self.wizard = None
        # 向导关掉后把光标还给输入框（首次启动也能「打开即可打字」）
        self.root.after(60, self._focus_input)

    def after_setup(self, result: Dict[str, Any]) -> None:
        """向导改的是顶层标量；同步回模型目录并重建后端（与 WebUI 一致）。"""
        try:
            mid = self.rt.models.active_id() or "default"
            cfg = self.rt.cfg
            saved = self.rt.save_model({
                "id": mid,
                "label": str(cfg.get("model", "") or mid),
                "provider": str(cfg.get("provider", "") or "openai_compat"),
                "model": str(cfg.get("model", "") or ""),
                "api_base": str(cfg.get("api_base", "") or ""),
                "api_key": str(cfg.get("api_key", "") or ""),
                "enabled": True,
            })
            if not saved.get("ok"):
                raise RuntimeError(str(saved.get("message", "模型目录同步失败")))
            self._wire_agent()
        except Exception as exc:
            write_log("重建模型后端失败：\n" + traceback.format_exc())
            _fatal("模型没切换成功", str(exc))
            return
        self._refresh_pickers()
        self._set_status("")
        self.refresh_balance()
        self._append_hint(str(result.get("message", "") or "设置已保存"))

    # ── 关闭 ──
    def on_close(self) -> None:
        if self.busy:
            if not messagebox.askokcancel(APP_TITLE, "还在回复中，确定要退出吗？",
                                          parent=self.root):
                return
        self.closing = True
        self.stop_requested.set()
        for rec in list(self.pending_confirms):
            rec["allow"] = False
            rec["event"].set()
        try:
            self.rt.shutdown()
        except Exception as exc:
            write_log("关闭运行时出错：%s" % exc)
        write_log("窗口关闭")
        try:
            self.root.destroy()
        except Exception:
            pass


def _next_action(action: str) -> str:
    return {
        "setup": "点下面的「去设置」检查一下模型来源和 Key。",
        "retry": "再问一次试试；一直不行就去设置里换一个模型来源。",
        "network": "检查网络，或者确认本地模型服务已经打开。",
    }.get(action, "再试一次，不行就打开设置检查配置。")


def _run_selftest(base_dir: str, frozen: bool, report_path: str) -> int:
    """构建自检：验证冻结后 Tcl/Tk 与扩展目录可用，不创建任何窗口。

    由环境变量 MINIAGENT_SELFTEST=<报告文件路径> 触发，只给打包验证用。
    """
    lines: List[str] = ["frozen=%s" % frozen, "cwd=%s" % os.getcwd()]
    ok = False
    try:
        interpreter = tk.Tcl()  # 只建 Tcl 解释器，不弹窗口
        lines.append("tcl_version=%s" % interpreter.call("set", "tcl_version"))
        tmp_home = tempfile.mkdtemp(prefix="miniagent_selftest_")
        try:
            rt = _make_runtime(base_dir, frozen, home=tmp_home)
            lines.append("tools=%d" % len(rt.registry.names()))
            lines.append("skills=%d" % len(rt.skills.names()))
            lines.append("skills_dir=%s" % rt.cfg.get("skills_dir"))
            lines.append("plugins_dir=%s" % rt.cfg.get("plugins_dir"))
            lines.append("configured=%s" % bool(check_setup(rt.cfg)["configured"]))
            rt.shutdown()
        finally:
            shutil.rmtree(tmp_home, ignore_errors=True)
        ok = True
        lines.append("RESULT=OK")
    except Exception:
        lines.append("RESULT=FAIL")
        lines.append(traceback.format_exc())
    try:
        d = os.path.dirname(os.path.abspath(report_path))
        if d and not os.path.isdir(d):
            os.makedirs(d)
        with open(report_path, "w", encoding="utf-8") as fh:
            fh.write("\n".join(lines) + "\n")
    except Exception:
        write_log("自检报告写不出来：\n" + traceback.format_exc())
    write_log("自检：\n" + "\n".join(lines))
    return 0 if ok else 1


def main() -> int:
    base_dir = _bootstrap()
    frozen = bool(getattr(sys, "frozen", False)) or hasattr(sys, "_MEIPASS")
    selftest = os.environ.get("MINIAGENT_SELFTEST", "").strip()
    if selftest:
        return _run_selftest(base_dir, frozen, selftest)
    try:
        root = tk.Tk()
        root.withdraw()
    except Exception as exc:
        _fatal("窗口创建失败", str(exc) + "\n" + traceback.format_exc())
        return 1
    try:
        rt = _make_runtime(base_dir, frozen)
        app = DesktopApp(root, rt, base_dir, frozen)
        root.deiconify()
        if not check_setup(rt.cfg).get("configured"):
            root.after(200, app.open_first_run_wizard)
        root.mainloop()
    except Exception as exc:
        _fatal("启动失败", str(exc) + "\n" + traceback.format_exc())
        try:
            root.destroy()
        except Exception:
            pass
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
