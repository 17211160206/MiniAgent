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

from miniagent import live_progress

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

from miniagent.config import Config, home_dir as _home_dir
from miniagent.onboarding import check_setup, friendly_tool, humanize_error
from miniagent.composer_menus import (ModelMenu, PlusMenu, EFFORT_CHOICES,
                                      effective_effort_code, effort_choices_for_model, _provider_label)
from miniagent.desktop_dialogs import AskUserDialog, ConfirmDialog, CONFIRM_TIMEOUT
from miniagent.desktop_settings import SetupWizard
from miniagent.window_style import (_apply_window_icon, _apply_caption_style,
                                    _window_icon_path, _release_icons)
from miniagent.planner import REPORT_PROMPT
from miniagent.util import is_within
from miniagent.runtime import Runtime
from miniagent import db, usage, schedule, changes
from miniagent import attachments
from miniagent import deepseek_api

# ── 外观：极光星芒品牌视觉（深墨青侧栏 + 雾白主区 + 品牌青点缀），无 emoji ──
from miniagent import ui_theme

APP_TITLE = "MiniAgent"
WIN_W = 1120
WIN_H = 740
SIDE_W = ui_theme.SIDE_W
SIDE_BG = ui_theme.SIDE_BG
SIDE_CARD = ui_theme.SIDE_CARD
SIDE_HOVER = ui_theme.SIDE_HOVER
SIDE_ACTIVE = ui_theme.SIDE_ACTIVE
SIDE_INK = ui_theme.SIDE_INK
SIDE_DIM = ui_theme.SIDE_DIM
SIDE_FAINT = ui_theme.SIDE_FAINT
SIDE_LINE = ui_theme.SIDE_LINE
SIDE_ACCENT = ui_theme.SIDE_ACCENT
GROUP_PAGE_SIZE = 5
BG = ui_theme.BG
CARD = ui_theme.CARD
INK = ui_theme.INK
MUTED = ui_theme.MUTED
FAINT = ui_theme.FAINT
BLUE = ui_theme.BLUE
BLUE_BG = ui_theme.BLUE_BG
ME_BUBBLE = ui_theme.ME_BUBBLE
ME_INK = ui_theme.ME_INK
AGENT_BUBBLE = BG
CARD_RAISED = ui_theme.CARD_RAISED
CYAN = ui_theme.CYAN
CYAN_BG = ui_theme.CYAN_BG
RED = ui_theme.RED
RED_BG = ui_theme.RED_BG
AMBER = ui_theme.AMBER
AMBER_BG = ui_theme.AMBER_BG
GREEN = ui_theme.GREEN
GREEN_BG = ui_theme.GREEN_BG
CODE_BG = ui_theme.CODE_BG
CODE_HEADER = ui_theme.CODE_HEADER
CODE_FG = ui_theme.CODE_FG
SELECT_BG = ui_theme.SELECT_BG
SELECT_FG = ui_theme.SELECT_FG
LINE = ui_theme.LINE
LINE_SOFT = ui_theme.LINE_SOFT
FIELD_BG = ui_theme.FIELD_BG
FONT = ui_theme.FONT
FONT_BOLD = ui_theme.FONT_BOLD
FONT_TITLE = ui_theme.FONT_TITLE
FONT_SMALL = ui_theme.FONT_SMALL
FONT_SMALL_BOLD = ui_theme.FONT_SMALL_BOLD
FONT_LOGO = ("Microsoft YaHei UI", 12, "bold")
POLL_MS = 80
PAGE_SIZE = 32
LOG_NAME = "desktop.log"


def _sync_theme_globals() -> None:
    g = globals()
    for key in ui_theme.PALETTES[ui_theme.current_mode()]:
        g[key] = getattr(ui_theme, key)
    g["AGENT_BUBBLE"] = ui_theme.BG
    g["ME_INK"] = ui_theme.ME_INK
    g["ME_BUBBLE"] = ui_theme.ME_BUBBLE
    g["SIDE_W"] = ui_theme.SIDE_W


def _setup_ttk_style(root: Any) -> None:
    style = ttk.Style(root)
    try:
        style.theme_use("clam")
    except Exception:
        pass
    scroll = ui_theme.SCROLL
    scroll_hover = ui_theme.SCROLL_HOVER
    style.configure("TScrollbar", gripcount=0, background=scroll,
                    troughcolor=BG, bordercolor=BG, lightcolor=scroll,
                    darkcolor=scroll, arrowcolor=BG)
    style.map("TScrollbar", background=[("active", scroll_hover), ("pressed", scroll_hover)])
    style.layout("Vertical.TScrollbar", [
        ("Vertical.Scrollbar.trough", {"sticky": "ns", "children": [
            ("Vertical.Scrollbar.thumb", {"expand": 1, "sticky": "nswe"})]})])
    style.layout("Horizontal.TScrollbar", [
        ("Horizontal.Scrollbar.trough", {"sticky": "ew", "children": [
            ("Horizontal.Scrollbar.thumb", {"expand": 1, "sticky": "nswe"})]})])
    style.configure("TCombobox", fieldbackground=CARD, background=CARD, bordercolor=LINE,
                    foreground=INK, selectbackground=CARD, selectforeground=INK)
    style.configure("Treeview", background=CARD, fieldbackground=CARD, foreground=INK,
                    bordercolor=LINE, lightcolor=CARD, darkcolor=CARD, rowheight=30,
                    font=FONT_SMALL)
    style.map("Treeview", background=[("selected", BLUE_BG)], foreground=[("selected", BLUE)])
    style.configure("Report.Treeview", rowheight=30, font=FONT, foreground=INK,
                    background=CARD, fieldbackground=CARD, borderwidth=0)
    style.map("Report.Treeview", background=[("selected", BLUE_BG)], foreground=[("selected", INK)])
    style.configure("Report.Treeview.Heading", font=FONT_BOLD, foreground=BLUE,
                    background=FIELD_BG, bordercolor=LINE_SOFT, relief="flat")
    style.configure("Treeview.Heading", background=FIELD_BG, foreground=MUTED,
                    bordercolor=LINE, relief="flat", font=FONT_SMALL_BOLD)
# 权限确认模式（参考 Kimi Code）：每次询问 / 必要时询问 / 完全自动
PERMISSION_MODES = [("每次询问", "ask"), ("必要时询问", "auto"), ("完全自动", "never")]
_READ_ONLY_TOOLS = ("read_file", "list_dir", "search_files", "grep_text", "get_symbols", "get_time", "recall", "ask_user_question")
_DANGEROUS_COMMAND_PATTERNS = [
    r"\brm\s+-[a-z]*[rf]", r"\bdel\s+/", r"\brd\s+/s\b", r"\brmdir\s+/s\b",
    r"\bformat\b", r"\bdiskpart\b", r"\breg\s+(add|delete|import)\b",
    r"\btaskkill\b", r"\bnet\s+user\b", r"\bicacls\b", r"\btakeown\b",
    r"\bmkfs\b", r">\s*[a-z]:\\",
]


# ── 日志与启动引导 ────────────────────────────────────────────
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
        cv.create_line(2.5, 5, 5.5, 8.5, 2.5, 12, fill=SIDE_FAINT, width=1.5,
                       capstyle="round", joinstyle="round")
    else:
        cv.create_line(2, 7, 5.5, 10.5, 9, 7, fill=SIDE_FAINT, width=1.5,
                       capstyle="round", joinstyle="round")
    pts = (12, 6, 15.5, 6, 17.5, 8, 26.5, 8, 26.5, 16.5, 12, 16.5)
    cv.create_polygon(pts, fill=bg, outline=color, width=1.3, joinstyle="round")
    cv.create_line(12, 9.5, 26.5, 9.5, fill=color, width=1.0)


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
        win.configure(bg=CARD)
        _apply_window_icon(win)
        body = tk.Frame(win, bg=CARD, padx=24, pady=20)
        body.pack(fill="both", expand=True)
        tk.Label(body, text=title, font=("Microsoft YaHei UI", 12, "bold"),
                 bg=CARD, fg=INK, anchor="w").pack(fill="x")
        tk.Label(body, text=prompt, font=FONT_SMALL, bg=CARD, fg=MUTED, anchor="w",
                 justify="left", wraplength=360).pack(fill="x", pady=(6, 12))
        var = self.var = tk.StringVar(value=initial)
        field = ui_theme.BorderedField(body, var, font=FONT)
        field.frame.pack(fill="x")
        entry = field.entry
        entry.selection_range(0, "end")
        entry.focus_set()
        btns = tk.Frame(body, bg=CARD)
        btns.pack(fill="x", pady=(18, 0))
        ui_theme.flat_button(btns, "取消", self._cancel, bg=CARD, fg=MUTED,
                             hover_bg=FIELD_BG, border=LINE, font=FONT_SMALL,
                             padx=16, pady=5).pack(side="right", padx=(8, 0))
        ok_btn = ui_theme.flat_button(btns, "确定", self._ok, bg=BLUE, fg="#FFFFFF",
                                      hover_bg=ui_theme.BLUE_HOVER, font=FONT_BOLD,
                                      padx=18, pady=5)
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


def _brief(text: Any, limit: int = 150) -> str:
    """折叠空白并截断，避免把一大段原始工具输出糊到界面上。"""
    s = " ".join(str(text or "").split())
    if len(s) > limit:
        return s[:limit] + " ..."
    return s


# ── 主窗口 ──────────────────────────────────────────────────
def _history_answer(row):
    """旧版会把正文里的 JSON 示例转成带本地生成 ID 的调用。仅在展示时还原正文。"""
    parts = []
    final = row["content"]
    for msg in row.get("protocol") or []:
        if not isinstance(msg, dict) or msg.get("role") != "assistant":
            continue
        body = msg.get("content")
        calls = msg.get("tool_calls")
        if not isinstance(body, str) or "```json" not in body or not isinstance(calls, list) or not calls:
            continue
        # 只恢复夹在说明文字中的示例，独立的旧协议调用仍留在过程区。
        pattern = r"```json\s*(.*?)\s*```"
        if not re.sub(pattern, "", body, flags=re.S).strip():
            continue
        examples = []
        for block in re.findall(pattern, body, re.S):
            try:
                example = json.loads(block)
            except ValueError:
                continue
            if isinstance(example, dict):
                examples.append(example.get("tool"))
        if all(isinstance(call, dict) and re.fullmatch(r"call_\d+", str(call.get("id")))
               and isinstance(call.get("function"), dict) and call["function"].get("name")
               and call["function"]["name"] in examples for call in calls) and body.strip() not in final:
            parts.append(body.strip())
    return "\n\n".join(parts + [final])


class DesktopApp(object):
    def __init__(self, root: Any, rt: Runtime, base_dir: str, frozen: bool):
        self.root = root
        self.rt = rt
        self.base_dir = base_dir
        self.frozen = frozen
        self.events: "queue.Queue" = queue.Queue()
        self.pending_confirms: List[Dict[str, Any]] = []
        self.confirm_dialog: Any = None
        self.question_dialog: Any = None
        self._recent_model_ids: List[str] = []
        self.wizard: Any = None
        self.busy = False
        self.steering = None
        self.supplements = []
        self.live_started = None
        self.closing = False
        self.tray = None
        self.tray_hidden = False
        self.deferred_confirm = None
        self.stop_requested = threading.Event()
        self.interrupt_armed = False
        self._interrupt_arm_after = None
        self._send_sig = None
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
        self.task_mid = None
        self.task_outcome = ""
        self.change_buttons = {}
        self.latest_change_mid = None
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

        self.theme_mode = ui_theme.set_mode(
            str(self.rt.cfg.get("ui_theme_mode", ui_theme.MODE_DARK) or ui_theme.MODE_DARK))
        _sync_theme_globals()
        root.title(APP_TITLE)
        root.geometry("%dx%d" % (WIN_W, WIN_H))
        root.minsize(880, 600)
        root.configure(bg=BG)
        _apply_window_icon(root)
        _setup_ttk_style(root)
        self._session_items = {}
        self._project_items = {}
        self._group_empty_items: Dict[str, Any] = {}
        self._extra_rows: List[Any] = []
        self._group_limits: Dict[str, int] = {}
        self._group_lookup: Dict[str, Dict[str, Any]] = {}
        self._sidebar_mode = "grouped"
        self._show_archived = False
        self._auto_loading_more = False
        self._menu_open_key: Optional[str] = None
        self._section_title_var = tk.StringVar(value="项目")
        self._side_measure_font = tkfont.Font(root=root, font=FONT)
        # ── 多会话：启动时确保至少一个会话，记住当前会话 ID ──
        db.init_db()
        self._cleanup_backups(periodic=True)
        self.scheduler = schedule.Scheduler(self)
        db.backfill_workspaces(self._default_workspace())
        _sessions = db.list_sessions()
        self.current_sid: Optional[str] = (
            _sessions[0]["id"] if _sessions else db.create_session("新的对话"))
        self._build_ui()
        self._attach_ask_handler()
        self._load_session(self.current_sid, silent=True)
        self._wire_agent()
        self._set_status("")
        root.protocol("WM_DELETE_WINDOW", self._close_window)
        root.after(POLL_MS, self._poll)
        root.after(3000, self.scheduler.tick)
        root.after(700, self.refresh_balance)

    # ── 布局（DSH 风格：左会话栏 + 右主区；全 grid，避免 pack 挤压 1x1）──
    def _build_ui(self) -> None:
        root = self.root
        root.columnconfigure(0, weight=0, minsize=SIDE_W)
        root.columnconfigure(1, weight=1)
        root.rowconfigure(0, weight=1)

        # ===== 左侧项目与对话栏 =====
        side = tk.Frame(root, bg=SIDE_BG, width=SIDE_W, highlightthickness=0)
        side.grid(row=0, column=0, sticky="nsew")
        side.grid_propagate(False)
        side.columnconfigure(0, weight=1)
        side.rowconfigure(2, weight=1)

        actions = tk.Frame(side, bg=SIDE_BG)
        actions.grid(row=0, column=0, sticky="ew", padx=14, pady=(10, 4))

        new_wrap = tk.Frame(actions, bg=SIDE_CARD, cursor="hand2",
                            highlightthickness=1, highlightbackground=SIDE_LINE)
        ui_theme.roundify(new_wrap, radius=11, outline=SIDE_LINE, sync_highlight=True)
        new_wrap.pack(fill="x", pady=(0, 8))
        plus_img = ui_theme.icon_image("plus", SIDE_ACCENT, 15)
        new_btn = tk.Button(new_wrap, text="  新建会话", image=plus_img, compound="left",
                            font=FONT_BOLD, bg=SIDE_CARD, fg=SIDE_ACCENT,
                            activebackground=SIDE_HOVER, activeforeground=SIDE_ACCENT,
                            relief="flat", bd=0, highlightthickness=0, cursor="hand2",
                            padx=11, pady=8, anchor="w", command=lambda: self.new_chat())
        new_btn.pack(side="left", fill="x", expand=True)
        new_key = tk.Label(new_wrap, text="Ctrl N", font=("Consolas", 8),
                           bg=SIDE_CARD, fg=SIDE_FAINT, cursor="hand2")
        new_key.pack(side="right", padx=(0, 11))

        def new_enter(event: Any = None) -> None:
            for w in (new_wrap, new_btn, new_key):
                w.configure(bg=SIDE_HOVER)
            new_wrap.configure(highlightbackground=SIDE_ACCENT)

        def new_leave(event: Any = None) -> None:
            if not _pointer_in(new_wrap):
                for w in (new_wrap, new_btn, new_key):
                    w.configure(bg=SIDE_CARD)
                new_wrap.configure(highlightbackground=SIDE_LINE)

        for w in (new_wrap, new_btn, new_key):
            w.bind("<Enter>", new_enter)
            w.bind("<Leave>", new_leave)
        for w in (new_wrap, new_key):
            w.bind("<Button-1>", lambda event: self.new_chat())
        _Tooltip(new_btn, "在当前项目新建会话（Ctrl+N）")
        ui_theme.flat_button(actions, "定时任务", self.scheduler.open, bg=SIDE_CARD,
                             fg=SIDE_DIM, hover_bg=SIDE_HOVER, border=SIDE_LINE,
                             font=FONT_SMALL, padx=10, pady=5, anchor="w",
                             icon=ui_theme.icon_image("list", SIDE_DIM, 14)).pack(
                                 fill="x", pady=(0, 8))

        search = tk.Frame(actions, bg=SIDE_CARD, padx=9, pady=6, cursor="xterm",
                          highlightthickness=1, highlightbackground=SIDE_LINE, highlightcolor=SIDE_ACCENT)
        ui_theme.roundify(search, radius=10, outline=SIDE_LINE)
        search.pack(fill="x")
        glass = tk.Label(search, image=ui_theme.icon_image("search", SIDE_DIM, 14),
                         bg=SIDE_CARD, bd=0)
        glass.pack(side="left")
        self.session_filter = tk.StringVar()
        field = tk.Entry(search, textvariable=self.session_filter, font=FONT_SMALL, width=10,
                         relief="flat", bd=0, highlightthickness=0,
                         bg=SIDE_CARD, fg=SIDE_INK, insertbackground=SIDE_ACCENT, insertwidth=1)
        field.pack(side="left", fill="x", expand=True, padx=(7, 0))
        ph_lbl = tk.Label(field, text="搜索会话或提问", font=FONT_SMALL, bg=SIDE_CARD,
                          fg=SIDE_FAINT, bd=0)

        focused = False
        clear_btn: Any = None

        def _sync_ph(*args: Any) -> None:
            has_text = bool(self.session_filter.get())
            if focused or has_text:
                ph_lbl.place_forget()
            else:
                ph_lbl.place(x=0, y=1)
            if clear_btn is not None:
                if has_text:
                    clear_btn.pack(side="right")
                else:
                    clear_btn.pack_forget()

        self.session_filter.trace_add("write", _sync_ph)

        def search_focus(active: bool) -> None:
            nonlocal focused
            focused = active
            search.configure(highlightbackground=BLUE if active else LINE)
            _sync_ph()

        field.bind("<FocusIn>", lambda event: search_focus(True))
        field.bind("<FocusOut>", lambda event: search_focus(False))
        for target in (search, glass, ph_lbl):
            target.bind("<Button-1>", lambda event: field.focus_set())
        clear_btn = tk.Button(search, text="×", font=FONT_SMALL, relief="flat", bd=0,
                              highlightthickness=0, bg=SIDE_CARD, fg=SIDE_DIM,
                              activebackground=SIDE_CARD, activeforeground=SIDE_INK,
                              cursor="hand2", padx=2, pady=0,
                              command=lambda: (self.session_filter.set(""), field.focus_set()))
        _sync_ph()
        self.session_filter.trace_add("write", self._filter_changed)
        field.bind("<Escape>", lambda event: self.session_filter.set(""))
        root.bind("<Control-f>", lambda event: field.focus_set())
        root.bind("<Control-k>", lambda event: (field.focus_set(), "break")[1])
        root.bind("<Control-n>", self._shortcut_new_chat)

        sec_bar = tk.Frame(side, bg=SIDE_BG)
        sec_bar.grid(row=1, column=0, sticky="ew", padx=(20, 10), pady=(12, 4))
        tk.Label(sec_bar, textvariable=self._section_title_var, font=FONT_SMALL,
                 bg=SIDE_BG, fg=SIDE_FAINT, anchor="w").pack(side="left")
        add_proj_btn = tk.Button(sec_bar, text="", image=ui_theme.icon_image("plus", SIDE_DIM, 14),
                                 font=FONT, bg=SIDE_BG, fg=SIDE_DIM,
                                 activebackground=SIDE_HOVER, activeforeground=SIDE_INK,
                                 relief="flat", bd=0, highlightthickness=0, cursor="hand2",
                                 padx=5, pady=2, command=self.choose_project)
        add_proj_btn.pack(side="right")
        self._bind_side_btn_hover(add_proj_btn, SIDE_BG)
        _Tooltip(add_proj_btn, "添加项目文件夹")
        view_btn = tk.Button(sec_bar, text="", image=ui_theme.icon_image("list", SIDE_DIM, 14),
                             font=FONT, bg=SIDE_BG, fg=SIDE_DIM,
                             activebackground=SIDE_HOVER, activeforeground=SIDE_INK,
                             relief="flat", bd=0, highlightthickness=0, cursor="hand2",
                             padx=5, pady=2, command=lambda: self._show_view_menu(view_btn))
        view_btn.pack(side="right")
        self._bind_side_btn_hover(view_btn, SIDE_BG)
        _Tooltip(view_btn, "分组方式 / 全部展开或折叠")

        sess = tk.Frame(side, bg=SIDE_BG)
        sess.grid(row=2, column=0, sticky="nsew")
        sess.columnconfigure(0, weight=1)
        sess.rowconfigure(0, weight=1)
        self._sess_canvas = tk.Canvas(sess, bg=SIDE_BG, highlightthickness=0, bd=0)
        self._sess_canvas.grid(row=0, column=0, sticky="nsew")
        self._sess_inner = tk.Frame(self._sess_canvas, bg=SIDE_BG)
        self.title_var = tk.StringVar(value="新对话")
        self._sess_inner.columnconfigure(0, weight=1)
        self.empty_sessions = tk.Label(self._sess_inner, text="还没有会话", font=FONT_SMALL,
                                       bg=SIDE_BG, fg=SIDE_FAINT, anchor="w", padx=18, pady=10,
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
        foot.grid(row=3, column=0, sticky="ew", padx=13, pady=(4, 13))
        tk.Frame(foot, height=1, bg=SIDE_LINE).pack(fill="x", pady=(0, 10))
        self._build_usage(foot)

        set_wrap = tk.Frame(foot, bg=SIDE_CARD, cursor="hand2",
                            highlightthickness=1, highlightbackground=SIDE_LINE)
        ui_theme.roundify(set_wrap, radius=11, outline=SIDE_LINE)
        set_wrap.pack(fill="x", pady=(2, 9))
        gear_img = ui_theme.icon_image("gear", SIDE_DIM, 15)
        set_btn = tk.Button(set_wrap, text="  设置", image=gear_img, compound="left",
                            font=FONT_SMALL, bg=SIDE_CARD, fg=SIDE_INK,
                            activebackground=SIDE_HOVER, activeforeground=SIDE_INK,
                            relief="flat", bd=0, highlightthickness=0, cursor="hand2",
                            padx=11, pady=6, anchor="w", command=self.open_settings)
        set_btn.pack(side="left", fill="x", expand=True)
        set_arrow = tk.Label(set_wrap, text="›", font=("Microsoft YaHei UI", 11),
                             bg=SIDE_CARD, fg=SIDE_FAINT, cursor="hand2")
        set_arrow.pack(side="right", padx=(0, 11))

        def set_enter(event: Any = None) -> None:
            for w in (set_wrap, set_btn, set_arrow):
                w.configure(bg=SIDE_HOVER)
            set_wrap.configure(highlightbackground=BLUE)

        def set_leave(event: Any = None) -> None:
            if not _pointer_in(set_wrap):
                for w in (set_wrap, set_btn, set_arrow):
                    w.configure(bg=SIDE_CARD)
                set_wrap.configure(highlightbackground=SIDE_LINE)

        for w in (set_wrap, set_btn, set_arrow):
            w.bind("<Enter>", set_enter)
            w.bind("<Leave>", set_leave)
        for w in (set_wrap, set_arrow):
            w.bind("<Button-1>", lambda event: self.open_settings())
        _Tooltip(set_btn, "外观、通用、模型服务与技能管理")

        self.balance_label = tk.Label(foot, textvariable=self.balance_var, font=FONT_SMALL,
                                      bg=SIDE_BG, fg=SIDE_DIM, anchor="w", cursor="hand2",
                                      padx=2, pady=1)
        self.balance_label.bind("<Button-1>", lambda event: self.refresh_balance(manual=True))
        self.balance_label.bind("<Enter>", lambda event: self.balance_label.configure(fg=SIDE_INK))
        self.balance_label.bind("<Leave>", lambda event: self.balance_label.configure(fg=SIDE_DIM))
        _Tooltip(self.balance_label, "点击刷新账户余额")

        self.status_row = tk.Frame(foot, bg=SIDE_BG)
        status_row = self.status_row
        status_row.pack(fill="x", anchor="w", pady=(1, 0))
        tk.Label(status_row, text="●", font=("Microsoft YaHei UI", 7),
                 bg=SIDE_BG, fg=GREEN).pack(side="left", padx=(3, 6), anchor="n", pady=(2, 0))
        tk.Label(status_row, textvariable=self.status_var, font=FONT_SMALL, bg=SIDE_BG,
                 fg=SIDE_DIM, anchor="w", justify="left", wraplength=SIDE_W - 48).pack(
                     side="left", fill="x", expand=True)
        tk.Frame(side, width=1, bg=SIDE_LINE).place(relx=1.0, x=-1, rely=0, relheight=1.0)

        # ===== 右侧主区 =====
        main = tk.Frame(root, bg=BG)
        main.grid(row=0, column=1, sticky="nsew")
        main.columnconfigure(0, weight=1)
        main.rowconfigure(0, weight=0)
        main.rowconfigure(1, weight=1)
        main.rowconfigure(2, weight=0)

        # 顶栏
        top = tk.Frame(main, bg=BG, padx=26, pady=10)
        top.grid(row=0, column=0, sticky="ew")
        self.top_bar = top
        self._title_font = tkfont.Font(root=root, font=("Microsoft YaHei UI", 13, "bold"))
        self._bubble_font = tkfont.Font(root=root, font=("Microsoft YaHei UI", 11))

        tbox = tk.Frame(top, bg=BG)
        tbox.pack(side="left", fill="x", expand=True)
        self.title_label = tk.Label(tbox, textvariable=self.title_var,
                                    font=("Microsoft YaHei UI", 13, "bold"), bg=BG,
                                    fg=INK, anchor="w")
        self.title_label.pack(fill="x")
        ws_row = tk.Frame(tbox, bg=BG)
        ws_row.pack(fill="x", pady=(3, 0))
        self._ws_icon = ui_theme.icon_image("folder", FAINT, 12)
        tk.Label(ws_row, image=self._ws_icon, bg=BG).pack(side="left", padx=(1, 5))
        self.workspace_var = tk.StringVar()
        ws_lbl = tk.Label(ws_row, textvariable=self.workspace_var, anchor="w", font=FONT_SMALL,
                          bg=BG, fg=MUTED, cursor="hand2")
        ws_lbl.pack(side="left", fill="x", expand=True)
        ws_lbl.bind("<Button-1>", lambda e: self.choose_workspace())
        ws_lbl.bind("<Enter>", lambda e: ws_lbl.configure(fg=BLUE))
        ws_lbl.bind("<Leave>", lambda e: ws_lbl.configure(fg=MUTED))
        _Tooltip(ws_lbl, "点击切换工作目录")

        right_top = tk.Frame(top, bg=BG)
        right_top.pack(side="right")

        def _effort_short(text: str) -> str:
            short = text.replace("思考·", "").replace("（默认）", "")
            if short == "关闭":
                short = "关"
            return "思考 · " + short

        self.effort_var = tk.StringVar()
        self.effort_box = ttk.Combobox(top, textvariable=self.effort_var, state="readonly",
                                       width=14, font=FONT_SMALL)
        self.effort_box.bind("<<ComboboxSelected>>", self._on_effort_pick)
        self.model_var = tk.StringVar()
        self.model_box = ttk.Combobox(top, textvariable=self.model_var, state="readonly",
                                      width=20, font=FONT_SMALL)
        self.model_box.bind("<<ComboboxSelected>>", self._on_model_pick)

        self.effort_picker = ui_theme.CapsulePicker(
            right_top, self.effort_box, _effort_short,
            on_change=lambda idx: self._on_effort_pick(None),
            bg=CARD, border=LINE, hover_bg=FIELD_BG, fg=INK)

        self.model_picker = ui_theme.CapsulePicker(
            right_top, self.model_box, lambda s: s or "选择模型",
            on_change=lambda idx: self._on_model_pick(None),
            bg=CARD, border=LINE, hover_bg=FIELD_BG, fg=INK)
        more_btn = ui_theme.flat_button(right_top, "", lambda: self._open_more_menu(more_btn),
                                        bg=CARD, fg=MUTED, hover_bg=FIELD_BG,
                                        border=LINE, hover_border=BLUE, padx=7, pady=4,
                                        icon=ui_theme.icon_image("dots", MUTED, 15))
        more_btn.pack(side="left")
        self.more_btn = more_btn
        _Tooltip(more_btn, "更多操作")

        top.bind("<Configure>", self._on_top_resize)
        self._refresh_pickers()
        tk.Frame(main, height=1, bg=LINE).grid(row=0, column=0, sticky="sew")

        # 底部输入卡片
        bottom = tk.Frame(main, bg=BG, padx=30, pady=8)
        bottom.grid(row=2, column=0, sticky="ew")
        inp_card = self.inp_card = tk.Frame(bottom, bg=CARD, highlightbackground=LINE,
                                            highlightcolor=BLUE,
                                            highlightthickness=1, bd=0)
        ui_theme.roundify(inp_card, radius=13, outline=LINE, sync_highlight=True)
        inp_card.pack(fill="x")
        self.attach_bar = tk.Frame(inp_card, bg=CARD)
        self.attach_bar.pack(side="top", fill="x")
        self.input = tk.Text(inp_card, width=1, height=2, wrap="word",
                             font=("Microsoft YaHei UI", 11),
                             relief="flat", bd=0, bg=CARD, fg=INK, padx=15, pady=10,
                             insertbackground=BLUE, highlightthickness=0, spacing1=2, spacing3=2)
        self.input.bind("<Return>", self._on_return)
        self.input.bind("<Control-v>", self._paste_image)
        self.input.bind("<Control-V>", self._paste_image)
        self.input.bind("<FocusIn>", lambda e: inp_card.configure(highlightbackground=BLUE, highlightcolor=BLUE))
        self.input.bind("<FocusOut>", lambda e: inp_card.configure(highlightbackground=LINE, highlightcolor=BLUE))
        self.input.bind("<KeyRelease>", lambda e: self._auto_grow_input(), add="+")
        self.input.bind("<Configure>", lambda e: self._auto_grow_input(), add="+")
        self.input.bind("<<Modified>>", lambda e: self._sync_input_ph(), add="+")
        self.input.pack(side="top", fill="x")

        self._input_ph = tk.Label(self.input, text="输入你的需求，或 Ctrl+V 直接粘贴图片…",
                                  font=("Microsoft YaHei UI", 11), bg=CARD, fg=FAINT,
                                  bd=0, anchor="nw")
        self._input_ph.bind("<Button-1>", lambda e: self._focus_input())

        tools = tk.Frame(inp_card, bg=CARD)
        tools.pack(side="top", fill="x", padx=14, pady=(0, 12))

        plus_btn = tk.Button(tools, text="", image=ui_theme.icon_image("plus", INK, 15),
                             font=FONT_BOLD, relief="flat", bd=0, highlightthickness=0,
                             cursor="hand2", padx=10, pady=4, bg=FIELD_BG, fg=INK,
                             activebackground=BLUE_BG, activeforeground=INK,
                             command=lambda: self._open_plus_menu(plus_btn))
        plus_btn.pack(side="left")
        self.plus_btn = plus_btn
        _Tooltip(plus_btn, "文件上传、引用文件与计划模式")

        self.perm_var = tk.StringVar()
        self.perm_box = ttk.Combobox(tools, textvariable=self.perm_var, state="readonly",
                                     width=10, font=FONT_SMALL,
                                     values=[label for label, _ in PERMISSION_MODES])
        self.perm_box.bind("<<ComboboxSelected>>", self._on_permission_pick)
        self.perm_picker = ui_theme.CapsulePicker(
            tools, self.perm_box, lambda s: s,
            on_change=lambda idx: self._on_permission_pick(None),
            icon_kind="shield", bg=FIELD_BG, border=FIELD_BG, hover_bg=BLUE_BG, fg=MUTED)
        self.perm_picker.wrap.pack(side="left", padx=(7, 0))
        _Tooltip(self.perm_picker.btn, "敏感操作需要确认的程度")
        self._set_permission_ui()

        self.plan_mode = tk.BooleanVar(value=False)
        plan_btn = tk.Button(tools, text="计划模式", font=FONT_SMALL, relief="flat",
                             bd=0, cursor="hand2", padx=10, pady=4,
                             bg=BLUE_BG, fg=BLUE,
                             activebackground=BLUE_BG, activeforeground=BLUE)
        self.plan_btn = plan_btn

        def _sync_plan(*args: Any) -> None:
            on = bool(self.plan_mode.get())
            if on:
                plan_btn.configure(text="✓ 计划模式  ×", bg=BLUE_BG, fg=BLUE)
                if not plan_btn.winfo_manager():
                    plan_btn.pack(side="left", padx=(7, 0), after=self.perm_picker.wrap)
            else:
                if plan_btn.winfo_manager():
                    plan_btn.pack_forget()

        self.plan_mode.trace_add("write", _sync_plan)
        _sync_plan()
        plan_btn.configure(command=lambda: self.plan_mode.set(not self.plan_mode.get()))
        _Tooltip(plan_btn, "当前处于计划模式：先出计划确认后再执行。点击或按 Shift+Tab 退出。")

        root.bind("<Shift-Tab>", self._toggle_plan_shortcut, add="+")

        # Kimi Code 同款圆形图标按钮：空闲为向上箭头圆钮，运行中左侧多一颗停止圆钮。
        self.send_button = ui_theme.RoundActionButton(tools, kind="send", command=self.send)
        self.send_button.pack(side="right")
        self.stop_button = ui_theme.RoundActionButton(tools, kind="stop", command=self.stop)
        self.stop_button.pack_forget()
        _Tooltip(self.send_button, "发送（Enter）")
        _Tooltip(self.stop_button, "停止当前任务（也可连按两次 ESC）")
        self.model_menu = ModelMenu(tools, self)
        self.model_menu.wrap.pack(side="right", padx=(0, 6))
        self.context_button = ui_theme.flat_button(
            tools, "上下文", self.open_context, bg=CARD, fg=MUTED, hover_bg=FIELD_BG,
            font=FONT_SMALL, padx=8, pady=4,
            icon=ui_theme.icon_image("context", BLUE, 14))
        self.context_button.pack(side="right", padx=(0, 2))
        from miniagent import context_panel
        context_panel.attach(self)
        from miniagent.slash_menu import SlashMenu
        self.slash_menu = SlashMenu(self)

        hint_line = tk.Frame(bottom, bg=BG)
        hint_line.pack(fill="x", pady=(6, 0))
        tk.Label(hint_line, text="Enter 发送 · Shift+Enter 换行 · 输入 / 调用技能",
                 font=FONT_SMALL, bg=BG, fg=FAINT).pack(side="right")

        # 中间消息区：grid + weight=1 吃掉全部弹性空间
        middle = tk.Frame(main, bg=BG, padx=28, pady=6)
        middle.grid(row=1, column=0, sticky="nsew")
        middle.columnconfigure(0, weight=1)
        middle.rowconfigure(0, weight=1)
        self.text = tk.Text(middle, height=10, wrap="word", state="disabled", bg=BG,
                            fg=INK, font=("Microsoft YaHei UI", 11), relief="flat", bd=0,
                            padx=10, pady=10, spacing1=2, spacing3=3,
                            selectbackground=SELECT_BG, selectforeground=SELECT_FG)
        self.follow_output = True
        self._pin_pending = False
        self.jump_latest = ui_theme.flat_button(middle, "↓  回到底部", self._latest,
                                                bg=CARD, fg=BLUE, hover_bg=BLUE_BG,
                                                border=LINE, font=FONT_SMALL, padx=12, pady=6)
        scroll = ttk.Scrollbar(middle, orient="vertical", command=self._scroll_chat)
        # 展开和收起过程时保留滚动条的位置，防止宽度来回变化导致气泡反复换行。
        middle.columnconfigure(1, minsize=scroll.winfo_reqwidth() + 6)
        def on_scroll(first, last):
            scroll.set(first, last)
            if float(last) >= 1:
                self.jump_latest.place_forget()
            elif self.follow_output and self.live_started is not None:
                self._queue_bottom()
            elif not self.rendering_page and not self.page_index:
                self.jump_latest.place(in_=self.text, relx=1, rely=1, x=-16, y=-12, anchor="se")
                self.jump_latest.lift()
            if float(first) == 0 and float(last) == 1:
                scroll.grid_remove()
            else:
                scroll.grid()
        self.text.configure(yscrollcommand=on_scroll)
        scroll.grid(row=0, column=1, sticky="ns", padx=(6, 0))
        self.text.grid(row=0, column=0, sticky="nsew")
        self.live_bar = tk.Frame(middle, bg=BLUE_BG)
        self.live_label = tk.Label(self.live_bar, bg=BLUE_BG, fg=BLUE, font=FONT_SMALL,
                                   width=1, anchor="w", padx=10, pady=6)
        self.live_label.pack(side="left", fill="x", expand=True)
        self.progress_panel = tk.Frame(middle, bg=FIELD_BG, highlightthickness=1, highlightbackground=LINE)
        self.progress_head = tk.Button(
            self.progress_panel, command=self._toggle_progress, anchor="w",
            bg=FIELD_BG, fg=BLUE, relief="flat", font=FONT_SMALL, cursor="hand2")
        self.progress_head.pack(fill="x")
        self.progress_rows = tk.Listbox(
            self.progress_panel, height=3, width=1, bg=FIELD_BG, fg=INK,
            font=FONT_SMALL, relief="flat", highlightthickness=0, exportselection=False)
        self._reset_progress()
        self.text.bind("<Configure>", self._resize_reports)
        # 点正文时把键盘焦点交给文字区，Ctrl+C / Ctrl+A 才会作用于选中的文字。
        self.text.bind("<Button-1>", self._focus_text, add="+")
        self.text.bind("<MouseWheel>", self._on_text_mousewheel, add="+")
        self.root.bind("<MouseWheel>", self._embedded_wheel, add="+")
        for key in ("Prior", "Next", "Home", "End", "Up", "Down"):
            self.text.bind("<%s>" % key, self._chat_key, add="+")
        self.text.bind("<Button-3>", self._text_menu, add="+")
        self.text.bind("<Control-c>", self._copy_selection)
        self.text.bind("<Control-C>", self._copy_selection)
        self.text.bind("<Control-a>", self._select_all)
        self.text.bind("<Control-A>", self._select_all)
        self.history_bar = tk.Frame(middle, bg=BG)
        self.history_bar.grid(row=1, column=0, sticky="ew")
        def nav(text, callback, side="left"):
            button = tk.Button(self.history_bar, text=text, command=callback, font=FONT_SMALL,
                               relief="flat", bg=BG, fg=BLUE, cursor="hand2")
            button.pack(side=side)
            return button
        self.older = nav("更早的消息", lambda: self._turn_page(1))
        self.newer = nav("较新的消息", lambda: self._turn_page(-1))
        nav("回到最新 ↓", self._latest, "right")
        self.history_bar.grid_remove()
        self._configure_tags()
        self._build_welcome()
        self._sync_input_ph()
        ui_theme.auto_round(root)
        self.root.bind("<Escape>", self._on_escape_interrupt, add="+")
        self._sync_send_buttons(force=True)
        self.root.after_idle(self._auto_grow_input)

        # withdraw 期间 focus_set 无效；等窗口真正 map 后再把光标放进输入框。
        self.root.bind("<Map>", self._on_map_focus, add="+")

    def _sync_input_ph(self) -> None:
        try:
            if self.input.get("1.0", "end-1c") == "":
                self._input_ph.place(x=3, y=1)
            else:
                self._input_ph.place_forget()
        except Exception:
            pass

    def _auto_grow_input(self) -> None:
        try:
            if not self.input.winfo_exists():
                return
            counted = self.input.count("1.0", "end-1c", "displaylines")
            lines = counted[0] if isinstance(counted, (tuple, list)) else counted
            target = max(2, min(9, int(lines or 1) + 1))
            if int(self.input.cget("height")) != target:
                self.input.configure(height=target)
        except Exception:
            pass

    def _open_more_menu(self, btn: Any) -> None:
        items = [
            ("file", "引用工作区文件", "", self.choose_files),
            ("image", "添加图片", "", self.choose_images),
            ("export", "导出回复为 Word", "", self.export_reply),
            ("export", "网页预览最近回复", "", lambda: self.open_preview(self.last_reply or "（暂无回复）")),
            "sep",
            ("folder", "切换工作目录", "", self.choose_workspace),
            ("context", "查看与整理上下文", "", self.open_context),
            "sep",
            ("list", "插件管理", "", self.open_plugins),
            ("sparkle", "运行轨迹", "", self.open_trajectory),
        ]
        menu = ui_theme.ActionMenu(btn, items)
        x = btn.winfo_rootx() + btn.winfo_width() - 220
        menu.open(max(btn.winfo_rootx(), x), btn.winfo_rooty() + btn.winfo_height() + 6,
                  min_width=220)

    def _on_map_focus(self, event: Any) -> None:
        # 子控件也会冒泡 Map 事件，不能在刷新列表时打断用户搜索。
        if event.widget is self.root:
            _apply_caption_style(self.root, ui_theme.current_mode() == ui_theme.MODE_DARK)
        if event.widget is self.root and self.root.focus_get() is None:
            self._focus_input()

    def _focus_input(self) -> None:
        if not self.closing:
            self.input.focus_set()

    def _configure_tags(self) -> None:
        t = self.text
        t.tag_config("me_label", foreground=FAINT, font=FONT_SMALL, justify="right",
                     rmargin=16, spacing1=12, spacing3=4)
        t.tag_config("me", foreground=ME_INK, background=ME_BUBBLE, justify="left",
                     font=("Microsoft YaHei UI", 11), lmargin1=56, lmargin2=56,
                     rmargin=20, spacing1=5, spacing2=4, spacing3=6)
        t.tag_config("me_row", justify="right", rmargin=14, spacing3=4)
        t.tag_config("agent_label", foreground=BLUE, font=("Microsoft YaHei UI", 10, "bold"),
                     lmargin1=20, spacing1=18, spacing3=7)
        dark = self.theme_mode == "dark"
        self._md_link = "#A99BFF" if dark else "#5B4BDB"
        self._md_hover = "#D2CAFF" if dark else "#3926AE"
        t.tag_config("agent", foreground="#E6EAF2" if dark else "#1F2430", background=AGENT_BUBBLE,
                     font=("Microsoft YaHei UI", 11), lmargin1=20, lmargin2=20,
                     rmargin=self._reply_margin(t.winfo_width()),
                     spacing1=5, spacing2=7, spacing3=9)
        t.tag_config("table_block", lmargin1=20, lmargin2=20, rmargin=0, spacing1=7, spacing3=10)
        t.tag_config("heading", font=FONT_TITLE, spacing1=12, spacing3=6)
        t.tag_config("strong", font=FONT_BOLD)
        t.tag_config("code", background=BLUE_BG, foreground=BLUE,
                     font=("Consolas", 10), wrap="char")
        t.tag_config("md_quote", foreground="#B9C2D1" if dark else "#4B5565",
                     background="#141A26" if dark else "#F3F4F8",
                     lmargin1=30, lmargin2=30 + self._bubble_font.measure("▎ "),
                     rmargin=32, spacing1=5, spacing3=5)
        t.tag_config("hint", foreground=MUTED, background=BG,
                     font=FONT_SMALL, lmargin1=20, lmargin2=20, rmargin=28,
                     spacing1=2, spacing3=2)
        t.tag_config("error_title", foreground=RED, background=RED_BG,
                     font=("Microsoft YaHei UI", 11, "bold"), lmargin1=24, lmargin2=24, rmargin=60,
                     spacing1=8, spacing3=2)
        t.tag_config("error_body", foreground=RED, background=RED_BG,
                     font=FONT, lmargin1=24, lmargin2=24, rmargin=60, spacing3=8)
        for name, size, color, sp1, sp3 in (
                ("h1", 16, INK, 14, 6), ("h2", 14, INK, 12, 6), ("h3", 12, INK, 8, 6),
                ("h4", 11, INK, 9, 4), ("h5", 10, BLUE, 8, 3), ("h6", 10, MUTED, 7, 3)):
            font = ("Microsoft YaHei UI", size, "bold")
            t.tag_config(name, font=font, foreground=color, lmargin1=20, lmargin2=20,
                         rmargin=40, spacing1=sp1, spacing3=sp3)
        t.tag_config("f_b", font=("Microsoft YaHei UI", 11, "bold"))
        t.tag_config("f_i", font=("Microsoft YaHei UI", 11, "italic"))
        t.tag_config("f_bi", font=("Microsoft YaHei UI", 11, "bold italic"))
        # 中文沿用正文，保留外层粗体。只有可操作的文字才显示下划线。
        t.tag_config("f_code", foreground="#CFC6FF" if dark else "#5A46D6")
        t.tag_config("f_mono", font=("Consolas", 11))
        t.tag_config("marker", foreground=self._md_link)
        t.tag_config("md_action", foreground=self._md_link, underline=True)
        if getattr(self, "_hover_link", None):
            t.tag_configure(self._hover_link, foreground="")
        self._hover_link = None
        self._report_style()
        if not t.tk.call(t._w, "tag", "bind", "md_action", "<Button-1>"):
            t.tag_bind("md_action", "<Button-1>", self._md_click)
            t.tag_bind("md_action", "<Enter>", lambda e: self._md_hover_link(e, True))
            t.tag_bind("md_action", "<Leave>", lambda e: self._md_hover_link(e, False))
        t.tag_config("f_math", font=("Cambria Math", 11), background=AMBER_BG, foreground=AMBER)
        t.tag_config("f_sup", font=("Microsoft YaHei UI", 8), offset=4, foreground=BLUE)
        t.tag_config("strike", overstrike=True)
        code_bg = "#111724" if dark else "#F5F6FA"
        t.tag_config("codeblock", font=("Consolas", 11), background=code_bg,
                     foreground="#DCE3F0" if dark else "#232B3A", wrap="char",
                     lmargin1=32, lmargin2=32, rmargin=28, spacing1=1, spacing2=3, spacing3=1)
        t.tag_config("code_cn", font=("Microsoft YaHei UI", 11))
        t.tag_config("codepad", font=("Consolas", 6), background=code_bg,
                     lmargin1=32, lmargin2=32, rmargin=28, spacing1=0, spacing3=0)
        t.tag_config("code_label", font=FONT_SMALL_BOLD, background=code_bg,
                     foreground=MUTED, lmargin1=32, lmargin2=32, rmargin=28, spacing1=8, spacing3=5)
        for token, night, day in (("keyword", "#94BFFF", "#224FBB"), ("string", "#86EFAC", "#116642"),
                                  ("comment", "#A3B1C9", "#58647A"), ("number", "#FCD34D", "#894900")):
            t.tag_config("tok_" + token, foreground=night if dark else day)
        t.tag_config("footnote", font=FONT_SMALL, foreground=MUTED, lmargin1=20,
                     lmargin2=20, rmargin=36)
        t.tag_config("qbar", foreground=self._md_link)
        t.tag_config("think_head", font=FONT_SMALL_BOLD, foreground=MUTED, lmargin1=20,
                     lmargin2=20, rmargin=40, spacing1=8, spacing3=3)
        t.tag_config("think", font=("Microsoft YaHei UI", 10), foreground=MUTED,
                     background=BG, lmargin1=36, lmargin2=36, rmargin=52,
                     spacing1=2, spacing2=4, spacing3=2)
        t.tag_config("sel", background=SELECT_BG, foreground=SELECT_FG)
        t.tag_raise("sel")

    def _insert_agent_label(self) -> None:
        self._dismiss_welcome()
        t = self.text
        state = t.cget("state")
        t.configure(state="normal")
        t.image_create("end", image=ui_theme.logo_image(16), padx=0, pady=0)
        t.insert("end", "  MiniAgent\n", "agent_label")
        t.configure(state=state)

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
    def _bind_side_btn_hover(btn: Any, base_bg: Any = None, base_fg: Any = None,
                             hover_fg: Any = None) -> None:
        def on_enter(event: Any) -> None:
            btn.configure(bg=SIDE_HOVER, fg=SIDE_INK if hover_fg is None else hover_fg)

        def on_leave(event: Any) -> None:
            btn.configure(bg=SIDE_BG, fg=SIDE_DIM)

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
        right = tk.Frame(item, width=36, height=26, bg=SIDE_BG)
        # 右侧槽位先 pack，测试与标题截断都依赖这个顺序。
        right.pack(side="right", padx=(0, 5))
        right.pack_propagate(False)
        select = tk.Button(item, font=FONT, pady=7, anchor="w", padx=8,
                           relief="flat", bd=0, highlightthickness=0, cursor="hand2",
                           bg=SIDE_BG, fg=SIDE_DIM,
                           activebackground=SIDE_ACTIVE, activeforeground=SIDE_INK,
                           command=lambda: self._select_session(item))
        select.pack(side="left", fill="x", expand=True)
        select.bind("<Double-Button-1>", lambda e, s=sid: (self._rename_session_prompt(s), "break")[1], add="+")
        time_lbl = tk.Label(right, text="", font=("Microsoft YaHei UI", 8), bg=SIDE_BG, fg=SIDE_FAINT)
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
        # 行本身已有圆角，内部按钮不再交给 auto_round 套第二层圆角。
        select._round_internal = True
        more._round_internal = True
        item._last_style = None
        item._applied_text = None
        ui_theme.roundify(item, radius=8, outline=None)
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
            hover = bool(hover)
            active = (item.sid == self.current_sid)
            sig = (hover, active, SIDE_BG, SIDE_HOVER, SIDE_ACTIVE)
            item._hover = hover
            if getattr(item, "_last_style", None) == sig:
                return
            item._last_style = sig
            bg = SIDE_ACTIVE if active else (SIDE_HOVER if hover else SIDE_BG)
            for w in (item, item.select, item.right, item.time_lbl, item.more):
                w.configure(bg=bg)
            item.bar.configure(bg=SIDE_ACCENT if active else bg)
            item.more.configure(bg=bg, fg=SIDE_INK if (hover or active) else SIDE_DIM)
            item.select.configure(fg=SIDE_INK if (active or hover) else SIDE_DIM,
                                  font=FONT_BOLD if active else FONT)
            if hover:
                item.more.tkraise()
            else:
                item.time_lbl.tkraise()
        except Exception:
            pass

    def _fit_session_title(self, item: Any) -> None:
        try:
            w = item.winfo_width()
            if w < 80:
                w = SIDE_W - 34
            text = _ellipsize_px(item._full_title_text, self._side_measure_font,
                                 max(40, w - 60))
            if text != getattr(item, "_applied_text", None):
                item.select.configure(text=text)
                item._applied_text = text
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
        more_btn._round_internal = True
        add_btn._round_internal = True
        frame._last_style = None
        frame._applied_text = None
        ui_theme.roundify(frame, radius=8, outline=None)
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
            sig = (hover, bool(frame._collapsed), bool(frame._has_current),
                   frame._full_name, SIDE_BG, SIDE_HOVER)
            prev = getattr(frame, "_last_style", None)
            frame._hover = hover
            if prev == sig:
                return
            frame._last_style = sig
            bg = SIDE_HOVER if hover else SIDE_BG
            frame.configure(bg=bg)
            frame.name_lbl.configure(bg=bg)
            frame.icon_cv.configure(bg=bg)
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
            frame._applied_text = None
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
            if text != getattr(frame, "_applied_text", None):
                frame.name_lbl.configure(text=text)
                frame._applied_text = text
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

    def _show_view_menu(self, widget: Any) -> None:
        grouped = self._sidebar_mode == "grouped"
        items = [
            ("check" if grouped else None, "按项目分组", "", lambda: self._set_sidebar_mode("grouped")),
            (None if grouped else "check", "平铺列表", "", lambda: self._set_sidebar_mode("flat")),
            "sep",
            ("check" if self._show_archived else None, "已归档会话", "", self._toggle_archived_view),
            ("list", "全部展开", "", lambda: self._collapse_all(False)),
            ("list", "全部折叠", "", lambda: self._collapse_all(True)),
        ]
        ui_theme.ActionMenu(widget, items).open(
            widget.winfo_rootx(), widget.winfo_rooty() + widget.winfo_height() + 6, min_width=162)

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
        frame = self._project_items.get(key)
        owner = anchor_widget or frame or self.root
        if x is None or y is None:
            x = owner.winfo_rootx() + max(0, owner.winfo_width() - 200)
            y = owner.winfo_rooty() + owner.winfo_height() + 6

        def toggle_pin():
            db.set_workspace_pinned(path, not pinned)
            self._refresh_sessions()

        items = [
            (None, "在此项目新建会话", "", lambda: self._new_chat_in_project_ws(path)),
            (None, "在资源管理器中打开", "", lambda: self._open_folder(path)),
            (None, "复制路径", "", lambda: self._copy_text(path)),
            (None, "重命名项目（显示名）", "", lambda: self._rename_project_prompt(key)),
            (None, "取消置顶" if pinned else "置顶项目", "", toggle_pin),
            "sep",
            (None, "从列表移除项目…", "", lambda: self._remove_project(key)),
        ]
        menu = ui_theme.ActionMenu(owner, items)
        menu.open(int(x), int(y), min_width=200)
        if frame is not None:
            self._menu_open_key = key
            self._set_project_hover(frame, True)

            def clear_hover(event):
                if event.widget is popup:
                    self._menu_open_key = None
                    self._check_project_leave(frame)
            popup = menu.pop
            popup.bind("<Destroy>", clear_hover, add="+")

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
        choice = messagebox.askyesnocancel(
            APP_TITLE,
            "项目「%s」下有 %d 条历史会话。\n\n"
            "点「是」：移除项目，暂停该项目的自动执行，并删除历史会话（不可恢复）\n"
            "点「否」：只从列表隐藏项目，保留历史会话（搜索标题或提问仍能找到）\n"
            "点「取消」：不操作\n\n"
            "磁盘上的文件夹本身不会被删除。" % (name, count),
            parent=self.root)
        if choice is None:
            return
        if not choice:
            db.hide_workspace(path)
            self._refresh_sessions()
            return
        try:
            deleted = set(db.delete_sessions_in_workspace(path, self._default_workspace(), self._release_docs))
            self._cleanup_backups()
        except Exception as exc:
            messagebox.showerror(APP_TITLE, "移除项目未完成：%s" % exc, parent=self.root)
            return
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
        archived = (db.get_session(sid) or {}).get("archived")
        archive = self._unarchive_session if archived else self._archive_session
        items = [
            (None, "重命名", "", lambda: self._rename_session_prompt(sid)),
            (None, "复制 sessionId", "", lambda: self._copy_text(sid)),
            (None, "取消归档" if archived else "归档", "", lambda: archive(sid)),
            "sep",
            (None, "删除", "", lambda: self._delete_session(sid)),
        ]
        if x is None or y is None:
            x = more.winfo_rootx()
            y = more.winfo_rooty() + more.winfo_height() + 6
        ui_theme.ActionMenu(item, items).open(int(x), int(y), min_width=148)
        self._check_session_leave(item)

    def _archive_session(self, sid: str) -> None:
        if self.busy and sid == self.current_sid:
            messagebox.showinfo(APP_TITLE, "正在回复中，等这句说完再归档。", parent=self.root)
            return
        db.set_session_archived(sid, True)
        if sid == self.current_sid:
            rows = db.list_sessions()
            if rows:
                self._load_session(rows[0]["id"])
            else:
                self._load_session(db.create_session("新的对话", workspace=self._default_workspace()))
        self._refresh_sessions()

    def _unarchive_session(self, sid: str, open_after: bool = False) -> None:
        db.set_session_archived(sid, False)
        self._refresh_sessions()
        if open_after:
            self._load_session(sid)

    def _toggle_archived_view(self) -> None:
        self._show_archived = not self._show_archived
        self._refresh_sessions()

    def _rename_session_prompt(self, sid: str) -> None:
        row = db.get_session(sid)
        cur_title = row["title"] if row else ""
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
        archived_view = bool(getattr(self, "_show_archived", False))
        rows = db.list_sessions(limit=1000, query=query, archived=archived_view)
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
            ts = r.get("chat_ts") or r.get("updated_at") or 0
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
        if archived_view:
            visible_groups = []
        visible_groups.sort(key=lambda g: (-int(g["pinned"]), -int(bool(g["sessions"])),
                                           -float(g["latest"] or g.get("ws_ts") or 0),
                                           int(g["position"]), g["key"]))
        self._group_lookup = {g["key"]: g for g in visible_groups}
        self._section_title_var.set("已归档" if archived_view else ("项目" if self._sidebar_mode == "grouped" else "会话"))

        layout: List[Any] = []
        if archived_view:
            layout = [("session", r, False) for r in rows]
        elif self._sidebar_mode == "grouped":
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
        empty_keys = {e[1] for e in layout if e[0] == "group_empty"}
        for key in list(self._group_empty_items.keys()):
            if key not in empty_keys:
                self._group_empty_items.pop(key).destroy()
        for w in self._extra_rows:
            try:
                w.destroy()
            except Exception:
                pass
        self._extra_rows = []

        def place_row(w: Any, row_i: int, padx: Any, pady: Any, sticky: str = "ew") -> None:
            spec = (row_i, padx, pady, sticky)
            if getattr(w, "_grid_spec", None) == spec:
                return
            w.grid(row=row_i, column=0, sticky=sticky, padx=padx, pady=pady)
            w._grid_spec = spec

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
                place_row(frame, i, (4, 4), (5 if i else 0, 1))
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
                item.match_id = s.get("match_id")
                item.archived = archived_view
                item.last_status = s.get("last_status")
                item.relative_time = _rel_time(s.get("chat_ts") or s.get("updated_at"))
                self._session_badge(item)
                self._set_session_hover(item, getattr(item, "_hover", False))
                self._fit_session_title(item)
                place_row(item, i, (20, 8) if self._sidebar_mode == "grouped" else (8, 8), 1.5)
            elif kind == "more":
                self._build_more_row(payload, collapsed, i)
            elif kind == "group_empty":
                lbl = self._group_empty_items.get(payload)
                if lbl is None:
                    lbl = tk.Label(self._sess_inner, text="暂无会话 · 点右侧 ＋ 新建", font=FONT_SMALL,
                                   bg=SIDE_BG, fg=SIDE_FAINT, anchor="w")
                    lbl.bind("<MouseWheel>", self._on_sess_wheel)
                    self._group_empty_items[payload] = lbl
                place_row(lbl, i, (36, 8), (1, 2))

        if not layout:
            if archived_view:
                empty_text = "没有找到匹配的归档会话" if query else "还没有已归档的会话\n在会话右侧菜单里可以归档"
            else:
                empty_text = "没有找到匹配的会话" if query else "还没有项目\n点击上方「＋」添加一个文件夹开始"
            self.empty_sessions.configure(text=empty_text)
            if self.empty_sessions.winfo_manager() != "grid":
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
            ui_theme.roundify(b_more, radius=9, outline=None)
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
            ui_theme.roundify(b_less, radius=9, outline=None)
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
        panel = tk.Frame(foot, bg=SIDE_CARD, padx=10, pady=7, highlightthickness=1,
                         highlightbackground=SIDE_LINE)
        self._usage_panel = panel
        panel.pack(fill="x", pady=(0, 9))
        panel.columnconfigure(0, weight=1, uniform="metrics")
        panel.columnconfigure(1, weight=1, uniform="metrics")
        self.usage_values = []
        self.usage_tips = []
        for i, caption in enumerate(("输出", "缓存命中", "输入", "速度")):
            row, col = divmod(i, 2)
            cell = tk.Frame(panel, bg=SIDE_CARD)
            cell.grid(row=row, column=col, sticky="ew",
                      padx=(0 if col == 0 else 8, 0), pady=(0 if row == 0 else 6, 0))
            cell.columnconfigure(0, weight=1)
            label = tk.Label(cell, text=caption, bg=SIDE_CARD, fg=SIDE_FAINT,
                             font=("Microsoft YaHei UI", 8), anchor="w", pady=0)
            label.grid(row=0, column=0, sticky="ew")
            if i == 3:
                self.speed_label = label
            value = tk.Label(cell, text="—", bg=SIDE_CARD, anchor="w", pady=0,
                             font=("Consolas", 10, "bold"),
                             fg=CYAN if i == 1 else SIDE_INK)
            value.grid(row=1, column=0, sticky="ew", pady=(1, 0))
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
            mem.file_session = sid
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
        self._show_archived = False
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

    def _queue_bottom(self):
        if not self._pin_pending:
            self._pin_pending = True
            self.root.after_idle(self._pin_bottom)

    def _pin_bottom(self):
        self._pin_pending = False
        if self.follow_output and not self.page_index and not self.rendering_page:
            self.text.yview_moveto(1.0)

    def _following(self):
        return (not getattr(self, "rendering_page", False) and getattr(self, "follow_output", True) and
                (getattr(self, "live_started", None) is not None or self.text.yview()[1] >= 0.9999))

    def _scroll_chat(self, *args):
        # 只让用户操作切换跟随状态。插入图片、卡片和重排也会触发滚动回调。
        self.follow_output = False
        self.text.yview(*args)
        self.follow_output = (args[0] == "moveto" and float(args[1]) >= 1) or self.text.yview()[1] >= 1
        if self.follow_output:
            self._queue_bottom()

    def _chat_key(self, event):
        key = event.keysym
        if key in ("Home", "End"):
            self._scroll_chat("moveto", int(key == "End"))
        else:
            self._scroll_chat("scroll", -1 if key in ("Up", "Prior") else 1,
                              "pages" if key in ("Prior", "Next") else "units")
        return "break"

    def _embedded_wheel(self, event):
        widget = event.widget
        if widget is self.text:
            return
        while widget and widget is not self.text:
            if isinstance(widget, tk.Text) and widget.yview() != (0.0, 1.0):
                return
            widget = getattr(widget, "master", None)
        if widget is self.text:
            return self._on_text_mousewheel(event)

    def _on_text_mousewheel(self, event: Any):
        if not event.delta:
            return "break"
        # 一格约六行，短窗口保留上下文。按像素滚动可平滑经过高表格。
        stride = min(self.text.winfo_pixels("1.6i"), max(60, self.text.winfo_height() // 2))
        amount = max(1, round(abs(event.delta) * stride / 120))
        self._scroll_chat("scroll", -amount if event.delta > 0 else amount, "pixels")
        if event.delta <= 0 or self.busy or self._auto_loading_more:
            return "break"
        if str(self.older.cget("state")) != "normal" or self.text.yview()[0] > 0.04:
            return "break"
        self._auto_loading_more = True
        sid, page = self.current_sid, self.page_index
        self.root.after(30, lambda: self._auto_load_older(sid, page))
        return "break"

    def _auto_load_older(self, sid: str, page: int) -> None:
        try:
            if (sid, page) != (self.current_sid, self.page_index):
                return
            self._turn_page(1)
            if self.page_index != page:
                self.text.see("end")
        finally:
            self.root.after(350, self._finish_auto_load_older)

    def _finish_auto_load_older(self) -> None:
        self._auto_loading_more = False

    def _turn_page(self, delta: int) -> None:
        if not self.busy and self.current_sid:
            self._show_page(max(0, self.page_index + delta))

    def _latest(self) -> None:
        if self.page_index:
            self._show_page(0)
        self.follow_output = True
        self.jump_latest.place_forget()
        self.text.see("end")
        self.text.yview_moveto(1.0)
        self._queue_bottom()

    def _show_page(self, page: int, target=None) -> None:
        self.follow_output = not page and target is None
        self.jump_latest.place_forget()
        # 只替换可见历史，不动模型上下文、会话权限和输入草稿。
        size = PAGE_SIZE if page else self.latest_size
        offset = self.latest_size + (page - 1) * PAGE_SIZE if page else 0
        rows = db.recent_messages(self.current_sid, size + 1, offset)
        if page and not rows:
            return
        more = len(rows) > size
        # 页首回复的提问可能在上一页，仍按原提问 ID 找备份。
        previous = rows[0] if more else None
        rows = rows[-size:]
        cards = db.page_compactions(self.current_sid, rows)
        self.page_index, self.page_count = page, len(rows)
        self.older.configure(state="normal" if more else "disabled")
        self.newer.configure(state="normal" if page else "disabled")
        if page or more:
            self.history_bar.grid()
        else:
            self.history_bar.grid_remove()
        if not page:
            self.last_reply = next((_history_answer(m) for m in reversed(rows) if m["role"] == "assistant"), "")
        self.rendering_page = True
        try:
            self._clear_view()
            if not rows:
                self._build_welcome()
            for index, row in enumerate(rows):
                matched = target == offset + len(rows) - index - 1
                if matched:
                    anchor = self.text.index("end-1c")
                if row["role"] == "user":
                    start = len(self._user_bubbles)
                    self._append_user(row["content"], row.get("skills"))
                    if matched and len(self._user_bubbles) > start:
                        # 只高亮本次定位的气泡，纯附件消息没有文字气泡。
                        view = self._user_bubbles[-1]["view"]
                        query = self.session_filter.get().strip()
                        view.tag_configure("match", background=AMBER_BG, foreground=AMBER)
                        view.tag_raise("sel")
                        count = tk.IntVar()
                        hit = view.search(query, "1.0", stopindex="end", nocase=True, exact=True, count=count)
                        if hit:
                            view.tag_add("match", hit, "%s + %dc" % (hit, count.get()))
                elif row["role"] == "assistant":
                    for note in row.get("supplements", []):
                        self._append_user_text("中途补充 · " + note)
                    self._render_history_process(row)
                    self._insert_agent_label()
                    self._rich_answer(_history_answer(row))
                    if not page and index == len(rows) - 1 and row.get("resume_available"):
                        self._resume_button()
                    if previous and previous["role"] == "user":
                        self._show_changes(previous)
                if row["role"] == "user" and (index + 1 == len(rows) or rows[index + 1]["role"] != "assistant"):
                    self._show_changes(row)
                for record in cards.get(row["id"], ()):
                    from miniagent import context_panel
                    context_panel.compact_card(self, record)
                previous = row
        finally:
            self.rendering_page = False
        if target is not None and offset <= target < offset + len(rows):
            self.text.yview(anchor)
        else:
            self.text.see("1.0" if page else "end")

    def _render_history_process(self, row: Dict[str, Any]) -> None:
        """只读回放一轮的中间过程（默认折叠）；完整工具输出在点开时才写入文本框，避免历史页卡顿。"""
        protocol = row.get("protocol")
        if not isinstance(protocol, list) or not protocol:
            return
        msgs = [m for m in protocol if isinstance(m, dict)]
        results = {}
        for m in msgs:
            if m.get("role") == "tool":
                cid = str(m.get("tool_call_id") or "")
                if cid:
                    results[cid] = m
        # 最后一条无工具调用的 assistant 就是最终结论，正文在折叠区外单独渲染，避免重复显示。
        final_idx = -1
        for idx in range(len(msgs) - 1, -1, -1):
            if msgs[idx].get("role") == "assistant" and not msgs[idx].get("tool_calls"):
                final_idx = idx
                break
        tool_count = sum(
            len(m.get("tool_calls")) if isinstance(m.get("tool_calls"), list) else 0
            for m in msgs if m.get("role") == "assistant")
        thought_count = sum(
            1 for m in msgs
            if m.get("role") == "assistant" and str(m.get("reasoning_content") or "").strip())
        if not tool_count and not thought_count:
            return
        seq = getattr(self, "_hp_seq", 0) + 1
        self._hp_seq = seq
        t = self.text
        t.tag_configure("hp_tool", font=FONT_SMALL_BOLD, foreground=INK,
                        lmargin1=24, lmargin2=24, spacing1=6, spacing3=1)
        t.tag_configure("hp_args", font=("Consolas", 9), foreground=MUTED,
                        lmargin1=40, lmargin2=40, rmargin=52)
        t.tag_configure("hp_out", font=("Microsoft YaHei UI", 9), foreground=MUTED,
                        lmargin1=40, lmargin2=40, rmargin=52, spacing3=2)
        t.tag_configure("hp_link", font=FONT_SMALL, foreground=BLUE,
                        lmargin1=40, lmargin2=40, spacing3=4)
        body_tag = "hp_body_%d" % seq
        parts = []
        if tool_count:
            parts.append("%d 次工具调用" % tool_count)
        if thought_count:
            parts.append("%d 段思考" % thought_count)
        summary = "执行过程  ·  " + "  ·  ".join(parts)
        t.tag_configure(body_tag, elide=True)

        def toggle() -> None:
            collapse = t.tag_cget(body_tag, "elide") != "1"
            t.tag_configure(body_tag, elide=True if collapse else False)
            button.configure(text=("▸  " if collapse else "▾  ") + summary)

        button = ui_theme.flat_button(t, "▸  " + summary, toggle, bg=BG, fg=MUTED,
                                      hover_bg=BLUE_BG, font=FONT_SMALL, padx=9, pady=4)
        state = t.cget("state")
        t.configure(state="normal")
        t.window_create("end", window=button)
        t.insert("end", "\n", "hint")
        counter = [0]
        matched = set()

        def add_output(output: str) -> None:
            text = output.strip() or "（无输出）"
            short = text[:240] + (" …" if len(text) > 240 else "")
            t.insert("end", "↳ " + short + "\n", ("hp_out", body_tag))
            if len(text) <= 240:
                return
            counter[0] += 1
            full_tag = "hp_full_%d_%d" % (seq, counter[0])
            t.tag_configure(full_tag, elide=True)
            holder = {"inserted": False}
            link_tag = "hp_link_%d_%d" % (seq, counter[0])

            def toggle_full(*args: Any) -> str:
                expanding = t.tag_cget(full_tag, "elide") == "1"
                t.tag_configure(full_tag, elide=False if expanding else True)
                s = t.cget("state")
                t.configure(state="normal")
                if expanding and not holder["inserted"]:
                    t.insert(full_tag + ".first", text + "\n",
                             ("hp_out", body_tag, full_tag))
                    holder["inserted"] = True
                label = ("－ 收起完整结果" if expanding
                         else "＋ 查看完整结果（%d 字）" % len(text))
                pos = t.index(link_tag + ".first")
                t.delete(pos, pos + " lineend")
                t.insert(pos, label, (body_tag, "hp_link", link_tag))
                t.configure(state=s)
                return "break"

            t.insert("end", "＋ 查看完整结果（%d 字）\n" % len(text),
                     (body_tag, "hp_link", link_tag))
            t.tag_bind(link_tag, "<Button-1>", toggle_full)
            self._hp_actions = getattr(self, "_hp_actions", {})
            self._hp_actions[link_tag] = toggle_full
            t.tag_bind(link_tag, "<Enter>", lambda e: t.configure(cursor="hand2"))
            t.tag_bind(link_tag, "<Leave>", lambda e: t.configure(cursor="xterm"))
            t.insert("end", "\n", (body_tag, full_tag))

        try:
            for idx, m in enumerate(msgs):
                if m.get("role") != "assistant":
                    continue
                thought = str(m.get("reasoning_content") or "").strip()
                if thought:
                    put_thought = thought[:8000] + ("\n…（思考过长，已截断）" if len(thought) > 8000 else "")
                    t.insert("end", put_thought + "\n", ("agent", "think", body_tag))
                middle = str(m.get("content") or "").strip()
                if middle and idx != final_idx:
                    t.insert("end", middle + "\n", ("agent", body_tag))
                calls = m.get("tool_calls") if isinstance(m.get("tool_calls"), list) else []
                for c in calls:
                    if not isinstance(c, dict):
                        continue
                    fn = c.get("function") if isinstance(c.get("function"), dict) else {}
                    name = str(fn.get("name") or c.get("name") or "工具")
                    raw_args = fn.get("arguments", "{}")
                    args = raw_args
                    if isinstance(raw_args, str):
                        try:
                            args = json.loads(raw_args)
                        except Exception:
                            args = raw_args
                    title = _brief(self._tool_title(name, args), 60)
                    t.insert("end", "✓ " + title + "\n", ("hp_tool", body_tag))
                    preview = self._tool_preview(name, args)
                    if preview:
                        if len(preview) > 260:
                            preview = preview[:260] + " …"
                        t.insert("end", preview + "\n", ("hp_args", body_tag))
                    cid = str(c.get("id") or "")
                    tmsg = results.get(cid)
                    if tmsg is not None:
                        matched.add(id(tmsg))
                        add_output(str(tmsg.get("content") or ""))
            for m in msgs:
                if m.get("role") == "tool" and id(m) not in matched:
                    name = str(m.get("name") or "工具")
                    t.insert("end", "✓ " + name + "\n", ("hp_tool", body_tag))
                    add_output(str(m.get("content") or ""))
            t.insert("end", "\n", body_tag)
        finally:
            t.configure(state=state)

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
        if self.busy:
            return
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

    def _confirm_image_input(self) -> bool:
        """模型明确标记不支持图片时先确认；用户取消返回 False。"""
        try:
            entry = self.rt.models.active() or {}
            it = entry.get("input_types")
            if isinstance(it, list) and "image" not in it:
                mlabel = entry.get("label") or entry.get("model") or "当前模型"
                return bool(messagebox.askyesno(
                    "模型未标记支持图片",
                    "当前模型「%s」的输入类型里没有勾选「图片」，发送后可能被拒绝或忽略。\n\n"
                    "仍要添加图片吗？\n（如需开启，可到 设置 → 模型服务 → 更多 → 编辑模型 勾选图片）" % mlabel,
                    parent=self.root))
        except Exception:
            pass
        return True

    def _attach_images(self, paths: List[str]) -> None:
        if paths and not self._confirm_image_input():
            return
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
            chip = tk.Frame(bar, bg=FIELD_BG, highlightthickness=1, highlightbackground=LINE)
            chip.pack(side="left", padx=(14 if i == 0 else 0, 8), pady=(10, 0))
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
                tk.Label(chip, image=photo, bg=FIELD_BG).pack(side="left", padx=(5, 4), pady=4)
            tk.Label(chip, text=(item.get("label") or item.get("name") or "图片")[:18],
                     font=FONT_SMALL, bg=FIELD_BG, fg=INK).pack(side="left", padx=(8, 2))
            tk.Button(chip, text="×", font=FONT_SMALL, bg=FIELD_BG, fg=MUTED, relief="flat",
                      bd=0, cursor="hand2", padx=4,
                      command=lambda idx=i: self.remove_attachment(idx)).pack(side="left")
        for i, item in enumerate(self.doc_attachments):
            chip = tk.Frame(bar, bg=FIELD_BG, highlightthickness=1, highlightbackground=LINE)
            chip.pack(side="left", padx=(14 if (i == 0 and not self.attachments) else 0, 8), pady=(10, 0))
            tk.Label(chip, text="文档", font=FONT_SMALL, bg=BLUE_BG, fg=BLUE,
                     padx=5, pady=2).pack(side="left", padx=(6, 0), pady=4)
            name = item.get("name") or "文档"
            label = name[:20] + ("…" if len(name) > 20 else "")
            tk.Label(chip, text=label, font=FONT_SMALL, bg=FIELD_BG, fg=INK).pack(
                side="left", padx=(6, 0))
            tk.Button(chip, text="×", font=FONT_SMALL, bg=FIELD_BG, fg=MUTED, relief="flat",
                      bd=0, cursor="hand2", padx=4,
                      command=lambda idx=i: self.remove_document(idx)).pack(side="left")

    def remove_attachment(self, index: int) -> None:
        if self.busy:
            return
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

    def _open_plus_menu(self, anchor: Any) -> Any:
        pm = getattr(self, "plus_menu", None)
        if pm is None:
            pm = self.plus_menu = PlusMenu(self)
        if pm.pop is not None:
            pm.close()
            return None
        return pm.open(anchor)

    def _toggle_plan_shortcut(self, event: Any = None):
        if self.busy:
            return "break"
        self.plan_mode.set(not self.plan_mode.get())
        return "break"

    def new_chat(self, workspace: Optional[str] = None) -> None:
        self._show_archived = False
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
        self._cleanup_backups()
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
        old = getattr(self, "_welcome_frame", None)
        if old is not None:
            try:
                old.destroy()
            except Exception:
                pass
        frame = self._welcome_frame = tk.Frame(self.text, bg=BG, padx=14, pady=12)
        frame.place(relx=.5, rely=.5, anchor="center")
        tk.Label(frame, text="今天想让我帮你做点什么？",
                 font=("Microsoft YaHei UI", 21, "bold"), bg=BG, fg=INK).pack()
        tk.Label(frame, text="整理文件、查找资料、写报告，直接告诉我一句话就行",
                 font=FONT, bg=BG, fg=MUTED).pack(pady=(8, 22))
        grid = tk.Frame(frame, bg=BG)
        grid.pack(fill="x")
        ideas = [
            ("folder", "浏览目录", "列出文件并按类型归类", "请按文件类型介绍当前目录的内容，只查看，不修改。"),
            ("image", "整理照片", "先看按月份整理的方案", "查看当前目录中的照片，给出按月份整理的计划，不移动文件。"),
            ("file", "汇总报告", "选文件并生成 Word 报告", REPORT_PROMPT),
            ("search", "查找资料", "联网搜索并附上来源", "请帮我查找以下内容，并列出信息来源："),
        ]
        def fill(prompt: str) -> None:
            if prompt == REPORT_PROMPT:
                if "引用文件：" not in self.input.get("1.0", "end") and not self.choose_files():
                    return
                self.plan_mode.set(True)
            if self.input.get("1.0", "end-1c").strip():
                self.input.insert("end", "\n")
            self.input.insert("end", prompt)
            self._auto_grow_input()
            self._focus_input()
        for i, (icon_kind, title, detail, prompt) in enumerate(ideas):
            card = tk.Frame(grid, bg=CARD, cursor="hand2", takefocus=True,
                            highlightthickness=1, highlightbackground=LINE, padx=15, pady=13)
            ui_theme.roundify(card, radius=14, outline=LINE)
            card.grid(row=i // 2, column=i % 2, sticky="nsew", padx=6, pady=6)
            top_row = tk.Frame(card, bg=CARD)
            top_row.pack(fill="x")
            tile_bg = CYAN_BG if i == 1 else BLUE_BG
            icon_color = CYAN if i == 1 else BLUE
            ibox_bg = tk.Frame(top_row, bg=tile_bg, padx=6, pady=5)
            ui_theme.roundify(ibox_bg, radius=8, outline=None)
            ibox_bg.pack(side="left")
            ibox = tk.Label(ibox_bg, image=ui_theme.icon_image(icon_kind, icon_color, 16), bg=tile_bg)
            ibox.pack()
            tlbl = tk.Label(top_row, text="  " + title, anchor="w",
                            font=("Microsoft YaHei UI", 10, "bold"), fg=INK, bg=CARD)
            tlbl.pack(side="left")
            dlbl = tk.Label(card, text=detail, anchor="w", font=FONT_SMALL, fg=MUTED,
                            bg=CARD, padx=40)
            dlbl.pack(fill="x", pady=(7, 0))
            all_w = [card, top_row, tlbl, dlbl]
            def tint(bg_color, border_color, widgets=all_w, box=ibox_bg, lbl=ibox, normal_bg=tile_bg, c=card):
                for child in widgets:
                    child.configure(bg=bg_color)
                box.configure(bg=normal_bg)
                lbl.configure(bg=normal_bg)
                c.configure(highlightbackground=border_color)
            for w in [card, top_row, ibox_bg, ibox, tlbl, dlbl]:
                w.bind("<Enter>", lambda e, f=tint: f(FIELD_BG, BLUE))
                w.bind("<Leave>", lambda e, f=tint: f(CARD, LINE))
                w.bind("<Button-1>", lambda e, p=prompt: fill(p))
            card.bind("<Return>", lambda e, p=prompt: fill(p))
        grid.columnconfigure(0, weight=1, minsize=225)
        grid.columnconfigure(1, weight=1, minsize=225)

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
                fixed = self.more_btn.winfo_reqwidth() + 96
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
        self.change_buttons.clear()
        self.latest_change_mid = None
        self._welcome_frame = None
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
        self._reset_progress()
        self._tool_wraps = []
        self.text.configure(cursor="xterm")
        for tag in self._link_targets:
            self.text.tag_delete(tag)
        self._hover_link = None
        self._link_targets.clear()
        self._link_by_url.clear()
        # 显式释放内嵌表格和工具卡片的 Python 回调。
        for child in self.text.winfo_children():
            child.destroy()
        self.text.configure(state="normal")
        self.text.delete("1.0", "end")
        for tag in list(self.text.tag_names()):
            if tag.startswith("hp_"):
                self.text.tag_delete(tag)
        self._hp_seq = 0
        self.text.configure(state="disabled")

    def _dismiss_welcome(self) -> None:
        wf = getattr(self, "_welcome_frame", None)
        if wf is not None:
            self._welcome_frame = None
            try:
                wf.destroy()
            except Exception:
                pass

    def _insert(self, content: str, tag: str = "agent") -> None:
        if tag != "hint":
            self._dismiss_welcome()
        follow = self._following()
        self.text.configure(state="normal")
        self.text.insert("end", content, tag)
        self.text.configure(state="disabled")
        if follow:
            self.text.see("end")

    def _embed(self, widget: Any) -> None:
        self._dismiss_welcome()
        ui_theme.auto_round(widget)
        follow = self._following()
        state = self.text.cget("state")
        self.text.configure(state="normal")
        self.text.window_create("end", window=widget)
        self.text.insert("end", "\n", "hint")
        self.text.configure(state=state)
        if follow:
            self.text.see("end")

    def _append_user(self, content: str, skills=None) -> None:
        if skills:
            self._embed_user_widget(ui_theme.skill_pill(self.text, "  /  ".join(skills)))
        else:
            self._insert("\n", "me_label")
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
        return max(170, min(int(width * 0.68), width - 60))

    def _embed_user_widget(self, widget: Any) -> None:
        t = self.text
        follow = self._following()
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
        paras = text.split("\n") or [""]
        natural = max(font.measure(p) for p in paras)
        width = max(56, min(max_text_width, natural + 36))
        inner_w = max(80, width - 36)
        lines = self._wrap_bubble_lines(text, inner_w) if natural > inner_w else paras
        line_h = font.metrics("linespace")
        return int(width), max(1, len(lines)) * line_h + 24

    def _size_bubble(self, item: Dict[str, Any], max_text_width: int) -> None:
        width, height = self._bubble_metrics(item["text"], max_text_width)
        width = max(60, width)
        if item.get("bubble_w") == width:
            return
        item["bubble_w"] = width
        # 离屏气泡还没有实际宽度，先按字体估算，等 Text 布局完成再精确测量。
        if width == item.get("measured_w"):
            height = item["measured_h"]
        item["frame"].configure(width=width, height=height)

    def _measure_bubble(self, item: Dict[str, Any]) -> None:
        view, frame = item["view"], item["frame"]
        width = view.winfo_width()
        if width != item.get("bubble_w") or width == item.get("measured_w"):
            return
        # 按实际换行后的像素高度计算，包含行间距，避免 1px 宽时每个字都算一行。
        pixels = int(view.tk.call(view._w, "count", "-update", "-ypixels", "1.0", "end"))
        if pixels > 0:
            item["measured_w"] = width
            item["measured_h"] = pixels + 2 * view.winfo_pixels(view["pady"])
            frame.configure(height=item["measured_h"])

    def _append_user_text(self, text: str) -> None:
        # 气泡用只读 Text 实现：既保持气泡外观，又能拖动选中、Ctrl+C 复制。
        frame = tk.Frame(self.text, bg=ME_BUBBLE, bd=0, highlightthickness=0)
        ui_theme.roundify(frame, radius=14, outline=None)
        frame.pack_propagate(False)
        view = tk.Text(frame, width=1, height=1, wrap="word", font=("Microsoft YaHei UI", 11),
                       bg=ME_BUBBLE, fg=ME_INK, relief="flat", bd=0, highlightthickness=0,
                       padx=16, pady=11, cursor="xterm", insertwidth=0, spacing2=3)
        view.insert("1.0", text)
        view.configure(state="disabled")
        view.tag_config("sel", background=SELECT_BG, foreground=SELECT_FG)
        view.tag_raise("sel")
        view.bind("<Button-1>", lambda e, v=view: v.focus_set(), add="+")
        view.bind("<Control-c>", lambda e, v=view: self._copy_from_widget(v))
        view.bind("<Control-C>", lambda e, v=view: self._copy_from_widget(v))
        view.bind("<Control-a>", lambda e, v=view: self._select_widget(v))
        view.bind("<Control-A>", lambda e, v=view: self._select_widget(v))
        view.bind("<Button-3>", lambda e, v=view, c=text: self._bubble_menu(e, c, v))
        view.pack(fill="both", expand=True)
        item: Dict[str, Any] = {"frame": frame, "view": view, "text": text}
        view.bind("<Configure>", lambda event: self._measure_bubble(item), add="+")
        self._user_bubbles.append(item)
        self._embed_user_widget(frame)
        self._size_bubble(item, self._bubble_wrap())

    def _bubble_menu(self, event: Any, text: str, widget: Any = None) -> None:
        items = []
        if widget is not None:
            copy = (lambda: self._copy_from_widget(widget)) if widget.tag_ranges("sel") else None
            items.extend([(None, "复制选中文字", "", copy), "sep"])
        items.append((None, "复制这条消息", "", lambda: self._copy_text(text)))
        ui_theme.ActionMenu(widget or self.root, items).open(event.x_root, event.y_root, min_width=158)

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
        label = tk.Label(self.text, image=photo, bg=CARD, cursor="hand2", padx=4, pady=4,
                         highlightthickness=1, highlightbackground=LINE)
        ui_theme.roundify(label, radius=12, outline=LINE)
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

    def _text_menu(self, event: Any) -> None:
        copy = self._copy_selection if self.text.tag_ranges("sel") else None
        items = [(None, "复制选中文字", "", copy), (None, "全选本页文字", "", self._select_all)]
        ui_theme.ActionMenu(self.text, items).open(event.x_root, event.y_root, min_width=158)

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

    def _reply_margin(self, width):
        # 用当前字体测量行长，宽屏上读到行尾也容易找到下一行。
        return max(28, width - 40 - 70 * self._bubble_font.measure("中"))

    def _table_width(self, width):
        return max(240, min(width - 68, 84 * self._bubble_font.measure("中")))

    def _resize_reports(self, event: Any) -> None:
        # 进度栏只改变高度，避免气泡测量触发布局事件后递归测量。
        if getattr(self, "_report_width", None) == event.width:
            return
        self._report_width = event.width
        self.text.tag_configure("agent", rmargin=self._reply_margin(event.width))
        # 启动时历史表格可能先于窗口布局，等实际宽度确定后再对齐。
        for child in self.text.winfo_children():
            if getattr(child, "report_table", False):
                child.configure(width=self._table_width(event.width))
            elif getattr(child, "report_rule", False):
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
                    label.configure(wraplength=max(140, event.width - 260))
            except Exception:
                pass

    def _report_style(self):
        style = ttk.Style(self.root)
        style.configure("Report.Treeview", rowheight=self._bubble_font.metrics("linespace") + 15,
                        font=("Microsoft YaHei UI", 11), foreground=INK, background=CARD,
                        fieldbackground=CARD, borderwidth=0)
        style.map("Report.Treeview", background=[("selected", BLUE_BG)],
                  foreground=[("selected", INK)])
        style.configure("Report.Treeview.Heading", font=FONT_BOLD, foreground=INK,
                        background="#182033" if self.theme_mode == "dark" else "#ECEEF6",
                        bordercolor=LINE_SOFT, relief="flat")

    def _table(self, rows: List[List[str]], aligns: Optional[List[str]] = None) -> None:
        from miniagent.mdblocks import plain_inline
        # 宽表只滚动表格，不把整个对话窗口撑宽。
        rows = [[plain_inline(cell) for cell in row] for row in rows if row]
        if not rows:
            return
        columns_count = len(rows[0])
        font = getattr(self, "_bubble_font", None) or tkfont.Font(root=self.root, font=("Microsoft YaHei UI", 11))
        max_width = max(320, 21 * font.measure("中"))
        rows = [row + [""] * (columns_count - len(row)) if len(row) < columns_count
                else row[:columns_count] for row in rows]
        frame = tk.Frame(self.text, bg=CARD)
        width = self._table_width(self.text.winfo_width())
        columns = ["col%d" % n for n in range(columns_count)]
        visible_rows = min(10, len(rows) - 1)
        grid = ttk.Treeview(frame, columns=columns, show="headings", style="Report.Treeview",
                            height=visible_rows, selectmode="browse")
        # 先于 Treeview 类绑定处理，避免表格和外层对话同时滚动。
        def table_wheel(event):
            if not event.state & 0x5:
                return self._on_text_mousewheel(event)
            view = grid.xview_scroll if event.state & 0x1 else grid.yview_scroll
            if event.delta:
                amount = max(1, abs(event.delta) // 40)
                view(-amount if event.delta > 0 else amount, "units")
            return "break"
        grid.bind("<MouseWheel>", table_wheel)
        measured = []
        for n, col in enumerate(columns):
            align = aligns[n] if aligns and n < len(aligns) else None
            if align is None:
                cells = [r[n].strip() for r in rows[1:] if r[n].strip()]
                if cells and all(re.fullmatch(r"[+-]?[￥¥$]?[0-9,]+(?:[.]\d+)?%?", v) for v in cells):
                    align = "right"
            anchor = {"center": "center", "right": "e"}.get(align, "w")
            grid.heading(col, text="  " + rows[0][n], anchor=anchor)
            # 只抽样测宽，避免大表逐格跨 Tcl 调用。
            samples = {row[n][:96] for row in rows[:32]}
            measured.append(30 + max(font.measure(v) for v in samples))
            size = max(84, min(max_width, measured[-1]))
            grid.column(col, width=size, minwidth=size, stretch=False, anchor=anchor)
        # 有长说明时把余宽让给长列，内容相近的列仍然均分余宽。
        longest = max(measured)
        for col, natural in zip(columns, measured):
            if natural >= longest * 0.7:
                grid.column(col, stretch=True)
        required_width = sum(grid.column(c, "minwidth") for c in columns)
        grid.tag_configure("stripe", background=FIELD_BG)
        for idx, row in enumerate(rows[1:]):
            grid.insert("", "end", values=row, tags=("stripe",) if idx % 2 else ())
        grid.grid(row=0, column=0, sticky="nsew")
        for side, axis, view in (("horizontal", "x", grid.xview), ("vertical", "y", grid.yview)):
            bar = ttk.Scrollbar(frame, orient=side, command=view)
            if axis == "x":
                horizontal = bar
            else:
                vertical = bar
            bar.bind("<MouseWheel>", table_wheel)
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
        frame.rowconfigure(0, weight=0)
        frame.grid_propagate(False)
        frame.configure(width=width)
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
        actions.grid(row=2, column=0, sticky="w", padx=6, pady=2)
        for label, action in (("复制表格", copy_table), ("导出 Excel", export_table)):
            tk.Button(actions, text=label, command=action, relief="flat",
                      font=FONT_SMALL, bg=CARD, fg=MUTED, activebackground=BLUE_BG,
                      activeforeground=BLUE, cursor="hand2").pack(side="left", padx=3)
        # 双击或点“展开本行”查看完整长文本，保持表格原有复制、导出和滚轮行为。
        detail = tk.Label(frame, bg=FIELD_BG, fg=INK, font=("Microsoft YaHei UI", 11),
                          justify="left", anchor="w", padx=10, pady=6)
        def resize(event=None):
            detail.configure(wraplength=max(100, frame.winfo_width() - 36))
            # 初次布局前 actions 可能只有 1px，直接测量按钮避免滚动后表格突然增高。
            height = grid.winfo_reqheight() + expand.winfo_reqheight() + 4
            available = frame.winfo_width() if frame.winfo_width() > 1 else width
            gutter = vertical.winfo_reqwidth() if len(rows) - 1 > visible_rows else 0
            if required_width > available - gutter - 2:
                height += horizontal.winfo_reqheight()
            if detail.winfo_manager():
                height += detail.winfo_reqheight()
            if int(frame.cget("height")) != height:
                frame.configure(height=height)
        def show_row(event=None):
            selected = grid.selection()
            if not selected:
                return
            values = rows[grid.index(selected[0]) + 1]
            detail.configure(text="\n".join("%s　%s" % pair for pair in zip(rows[0], values)))
            resize()
        def toggle_row(event=None):
            if detail.winfo_manager():
                detail.grid_remove()
                expand.configure(text="展开本行")
                resize()
            elif grid.get_children():
                if not grid.selection():
                    grid.selection_set(grid.get_children()[0])
                detail.grid(row=3, column=0, sticky="ew")
                expand.configure(text="收起本行")
                show_row()
        expand = tk.Button(actions, text="展开本行", command=toggle_row, relief="flat",
                           font=FONT_SMALL, bg=CARD, fg=MUTED, activebackground=BLUE_BG,
                           activeforeground=BLUE, cursor="hand2")
        expand.pack(side="left", padx=3)
        grid.bind("<Double-Button-1>", toggle_row)
        grid.bind("<<TreeviewSelect>>", lambda e: show_row() if detail.winfo_manager() else None)
        frame.bind("<Configure>", resize)
        grid.bind("<Configure>", resize)
        resize()
        self.text.window_create("end", window=frame)
        self.text.tag_add("table_block", "end-2c", "end-1c")
        self.text.insert("end", "\n", "table_block")

    def _reply_actions(self, content: str) -> None:
        from miniagent.skill_panel import reply_draft
        # 所有消息共用几组点击事件，翻页时只需释放当前页的原文。
        t = self.text
        if not hasattr(self, "_reply_texts"):
            self._reply_texts = []
            for action in ("copy", "quote", "word", "web", "save_skill"):
                t.tag_configure(action, font=FONT_SMALL, foreground=MUTED, spacing3=8)
                t.tag_bind(action, "<Enter>", lambda e, a=action: (t.configure(cursor="hand2"), t.tag_configure(a, foreground=BLUE)))
                t.tag_bind(action, "<Leave>", lambda e, a=action: (t.configure(cursor="xterm"), t.tag_configure(a, foreground=MUTED)))
                t.tag_bind(action, "<Button-1>", lambda e, key=action: self._reply_click(e, key))
            t.tag_raise("sel")
        ref = "reply_%d" % len(self._reply_texts)
        self._reply_texts.append(content)
        if reply_draft(content):
            t.insert("end", "保存为技能", ("hint", "save_skill", ref))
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
        elif action == "save_skill":
            from miniagent.skill_panel import reply_draft
            draft = reply_draft(content)
            if draft:
                win = self.open_skills()
                if win and not win.skill_panel.dirty():
                    win.skill_panel.editor(draft=draft)
        return "break"

    # ── Markdown 富文本渲染 ─────────────────────────────────
    def _render_summary(self, body, content):
        # 摘要复用聊天排版，链接和嵌入控件只属于当前弹层。
        from copy import copy
        view = copy(self)
        view.text = body
        view._welcome_frame = view._hover_link = None
        view._link_targets, view._link_by_url = {}, {}
        view._diagram_bodies, view._user_bubbles, view._tool_wraps = [], [], []
        view.rendering_page = True
        view._report_width = None
        view._on_text_mousewheel = lambda e: body.yview_scroll(-3 if e.delta > 0 else 3, "units") or "break"
        view._configure_tags()
        body.bind("<Configure>", view._resize_reports)
        view._rich_answer(content, follow=False, actions=False)
        body.yview_moveto(0)

    def _rich_answer(self, content: str, follow: Optional[bool] = None, actions=True, full=None) -> None:
        """把 Markdown 解析成标签和控件；模型输出始终当纯文本处理。"""
        from miniagent.mdblocks import parse_markdown
        t = self.text
        if follow is None:
            follow = self._following()
        t.configure(state="normal")
        try:
            for block in parse_markdown(content):
                self._render_block(block, full or content)
            if actions and (full or content).strip():
                self._reply_actions(full or content)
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
                if item.get("task") is not None:
                    marker = "☑ " if item["task"] else "☐ "
                elif item.get("ordered"):
                    marker = "%s. " % (item.get("number") or 1)
                else:
                    marker = "• " if level == 0 else "◦ "
                # 按实际序号宽度确定续行位置，10. 和 1. 不再共用固定缩进。
                indent = 20 + level * self._bubble_font.measure("中 ")
                hang = self._bubble_font.measure(marker)
                li = "li_%d_%d" % (level, hang)
                t.tag_config(li, lmargin1=indent, lmargin2=indent + hang,
                             spacing1=3, spacing2=6, spacing3=6)
                t.insert("end", marker, ("agent", li, "marker"))
                self._render_inline(item.get("text", ""), ("agent", li))
                t.insert("end", "\n", ("agent", li))
        elif kind == "quote":
            for line in block.get("lines") or []:
                depth = max(1, int(line.get("depth", 1)))
                t.insert("end", "▎ " * depth, ("agent", "md_quote", "qbar"))
                self._render_inline(line.get("text", ""), ("agent", "md_quote"))
                t.insert("end", "\n", ("agent", "md_quote"))
        elif kind == "hr":
            rule = tk.Frame(t, height=1, bg=LINE)
            rule.report_rule = True
            rule.configure(width=max(60, t.winfo_width() - 60))
            self._embed(rule)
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
            if kind in ("text", "code"):
                value = token[1]
                style = base
                if kind == "code":
                    style += ("f_code",)
                path = self._report_file(value)
                if path:
                    style += ("md_action", self._link_tag(path))
                elif kind == "code" and value.isascii() and not set(base).intersection(("f_b", "f_i", "f_bi")):
                    style += ("f_mono",)
                t.insert("end", value, style)
            elif kind in ("strong", "em", "strong_em", "strike"):
                tag = {"strong": "f_b", "em": "f_i", "strong_em": "f_bi", "strike": "strike"}[kind]
                if len(base) < 8:
                    self._render_inline(token[1], base + (tag,))
                else:
                    t.insert("end", token[1], base + (tag,))
            elif kind == "math":
                t.insert("end", "$" + token[1] + "$", base + ("f_math",))
            elif kind == "link":
                url = token[2]
                label = token[1] or url
                target = url if self._is_web_url(url) else self._report_file(url)
                if target:
                    t.insert("end", label, base + ("md_action", self._link_tag(target)))
                else:
                    t.insert("end", label, base)
            elif kind == "autolink":
                t.insert("end", token[1], base + ("md_action", self._link_tag(token[1])))
            elif kind == "image":
                label = "［图片：%s］" % (token[1] or "查看")
                if self._is_web_url(token[2]):
                    t.insert("end", label, base + ("md_action", self._link_tag(token[2])))
                else:
                    t.insert("end", label, base)
            elif kind == "footnote":
                t.insert("end", "[%s]" % token[1], base + ("f_sup",))

    def _code_block(self, lang: str, text: str) -> None:
        from miniagent.mdblocks import highlight_code_line
        t = self.text
        lines = text.split("\n")
        # 默认只展开长代码的前 24 行。复制始终使用完整原文。
        bar = tk.Frame(t, bg=CARD)
        tk.Label(bar, text=(lang or "代码").upper(), font=FONT_SMALL_BOLD,
                 fg=MUTED, bg=CARD).pack(side="left", padx=8)
        def copy():
            self.root.clipboard_clear()
            self.root.clipboard_append(text)
            copy_btn.configure(text="已复制")
        copy_btn = tk.Button(bar, text="复制代码", command=copy, font=FONT_SMALL,
                             fg=INK, bg=FIELD_BG, relief="flat", cursor="hand2")
        copy_btn.pack(side="left", padx=4)
        ui_theme.auto_round(bar)
        t.window_create("end", window=bar, padx=20, pady=4)
        t.insert("end", "\n", "agent")
        fold = "fold_code_%s" % t.index("end-1c")
        if len(lines) > 32:
            t.tag_configure(fold, elide=True)
            def toggle():
                hidden = t.tk.getboolean(t.tag_cget(fold, "elide"))
                t.tag_configure(fold, elide=not hidden)
                button.configure(text="收起" if hidden else more)
            more = "展开剩余 %d 行" % (len(lines) - 24)
            button = tk.Button(bar, text=more, command=toggle, font=FONT_SMALL,
                               fg=INK, bg=FIELD_BG, relief="flat")
            button.pack(side="left", padx=4)
            bar.bind("<Destroy>", lambda e: t.tag_delete(fold))
        for index, line in enumerate(lines[:400]):
            base = ("agent", "codeblock")
            if index >= 24 and len(lines) > 32:
                base += (fold,)
            for piece, kind in (highlight_code_line(line, lang) if lang else [(line, "plain")]):
                style = base if kind == "plain" else base + ("tok_" + kind,)
                if not piece.isascii():
                    style += ("code_cn",)
                t.insert("end", piece, style)
            t.insert("end", "\n", base)
        if len(lines) > 400:
            t.insert("end", "仅预览前 400 行，复制代码可获取全文\n", ("code_label", fold))
        t.insert("end", " \n", "codepad")

    def _diagram_card(self, title: str, text: str, source: str) -> None:
        panel = tk.Frame(self.text, bg=CARD, highlightthickness=1, highlightbackground=LINE)
        head = tk.Frame(panel, bg=CARD)
        head.pack(fill="x")
        tk.Label(head, text=title, font=FONT_SMALL_BOLD, bg=CARD, fg=BLUE).pack(
            side="left", padx=(12, 8), pady=(9, 6))
        ui_theme.flat_button(head, "浏览器预览", lambda: self.open_preview(source),
                             bg=BLUE_BG, fg=BLUE, hover_bg=BLUE_BG,
                             font=FONT_SMALL, padx=10, pady=2).pack(side="right", padx=(4, 10), pady=(7, 5))
        def copy_src() -> None:
            self.root.clipboard_clear()
            self.root.clipboard_append(text)
        ui_theme.flat_button(head, "复制源码", copy_src,
                             bg=CARD, fg=MUTED, hover_bg=FIELD_BG,
                             font=FONT_SMALL, padx=8, pady=2).pack(side="right", pady=(7, 5))
        body = tk.Label(panel, text=(text[:1200] + ("…" if len(text) > 1200 else "")),
                        justify="left", anchor="w", font=("Consolas", 10),
                        bg=FIELD_BG, fg=INK, padx=12, pady=10,
                        wraplength=max(300, self.text.winfo_width() - 140))
        body.pack(fill="x", padx=12, pady=(0, 12))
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
        return tag

    def _md_target(self, event):
        tags = self.text.tag_names("@%d,%d" % (event.x, event.y))
        return next((name for name in tags if name in self._link_targets), None)

    def _md_hover_link(self, event, enter):
        t = self.text
        if self._hover_link:
            t.tag_configure(self._hover_link, foreground="")
        self._hover_link = self._md_target(event) if enter else None
        if self._hover_link:
            t.tag_configure(self._hover_link, foreground=self._md_hover)
            t.tag_raise("sel")
        t.configure(cursor="hand2" if enter else "xterm")

    def _report_file(self, name):
        # 仅识别当前目录里的常用交付物，排除网络路径、脚本、快捷方式与目录联接。
        if not name.lower().endswith((".xlsx", ".docx", ".pptx", ".pdf", ".txt", ".csv",
                                      ".png", ".jpg", ".jpeg", ".md")):
            return None
        if name.startswith(("/", "\\")) or any(ch in name for ch in '\0\n\r"<>|?*'):
            return None
        try:
            root = os.path.abspath(self.rt.cfg.get("workspace", "."))
            if os.path.splitdrive(name)[0] and not os.path.isabs(name):
                return None
            path = os.path.abspath(os.path.join(root, name))
            if os.path.normcase(os.path.commonpath([root, path])) != os.path.normcase(root):
                return None
            changes._check(path)
            return path if os.path.isfile(path) else None
        except (OSError, ValueError):
            return None

    def _md_click(self, event):
        target = self._link_targets.get(self._md_target(event))
        if not target:
            return "break"
        if self._is_web_url(target):
            return self._open_url(target)
        try:
            if self._report_file(target) != target:
                raise ValueError("文件已移动或不在当前工作目录。")
            os.startfile(target)
        except (OSError, ValueError) as exc:
            messagebox.showerror("无法打开文件", str(exc), parent=self.root)
        return "break"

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
        seconds = block.get("seconds", 0)
        status = "已思考 %.1f 秒" % seconds if seconds >= 0.1 else "已思考"
        if block.get("truncated"):
            status += "（仅显示前 8000 字）"
        return status

    def _set_thought_head(self, block: Dict[str, Any], collapsed: bool) -> None:
        arrow = "▸" if collapsed else "▾"
        text = "%s %s" % (arrow, self._thought_status(block, collapsed))
        t = self.text
        state = t.cget("state")
        t.configure(state="normal")
        start = t.index(block["head_tag"] + ".first")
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
        t.insert("end", "▾ 正在思考…\n", ("agent", "think_head", head_tag))
        t.tag_config(body_tag, elide=False)
        t.tag_bind(head_tag, "<Enter>", lambda e: t.configure(cursor="hand2"))
        t.tag_bind(head_tag, "<Leave>", lambda e: t.configure(cursor="xterm"))
        block: Dict[str, Any] = {
            "id": idx, "head_tag": head_tag, "body_tag": body_tag, "started": time.monotonic(),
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
        follow = self._following()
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
        block["seconds"] = time.monotonic() - block["started"]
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
        block["collapsed"] = self.follow_output
        try:
            t.tag_configure(block["body_tag"], elide=block["collapsed"])
        except Exception:
            pass
        self._set_thought_head(block, block["collapsed"])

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
        if name == "edit_file":
            if isinstance(arguments.get("edits"), list):
                parts = [str(arguments.get("path", ""))]
                for i, edit in enumerate(arguments["edits"], 1):
                    if isinstance(edit, dict):
                        if "insert_before" in edit or "insert_after" in edit:
                            before = "insert_before" in edit
                            parts.append("第 %d 处 · %s\n%s\n%s" % (
                                i, edit.get("insert_before" if before else "insert_after"),
                                "在该行前插入" if before else "在该行后插入", edit.get("new_string", "")))
                            continue
                        parts.append("第 %d 处 · %s\n%s\n替换为\n%s" % (
                            i, edit.get("range_anchor") or edit.get("anchor") or "原文", edit.get("old_string", ""), edit.get("new_string", "")))
                return "\n\n".join(parts)
            return "%s\n\n原文\n%s\n\n替换为\n%s" % (
                arguments.get("path", ""), arguments.get("old_string", ""), arguments.get("new_string", ""))
        if name in ("write_file", "create_document"):
            path = str(arguments.get("path") or "")
            content = str(arguments.get("content") or "")
            return (path + ("\n" + content if content else "")).strip()
        if name in ("fetch_url", "web_search"):
            return str(arguments.get("url") or arguments.get("query") or "")
        return ""

    def _session_badge(self, item):
        label, color = item.relative_time, SIDE_FAINT
        if item.archived:
            label = "已归档"
        elif self.busy and item.sid == self.current_sid:
            if self.pending_confirms or self.deferred_confirm:
                label, color = "待确认", AMBER
            else:
                label, color = "执行" + "." * (1 + int(time.monotonic()) % 3), BLUE
        # 旧记录的“有失败”只表示某一步出错，不能据此判定整轮异常。
        elif item.last_status in ("失败", "未全部完成", "执行中"):
            label, color = ("中断" if item.last_status == "执行中" else "异常"), RED
        elif item.match_id:
            label, color = "提问", BLUE
        if item.time_lbl.cget("text") != label or item.time_lbl.cget("fg") != color:
            item.time_lbl.configure(text=label, fg=color)

    def _select_session(self, item):
        sid, mid = item.sid, item.match_id
        if self.busy:
            return self._set_status("请等本轮结束后再切换会话")
        if item.archived:
            self._unarchive_session(sid, open_after=True)
        elif not mid or sid != self.current_sid:
            self._load_session(sid)
        if mid and self.current_sid == sid:
            target = db.message_offset(sid, mid)
            page = 0 if target < self.latest_size else 1 + (target - self.latest_size) // PAGE_SIZE
            self._show_page(page, target)

    def _cleanup_backups(self, periodic=False):
        try:
            changes.cleanup()
        except Exception:
            write_log("备份清理失败：" + traceback.format_exc())
        if periodic:
            self.root.after(86400000, lambda: self._cleanup_backups(periodic=True))

    def _show_changes(self, request):
        mid = request["id"]
        # 已撤销或过期的轮次也要记住，避免连续说「撤销」时误选更早的文件。
        if request.get("had_changes"):
            self.latest_change_mid = mid
        status = request.get("task_status")
        if status == "有失败":
            self._append_hint("部分工具调用失败")
        elif status in ("已停止", "已取消", "失败", "未全部完成", "执行中"):
            self._append_hint("已中断" if status == "执行中" else status)
        try:
            rows = changes.records(mid)
        except Exception:
            write_log(traceback.format_exc())
            self._append_hint("文件变更记录暂时无法读取")
            return
        if not rows:
            if request.get("had_changes"):
                self._append_hint("文件备份已过期或已撤销，无法再次恢复。")
            return
        btn = ui_theme.flat_button(self.text, "文件变更 · %d 个文件" % len(rows),
                                   lambda: self._open_changes(mid), bg=FIELD_BG, fg=BLUE)
        self.change_buttons[mid] = btn
        self.latest_change_mid = mid
        self._embed(btn)
        return True

    def _open_changes(self, mid):
        if self.busy:
            return self._set_status("请等当前操作结束后再查看文件变更")
        try:
            rows = changes.records(mid)
        except Exception as exc:
            return messagebox.showerror("读取备份失败", str(exc), parent=self.root)
        if not rows:
            return messagebox.showinfo("文件变更", "备份已过期或已撤销。", parent=self.root)
        win = tk.Toplevel(self.root)
        win.title("文件变更")
        win.transient(self.root)
        win.configure(bg=CARD, padx=14, pady=12)
        _apply_window_icon(win)
        tk.Label(win, text="本地备份保留 7 天。带 * 的文件在命令或脚本运行期间变化，可能来自其他程序。",
                 bg=CARD, fg=MUTED, font=FONT_SMALL).pack(anchor="w")
        listing = tk.Frame(win, bg=CARD)
        listing.pack(fill="x", pady=8)
        tree = ttk.Treeview(listing, columns=("kind", "path"), show="headings", height=6, selectmode="browse")
        for key, title, width in (("kind", "变更", 78), ("path", "文件路径", 560)):
            tree.heading(key, text=title, anchor="w")
            tree.column(key, width=width)
        scroll = ttk.Scrollbar(listing, command=tree.yview)
        tree.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        tree.pack(fill="x")
        from tkinter.scrolledtext import ScrolledText
        view = ScrolledText(win, height=13, width=76, wrap="char", font=FONT_SMALL, relief="flat",
                            bg=CARD, fg=INK, selectbackground=SELECT_BG, selectforeground=SELECT_FG, insertbackground=BLUE)
        view.pack(fill="both", expand=True)
        view.tag_configure("add", foreground=GREEN)
        view.tag_configure("remove", foreground=RED)

        def show(event=None):
            if not tree.selection():
                return
            path = tree.item(tree.selection()[0], "values")[1]
            view.configure(state="normal")
            view.delete("1.0", "end")
            view.insert("end", path + "\n\n")
            for line in changes.preview(mid, path).splitlines():
                tag = "add" if line.startswith("+") else "remove" if line.startswith("-") else ""
                view.insert("end", line + "\n", tag)
            view.configure(state="disabled")

        def refresh(records):
            tree.delete(*tree.get_children())
            for row in records:
                kind = (row["kind"] or "未确认") + (" *" if row["indirect"] else "")
                tree.insert("", "end", values=(kind, row["path"]))
            if records:
                tree.selection_set(tree.get_children()[0])
            else:
                win.destroy()

        def restore(whole):
            keys = tree.get_children() if whole else tree.selection()
            if not keys or self.busy:
                return
            files = [tree.item(key, "values") for key in keys]
            prompt = "确认撤销 %d 个文件的变更？\n新增文件会被删除，其他文件将恢复到本轮开始前。\n\n" % len(files)
            prompt += "\n".join(kind + "  " + path for kind, path in files[:6])
            if len(files) > 6:
                prompt += "\n另有 %d 个文件，请核对窗口中的完整清单。" % (len(files) - 6)
            if any("*" in kind for kind, path in files):
                prompt += "\n包含命令期间的变化，请确认没有其他程序的修改。"
            if not messagebox.askyesno("确认撤销", prompt, default="no", parent=win) or self.busy:
                return
            try:
                changes.undo(mid, [path for kind, path in files])
                self._set_status("已撤销 %d 个文件的变更" % len(files))
            except Exception as exc:
                messagebox.showerror("未全部撤销，请核对剩余文件", str(exc), parent=win)
            # 部分恢复也可能成功，按磁盘上实际剩余的记录更新两处入口。
            try:
                remaining = changes.records(mid)
            except Exception as exc:
                messagebox.showerror("读取备份失败", str(exc), parent=win)
                win.destroy()
                return
            btn = self.change_buttons.get(mid)
            if btn and btn.winfo_exists():
                if remaining:
                    btn.configure(text="文件变更 · %d 个文件" % len(remaining))
                else:
                    btn.configure(text="文件变更已撤销", state="disabled")
            refresh(remaining)

        tree.bind("<<TreeviewSelect>>", show)
        refresh(rows)
        for title, whole in (("撤销整轮", True), ("撤销选中", False)):
            ui_theme.flat_button(win, title, lambda flag=whole: restore(flag),
                                 bg=FIELD_BG, fg=BLUE).pack(side="right", padx=4, pady=(10, 0))
        win.grab_set()
        win.bind("<Escape>", lambda e: win.destroy())
        return win

    def _record_task(self, status, had_changes=False):
        if self.task_mid is None:
            return
        try:
            db.set_task_status(self.task_mid, status, had_changes)
        except Exception as exc:
            write_log("任务记录更新失败：%s" % exc)

    def _start_live(self, plan):
        self.resume_available = False
        # 工具在消息中已经逐行显示，进度区只在模型给出清单时自动展开。
        self.progress_open = False
        self.reviewed_turn = plan
        self.steering = None if plan or self.scheduler.running else live_progress.Steering()
        self.supplements = []
        self.live_started = time.monotonic()
        self.live_bar.grid(row=3, column=0, columnspan=2, sticky="ew")
        self.process_start = self.text.index("end-1c")
        self.thought_start = len(self._thought_blocks)
        self.process_tag = "process_%s" % self.task_mid
        self._activity("正在生成计划" if plan else "等待模型回复")
        self._refresh_live()

    def _activity(self, action):
        self.live_action = action
        self.live_changed = time.monotonic()
        self.live_tick = -1

    def _refresh_live(self):
        if self.live_started is None:
            return
        now = time.monotonic()
        elapsed = int(now - self.live_started)
        if self.live_tick == elapsed:
            return
        self.live_tick = elapsed
        if self.current_sid in self._session_items:
            self._session_badge(self._session_items[self.current_sid][0])
        action = self.live_action
        if self.stop_requested.is_set():
            action = "正在停止，等待当前操作结束"
        elif self.pending_confirms or self.deferred_confirm:
            action = "等待你确认"
        elif self.steering is not None and self.steering.pending():
            action = "补充待送入 · " + action
        self.live_label.configure(text=live_progress.status_text(
            action, elapsed, int(now - self.live_changed)))

    def _mark_process(self):
        # 只标记已经结束的阶段。用户的补充和最后的答复始终留在外面。
        if self.live_started is not None:
            self.text.tag_add(self.process_tag, self.process_start, "end-1c")
            self.process_start = self.text.index("end-1c")

    def _fold_process(self):
        t, tag = self.text, self.process_tag
        spans = t.tag_ranges(tag)
        if not spans:
            return
        count = len(self._tool_cards) - self.progress_start
        seconds = sum(b.get("seconds", 0) for b in self._thought_blocks[self.thought_start:])
        summary = "执行过程"
        if seconds:
            summary += "  ·  思考 %.1f 秒" % seconds
        if count:
            summary += "  ·  %d 次工具调用" % count
        def toggle():
            hidden = t.tag_cget(tag, "elide") != "1"
            t.tag_configure(tag, elide=True if hidden else "")
            button.configure(text=("▸  " if hidden else "▾  ") + summary)
        button = ui_theme.flat_button(t, "执行过程", toggle, bg=BG, fg=MUTED,
                                      hover_bg=BLUE_BG, font=FONT_SMALL, padx=9, pady=4)
        t.configure(state="normal")
        t.insert(spans[0], "\n", "hint")
        t.window_create(spans[0], window=button)
        t.configure(state="disabled")
        t.tag_raise(tag)
        toggle()

    def _reset_progress(self) -> None:
        self.live_plan = []
        self.progress_start = len(self._tool_cards)
        self.progress_end = ""
        self.progress_panel.grid_remove()
        self.progress_rows.pack_forget()
        self.progress_rows.delete(0, "end")
        self.progress_open = True

    def _toggle_progress(self) -> None:
        self.progress_open = not self.progress_open
        self._show_progress()

    def _show_progress(self, end: str = "") -> None:
        # 只统计本轮实际发起的操作，模型的最大轮数不代表任务总步数。
        steps = self._tool_cards[self.progress_start:]
        if len(steps) < 2 and not self.live_plan:
            return
        if end and not self.progress_end:
            self.progress_end = end
            self.progress_open = False
            for step in steps:
                if step["progress"] == "执行中":
                    step["progress"] = "未完成"
        rows = self.progress_rows
        rows.delete(0, "end")
        focus = "end"
        prefix = "－" if self.progress_open else "＋"
        if self.live_plan:
            done = 0
            current = "按助手计划更新"
            for i, (state, label) in enumerate(self.live_plan):
                done += int(state == "completed")
                active = state == "in_progress" and not self.progress_end
                if active:
                    focus = i
                    current = _brief(label, 28)
                title = live_progress.STATES[state]
                if self.progress_end and state != "completed":
                    title = "未确认完成"
                rows.insert("end", "%d   %s   %s" % (i + 1, title, label))
                rows.itemconfigure(i, fg=BLUE if active else GREEN if state == "completed" else MUTED)
            self.progress_head.configure(text="%s  任务清单  ·  %d/%d  ·  %s" %
                                         (prefix, done, len(self.live_plan), self.progress_end or current))
        else:
            counts = {}
            for i, step in enumerate(steps, 1):
                state = step["progress"]
                counts[state] = counts.get(state, 0) + 1
                rows.insert("end", "%d   %s   %s" % (i, state, step["label"]))
                rows.itemconfigure(i - 1, fg={"失败": RED, "执行中": BLUE}.get(state, MUTED))
            summary = ["已完成 %d 步" % counts.get("完成", 0)]
            for state in ("失败", "已取消", "未完成"):
                if counts.get(state):
                    summary.append("%s %d 步" % (state, counts[state]))
            current = self.progress_end or ("正在" + steps[-1]["label"]
                                           if counts.get("执行中") else "等待模型回复")
            self.progress_head.configure(text=prefix + "  任务进度  ·  " + "  ·  ".join(summary + [current]))
        if self.progress_open:
            rows.configure(height=min(4, rows.size()))
            rows.pack(fill="x", padx=8, pady=(0, 4))
            rows.see(focus)
        else:
            rows.pack_forget()
        self.progress_panel.grid(row=2, column=0, columnspan=2, sticky="ew")

    def _tool_card(self, name: str, arguments: Any, risky: bool) -> None:
        wrap = max(140, self.text.winfo_width() - 260)
        card = tk.Frame(self.text, bg=BG)
        head = tk.Frame(card, bg=BG)
        head.pack(fill="x", padx=14, pady=2)
        status = tk.Label(head, text="●", font=("Microsoft YaHei UI", 9, "bold"),
                          bg=BG, fg=BLUE)
        status.pack(side="left")
        title = tk.Label(head, text=_brief(self._tool_title(name, arguments), 42), font=FONT_SMALL,
                         bg=BG, fg=INK, anchor="w", justify="left", wraplength=wrap)
        title.pack(side="left", padx=(8, 8), fill="x", expand=True)
        badge = tk.Label(head, text="等待确认" if risky else "执行中",
                         font=FONT_SMALL, bg=BG, fg=MUTED, padx=5, pady=2)
        badge.pack(side="left")
        self._tool_wraps.append(title)
        preview = self._tool_preview(name, arguments)
        item: Dict[str, Any] = {"name": name, "frame": card, "status": status,
                                "title": title, "badge": badge, "done": False,
                                "preview": preview[:2000] + (" …" if len(preview) > 2000 else "")}
        self._pending_tools.append(item)
        item.update(progress="执行中", label=_brief(title.cget("text"), 30))
        self._tool_cards.append(item)
        if len(self._tool_cards) == self.progress_start + 1:
            self._record_task("执行中")
        self._show_progress()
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
        item["progress"] = "已取消" if cancelled else "失败" if failed else "完成"
        self._show_progress()
        if cancelled:
            item["status"].configure(text="–", fg=MUTED)
            item["title"].configure(text=item["title"].cget("text") + " · 已取消", fg=MUTED)
        elif failed:
            item["status"].configure(text="✗", fg=RED)
        else:
            item["status"].configure(text="✓", fg=GREEN)
        badge_text = "%s 秒" % info["seconds"] if "seconds" in info else ""
        item["badge"].configure(text=badge_text)
        item["done"] = True
        frame = item["frame"]
        bar = tk.Frame(item["badge"].master, bg=BG)
        bar.pack(side="left")
        if item["preview"]:
            output = item["preview"] + "\n\n输出\n" + output
        details = tk.Text(frame, width=56,
                          height=min(10, max(2, 2 + output.count("\n") + len(output) // 60)),
                          wrap="word", font=("Consolas", 9), relief="flat", bd=0,
                          bg=CODE_BG, fg=CODE_FG, padx=10, pady=8, highlightthickness=0)
        details.insert("end", output[:32000])
        if len(output) > 32000:
            details.insert("end", "\n… 仅展示前 32000 个字符")
        details.configure(state="disabled")
        ui_theme.roundify(details, radius=9, outline=None)

        def toggle() -> None:
            if details.winfo_manager():
                details.pack_forget()
                toggle_btn.configure(text="展开详情 ▸")
            else:
                details.pack(fill="x", padx=12, pady=(0, 10))
                toggle_btn.configure(text="收起详情 ▾")

        toggle_btn = tk.Button(bar, text="展开详情 ▸", font=FONT_SMALL,
                               bg=BG, fg=BLUE, relief="flat", cursor="hand2",
                               activebackground=BLUE_BG, padx=9, pady=2, command=toggle)
        toggle_btn.pack(side="left")
        path = info.get("document")
        if path and os.path.splitext(path)[1].lower() in (".docx", ".xlsx"):
            def reveal() -> None:
                try:
                    os.startfile(os.path.dirname(path))
                except OSError as exc:
                    messagebox.showerror("无法打开目录", str(exc), parent=self.root)
            tk.Button(bar, text="打开所在目录", command=reveal, relief="flat", cursor="hand2",
                      bg=BLUE_BG, fg=BLUE, font=FONT_SMALL, padx=8, pady=2).pack(
                          side="left", padx=(6, 0))
        item["result_frame"] = bar
        item["details"] = details
        item["toggle"] = toggle_btn
        if self._following():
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

    def _stream_chunk(self, chunk):
        from miniagent.mdblocks import parse_markdown
        t = self.text
        body = self._md_stream.feed(chunk)
        if not body:
            self._insert(chunk, "agent")
            return
        follow = self._following()
        # 只替换刚闭合的部分，后面尚未成形的内容继续按原文显示。
        rest = chunk[chunk.rfind("\n") + 1:]
        if self._md_stream.lines:
            rest = "".join(self._md_stream.lines) + rest
        t.configure(state="normal")
        try:
            t.delete("md_tail", "end-1c")
            for block in parse_markdown(body):
                # 脚注要排到全文末尾，公式和图表的预览需要完整回复。
                if block["type"] in ("footnotes", "math") or block.get("lang") == "mermaid":
                    self._md_stream.reflow = True
                self._render_block(block, body)
            t.mark_set("md_tail", "end-1c")
            t.insert("end", rest, "agent")
        finally:
            t.configure(state="disabled")
        self._stream_done += len(body)
        if follow:
            t.see("end")

    def _close_answer(self, final: str = "") -> None:
        if self.answer_started:
            # 续写去重可能改变前文，只有最终文本一致时才能复用已排版部分。
            t = self.text
            follow = self._following()
            # 结束流式显示时整段重排，先记住用户正在阅读的位置。
            anchor = t.index("@0,0") if not follow else None
            raw = "".join(self.answer_buf)
            done = getattr(self, "_stream_done", 0) if not final or raw == final else 0
            if getattr(getattr(self, "_md_stream", None), "reflow", False):
                done = 0
            start = t.index("md_tail" if done else "reply_start")
            sample = t.get(anchor, anchor + " +40c") if anchor and t.compare(anchor, ">=", start) else ""
            self._md_stream = None
            t.configure(state="normal")
            t.delete(start, "end-1c")
            t.mark_unset("md_tail")
            t.mark_unset("reply_start")
            t.configure(state="disabled")
            self.answer_started = False
            self._rich_answer((final or raw)[done:], follow, actions=bool(final), full=final or raw)
            if anchor and sample:
                found = t.search(sample, start, stopindex="end", exact=True)
                t.yview(found if found and not t.search(sample, found + " +1c", stopindex="end") else anchor)

    def _tool_result(self, info: Dict[str, Any]) -> None:
        output = str(info.get("output") or "无输出")
        title = "查看结果 · " + _brief(output, 44)
        if "seconds" in info:
            title += "   %s 秒" % info["seconds"]
        panel = tk.Frame(self.text, bg=CARD, highlightthickness=1, highlightbackground=LINE)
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
                details.pack(fill="x", padx=12, pady=(0, 10))
                button.configure(text="－ 收起结果")
        button = tk.Button(panel, text="＋ " + title, command=toggle, font=FONT_SMALL,
                           anchor="w", relief="flat", bg=CARD, fg=BLUE, cursor="hand2",
                           activebackground=FIELD_BG, padx=12, pady=7,
                           wraplength=max(260, self.text.winfo_width()-120))
        button.pack(fill="x")
        details = tk.Text(panel, height=min(8, 2 + len(output)//55 + output.count("\n")),
                          width=46, wrap="word", font=("Consolas", 9), relief="flat",
                          state="disabled", bg=FIELD_BG, fg=INK, padx=10, pady=6)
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
        if kind == "resume_available":
            self.resume_available = True
            return
        if kind == "recovering":
            self._close_thought()
            if not data["text"]:
                self._close_answer()
                self.answer_buf = []
            self._activity(("回复达到长度上限，正在续写" if data["text"] else
                            "输出达到上限，正在重新生成较短的步骤") + "（第 %d 次）" % data["attempt"])
            self._refresh_live()
            return
        if kind == "task_notice":
            if not self.answer_started:
                self._append_hint(str(data))
            self._set_status(str(data))
            return
        if self.live_started is not None:
            if kind in ("delta", "thought_delta"):
                action = "正在撰写回复" if kind == "delta" else "正在分析"
                if self.live_action != action:
                    self._activity(action)
                self.live_changed = time.monotonic()
            elif kind == "step" and not data.get("recovering"):
                self._mark_process()
                self._activity("正在执行任务" if self.reviewed_turn else "等待模型回复")
            elif kind == "tool_call":
                self._activity(_brief(friendly_tool(data.get("name"), data.get("arguments")), 36))
            elif kind in ("tool_result", "live_plan"):
                self._activity("正在整理结果")
            elif kind == "draft":
                self._activity("正在生成文档")
        if kind in ("steered", "milestone", "live_plan"):
            self._close_thought()
            streamed = self.answer_started
            self._close_answer()
            self.answer_buf = []
            if kind == "steered":
                self._mark_process()
                self.supplements.append(data)
                self._insert("我 · 已送入补充要求\n", "me_label")
                self._append_user_text(data)
                self.process_start = self.text.index("end-1c")
            elif kind == "live_plan":
                if not self.live_plan:
                    self.progress_open = True
                self.live_plan = data
                self._show_progress()
            elif not streamed:
                self._append_hint(data)
            return
        if kind == "backup_warning":
            self._append_hint(data)
            return
        if kind == "model_usage":
            self._refresh_usage(*data)
            return
        if kind == "context_usage":
            self.last_usage = data
            return
        if kind == "compact_done":
            from miniagent import context_panel
            context_panel.on_compact_done(self, data if isinstance(data, dict) else {})
            return
        if kind == "auto_compact_done":
            from miniagent import context_panel
            context_panel.on_auto_compact_done(self, data if isinstance(data, dict) else {})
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
                db.rename_session(self.current_sid, title, custom=False)
                self._refresh_sessions()
        elif kind == "thought_delta":
            self._append_thought(str(data or ""))
        elif kind == "delta":
            chunk = str(data or "")
            if not chunk:
                return
            self._close_thought()
            if not self.answer_started:
                self._insert_agent_label()
                self.text.mark_set("reply_start", "end-1c")
                self.text.mark_gravity("reply_start", "left")
                self.answer_started = True
                self._stream_done = 0
                from miniagent.mdblocks import MarkdownStream
                self._md_stream = MarkdownStream()
                self.text.mark_set("md_tail", "reply_start")
                self.text.mark_gravity("md_tail", "left")
            self.answer_buf.append(chunk)
            self._stream_chunk(chunk)
        elif kind == "thought":
            self._append_thought(str(data or ""))
            self._close_thought()
        elif kind == "trajectory":
            self._append_hint("· 思考：" + _brief(data, 200))
        elif kind == "step":
            info = data if isinstance(data, dict) else {}
            self.current_step = int(info.get("step", 1) or 1)
            self.step_max = int(info.get("max", 0) or 0)
            self._set_status("正在处理…")
        elif kind == "draft":
            self._close_thought()
            self._set_status("正在根据文件生成正文…")
            self._append_hint("正在整理已读取的材料，生成 " + data["path"])
        elif kind == "tool_call":
            info = data if isinstance(data, dict) else {}
            self._close_answer()
            self.answer_buf = []
            self._close_thought()
            name = str(info.get("name", "") or "")
            self._tool_card(name, info.get("arguments"), bool(info.get("risky")))
        elif kind == "tool_result":
            info = data if isinstance(data, dict) else {}
            if not self._finish_tool_card(info):
                self._tool_cards.append({"progress": "失败", "label": str(info.get("name", "未知工具"))})
                self._record_task("执行中")
                self._show_progress()
                self._tool_result(info)
        elif kind == "error":
            self._show_progress("执行出错")
            self._close_answer()
            self._close_thought()
            self._cancel_pending_tools()
            provider = str(self.rt.cfg.get("provider", "") or "")
            info = humanize_error(data, provider)
            self._insert("出了问题 · %s\n" % info["title"], "error_title")
            self._insert("%s\n下一步：%s\n"
                         % (info["detail"], _next_action(info.get("action", ""))),
                         "error_body")
            btn = ui_theme.flat_button(self.text, "去设置", self.open_settings,
                                       bg=CARD, fg=BLUE, hover_bg=BLUE_BG,
                                       border=RED, font=FONT_SMALL, padx=12, pady=3)
            self._embed(btn)
            self.error_shown = True
            write_log("对话报错：%s | 原始：%s" % (info["title"], info["raw"]))
        elif kind == "stopped":
            self.task_outcome = "已停止"
            self._show_progress("已停止")
            self._close_answer()
            self._close_thought()
            self._cancel_pending_tools()
            self.answer_buf = []
            self._append_hint("任务已停止，已完成的操作保留。")
        elif kind == "task_outcome":
            self.task_outcome = data
        elif kind == "final":
            self._close_thought()
            # 等同一任务的 worker_done 再解锁，防止旧任务误结束下一轮。
            self.pending_final = str(data or "")
        elif kind == "worker_done":
            self.deferred_confirm = None
            self._show_progress(self.task_outcome or "本轮结束")
            self._close_thought()
            self._cancel_pending_tools()
            if self.follow_output and self.live_started is not None and self.pending_final and not self.error_shown:
                if self.reviewed_turn:
                    self._mark_process()
                self._fold_process()
            self._finish_answer(self.pending_final)
            if getattr(self, "resume_available", False) and not self.error_shown:
                self._resume_button()
            steps = self._tool_cards[self.progress_start:]
            states = {step["progress"] for step in steps}
            # 工具失败后模型可以换方法继续，明确的整轮结果优先于步骤状态。
            status = "失败" if self.error_shown else self.task_outcome
            if not status:
                recovered = self.pending_final.strip() and states <= {"完成", "失败"}
                status = "已完成" if recovered or states <= {"完成"} else "未全部完成"
            if status == "已完成" and self.follow_output:
                self.progress_panel.grid_remove()
            if self.task_mid:
                changed = self._show_changes({"id": self.task_mid})
                if changed or steps or self.scheduler.running or self.task_outcome or self.error_shown:
                    self._record_task(status, bool(changed))
                self._refresh_sessions()
            if self.task_mid and (self.tray_hidden or self.root.state() == "iconic"
                                  or self.scheduler.running or not self.root.focus_displayof()):
                self.notify("MiniAgent · " + status, "打开 MiniAgent 查看本次结果。",
                            status != "已完成")
            self.scheduler.running = False
            self.task_mid = None

    def _resume_button(self):
        sid, count = self.current_sid, self.page_count
        def resume():
            if self.busy or sid != self.current_sid or count != self.page_count:
                return self._set_status("请在最新一条回复后继续")
            if self.input.get("1.0", "end-1c").strip() or self.attachments or self.doc_attachments:
                return self._set_status("输入框已有草稿，请先处理草稿")
            from miniagent.agent import RESUME
            self.send(RESUME)
        self._embed(ui_theme.flat_button(self.text, "继续执行", resume, bg=BLUE_BG, fg=BLUE))

    def _finish_answer(self, final: str) -> None:
        if not self.busy:
            return
        vars(self.rt.memory).pop("turn_skills", None)
        self._close_thought()
        if final and not self.error_shown:
            self.last_reply = final
        if self.answer_started:
            self._close_answer(final)
        elif final and not self.error_shown:
            self._insert_agent_label()
            self._rich_answer(final)
        if self.current_sid and not self.error_shown:
            answer = (final or "").strip() or "".join(self.answer_buf).strip()
            if answer:
                last = self.rt.memory._messages[-1:] or [{}]
                protocol = last[0].get("protocol") if last[0].get("role") == "assistant" else None
                try:
                    meta = {"protocol": protocol} if protocol else {}
                    if self.resume_available:
                        meta["resume_available"] = True
                    if self.supplements:
                        meta["supplements"] = list(self.supplements)
                    db.add_message(self.current_sid, "assistant", answer, meta or None)
                    self.page_count += 1
                except Exception as exc:
                    self.resume_available = False
                    messagebox.showerror(APP_TITLE, "回复未能保存，请复制留存。%s" % exc, parent=self.root)
        if self.page_count > PAGE_SIZE:
            self.latest_size = self.page_count
        if self.current_sid:
            self._sync_memory(self.current_sid)
        self.answer_buf = []
        self._set_idle()

    def _set_idle(self) -> None:
        """解除后台任务占用，恢复输入区可用状态。"""
        self.busy = False
        if self.live_started is not None:
            if self.follow_output:
                self._queue_bottom()
            unsent = self.steering.drain() if self.steering else []
            if self.error_shown or self.stop_requested.is_set():
                unsent = self.supplements + unsent
            if unsent:
                self.input.insert("1.0", "\n".join(unsent) + "\n")
                self._append_hint("补充要求未完成，已放回输入框，请核对后再发。")
            self.live_started = self.steering = None
            self.live_bar.grid_remove()
        self.model_box.configure(state="readonly")
        self.effort_box.configure(state="readonly")
        if getattr(self, "model_menu", None) is not None:
            self.model_menu.refresh_trigger()
        self.perm_box.configure(state="readonly")
        self._reset_interrupt_armed()
        self._sync_send_buttons(force=True)
        self._set_status("")

    def _set_status(self, extra: str) -> None:
        cfg = self.rt.cfg
        provider = str(cfg.get("provider", "") or "")
        model = str(cfg.get("model", "") or "未设置")
        text = "当前：%s · %s" % (_provider_label(provider), model)
        if extra:
            text += " · " + extra
        self.status_var.set(extra or ("离线演示 · 未连接模型" if provider == "mock" else text))
        st = "disabled" if self.busy else "normal"
        cur = "arrow" if self.busy else "hand2"
        for pk_name in ("model_picker", "effort_picker", "perm_picker"):
            pk = getattr(self, pk_name, None)
            if pk is not None:
                try:
                    pk.btn.configure(state=st, cursor=cur)
                except Exception:
                    pass

    def refresh_balance(self, manual: bool = False) -> None:
        """后台查询 DeepSeek 账户余额；不支持查余额的渠道直接隐藏余额行，不占用状态提示。"""
        try:
            configured = bool(deepseek_api.deepseek_root(self.rt.cfg))
        except Exception:
            configured = False
        if not configured:
            if self.balance_label.winfo_manager():
                self.balance_label.pack_forget()
            self.balance_var.set("")
            if manual:
                self._set_status("")
            return
        if not self.balance_label.winfo_manager():
            self.balance_label.pack(before=self.status_row, fill="x", anchor="w")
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
            labels = []
            for m in cat["models"]:
                base_label = "离线演示" if m.get("provider") == "mock" else (m["label"] or m["model"])
                pname = m.get("provider_name") or "" if m.get("provider_id") else ""
                labels.append((pname + " · " + base_label) if pname else base_label)
            self.model_box["values"] = labels
            self._model_ids = [m["id"] for m in cat["models"]]
            cur = cat["active_model"]
            if cur in self._model_ids:
                self.model_box.current(self._model_ids.index(cur))
            else:
                self.model_var.set("")
            entry = self.rt.models.active() or {}
            raw_pairs = effort_choices_for_model(entry)
            t = entry.get("thinking")
            explicit_no_thinking = isinstance(t, dict) and not t.get("supported")
            if explicit_no_thinking or not raw_pairs:
                self._effort_box_map = {}
                self.effort_box["values"] = ["不支持思考"]
                self.effort_var.set("不支持思考")
                self.effort_box.configure(state="disabled")
            else:
                pairs = [("思考·" + l, c) for l, c in raw_pairs]
                self._effort_box_map = {l: c for l, c in pairs}
                labels = [l for l, _ in pairs]
                codes = [c for _, c in pairs]
                self.effort_box["values"] = labels
                self.effort_box.configure(state="readonly")
                cur = effective_effort_code(entry, self.rt.cfg.get("reasoning_effort", ""))
                self.effort_var.set(labels[codes.index(cur)])
            for pk_name in ("model_picker", "effort_picker"):
                pk = getattr(self, pk_name, None)
                if pk is not None:
                    pk.sync()
            mm = getattr(self, "model_menu", None)
            if mm is not None:
                mm.refresh_trigger()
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
        self._switch_model(mid)

    def _switch_model(self, mid: str) -> None:
        result = self.rt.use_model(mid)
        if result.get("ok"):
            recent = [x for x in self._recent_model_ids if x != mid]
            self._recent_model_ids = [mid] + recent[:5]
            self._wire_agent()
            self._set_status("")
            self._append_hint(result["message"])
            self.refresh_balance()
        else:
            messagebox.showwarning("切换失败", str(result.get("message", "")), parent=self.root)
        self._refresh_pickers()
        if self.wizard and self.wizard.winfo_exists() and hasattr(self.wizard, "provider_list_frame"):
            self.wizard.refresh_provider_list()

    def open_model_switcher(self) -> Any:
        if self.busy:
            self._set_status("任务结束后可切换模型")
            return None
        mm = getattr(self, "model_menu", None)
        if mm is not None:
            mm.open()
            return mm.pop
        return None

    def _on_effort_pick(self, event: Any = None) -> None:
        val = self.effort_var.get()
        code = (getattr(self, "_effort_box_map", {}) or {}).get(val)
        if not code:
            try:
                idx = list(self.effort_box["values"]).index(val)
                code = EFFORT_CHOICES[idx][1]
            except (ValueError, IndexError, AttributeError):
                return
        self._set_effort_code(code)

    def _set_effort_code(self, code: str) -> None:
        code = str(code or "").strip().lower()
        if code == "off":
            code = "none"
        entry = self.rt.models.active() or {}
        t = entry.get("thinking")
        if isinstance(t, dict) and not t.get("supported"):
            self._refresh_pickers()
            return
        if isinstance(t, dict) and t.get("supported"):
            code = effective_effort_code({"thinking": t}, code)
        if hasattr(self.rt, "set_model_effort"):
            self.rt.set_model_effort(code)
        else:
            self.rt.cfg.set("reasoning_effort", code)
            self.rt.cfg.save(self.rt.config_path)
        self._refresh_pickers()
        short = {"none": "关闭", "minimal": "极简", "low": "低", "medium": "中",
                 "high": "高", "xhigh": "超高", "max": "最强"}.get(code, code)
        self._append_hint("当前模型的思考强度已设为「%s」" % short)

    def _set_permission_ui(self) -> None:
        labels = [label for label, _ in PERMISSION_MODES]
        codes = [code for _, code in PERMISSION_MODES]
        self.perm_box["values"] = labels
        cur = getattr(self, "permission_mode", "ask")
        self.perm_var.set(labels[codes.index(cur)] if cur in codes else labels[0])
        pk = getattr(self, "perm_picker", None)
        if pk is not None:
            pk.sync()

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
        if not self._confirm_image_input():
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
        # 明确的整轮恢复请求只做本地引导，不交给模型猜测原文件内容。
        if not pending and not docs and not self.scheduler.running and re.fullmatch(
                r"(?:请|帮我|请帮我)?(?:撤销(?:刚才|上次|上一轮)?(?:的)?(?:文件)?(?:修改|变更|操作)?|"
                r"(?:把|将)?(?:刚才|上次|上一轮)?(?:的)?(?:文件|修改|变更)(?:全部)?恢复(?:到)?原样|恢复原样)[。！! ]*", content):
            if self.busy:
                return self._set_status("请等当前操作结束后再撤销")
            if self.input.get("1.0", "end-1c").strip() == content:
                self.input.delete("1.0", "end")
            if not self.page_index and self.latest_change_mid is not None:
                self._open_changes(self.latest_change_mid)
            else:
                messagebox.showinfo("撤销文件修改", "请找到对应回复，点击「文件变更」核对后撤销。备份保留 7 天。",
                                    parent=self.root)
            return
        if self.busy:
            if self.steering is None or self.stop_requested.is_set() or pending or docs:
                self._set_status("当前无法插入，文字已保留，请在任务结束后发送")
                return
            self.steering.put(content)
            self._latest()
            self.input.delete("1.0", "end")
            self.live_tick = -1
            self._refresh_live()
            return
        if self.doc_uploading:
            messagebox.showinfo(APP_TITLE, "文档还在上传解析，等解析完成再发送。", parent=self.root)
            return
        if not pending and not docs and self.scheduler.offer(content):
            return
        if not os.path.isdir(self.rt.cfg.get("workspace", ".")):
            messagebox.showinfo(APP_TITLE, "工作目录不存在，请切换到可用目录。", parent=self.root)
            return
        if not content:
            content = "请看附件" if (pending or docs) else ""
        if docs and min(d["expires"] for d in docs) <= time.time():
            return messagebox.showerror(APP_TITLE, "文档已过期，请移除后重新添加。", parent=self.root)
        from miniagent import context_panel
        context_panel.dismiss(self)
        self.slash_menu.hide()
        self.draft_before_send = self.input.get("1.0", "end-1c")
        self.input.delete("1.0", "end")
        if context_panel.should_auto_compact(self):
            self._latest()
            # 触发自动压缩时先自动整理摘要，完成后（或失败降级后）再接着发这句话。
            context_panel.start_auto_compact(
                self, lambda: self._send_message(content, pending, docs))
            return
        self._send_message(content, pending, docs)

    def _send_message(self, content: str, pending: list, docs: list) -> None:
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
        selected = [] if self.scheduler.running else list(self.rt.memory.chosen)
        if selected:
            meta["skills"] = selected
        if docs:
            meta["uploads"] = [d["file_id"] for d in docs]
            meta["expires"] = min(d["expires"] for d in docs)
        try:
            self.task_mid = db.add_message(self.current_sid, "user", store_text, meta)
        except Exception as exc:
            draft = getattr(self, "draft_before_send", "")
            if draft and not self.input.get("1.0", "end-1c").strip():
                self.input.insert("1.0", draft)
            return messagebox.showerror(APP_TITLE, "消息保存失败，尚未发送。%s" % exc, parent=self.root)
        self.draft_before_send = ""
        # 落库成功才消费草稿。工作线程读取独立副本，避免清空标签时丢掉本轮指令。
        self.rt.memory.turn_skills = selected
        if selected:
            self.rt.memory.chosen.clear()
            self.save_skill_choices()
            self.slash_menu.sync_chips([])
        # 消息落库后才把附件交给历史记录，写入失败仍能直接重发。
        self.attachments = []
        self.doc_attachments = []
        self._refresh_attachments()
        if not self.page_count:
            self._clear_view()
        self._append_user(store_text, selected)
        self._reset_progress()
        first_turn = self.page_count == 0
        if self.scheduler.running:
            self._record_task("执行中")
        if first_turn:
            db.rename_session(self.current_sid, content[:24], custom=False)
            self._refresh_sessions()
        self.page_count += 1
        self.pending_final = ""
        self.task_outcome = ""
        self.stop_requested.clear()
        self.model_box.configure(state="disabled")
        self.effort_box.configure(state="disabled")
        if getattr(self, "model_menu", None) is not None:
            self.model_menu.refresh_trigger()
        self.perm_box.configure(state="disabled")
        self.busy = True
        self._reset_interrupt_armed()
        self._sync_send_buttons(force=True)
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
        self._start_live(plan)
        # 气泡和进度栏都会改变可视高度，等两者就位再跟随。
        self._latest()
        self._set_status("正在生成计划…" if plan else "正在回复…")
        threading.Thread(target=self._chat_worker, args=(agent_content, plan, image_paths, first_turn),
                         daemon=True).start()

    def _sync_send_buttons(self, force: bool = False) -> None:
        """同步圆形发送/停止按钮：参考 Kimi Code，canSend 为假时发送钮 disabled。"""
        try:
            busy = bool(self.busy)
            has_input = bool(self.input.get("1.0", "end-1c").strip()
                             or self.attachments or self.doc_attachments)
            can_send = has_input and not self.doc_uploading
            stopping = self.stop_requested.is_set()
            armed = bool(self.interrupt_armed)
        except Exception:
            return
        sig = (busy, can_send, stopping, armed)
        if not force and sig == self._send_sig:
            return
        self._send_sig = sig
        self.send_button.configure(command=self.send,
                                   state="normal" if can_send else "disabled")
        if busy:
            self.stop_button.configure(state="disabled" if stopping else "normal")
            self.stop_button.set_armed(armed and not stopping)
            if not self.stop_button.winfo_manager():
                self.stop_button.pack(side="right", after=self.send_button, padx=(0, 4))
        else:
            self.stop_button.set_armed(False)
            self.stop_button.pack_forget()

    def _reset_interrupt_armed(self) -> None:
        self.interrupt_armed = False
        if self._interrupt_arm_after is not None:
            try:
                self.root.after_cancel(self._interrupt_arm_after)
            except Exception:
                pass
            self._interrupt_arm_after = None

    def _on_interrupt_arm_timeout(self) -> None:
        if self._interrupt_arm_after is not None:
            try:
                self.root.after_cancel(self._interrupt_arm_after)
            except Exception:
                pass
            self._interrupt_arm_after = None
        self.interrupt_armed = False
        self._sync_send_buttons(force=True)

    def _on_escape_interrupt(self, event: Any = None) -> Any:
        """参考 Kimi Code 的 a8 状态机：运行中按 ESC 先进入 2 秒确认态（显示 ESC），再按一次才中断。"""
        if self.closing or not self.busy or self.stop_requested.is_set():
            return
        if self.confirm_dialog is not None:
            return
        if (getattr(self.root, "_active_popup", None) is not None
                or getattr(self.root, "_action_menu", None) is not None
                or getattr(self.model_menu, "pop", None) is not None):
            return
        if self.slash_menu.items:
            return
        if self.interrupt_armed:
            self._reset_interrupt_armed()
            self.stop()
            return "break"
        self._reset_interrupt_armed()
        self.interrupt_armed = True
        self._interrupt_arm_after = self.root.after(2000, self._on_interrupt_arm_timeout)
        self._sync_send_buttons(force=True)
        self._set_status("再按一次 ESC 停止当前任务，也可直接点击左侧停止按钮")
        return "break"

    def stop(self) -> None:
        # 已启动的外部命令可能仍在写文件，等它返回再结束任务。
        self._reset_interrupt_armed()
        self.stop_requested.set()
        self._sync_send_buttons(force=True)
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
            with usage.track(self.events, self.current_sid), changes.tracking(
                    self.task_mid, self.rt.cfg.get("workspace", "."),
                    lambda msg: self.events.put(("backup_warning", msg))):
                if plan:
                    agent.run_reviewed_plan(
                        content, lambda text: self._ask(text, "plan", plan=True),
                        self.stop_requested.is_set)
                    return
                urls = [attachments.image_data_url(path) for path in (image_paths or [])]
                agent.chat(content, stream=bool(self.rt.cfg.get("stream", True)),
                           cancelled=self.stop_requested.is_set, images=urls or None,
                           want_title=bool(want_title), steering=self.steering)
        except Exception as exc:
            write_log("对话线程异常：\n" + traceback.format_exc())
            self.events.put(("error", str(exc)))
        finally:
            self.events.put(("worker_done", None))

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
                if self.closing:
                    return
            if chunks:
                self._handle(("delta", "".join(chunks)))
            self._refresh_live()
            self._sync_send_buttons()
        except Exception:
            write_log("界面刷新异常：\n" + traceback.format_exc())
        if not self.closing:
            self.root.after(POLL_MS, self._poll)

    def _handle(self, item: Any) -> None:
        if not isinstance(item, tuple) or len(item) != 2:
            return
        kind, data = item
        if kind == "tray" and self.tray and not self.closing:
            self._tray_action(data)
            return
        if kind == "confirm":
            self._open_confirm(data if isinstance(data, dict) else {})
            return
        if kind == "ask_user":
            self._open_ask_user(data if isinstance(data, dict) else {})
            return
        if kind == "config_tool_changed":
            self._apply_config_tool_change(data if isinstance(data, dict) else {})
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
        agent.live_progress = True
        if live_progress.PROMPT not in agent.extra_system:
            agent.extra_system.append(live_progress.PROMPT)
        self.refresh_context()
        agent.on_event = self._on_event_from_worker
        agent.confirm = self._confirm_from_worker
        self.session_grants.clear()
        agent.permission_check = self._needs_approval
        # 桌面端禁止全局自动放行，只有相同联网请求可以在会话内复用许可。
        agent.auto_confirm = False
        self._attach_ask_handler()

    def _attach_ask_handler(self) -> None:
        ctx = getattr(self.rt, "ctx", None)
        if ctx is not None:
            ctx.ask_user_handler = self._ask_user_from_worker
            ctx.config_changed_handler = self._on_config_tool_changed

    def _on_config_tool_changed(self, payload: Dict[str, Any]) -> None:
        self.events.put(("config_tool_changed", payload if isinstance(payload, dict) else {}))

    def _apply_config_tool_change(self, data: Dict[str, Any]) -> None:
        try:
            target_theme = str(data.get("ui_theme_mode") or "").strip()
            if target_theme in ("dark", "light") and target_theme != self.theme_mode:
                self.set_theme_mode(target_theme, persist=False)
            self._wire_agent()
            self._refresh_pickers()
            if getattr(self, "model_menu", None) is not None:
                self.model_menu.refresh_trigger()
            self.refresh_balance()
        except Exception:
            write_log("刷新配置变更界面失败：\n" + traceback.format_exc())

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
        if getattr(getattr(self, "scheduler", None), "running", False):
            if self._sensitive_arguments(arguments):
                return True
            mode = "ask"
        if tool.name == "update_config" and str(arguments.get("action", "")).lower() in ("get", "read", "status"):
            return False
        if mode == "never":
            return False
        if tool.name == "update_config" and (arguments.get("provider") or arguments.get("model")
                                              or arguments.get("active_model")):
            return True
        if mode == "auto":
            # 必要时询问：普通调用自动放行，敏感文件与危险命令仍要确认。
            if self._sensitive_arguments(arguments):
                return True
            if tool.name == "run_command" and self._dangerous_command(arguments):
                return True
            return False
        # 清理本轮临时文件只能删本轮专属目录，每次询问模式下也自动放行。
        if tool.name == "delete_temp_files" and tool.source == "builtin":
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
        if tool.name == "update_config":
            safe_args = json.loads(json.dumps(arguments, ensure_ascii=False))
            if isinstance(safe_args.get("provider"), dict) and safe_args["provider"].get("api_key"):
                safe_args["provider"]["api_key"] = "（新 Key 已填写，此处隐藏显示）"
            text = "AI 想要更新 MiniAgent 的配置（自动备份并立即生效）\n\n" + json.dumps(
                safe_args, ensure_ascii=False, indent=2)
        if tool.name == "create_document" and tool.source == "builtin":
            path = os.path.abspath(os.path.join(self.rt.cfg.get("workspace", "."), arguments["path"]))
            text = "新建文件（不会覆盖已有文件）\n%s\n\n内容预览\n%s" % (path, arguments["content"])
        if tool.source == "builtin" and tool.name == "edit_file":
            text = "局部编辑（全部匹配后一次写入）\n工作目录：%s\n%s" % (
                self.rt.cfg.get("workspace", "."), self._tool_preview(tool.name, arguments))
        if tool.source == "builtin" and tool.name == "write_file":
            text = changes.write_preview(self.rt.cfg.get("workspace", "."), arguments)
        if tool.name in ("run_command", "python_eval"):
            text += "\n\n仅尝试备份工作目录内的普通文件（最多 2000 个、64 MB）。命令可能产生无法撤销的更改。"
        if tool.name in ("read_file", "grep_text", "get_symbols"):
            text += "\n\n读取的内容可能随对话发送给当前模型。"
        return self._ask(text, tool.name, key)

    def _ask(self, text: str, name: str, key: str = "", plan: bool = False) -> bool:
        rec = {"event": threading.Event(), "allow": False, "can_remember": bool(key)}
        rec["deadline"] = time.monotonic() + CONFIRM_TIMEOUT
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
        remaining = int(rec["deadline"] - time.monotonic()) if "deadline" in rec else CONFIRM_TIMEOUT
        if remaining <= 0:
            rec["event"].set()
            return
        if self.tray_hidden and self.notify("MiniAgent · 等待确认", "请在 90 秒内打开窗口确认，超时自动拒绝。", True):
            self.deferred_confirm = data
            return
        if self.tray_hidden:
            self._restore_window()
        elif self.root.state() == "iconic":
            self.notify("MiniAgent · 等待确认", "请打开窗口确认操作。", True)
        self.pending_confirms.append(rec)
        if self._dialog_alive():
            # 同时只允许一个确认框；后来的直接拒绝，避免堆积
            rec["allow"] = False
            rec["event"].set()
            return
        try:
            self.confirm_dialog = ConfirmDialog(
                self.root, rec, str(data.get("text", "") or ""), self._confirm_done, timeout=remaining)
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

    def _ask_user_from_worker(self, questions: List[Dict[str, Any]]) -> Dict[str, Any]:
        if self.closing or self.stop_requested.is_set():
            return {"answers": {}, "note": "任务已停止或程序正在退出，用户未能作答。"}
        timeout = 300
        rec = {"event": threading.Event(), "allow": False, "answers": {},
               "deadline": time.monotonic() + timeout}
        try:
            self.events.put(("ask_user", {"record": rec, "questions": questions}))
            answered = rec["event"].wait(timeout)
            answers = rec.get("answers") or {}
            if answered and answers and not self.stop_requested.is_set() and not self.closing:
                return {"answers": answers}
        except Exception:
            write_log("提问等待异常：\n" + traceback.format_exc())
        return {"answers": {}, "note": "用户未作答（可能跳过、超时或停止了任务），请根据上下文自行判断继续，不要重复提问。"}

    def _open_ask_user(self, data: Dict[str, Any]) -> None:
        rec = data.get("record")
        questions = data.get("questions") or []
        if not isinstance(rec, dict) or not questions:
            if isinstance(rec, dict):
                rec["event"].set()
            return
        if self.stop_requested.is_set() or self.closing:
            rec["event"].set()
            return
        if self.tray_hidden or self.root.state() == "iconic":
            self.notify("MiniAgent · 想听听你的想法", "AI 在执行中有问题想问你，打开窗口查看。", True)
            self._restore_window()
        # 同时只保留一个交互弹窗，避免确认框和提问框叠在一起卡住用户。
        if self._dialog_alive() or (self.question_dialog is not None and self.question_dialog.winfo_exists()):
            rec["event"].set()
            return
        self.pending_confirms.append(rec)
        try:
            timeout = max(10, int((rec.get("deadline") or (time.monotonic() + 300)) - time.monotonic()))
            self.question_dialog = AskUserDialog(
                self.root, rec, questions, self._ask_user_done, timeout=timeout)
            self.question_dialog.lift()
        except Exception:
            write_log("提问弹窗创建失败：\n" + traceback.format_exc())
            rec["event"].set()
            self._ask_user_done(rec)

    def _ask_user_done(self, rec: Dict[str, Any]) -> None:
        self.question_dialog = None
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
            cfg = self.rt.cfg
            active = self.rt.models.active() or {}
            if (active.get("provider_id") or
                    (active.get("api_base") and active["api_base"].rstrip("/") !=
                     str(cfg.get("api_base") or "").rstrip("/"))):
                import uuid as _uuid
                mid = "default"
                if self.rt.models.get(mid):
                    mid = "custom-" + _uuid.uuid4().hex[:6]
            else:
                mid = self.rt.models.active_id() or "default"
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
            self.rt.models.set_active(mid)
            self.rt.rebuild_llm()
            self._wire_agent()
        except Exception as exc:
            write_log("重建模型后端失败：\n" + traceback.format_exc())
            _fatal("模型没切换成功", str(exc))
            return
        self._refresh_pickers()
        self._set_status("")
        self.refresh_balance()
        self._append_hint(str(result.get("message", "") or "设置已保存"))

    def set_theme_mode(self, mode: str, persist: bool = True) -> str:
        """切换深色/浅色模式：只刷新界面颜色与样式，不重建会话或模型。"""
        mode = ui_theme.MODE_LIGHT if mode == ui_theme.MODE_LIGHT else ui_theme.MODE_DARK
        if persist:
            self.rt.cfg.set("ui_theme_mode", mode)
            try:
                from miniagent.onboarding import config_target
                self.rt.cfg.save(config_target(self.rt.cfg))
            except Exception as exc:
                write_log("保存界面主题失败：%s" % exc)
        if getattr(self, "context_popup", None) is not None:
            try:
                from miniagent import context_panel
                context_panel.dismiss(self)
            except Exception:
                pass
        for attr in ("_active_popup", "_action_menu"):
            active = getattr(self.root, attr, None)
            if active is not None:
                try:
                    active.close()
                except Exception:
                    pass
        ui_theme.retheme_widgets(self.root, mode)
        self.theme_mode = mode
        _sync_theme_globals()
        self.root.configure(bg=BG)
        _setup_ttk_style(self.root)
        self._configure_tags()
        self.text.configure(bg=BG, fg=INK, selectbackground=SELECT_BG, selectforeground=SELECT_FG)
        try:
            focused = self.root.focus_get()
            self.inp_card.configure(highlightbackground=BLUE if focused is self.input else LINE)
        except Exception:
            self.inp_card.configure(highlightbackground=LINE)
        for name in ("model_picker", "effort_picker", "perm_picker"):
            pk = getattr(self, name, None)
            if pk is not None:
                try:
                    pk.sync()
                except Exception:
                    pass
        if getattr(self, "model_menu", None) is not None:
            self.model_menu.close()
            self.model_menu.refresh_trigger()
        if getattr(self, "plus_menu", None) is not None:
            self.plus_menu.close()
        for item, _select, _more in list(self._session_items.values()):
            self._set_session_hover(item, getattr(item, "_hover", False))
        for frame in list(self._project_items.values()):
            self._set_project_hover(frame, getattr(frame, "_hover", False))
        wf = getattr(self, "_welcome_frame", None)
        if wf is not None:
            try:
                if wf.winfo_exists():
                    self._build_welcome()
            except Exception:
                pass
        if self.progress_panel.winfo_manager():
            self._show_progress(self.progress_end)
        _apply_window_icon(self.root)
        for child in self.root.winfo_children():
            if isinstance(child, tk.Toplevel):
                try:
                    if child.wm_state() != "withdrawn":
                        _apply_window_icon(child)
                except Exception:
                    pass
        if self._wizard_alive():
            try:
                self.wizard.nav_sep.configure(bg=LINE)
                self.wizard.refresh_theme_cards()
                self.wizard.select_page(self.wizard.active_page)
            except Exception:
                pass
        return mode

    # ── 关闭 ──
    def enable_tray(self):
        if sys.platform != "win32":
            return
        try:
            from miniagent.tray import Tray
            self.tray = Tray(_window_icon_path(), self.events)
        except Exception:
            write_log("系统托盘不可用，将保留正常退出方式：" + traceback.format_exc())

    def notify(self, title, body, warning=False):
        return bool(self.tray and self.tray.notify(title, body, warning))

    def _close_window(self):
        # 点窗口 X 直接最小化到托盘，不弹确认框或气泡通知；仅托盘右键菜单退出程序。
        if not self.tray:
            return self.on_close()
        self.tray_hidden = True
        if self.scheduler.win and self.scheduler.win.winfo_exists():
            self.scheduler.win.destroy()
        self.root.withdraw()

    def _restore_window(self):
        self.tray_hidden = False
        self.root.deiconify()
        self.root.lift()
        self.root.focus_force()
        # 隐藏期间只等待用户决定，恢复时再创建模态框。
        if self.deferred_confirm:
            data, self.deferred_confirm = self.deferred_confirm, None
            self._open_confirm(data)
        elif self._dialog_alive():
            self.confirm_dialog.lift()
            self.confirm_dialog.focus_force()

    def _tray_action(self, action):
        if action == "restart":
            if not self.tray.add():
                self.tray.close()
                self.tray = None
                if self.tray_hidden:
                    self._restore_window()
            return
        if action == "menu":
            # 托盘事件已在 Tk 主线程分发，主窗口隐藏时也能独立弹出菜单。
            owner = self.root.grab_current() or self.root
            items = [
                ("sparkle", "打开 MiniAgent", "", lambda: self._tray_action("show")),
                ("clock", "定时任务", "", lambda: self._tray_action("cron")),
                "sep",
                ("close", "退出 MiniAgent", "", lambda: self._tray_action("exit")),
            ]
            menu = ui_theme.ActionMenu(owner, items)
            menu.open(*self.root.winfo_pointerxy())
            menu.pop.focus_force()
            return
        if not action:
            return
        if action == "exit":
            return self.on_close(force=True)
        self._restore_window()
        if not self._dialog_alive():
            if action == "cron":
                self.scheduler.open()

    def on_close(self, force: bool = False) -> None:
        if self.busy and not force:
            if not messagebox.askokcancel(APP_TITLE, "还在回复中，确定要退出吗？",
                                          parent=self.root):
                return
        self.closing = True
        if self.tray:
            self.tray.close()
            self.tray = None
        if self.deferred_confirm:
            self.pending_confirms.append(self.deferred_confirm["record"])
            self.deferred_confirm = None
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
        "filter": "请检查输入内容，调整后再发送。",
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


def _instance_event(name):
    """同一 Windows 登录会话内，后启动的进程只通知已有窗口。"""
    import ctypes
    from ctypes import wintypes
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateEventW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.BOOL, wintypes.LPCWSTR]
    kernel.CreateEventW.restype = wintypes.HANDLE
    kernel.SetEvent.argtypes = [wintypes.HANDLE]
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    ctypes.set_last_error(0)
    handle = kernel.CreateEventW(None, False, False, name)
    if not handle:
        raise ctypes.WinError(ctypes.get_last_error())
    if ctypes.get_last_error() == 183:  # ERROR_ALREADY_EXISTS
        try:
            if not kernel.SetEvent(handle):
                raise ctypes.WinError(ctypes.get_last_error())
        finally:
            kernel.CloseHandle(handle)
        return None
    return kernel, handle


def main() -> int:
    base_dir = _bootstrap()
    frozen = bool(getattr(sys, "frozen", False)) or hasattr(sys, "_MEIPASS")
    selftest = os.environ.get("MINIAGENT_SELFTEST", "").strip()
    if selftest:
        return _run_selftest(base_dir, frozen, selftest)
    event = None
    if os.name == "nt":
        try:
            event = _instance_event(r"Local\MiniAgent.Desktop.Restore.v1")
            if event is None:
                return 0
        except OSError as exc:
            _fatal("无法检查运行状态", str(exc))
            return 1
    try:
        root = tk.Tk()
        root.withdraw()
    except Exception as exc:
        _fatal("窗口创建失败", str(exc) + "\n" + traceback.format_exc())
        if event:
            event[0].CloseHandle(event[1])
        return 1
    try:
        rt = _make_runtime(base_dir, frozen)
        app = DesktopApp(root, rt, base_dir, frozen)
        if event:
            kernel, handle = event
            def restore():
                if not app.closing:
                    root.after(350, restore)
                    if kernel.WaitForSingleObject(handle, 0) == 0:
                        app._restore_window()
                        modal = root.grab_current()
                        if modal:
                            modal.winfo_toplevel().lift()
                            modal.focus_force()
            restore()
        app.enable_tray()
        root.deiconify()
        try:
            root.state("zoomed")
        except tk.TclError:
            pass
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
    finally:
        _release_icons()
        if event:
            event[0].CloseHandle(event[1])
    return 0


if __name__ == "__main__":
    sys.exit(main())
