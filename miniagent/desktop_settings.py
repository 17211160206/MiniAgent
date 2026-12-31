"""设置窗口、供应商管理和离线自检。"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import tkinter as tk
from tkinter import messagebox, ttk
from typing import Any, Dict, List, Optional

from . import agents_md, autostart, model_catalog, ui_theme, web_tools
from .config import Config, home_dir as _home_dir, key_needs_reentry
from .models import OVERRIDABLE_FIELDS, headers_to_text, parse_headers_text
from .onboarding import PRESETS, apply_setup, check_setup, test_connection
from .util import LOG, ensure_parent, read_text, write_text
from .window_style import _apply_window_icon

_PROJECT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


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


def _start_offline_check():
    # 独立进程隔离自检的临时用户目录，关闭设置不会中止检查。
    exe = os.path.join(os.path.dirname(sys.executable), "python.exe") if os.name == "nt" else sys.executable
    script = os.path.join(_PROJECT_DIR, "tests", "desktop_check.py")
    if not os.path.isfile(script):
        raise FileNotFoundError("缺少自检文件，请重新完整解压或安装。")
    os.makedirs(_home_dir(), exist_ok=True)
    with open(os.path.join(_home_dir(), "selfcheck.txt"), "wb") as report:
        return subprocess.Popen([exe, "-B", "-E", "-s", "-X", "utf8", script],
                                cwd=_PROJECT_DIR, stdin=subprocess.DEVNULL, stdout=report,
                                stderr=subprocess.STDOUT, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


# ── 设置向导（首次打开 / 右上角「设置」）───────────────────────
class SetupWizard(tk.Toplevel):
    """首次启动直接配置模型，日常设置按需创建各分栏。"""

    def __init__(self, parent: Any, app: "DesktopApp", first_run: bool = False):
        tk.Toplevel.__init__(self, parent)
        self.app = app
        self.first_run = first_run
        self.test_result: Optional[Dict[str, Any]] = None
        cfg = app.rt.cfg
        if first_run:
            # 首次引导只连接官方地址，不复用第三方平台的密钥。
            state = check_setup(cfg)
            defaults = _preset("cloud")["config"]
            self.model_var = tk.StringVar(value=defaults["model"])
            self.base_var = tk.StringVar(value=defaults["api_base"])
            self.key_var = tk.StringVar()

        self.title("设置 · MiniAgent")
        self.transient(parent)
        self.configure(bg=ui_theme.CARD)
        _apply_window_icon(self)

        self.pages = {}
        self.nav = {}
        self.active_page = ""
        if not first_run:
            self._build_navigation()
        page_bg = ui_theme.CARD if not first_run else ui_theme.BG
        outer = tk.Frame(self, bg=page_bg, padx=24, pady=20)
        self.pages["model"] = outer
        outer.pack(fill="both", expand=True)
        tk.Label(outer, text="配置 DeepSeek 模型" if first_run else "模型服务",
                 font=ui_theme.SETTINGS_TITLE, bg=page_bg, fg=ui_theme.INK,
                 anchor="w").pack(fill="x")
        tk.Label(outer, text="填入 DeepSeek API Key 即可开始对话。" if first_run else "选好平台后，点击模型旁的「使用」即可切换。首次连接请先添加平台。",
                 font=ui_theme.FONT_SMALL, bg=page_bg, fg=ui_theme.MUTED, anchor="w",
                 justify="left").pack(fill="x", pady=(5, 14))

        buttons = tk.Frame(outer, bg=page_bg)
        buttons.pack(fill="x", side="bottom", pady=(14, 2))
        if first_run:
            self.test_btn = ui_theme.settings_button(buttons, "测试连接", self._on_test)
            self.test_btn.pack(side="left")
            ui_theme.settings_button(buttons, "保存并开始",
                                     self._on_save, True).pack(side="right")
        else:
            ui_theme.settings_button(buttons, "完成",
                                     lambda: self._close(checked=True), True).pack(side="right")

        if first_run:
            card = tk.Frame(outer, bg=ui_theme.FIELD_BG, padx=14, pady=11, highlightthickness=1,
                            highlightbackground=ui_theme.LINE)
            card.pack(fill="x", pady=(0, 16))
            cicon = tk.Label(card, image=ui_theme.icon_image("sparkle", ui_theme.BLUE, 18), bg=ui_theme.FIELD_BG)
            cicon.pack(side="left", anchor="n", pady=2)
            ctext = tk.Frame(card, bg=ui_theme.FIELD_BG)
            ctext.pack(side="left", fill="x", expand=True, padx=(10, 0))
            tk.Label(ctext, text="云端模型 · DeepSeek",
                     font=ui_theme.FONT_BOLD, bg=ui_theme.FIELD_BG, fg=ui_theme.BLUE,
                     anchor="w").pack(fill="x")
            tk.Label(ctext, text="默认使用 DeepSeek，测试或保存前请核对下方服务地址。",
                     font=ui_theme.FONT_SMALL, bg=ui_theme.FIELD_BG, fg=ui_theme.MUTED, anchor="w").pack(fill="x", pady=(2, 0))

            detail = tk.Frame(outer, bg=ui_theme.CARD, padx=16, pady=10, highlightthickness=1, highlightbackground=ui_theme.LINE)
            detail.pack(fill="x")
            detail.columnconfigure(1, weight=1)

            rows = (("模型名", self.model_var, ""), ("服务地址", self.base_var, ""),
                    ("API Key", self.key_var, "*"))
            for r, (label_text, var, show) in enumerate(rows):
                tk.Label(detail, text=label_text, font=ui_theme.FONT_SMALL, bg=ui_theme.CARD, fg=ui_theme.INK, anchor="e", width=11).grid(
                    row=r, column=0, sticky="e", pady=6)
                bf = ui_theme.BorderedField(detail, var, width=30, show=show, font=ui_theme.FONT_SMALL)
                bf.frame.grid(row=r, column=1, sticky="ew", pady=6, padx=(12, 0))
                if show == "*":
                    self.key_entry = bf.entry
                    def reveal():
                        hidden = bool(self.key_entry.cget("show"))
                        self.key_entry.configure(show="" if hidden else "*")
                        visibility.configure(text="隐藏" if hidden else "显示")
                    self.key_visibility = visibility = ui_theme.flat_button(bf.frame, "显示", reveal, fg=ui_theme.BLUE)
                    visibility.pack(side="right", before=bf.entry)

            self.key_hint = tk.StringVar()
            same_base = str(cfg.get("api_base") or "").rstrip("/") == defaults["api_base"].rstrip("/")
            if same_base and state.get("api_key_set"):
                self.key_hint.set("服务地址不变时可留空，换地址请重新填写 Key。")
            else:
                self.key_hint.set("Key 只保存在你自己的用户目录里，不会写进项目文件夹，可在 platform.deepseek.com 申请。")
            tk.Label(detail, textvariable=self.key_hint, font=ui_theme.FONT_SMALL, bg=ui_theme.CARD,
                     fg=ui_theme.MUTED, anchor="w", justify="left", wraplength=430).grid(
                row=3, column=0, columnspan=2, sticky="w", pady=(2, 0))
        else:
            ws = tk.Frame(outer, bg=ui_theme.CARD, highlightthickness=1, highlightbackground=ui_theme.LINE)
            ws.pack(fill="both", expand=True)
            self.bind("<MouseWheel>", self._on_model_wheel, add="+")
            self.provider_workspace = ws
            left_wrap = tk.Frame(ws, bg=ui_theme.FIELD_BG, width=236, highlightthickness=1, highlightbackground=ui_theme.LINE)
            left_wrap.pack(side="left", fill="y")
            left_wrap.pack_propagate(False)
            self._prov_left_wrap = left_wrap

            left_add_bar = tk.Frame(left_wrap, bg=ui_theme.FIELD_BG)
            left_add_bar.pack(side="bottom", fill="x", padx=10, pady=10)
            self._mini_btn(left_add_bar, "＋ 添加平台", self._add_provider_dialog, True).pack(fill="x")

            left_cv = tk.Canvas(left_wrap, bg=ui_theme.FIELD_BG, highlightthickness=0, bd=0, width=234)
            left_sb = ttk.Scrollbar(left_wrap, orient="vertical", command=left_cv.yview)
            left_cv.configure(yscrollcommand=left_sb.set)
            left_sb.pack(side="right", fill="y")
            left_cv.pack(side="left", fill="both", expand=True)
            self.provider_list_frame = tk.Frame(left_cv, bg=ui_theme.FIELD_BG)
            left_win = left_cv.create_window((0, 0), window=self.provider_list_frame, anchor="nw")
            self.provider_list_frame.bind(
                "<Configure>", lambda e: left_cv.configure(scrollregion=left_cv.bbox("all")) or left_cv.itemconfigure(left_win, width=left_cv.winfo_width()), add="+")
            left_cv.bind("<Configure>", lambda e: left_cv.itemconfigure(left_win, width=e.width), add="+")
            self._prov_left_cv = left_cv

            self.provider_detail_frame = tk.Frame(ws, bg=ui_theme.CARD, padx=16, pady=12)
            self.provider_detail_frame.pack(side="left", fill="both", expand=True)
            self._selected_provider_id = ""
            self._model_search_var = tk.StringVar()
            self._model_search_var.trace_add("write", self._on_model_search_change)
            self.refresh_provider_list()


        # 按实际内容定高，避免不同电脑字体/缩放下把底部按钮裁掉
        self.update_idletasks()
        if first_run:
            width = min(self.winfo_screenwidth() - 24, max(560, self.winfo_reqwidth()))
            height = max(0, self.winfo_reqheight())
        else:
            width = min(self.winfo_screenwidth() - 32, 1160)
            height = min(max(640, self.winfo_screenheight() - 70), 820)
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
        self.minsize(min(width, 940) if not first_run else width, min(height, 620) if not first_run else height)
        self.resizable(True, True)

        ui_theme.auto_round(self)
        self.protocol("WM_DELETE_WINDOW", self._close)
        try:
            self.grab_set()
        except Exception:
            pass
        self.lift()
        self.focus_force()

    def _build_navigation(self):
        rail_bg = ui_theme.NAV_BG
        self._rail_bg = rail_bg
        rail = tk.Frame(self, bg=rail_bg, width=188)
        self.nav_rail = rail
        rail.pack(side="left", fill="y")
        rail.pack_propagate(False)
        self.nav_sep = tk.Frame(self, width=1, bg=ui_theme.LINE)
        self.nav_sep.pack(side="left", fill="y")
        brand_row = tk.Frame(rail, bg=rail_bg)
        brand_row.pack(fill="x", padx=16, pady=(22, 20))
        tk.Label(brand_row, text="设置", font=("Microsoft YaHei UI", 14, "bold"),
                 bg=rail_bg, fg=ui_theme.INK, anchor="w").pack(side="left", padx=(10, 0))
        self._nav_icon_kinds = {}
        entries = (("general", "通用", "gear"), ("appearance", "外观", "sun"),
                   ("model", "模型服务", "chip"),
                   ("skills", "技能管理", "sparkle"))
        for key, title, icon_kind in entries:
            if key == "skills":
                tk.Frame(rail, height=1, bg=ui_theme.LINE).pack(fill="x", padx=14, pady=10)
                tk.Label(rail, text="扩展", font=ui_theme.FONT_SMALL, bg=rail_bg, fg=ui_theme.MUTED,
                         anchor="w").pack(fill="x", padx=18, pady=(2, 5))
            holder = tk.Frame(rail, bg=rail_bg, padx=0)
            holder.pack(fill="x", padx=10, pady=2)
            self._nav_icon_kinds[key] = icon_kind
            btn = tk.Button(holder, text="  " + title, anchor="w", font=ui_theme.FONT, relief="flat",
                            image=ui_theme.icon_image(icon_kind, ui_theme.MUTED, 16), compound="left",
                            bd=0, padx=10, pady=9, cursor="hand2", activebackground=ui_theme.BLUE_BG,
                            activeforeground=ui_theme.BLUE, highlightthickness=0,
                            bg=rail_bg, fg=ui_theme.INK, command=lambda k=key: self.select_page(k))
            btn.pack(fill="x", padx=(3, 0))
            btn.bind("<Enter>", lambda e, b=btn, k=key: b.configure(
                bg=ui_theme.NAV_ACTIVE if k == self.active_page else ui_theme.FIELD_BG))
            btn.bind("<Leave>", lambda e, b=btn, k=key: b.configure(
                bg=ui_theme.NAV_ACTIVE if k == self.active_page else ui_theme.NAV_BG))
            self.nav[key] = btn
        close_btn = tk.Button(rail, text="  关闭设置", command=self._close, font=ui_theme.FONT_SMALL,
                              relief="flat", bg=rail_bg, fg=ui_theme.MUTED, cursor="hand2",
                              anchor="w", padx=10, pady=8, activebackground=ui_theme.FIELD_BG)
        close_btn.pack(side="bottom", fill="x", padx=10, pady=14)
        self._select_initial = "model"

    def select_page(self, key):
        if self.first_run or key not in self.nav:
            return
        if key == "skills" and self.app.busy:
            messagebox.showinfo("技能管理", "请等待当前任务结束后管理技能。", parent=self)
            return
        if key not in self.pages:
            page = tk.Frame(self, bg=ui_theme.CARD, padx=26, pady=22)
            if key == "skills":
                from miniagent.skill_panel import SkillPanel
                self.skill_panel = SkillPanel(self.app, page)
            elif key == "appearance":
                self._appearance(page)
            else:
                self._general(page)
            self.pages[key] = page
        for name, page in self.pages.items():
            if name != key:
                page.pack_forget()
        self.pages[key].pack(fill="both", expand=True)
        ui_theme.auto_round(self.pages[key])
        self.active_page = key
        rail_bg = ui_theme.NAV_BG
        self._rail_bg = rail_bg
        for name, button in self.nav.items():
            active = name == key
            button.master.configure(bg=ui_theme.BLUE_BG if active else rail_bg)
            button.configure(bg=ui_theme.BLUE_BG if active else rail_bg,
                             fg=ui_theme.BLUE if active else ui_theme.INK,
                             image=ui_theme.icon_image(self._nav_icon_kinds.get(name, "gear"),
                                                       ui_theme.BLUE if active else ui_theme.MUTED, 16),
                             font=ui_theme.FONT_BOLD if active else ui_theme.FONT)
            ui_theme.roundify(button.master, radius=9, outline=None)
            ui_theme.roundify(button, radius=9)

    def _theme_preview(self, parent: Any, mode: str) -> Any:
        pal = ui_theme.PALETTES[mode]
        cv = tk.Canvas(parent, height=96, bg=pal["BG"], highlightthickness=0, bd=0)
        cv._static_theme_preview = True

        def draw(event: Any = None) -> None:
            cv.delete("all")
            w = max(180, cv.winfo_width())
            cv.create_rectangle(0, 0, w, 96, fill=pal["BG"], outline="")
            cv.create_rectangle(0, 0, 58, 96, fill=pal["SIDE_BG"], outline="")
            cv.create_rectangle(9, 10, 49, 19, fill=pal["BLUE"], outline="")
            for y, width in ((27, 38), (37, 32), (47, 36)):
                cv.create_rectangle(9, y, 9 + width, y + 5,
                                    fill=pal["SIDE_ACTIVE"] if y == 27 else pal["SIDE_CARD"], outline="")
            cv.create_rectangle(105, 10, w - 14, 24, fill=pal["ME_BUBBLE"], outline="")
            cv.create_rectangle(70, 32, w - 14, 70, fill=pal["CARD"], outline=pal["LINE"])
            cv.create_rectangle(78, 39, 92, 45, fill=pal["BLUE"], outline="")
            cv.create_rectangle(96, 40, 164, 44, fill=pal["LINE"], outline="")
            cv.create_rectangle(78, 51, w - 26, 54, fill=pal["FIELD_BG"], outline="")
            cv.create_rectangle(70, 76, w - 14, 89, fill=pal["CARD"], outline=pal["LINE"])
            cv.create_oval(w - 31, 78, w - 21, 88, fill=pal["BLUE"], outline="")
        cv.bind("<Configure>", draw)
        cv.after_idle(draw)
        return cv

    def _appearance(self, page: Any) -> None:
        tk.Label(page, text="外观", font=ui_theme.SETTINGS_TITLE, bg=ui_theme.CARD, fg=ui_theme.INK).pack(anchor="w")
        tk.Label(page, text="选择界面颜色模式，点击后立即生效并自动保存。", font=ui_theme.FONT_SMALL,
                 bg=ui_theme.CARD, fg=ui_theme.MUTED).pack(anchor="w", pady=(5, 18))
        wrap = tk.Frame(page, bg=ui_theme.CARD)
        wrap.pack(fill="x")
        wrap.columnconfigure(0, weight=1, uniform="theme")
        wrap.columnconfigure(1, weight=1, uniform="theme")
        self._theme_cards = {}
        for col, mode, name, hint in ((0, ui_theme.MODE_DARK, "深色模式", "深色界面与深色标题栏"),
                                      (1, ui_theme.MODE_LIGHT, "浅色模式", "明亮界面与浅色标题栏")):
            card = tk.Frame(wrap, bg=ui_theme.CARD, padx=14, pady=13, cursor="hand2",
                            highlightthickness=1, highlightbackground=ui_theme.LINE)
            card.grid(row=0, column=col, sticky="ew", padx=(0 if col == 0 else 8, 8 if col == 0 else 0))
            cv = self._theme_preview(card, mode)
            cv.pack(fill="x", pady=(0, 12))
            btn = tk.Button(card, text=name, font=("Microsoft YaHei UI", 11, "bold"),
                            relief="flat", bd=0, cursor="hand2", pady=7,
                            command=lambda m=mode: self.app.set_theme_mode(m, True))
            btn.pack(fill="x")
            tk.Label(card, text=hint, font=ui_theme.FONT_SMALL, bg=card.cget("bg"), fg=ui_theme.MUTED).pack(pady=(7, 0))
            self._theme_cards[mode] = (card, btn)
            for w in (card, cv, btn):
                w.bind("<Button-1>", lambda e, m=mode: self.app.set_theme_mode(m, True), add="+")
        tip = tk.Frame(page, bg=ui_theme.FIELD_BG, padx=14, pady=11, highlightthickness=1,
                       highlightbackground=ui_theme.LINE)
        tip.pack(fill="x", pady=(16, 0))
        tk.Label(tip, text="提示：切换主题只会改变界面外观，不会影响模型、会话或文件。",
                 font=ui_theme.FONT_SMALL, bg=ui_theme.FIELD_BG, fg=ui_theme.MUTED, anchor="w").pack(fill="x")
        self.refresh_theme_cards()

    def refresh_theme_cards(self) -> None:
        cards = getattr(self, "_theme_cards", None)
        if not cards:
            return
        current = self.app.theme_mode
        for mode, (card, btn) in cards.items():
            if not card.winfo_exists():
                continue
            selected = mode == current
            bg = ui_theme.BLUE_BG if selected else ui_theme.CARD
            card.configure(bg=bg, highlightbackground=ui_theme.BLUE if selected else ui_theme.LINE)
            btn.configure(bg=bg, fg=ui_theme.BLUE if selected else ui_theme.INK,
                          activebackground=bg, activeforeground=ui_theme.BLUE if selected else ui_theme.INK)
            for child in card.winfo_children():
                if isinstance(child, tk.Label):
                    child.configure(bg=bg, fg=ui_theme.BLUE if selected and child.cget("text") == btn.cget("text") else ui_theme.MUTED)

    def _general(self, page):
        tk.Label(page, text="通用", font=ui_theme.SETTINGS_TITLE, bg=ui_theme.CARD, fg=ui_theme.INK).pack(anchor="w")
        tk.Label(page, text="设置启动方式、检查运行环境或查看快捷键。", font=ui_theme.FONT_SMALL,
                 bg=ui_theme.CARD, fg=ui_theme.MUTED).pack(anchor="w", pady=(5, 14))
        row = tk.Frame(page, bg=ui_theme.CARD, padx=16, pady=10, highlightthickness=1, highlightbackground=ui_theme.LINE)
        row.pack(fill="x", pady=(0, 16))
        tk.Label(row, text="登录 Windows 后自动启动", bg=ui_theme.CARD, fg=ui_theme.INK, font=ui_theme.FONT_SMALL).pack(side="left")
        def update_label():
            old = getattr(self, "_general_switch", None)
            if old is not None:
                try:
                    old.destroy()
                except tk.TclError:
                    pass
            try:
                control = ui_theme.settings_switch(row, autostart.is_enabled(), toggle)
            except Exception:
                control = ui_theme.flat_button(row, "状态未知，重试", update_label)
            self._general_switch = control
            control.pack(side="right")

        def toggle():
            try:
                autostart.toggle()
            except Exception as exc:
                messagebox.showerror("切换开机自启失败", str(exc), parent=self)
            update_label()

        update_label()
        check = tk.Frame(page, bg=ui_theme.CARD, padx=16, pady=8, highlightthickness=1, highlightbackground=ui_theme.LINE)
        check.pack(fill="x", pady=(0, 12))
        tk.Label(check, text="检查桌面组件和内置工具，无需 API Key", bg=ui_theme.CARD,
                 fg=ui_theme.MUTED, font=ui_theme.FONT_SMALL).pack(side="left")
        self.check_btn = ui_theme.settings_button(check, "离线自检", self._offline_check)
        self.check_btn.pack(side="right")
        self._check_status()

        rules_card = tk.Frame(page, bg=ui_theme.CARD, padx=16, pady=12, highlightthickness=1,
                              highlightbackground=ui_theme.LINE)
        rules_card.pack(fill="x", pady=(0, 12))
        tk.Label(rules_card, text="自定义规则（AGENTS.md）", bg=ui_theme.CARD, fg=ui_theme.INK,
                 font=ui_theme.FONT_BOLD).pack(anchor="w")
        tk.Label(rules_card, text="和 Kimi Code 一样用 Markdown 文件定制行为：全局规则对所有项目生效，项目规则只对当前目录生效。"
                                  "保存后自动热更新，无需重启。",
                 bg=ui_theme.CARD, fg=ui_theme.MUTED, font=ui_theme.FONT_SMALL,
                 justify="left", wraplength=680).pack(anchor="w", pady=(4, 8))
        self.agents_rules_info = tk.Label(rules_card, text="", bg=ui_theme.CARD, fg=ui_theme.MUTED,
                                          font=ui_theme.FONT_SMALL, justify="left", anchor="w")
        self.agents_rules_info.pack(fill="x", pady=(0, 8))
        rules_btns = tk.Frame(rules_card, bg=ui_theme.CARD)
        rules_btns.pack(anchor="w")
        ui_theme.flat_button(rules_btns, "编辑全局 AGENTS.md",
                             lambda: self._edit_agents_md("global"),
                             bg=ui_theme.FIELD_BG, fg=ui_theme.INK, hover_bg=ui_theme.BLUE_BG,
                             font=ui_theme.FONT_SMALL, padx=12, pady=5).pack(side="left", padx=(0, 8))
        ui_theme.flat_button(rules_btns, "编辑当前项目 AGENTS.md",
                             lambda: self._edit_agents_md("project"),
                             bg=ui_theme.FIELD_BG, fg=ui_theme.INK, hover_bg=ui_theme.BLUE_BG,
                             font=ui_theme.FONT_SMALL, padx=12, pady=5).pack(side="left")
        self._refresh_agents_card()

        box = tk.Frame(page, bg=ui_theme.CARD, padx=16, pady=12, highlightthickness=1, highlightbackground=ui_theme.LINE)
        box.pack(fill="x")
        tk.Label(box, text="快捷键", bg=ui_theme.CARD, fg=ui_theme.INK, font=ui_theme.FONT_BOLD).pack(anchor="w", pady=(0, 8))
        for text, shortcut in (("快捷操作与技能", "/"), ("发送消息", "Enter"),
                               ("输入换行", "Shift + Enter"), ("新建对话", "Ctrl + N"),
                               ("搜索对话", "Ctrl + F"), ("粘贴图片", "Ctrl + V")):
            line = tk.Frame(box, bg=ui_theme.CARD)
            line.pack(fill="x", pady=4)
            tk.Label(line, text=text, bg=ui_theme.CARD, fg=ui_theme.INK, font=ui_theme.FONT_SMALL).pack(side="left")
            tk.Label(line, text=shortcut, bg=ui_theme.FIELD_BG, padx=10, pady=2, fg=ui_theme.MUTED,
                     font=("Consolas", 9)).pack(side="right")

    def _agents_rule_dir(self, scope: str) -> str:
        if scope == "global":
            return str(getattr(self.app.rt, "home", "") or _home_dir())
        return str(self.app.rt.cfg.get("workspace", ".") or ".")

    def _refresh_agents_card(self):
        if not getattr(self, "agents_rules_info", None):
            return
        lines = []
        for label, scope in (("全局", "global"), ("当前项目", "project")):
            path = agents_md.rules_file(self._agents_rule_dir(scope))
            state = "已配置" if agents_md.read_rules_file(path).strip() else "未创建（点击按钮新建）"
            lines.append("%s：%s · %s" % (label, state, path))
        self.agents_rules_info.configure(text="\n".join(lines))

    def _edit_agents_md(self, scope: str):
        path = agents_md.rules_file(self._agents_rule_dir(scope))
        title = "编辑全局 AGENTS.md" if scope == "global" else "编辑当前项目 AGENTS.md"
        win = tk.Toplevel(self)
        win.title(title)
        win.geometry("720x560")
        win.configure(bg=ui_theme.CARD)
        win.transient(self)
        _apply_window_icon(win)
        top = tk.Frame(win, bg=ui_theme.CARD, padx=16, pady=12)
        top.pack(fill="x")
        tk.Label(top, text=title, bg=ui_theme.CARD, fg=ui_theme.INK,
                 font=ui_theme.SETTINGS_TITLE).pack(anchor="w")
        path_label = tk.Label(top, text=path, bg=ui_theme.FIELD_BG, fg=ui_theme.MUTED,
                              font=ui_theme.FONT_SMALL, anchor="w", justify="left",
                              padx=8, pady=4, wraplength=660)
        path_label.pack(fill="x", pady=(8, 4))
        tk.Label(top, text="支持热更新：保存后正在进行的对话下一步、或下一轮对话都会自动读取新内容。",
                 bg=ui_theme.CARD, fg=ui_theme.MUTED, font=ui_theme.FONT_SMALL).pack(anchor="w")

        body = tk.Frame(win, bg=ui_theme.CARD, padx=16)
        body.pack(fill="both", expand=True)
        editor = tk.Text(body, wrap="word", font=("Consolas", 10), relief="flat",
                         bg=ui_theme.FIELD_BG, fg=ui_theme.INK, insertbackground=ui_theme.INK,
                         padx=12, pady=10)
        editor.pack(fill="both", expand=True, pady=(6, 10))
        initial = read_text(path) if os.path.isfile(path) else ""
        editor.insert("1.0", initial or "")
        editor.focus_set()

        def do_save():
            content = editor.get("1.0", "end-1c")
            try:
                ensure_parent(path)
                write_text(path, content)
                agents_md.invalidate_cache(path)
            except Exception as exc:
                messagebox.showerror("保存失败", str(exc), parent=win)
                return False
            self._refresh_agents_card()
            messagebox.showinfo("已保存", "自定义规则已保存并立即生效：\n" + path, parent=win)
            return True

        bottom = tk.Frame(win, bg=ui_theme.CARD, padx=16, pady=12)
        bottom.pack(fill="x")
        ui_theme.flat_button(bottom, "保存", do_save, bg=ui_theme.BLUE, fg="#FFFFFF",
                             hover_bg=ui_theme.BLUE_HOVER, font=ui_theme.FONT_SMALL,
                             padx=16, pady=5).pack(side="right", padx=(8, 0))
        ui_theme.flat_button(bottom, "关闭", win.destroy, bg=ui_theme.FIELD_BG, fg=ui_theme.INK,
                             hover_bg=ui_theme.BLUE_BG, font=ui_theme.FONT_SMALL,
                             padx=16, pady=5).pack(side="right")
        win._save_for_test = do_save
        return win

    def _offline_check(self):
        if getattr(self.app, "check_process", None) is not None:
            return
        try:
            self.app.check_process = _start_offline_check()
        except OSError as exc:
            return messagebox.showerror("无法开始自检", str(exc), parent=self)
        self._check_status()

    def _check_status(self):
        process = getattr(self.app, "check_process", None)
        if process is None:
            return
        code = process.poll()
        if code is None:
            self.check_btn.config(text="自检中…", state="disabled")
            self.after(500, self._check_status)
            return
        self.app.check_process = None
        self.check_btn.config(text="离线自检", state="normal")
        report = os.path.join(_home_dir(), "selfcheck.txt")
        status = "自检通过" if code == 0 else "自检未通过"
        if messagebox.askyesno(status, status + "。要打开报告吗？\n" + report, parent=self):
            try:
                os.startfile(report)
            except OSError as exc:
                messagebox.showerror("报告打开失败", str(exc), parent=self)

    # ── 多供应商与模型管理（参考 Kimi Code /provider）──
    @staticmethod
    def _fmt_ctx(n: Any) -> str:
        try:
            n = int(n or 0)
        except (TypeError, ValueError):
            n = 0
        if n <= 0:
            return "上下文未知"
        if n >= 1000000:
            return ("%.1fM" % (n / 1000000.0)).replace(".0M", "M")
        if n >= 1000:
            return "%dK" % round(n / 1000.0)
        return str(n)

    @staticmethod
    def _cap_tags(m: Dict[str, Any]) -> str:
        tags: List[str] = []
        it = m.get("input_types") or []
        if isinstance(it, list):
            if "image" in it:
                tags.append("图片")
            if "video" in it:
                tags.append("视频")
            if "pdf" in it:
                tags.append("PDF")
        t = m.get("thinking")
        if isinstance(t, dict) and t.get("supported"):
            tags.append("思考")
        return " · ".join(tags)

    def refresh_provider_list(self) -> None:
        box = getattr(self, "provider_list_frame", None)
        if box is None or not box.winfo_exists():
            return
        for child in box.winfo_children():
            child.destroy()
        detail = getattr(self, "provider_detail_frame", None)
        for child in detail.winfo_children():
            child.destroy()

        models = self.app.rt.model_catalog().get("models", [])
        providers = self.app.rt.models.providers()
        loose = [m for m in models if not m.get("provider_id")]
        active_pid = next((m.get("provider_id") for m in models if m.get("active")), "")

        valid_keys = [p["id"] for p in providers] + (["__loose__"] if loose else [])
        if getattr(self, "_selected_provider_id", "") not in valid_keys:
            if active_pid and active_pid in valid_keys:
                self._selected_provider_id = active_pid
            elif providers:
                self._selected_provider_id = providers[0]["id"]
            elif loose:
                self._selected_provider_id = "__loose__"
            else:
                self._selected_provider_id = ""

        tk.Label(box, text="平台（%d）" % len(providers), font=ui_theme.FONT_SMALL,
                 bg=ui_theme.FIELD_BG, fg=ui_theme.MUTED, anchor="w").pack(fill="x", padx=12, pady=(10, 6))

        def add_left_row(key: str, title: str, count: int, is_active: bool) -> None:
            sel = self._selected_provider_id == key
            bg = ui_theme.BLUE_BG if sel else ui_theme.FIELD_BG
            row = tk.Frame(box, bg=bg, cursor="hand2")
            row.pack(fill="x", padx=6, pady=1)
            inner = tk.Frame(row, bg=bg, cursor="hand2")
            inner.pack(fill="x", padx=8, pady=7)
            lbl = tk.Label(inner, text=title, font=ui_theme.FONT_SMALL_BOLD if sel else ui_theme.FONT_SMALL,
                           bg=bg, fg=ui_theme.BLUE if sel else ui_theme.INK, anchor="w", cursor="hand2")
            lbl.pack(side="left", fill="x", expand=True)
            dot = None
            if is_active:
                dot = tk.Label(inner, text="●", font=("Microsoft YaHei UI", 8), bg=bg, fg=ui_theme.BLUE)
                dot.pack(side="right", padx=(0, 4))
            cnt = tk.Label(inner, text=str(count), font=ui_theme.FONT_SMALL, bg=bg, fg=ui_theme.MUTED)
            cnt.pack(side="right")
            ws = (row, inner, lbl, cnt) + ((dot,) if dot is not None else ())
            for w in ws:
                w.bind("<Button-1>", lambda e, k=key: self._select_provider(k))
                w.bind("<Enter>", lambda e, ws=ws, s=sel: [x.configure(bg=ui_theme.CARD if not s else ui_theme.BLUE_BG) for x in ws])
                w.bind("<Leave>", lambda e, ws=ws, s=sel: [x.configure(bg=ui_theme.BLUE_BG if s else ui_theme.FIELD_BG) for x in ws])

        for p in providers:
            pms = [m for m in models if m.get("provider_id") == p.get("id")]
            add_left_row(p["id"], p.get("name", ""), len(pms), any(m.get("active") for m in pms))
        if loose:
            add_left_row("__loose__", "独立模型", len(loose), any(m.get("active") for m in loose))



        if self._selected_provider_id == "__loose__":
            tk.Label(detail, text="独立模型", font=ui_theme.FONT_BOLD, bg=ui_theme.CARD, fg=ui_theme.INK).pack(anchor="w")
            tk.Label(detail, text="这些模型单独保存了连接信息，可在「更多」中编辑。",
                     font=ui_theme.FONT_SMALL, bg=ui_theme.CARD, fg=ui_theme.MUTED, anchor="w").pack(fill="x", pady=(4, 10))
            self._build_detail_models(detail, loose)
        elif self._selected_provider_id:
            prov = self.app.rt.models.get_provider(self._selected_provider_id)
            if prov:
                self._build_provider_detail(detail, prov, [m for m in models if m.get("provider_id") == prov["id"]])
        else:
            tk.Label(detail, text="还没有平台", font=ui_theme.FONT_BOLD, bg=ui_theme.CARD, fg=ui_theme.INK).pack(anchor="w", pady=(20, 6))
            tk.Label(detail, text="点击「＋ 添加平台」，选择 DeepSeek、Kimi 或百炼等平台，填入 API Key 后选择模型。",
                     font=ui_theme.FONT_SMALL, bg=ui_theme.CARD, fg=ui_theme.MUTED, wraplength=560,
                     justify="left", anchor="w").pack(fill="x")

    def _select_provider(self, key: str) -> None:
        if key != self._selected_provider_id:
            self._model_search_var.set("")
            self._selected_provider_id = key
            self.refresh_provider_list()

    def _build_provider_detail(self, parent: Any, prov: Dict[str, Any], models: List[Dict[str, Any]]) -> None:
        head = tk.Frame(parent, bg=ui_theme.CARD)
        head.pack(fill="x")
        tk.Label(head, text=prov.get("name", ""), font=("Microsoft YaHei UI", 12, "bold"),
                 bg=ui_theme.CARD, fg=ui_theme.INK).pack(side="left")
        self._fetch_button = self._mini_btn(head, "添加模型", lambda: self._fetch_models_dialog(prov), True)
        self._fetch_button.pack(side="right")
        test_btn = self._mini_btn(head, "测试连接", lambda: self._test_provider(prov, test_btn))
        test_btn.pack(side="right", padx=6)
        self._more_menu(head, [
            ("编辑连接", lambda: self._edit_provider_dialog(prov)),
            ("手动添加模型", lambda: self._edit_model_dialog(prov)),
            ("更新模型参数", lambda: self._sync_metadata_for_provider(prov)),
            ("删除平台", lambda: self._delete_provider(prov)),
        ])
        if not prov.get("api_key"):
            self._mini_btn(head, "填写 API Key", lambda: self._edit_provider_dialog(prov)).pack(side="right")

        if (prov.get("type") in ("openai", "openai_compat") and prov.get("api_key")
                and not web_tools.is_bailian(prov)):
            row = tk.Frame(parent, bg=ui_theme.CARD)
            row.pack(fill="x", pady=(8, 0))
            info = tk.Label(row, font=ui_theme.FONT_SMALL, bg=ui_theme.CARD,
                            fg=ui_theme.MUTED, anchor="w", justify="left")

            def refresh(reset=False):
                search = web_tools.capability(prov, "search", reset)
                fetch = web_tools.capability(prov, "fetch", reset)
                info.configure(text=f"联网搜索  {search}    ·    网页抓取  {fetch}")

            refresh()
            self._mini_btn(row, "下次使用时重测", lambda: refresh(True)).pack(side="right")
            info.pack(side="left", fill="x", expand=True)
            info.bind("<Configure>", lambda event: info.configure(wraplength=max(100, event.width)))

        self._build_detail_models(parent, models, provider=prov)

    def _build_detail_models(self, parent: Any, models: List[Dict[str, Any]],
                             provider: Optional[Dict[str, Any]] = None) -> None:
        bar = tk.Frame(parent, bg=ui_theme.CARD)
        bar.pack(fill="x", pady=(10, 6))
        tk.Label(bar, text="模型（%d）" % len(models), font=ui_theme.FONT_BOLD,
                 bg=ui_theme.CARD, fg=ui_theme.INK).pack(side="left")
        if len(models) > 6 or self._model_search_var.get():
            search_wrap = tk.Frame(bar, bg=ui_theme.CARD)
            search_wrap.pack(side="right", padx=(0, 8))
            tk.Label(search_wrap, text="搜索", font=ui_theme.FONT_SMALL, bg=ui_theme.CARD, fg=ui_theme.MUTED).pack(side="left", padx=(0, 4))
            s_entry = tk.Entry(search_wrap, textvariable=self._model_search_var, font=ui_theme.FONT_SMALL, width=16,
                               bg=ui_theme.FIELD_BG, fg=ui_theme.INK, insertbackground=ui_theme.BLUE,
                               relief="flat", bd=3, highlightthickness=1, highlightbackground=ui_theme.LINE)
            s_entry.pack(side="left")

        wrap = tk.Frame(parent, bg=ui_theme.CARD, height=290)
        wrap.pack(fill="both", expand=True)
        wrap.pack_propagate(False)
        cv = tk.Canvas(wrap, bg=ui_theme.CARD, highlightthickness=0, bd=0)
        sb = ttk.Scrollbar(wrap, orient="vertical", command=cv.yview)
        cv.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        cv.pack(side="left", fill="both", expand=True)
        inner = tk.Frame(cv, bg=ui_theme.CARD)
        win_id = cv.create_window((0, 0), window=inner, anchor="nw")
        inner.bind("<Configure>", lambda e: cv.configure(scrollregion=cv.bbox("all")), add="+")
        cv.bind("<Configure>", lambda e: cv.itemconfigure(win_id, width=e.width), add="+")

        self._model_list_cv = cv
        self._detail_models_cache = (models, provider, inner)
        self._render_detail_models()

    def _on_model_search_change(self, *args: Any) -> None:
        if hasattr(self, "_detail_models_cache"):
            try:
                self._render_detail_models()
            except Exception:
                pass

    def _render_detail_models(self) -> None:
        models, provider, inner = self._detail_models_cache
        if not inner.winfo_exists():
            return
        for child in inner.winfo_children():
            child.destroy()
        q = self._model_search_var.get().strip().lower()
        shown = [m for m in models if not q or q in (str(m.get("label", "")) + " " + str(m.get("model", ""))).lower()]
        if not shown:
            tk.Label(inner, text="点击「添加模型」从平台选择，也可在「更多」中手动添加。" if not models else "没有匹配的模型",
                     font=ui_theme.FONT_SMALL, bg=ui_theme.CARD, fg=ui_theme.MUTED, pady=16).pack(anchor="w")
            return
        prov = provider or {}
        for m in shown:
            row = tk.Frame(inner, bg=ui_theme.FIELD_BG, padx=10, pady=7)
            row.pack(fill="x", pady=(0, 6))
            mid = m.get("id")
            active = bool(m.get("active"))
            enabled = bool(m.get("enabled", True))

            info = tk.Frame(row, bg=ui_theme.FIELD_BG)
            info.pack(side="left", fill="x", expand=True)
            r1 = tk.Frame(info, bg=ui_theme.FIELD_BG)
            r1.pack(fill="x")
            lbl = m.get("label") or m.get("model")
            name_txt = ("✓ " if active else "") + lbl
            tk.Label(r1, text=name_txt, font=ui_theme.FONT_SMALL_BOLD if active else ui_theme.FONT_SMALL,
                     bg=ui_theme.FIELD_BG, fg=ui_theme.BLUE if active else (ui_theme.INK if enabled else ui_theme.MUTED),
                     anchor="w").pack(side="left")
            if m.get("user_overrides"):
                tk.Label(r1, text="已自定义", font=("Microsoft YaHei UI", 8), bg=ui_theme.FIELD_BG,
                         fg=ui_theme.BLUE, padx=4).pack(side="left")
            if not enabled:
                tk.Label(r1, text="已停用", font=("Microsoft YaHei UI", 8), bg=ui_theme.FIELD_BG,
                         fg=ui_theme.MUTED, padx=4).pack(side="left")

            sub = self._fmt_ctx(m.get("context_window"))
            tags = self._cap_tags(m)
            if tags:
                sub += "  ｜  " + tags
            tk.Label(info, text=sub, font=("Microsoft YaHei UI", 8), bg=ui_theme.FIELD_BG,
                     fg=ui_theme.MUTED, anchor="w", justify="left").pack(fill="x", pady=(2, 0))

            native = (prov.get("type") in ("openai", "openai_compat") and web_tools.is_bailian(prov))
            if native:
                scope = dict(prov, model=m.get("model"))
                status = "搜索 %s  ·  抓取 %s" % (web_tools.capability(scope, "search"),
                                               web_tools.capability(scope, "fetch"))
                tk.Label(info, text=status, font=ui_theme.FONT_SMALL, fg=ui_theme.MUTED,
                         bg=ui_theme.FIELD_BG, anchor="w", justify="left", wraplength=305).pack(fill="x")

            btns = tk.Frame(row, bg=ui_theme.FIELD_BG)
            btns.pack(side="right", padx=(8, 0))
            if m.get("enabled", True) and not active:
                self._mini_btn(btns, "使用", lambda i=mid: self.app._switch_model(i)).pack(side="left", padx=(0, 4))
            elif active:
                tk.Label(btns, text="当前使用", font=ui_theme.FONT_SMALL, bg=ui_theme.BLUE_BG, fg=ui_theme.BLUE,
                     padx=7, pady=2).pack(side="left")
            actions = [("编辑模型", lambda pr=prov, e=m: self._edit_model_dialog(pr, e))]
            if native:
                def reset_web(config=scope):
                    for op in ("search", "fetch"):
                        web_tools.capability(config, op, reset=True)
                    self._render_detail_models()
                actions.append(("下次使用时重测联网能力", reset_web))
            if provider is not None:
                actions.append(("停用" if enabled else "启用",
                                lambda i=mid, en=enabled: self._toggle_model(i, not en)))
            if provider is not None or len(self.app.rt.models.entries()) > 1:
                actions.append(("删除模型", lambda i=mid: self._delete_model(i)))
            self._more_menu(btns, actions)

    def _more_menu(self, parent, actions):
        def show():
            items = []
            for label, callback in actions:
                if label.startswith("删除"):
                    items.append("sep")
                items.append((None, label, "", callback))
            # 和技能页共用主题菜单，右边缘对齐按钮。
            menu = ui_theme.ActionMenu(button, items)
            menu.open(button.winfo_rootx(), button.winfo_rooty(), min_width=158, align_right=True)

        button = self._mini_btn(parent, "更多 ▾", show)
        button.pack(side="right", padx=6)

    def _toggle_model(self, mid: str, enabled: bool) -> None:
        self.app.rt.toggle_model(mid, enabled)
        self._after_provider_change()

    def _sync_metadata_for_provider(self, prov: Dict[str, Any]) -> None:
        """合并接口实报、模型目录与命名规则刷新元数据（跳过用户手改字段与兜底默认值）。"""
        pid = prov.get("id", "")
        home = self.app.rt.home
        entries = [m for m in self.app.rt.model_catalog().get("models", [])
                   if m.get("provider_id") == pid]
        result_box: List[Any] = []

        def work():
            by_id = {}
            try:
                remote = model_catalog.fetch_remote_models(prov, home=home, allow_catalog_network=True)
                by_id = {m.get("id"): m for m in remote.get("models", []) if m.get("id")}
            except Exception as exc:
                LOG.debug("同步参数拉取接口模型失败，改用本地目录与规则: %s", exc)
            cat_models = {}
            cat_id = model_catalog.infer_catalog_id(prov)
            if cat_id:
                try:
                    cat_models = model_catalog.lookup_catalog_models(cat_id, home, allow_network=False) or {}
                except Exception:
                    cat_models = {}
            info_list = []
            for m in entries:
                mid = m.get("model", "")
                merged = by_id.get(mid)
                if merged is None:
                    cat_info = model_catalog._lookup_in_catalog(cat_models, mid)
                    merged = model_catalog.merge_metadata(mid, None, cat_info, model_catalog.guess_by_name(mid))
                row = dict(merged)
                row["model"] = mid
                info_list.append(row)
            result_box.append(info_list)

        threading.Thread(target=work, daemon=True).start()

        def poll() -> None:
            if not self.winfo_exists():
                return
            if not result_box:
                self.after(100, poll)
                return
            self._finish_sync_metadata(pid, result_box[0])

        self.after(100, poll)

    def _finish_sync_metadata(self, pid: str, info_list: List[Dict[str, Any]]) -> None:
        if not self.winfo_exists():
            return
        r = self.app.rt.refresh_models_metadata(pid, info_list)
        self._after_provider_change()
        messagebox.showinfo("参数已同步",
                            "已刷新 %d 个模型的参数（标记「已自定义」的手动修改已保留）。" % int(r.get("updated", 0)),
                            parent=self)

    def _on_model_wheel(self, event: Any) -> Any:
        # 行内按钮、文字和空白处都只滚动所在列表，刷新后无需逐个重新绑定。
        widget = event.widget
        while widget is not None and widget is not self:
            if widget is self._prov_left_cv or widget is getattr(self, "_model_list_cv", None):
                if event.delta and widget.yview() != (0.0, 1.0):
                    steps = max(1, abs(event.delta) // 120)
                    widget.yview_scroll(-steps if event.delta > 0 else steps, "units")
                return "break"
            widget = getattr(widget, "master", None)

    def _mini_btn(self, parent: Any, text: str, command: Any, primary: bool = False) -> Any:
        return ui_theme.flat_button(
            parent, text, command, bg=ui_theme.BLUE if primary else ui_theme.CARD,
            fg="#FFFFFF" if primary else ui_theme.INK, border=ui_theme.BLUE if primary else ui_theme.LINE,
            hover_bg=ui_theme.BLUE_HOVER if primary else ui_theme.FIELD_BG,
            font=ui_theme.FONT_SMALL, padx=9, pady=3)

    def _after_provider_change(self) -> None:
        self.refresh_provider_list()
        self.app._refresh_pickers()
        try:
            if self.app.rt.agent is not None:
                self.app._wire_agent()
        except Exception:
            pass
        self.app.refresh_balance()

    def _delete_model(self, mid: str) -> None:
        if not messagebox.askyesno("删除模型", "确定从列表中删除这个模型吗？", parent=self):
            return
        result = self.app.rt.remove_model(mid)
        if not result.get("ok"):
            messagebox.showwarning("无法删除", str(result.get("message", "")), parent=self)
        self._after_provider_change()

    def _delete_provider(self, prov: Dict[str, Any]) -> None:
        name = prov.get("name", "")
        if not messagebox.askyesno("删除平台",
                                   "确定删除平台「%s」及其名下的模型吗？\n不会删除你的会话记录。" % name,
                                   parent=self):
            return
        result = self.app.rt.remove_provider(prov.get("id"))
        if not result.get("ok"):
            messagebox.showwarning("删除失败", str(result.get("message", "")), parent=self)
        self._after_provider_change()

    def _test_provider(self, prov: Dict[str, Any], button: Any) -> None:
        # 只验证列表接口，跳过外部目录查询和付费对话。
        parent = button.winfo_toplevel()
        button.configure(text="测试中…", state="disabled")
        result_box = []

        def work():
            try:
                result_box.append(model_catalog.fetch_remote_models(prov, allow_catalog_network=False))
            except Exception as exc:
                result_box.append({"ok": False, "message": str(exc)})

        def poll():
            if not button.winfo_exists():
                return
            if not result_box:
                parent.after(200, poll)
                return
            button.configure(text="测试连接", state="normal")
            result = result_box[0]
            count = len(result.get("models") or [])
            if count:
                messagebox.showinfo("连接成功", f"已获取 {count} 个对话模型。未发送聊天请求。", parent=parent)
            else:
                messagebox.showwarning("模型列表测试未通过", result.get("message") or
                                       "接口已响应，但没有可识别的对话模型。", parent=parent)

        threading.Thread(target=work, daemon=True).start()
        parent.after(200, poll)

    def _provider_form_dialog(self, title: str, width: int = 520) -> tuple:
        win = tk.Toplevel(self)
        win.title(title)
        win.configure(bg=ui_theme.CARD)
        win.transient(self)
        win.resizable(False, False)
        _apply_window_icon(win)

        tk.Label(win, text=title, font=("Microsoft YaHei UI", 12, "bold"),
                 bg=ui_theme.CARD, fg=ui_theme.INK, anchor="w").pack(fill="x", padx=22, pady=(16, 0))
        wrap = tk.Frame(win, bg=ui_theme.CARD)
        wrap.pack(fill="both", expand=True)
        cv = tk.Canvas(wrap, bg=ui_theme.CARD, highlightthickness=0, bd=0, width=width)
        sb = ttk.Scrollbar(wrap, orient="vertical", command=cv.yview)
        cv.configure(yscrollcommand=sb.set)
        cv.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")
        body = tk.Frame(cv, bg=ui_theme.CARD, padx=22, pady=12)
        win_id = cv.create_window((0, 0), window=body, anchor="nw")
        max_h = max(320, self.winfo_screenheight() - 180)

        def _fit(e: Any = None) -> None:
            req = body.winfo_reqheight()
            if req > 20:
                h = min(req, max_h)
                if cv.winfo_height() != h:
                    cv.configure(height=h)
            cv.configure(scrollregion=cv.bbox("all"))
            cv.itemconfigure(win_id, width=max(1, cv.winfo_width()))

        body.bind("<Configure>", _fit, add="+")
        cv.bind("<Configure>", lambda e: cv.itemconfigure(win_id, width=max(1, e.width)), add="+")

        def _wheel(e: Any) -> str:
            cv.yview_scroll(int(-1 * (e.delta / 120)) if e.delta else 0, "units")
            return "break"
        cv.bind("<MouseWheel>", _wheel)
        win.bind("<MouseWheel>", lambda e: None)

        def _place() -> None:
            try:
                if not win.winfo_exists():
                    return
                win.update_idletasks()
                w = width + 16
                h = min(max_h + 60, win.winfo_reqheight())
                px, py = self.winfo_rootx(), self.winfo_rooty()
                pw, ph = self.winfo_width(), self.winfo_height()
                x = px + max(0, (pw - w) // 2) if pw > 10 else (self.winfo_screenwidth() - w) // 2
                y = py + max(0, (ph - h) // 2) if ph > 10 else (self.winfo_screenheight() - h) // 2
                win.geometry("%dx%d+%d+%d" % (w, h, max(0, x), max(0, y)))
            except Exception:
                pass
        # 快速保存或取消时撤销定位任务，防止窗口销毁后回调落到新控件上。
        place_timer = win.after(30, _place)
        win.bind("<Destroy>", lambda e: win.after_cancel(place_timer) if e.widget is win else None, add="+")
        win._fit_form = _place
        win._scroll_canvas = cv
        return win, body

    @staticmethod
    def _form_text_box(parent: Any, initial: str = "", height: int = 3) -> tk.Text:
        t = tk.Text(parent, width=1, font=ui_theme.FONT_SMALL, height=height, bg=ui_theme.FIELD_BG, fg=ui_theme.INK,
                    insertbackground=ui_theme.BLUE, relief="flat", bd=0, wrap="word",
                    highlightthickness=1, highlightbackground=ui_theme.LINE, padx=8, pady=6)
        t.insert("1.0", initial or "")
        return t

    def _edit_provider_dialog(self, prov: Optional[Dict[str, Any]] = None) -> None:
        editing = dict(prov or {})
        defaults = {"openai": "https://api.openai.com/v1", "anthropic": "https://api.anthropic.com"}
        fmt0 = "anthropic" if editing.get("type") == "anthropic" else "openai"
        name_var = tk.StringVar(value=editing.get("name", ""))
        type_var = tk.StringVar(value=fmt0)
        base_var = tk.StringVar(value=editing.get("api_base", "") or defaults[fmt0])
        key_var = tk.StringVar(value="")
        catalog_var = tk.StringVar(value=editing.get("catalog_id", "") or "")

        preset = editing.get("source") == "catalog" and not editing.get("id")
        title = "连接 " + name_var.get() if preset else ("编辑连接" if editing.get("id") else "添加平台")
        win, body = self._provider_form_dialog(title, width=580)
        advanced = tk.Frame(body, bg=ui_theme.CARD)
        # 预设已带有协议和地址，仍显示实际接收密钥的地址。
        connection = advanced if preset else body
        if preset:
            tk.Label(body, textvariable=base_var, font=ui_theme.FONT_SMALL, bg=ui_theme.CARD,
                     fg=ui_theme.MUTED, wraplength=510, justify="left").pack(anchor="w")
        tk.Label(connection, text="平台名称", font=ui_theme.FONT_SMALL, bg=ui_theme.CARD, fg=ui_theme.INK).pack(anchor="w", pady=(6, 4))
        ui_theme.BorderedField(connection, name_var, font=ui_theme.FONT_SMALL).frame.pack(fill="x")

        tk.Label(connection, text="接口协议格式", font=ui_theme.FONT_SMALL, bg=ui_theme.CARD, fg=ui_theme.INK).pack(anchor="w", pady=(12, 4))
        fmt_row = tk.Frame(connection, bg=ui_theme.CARD)
        fmt_row.pack(fill="x")
        fmt_btns = {}

        def pick_fmt(f):
            old_fmt = type_var.get()
            type_var.set(f)
            cur_base = base_var.get().strip().rstrip("/")
            if old_fmt != f and (not cur_base or cur_base == defaults[old_fmt].rstrip("/")):
                base_var.set(defaults[f])
            for k, btn in fmt_btns.items():
                btn.configure(bg=ui_theme.BLUE if k == f else ui_theme.FIELD_BG,
                              fg="#FFFFFF" if k == f else ui_theme.INK,
                              activebackground=ui_theme.BLUE if k == f else ui_theme.FIELD_BG,
                              activeforeground="#FFFFFF" if k == f else ui_theme.INK)
        for f, label in (("openai", "OpenAI 兼容格式"), ("anthropic", "Anthropic 格式")):
            b = tk.Button(fmt_row, text=label, font=ui_theme.FONT_SMALL, relief="flat", bd=0, cursor="hand2",
                          padx=12, pady=6, command=lambda k=f: pick_fmt(k))
            b.pack(side="left", padx=(0, 8))
            fmt_btns[f] = b
        pick_fmt(fmt0)

        tk.Label(connection, text="服务地址（Base URL）", font=ui_theme.FONT_SMALL, bg=ui_theme.CARD, fg=ui_theme.INK).pack(anchor="w", pady=(12, 4))
        ui_theme.BorderedField(connection, base_var, font=ui_theme.FONT_SMALL).frame.pack(fill="x")

        tk.Label(body, text="API Key" + ("（地址不变可留空，换地址需重填）" if editing.get("api_key") else ""),
                 font=ui_theme.FONT_SMALL, bg=ui_theme.CARD, fg=ui_theme.INK).pack(anchor="w", pady=(12, 4))
        key_wrap = tk.Frame(body, bg=ui_theme.CARD)
        key_wrap.pack(fill="x")
        kf = ui_theme.BorderedField(key_wrap, key_var, show="*", font=ui_theme.FONT_SMALL)
        kf.frame.pack(side="left", fill="x", expand=True)
        key_entry = kf.entry

        def toggle_key():
            hidden = bool(key_entry.cget("show"))
            key_entry.configure(show="" if hidden else "*")
            show_btn.config(text="隐藏" if hidden else "显示")
        show_btn = tk.Button(key_wrap, text="显示", command=toggle_key, font=ui_theme.FONT_SMALL, relief="flat",
                             bg=ui_theme.CARD, fg=ui_theme.BLUE, activebackground=ui_theme.CARD, activeforeground=ui_theme.BLUE, cursor="hand2")
        show_btn.pack(side="left", padx=(8, 0))

        def toggle_advanced():
            if advanced.winfo_manager():
                advanced.pack_forget()
                toggle.configure(text="高级设置 ▾")
            else:
                advanced.pack(fill="x", after=toggle)
                toggle.configure(text="收起高级设置 ▴")
            win._fit_form()

        toggle = tk.Button(body, text="高级设置 ▾", command=toggle_advanced, relief="flat",
                           bg=ui_theme.CARD, fg=ui_theme.BLUE, cursor="hand2")
        toggle.pack(anchor="w", pady=(10, 0))
        tk.Label(advanced, text="目录供应商 ID（可选，用于补全模型元数据，如 deepseek / moonshotai-cn / openai / anthropic）",
                 font=ui_theme.FONT_SMALL, bg=ui_theme.CARD, fg=ui_theme.MUTED, wraplength=520, justify="left").pack(anchor="w", pady=(12, 4))
        ui_theme.BorderedField(advanced, catalog_var, font=ui_theme.FONT_SMALL).frame.pack(fill="x")

        tk.Label(advanced, text="自定义请求头（每行一条：请求头名: 值，如 X-Team: dev）",
                 font=ui_theme.FONT_SMALL, bg=ui_theme.CARD, fg=ui_theme.MUTED).pack(anchor="w", pady=(12, 4))
        headers_box = self._form_text_box(advanced, headers_to_text(editing.get("custom_headers") or {}), height=3)
        headers_box.pack(fill="x")

        tk.Label(advanced, text="附加请求参数（可选 JSON 对象，会合并进每次对话请求体，例如 {\"enable_search\": true}）",
                 font=ui_theme.FONT_SMALL, bg=ui_theme.CARD, fg=ui_theme.MUTED, wraplength=520, justify="left").pack(anchor="w", pady=(12, 4))
        extra_box = self._form_text_box(advanced, json.dumps(editing["extra_body"], ensure_ascii=False)
                                       if editing.get("extra_body") else "", height=2)
        extra_box.pack(fill="x")

        if preset:
            key_entry.focus_set()

        def connection_fields():
            return {"type": type_var.get(), "api_base": base_var.get().strip() or defaults[type_var.get()],
                    "api_key": key_var.get().strip(),
                    "custom_headers": parse_headers_text(headers_box.get("1.0", "end"))}

        def do_test():
            fields = connection_fields()
            # 与保存时保持一致，换地址不能沿用旧密钥。
            old_key = editing.get("api_key", "")
            if key_needs_reentry(editing.get("api_base"), fields["api_base"], old_key, fields["api_key"]):
                messagebox.showwarning("提示", "服务地址已改变，请重新填写 API Key。", parent=win)
                return
            fields["api_key"] = fields["api_key"] or old_key
            self._test_provider(fields, test_btn)

        def do_save():
            name = name_var.get().strip()
            if not name:
                messagebox.showwarning("提示", "请先填写供应商名称。", parent=win)
                return
            extra_raw = extra_box.get("1.0", "end").strip()
            extra_body = {}
            if extra_raw:
                try:
                    extra_body = json.loads(extra_raw)
                except ValueError:
                    messagebox.showwarning("格式错误", "附加请求参数不是合法的 JSON，请检查引号和逗号。", parent=win)
                    return
                if not isinstance(extra_body, dict):
                    messagebox.showwarning("格式错误", "附加请求参数需要是 JSON 对象（用花括号 { } 包起来）。", parent=win)
                    return
            item = {**connection_fields(), "name": name, "enabled": bool(editing.get("enabled", True)),
                    "extra_body": extra_body,
                    "catalog_id": catalog_var.get().strip(),
                    "source": editing.get("source", "custom")}
            if editing.get("id"):
                item["id"] = editing["id"]
            result = self.app.rt.save_provider(item)
            if not result.get("ok"):
                messagebox.showerror("保存失败", str(result.get("message", "")), parent=win)
                return
            self._model_search_var.set("")
            self._selected_provider_id = result.get("id") or self._selected_provider_id
            win.destroy()
            self._after_provider_change()
            if not editing.get("id"):
                self._fetch_models_dialog(result["provider"])
        win._save_for_test = do_save

        btns = tk.Frame(body, bg=ui_theme.CARD)
        btns.pack(fill="x", pady=(16, 0))
        test_btn = ui_theme.settings_button(btns, "测试连接", do_test)
        test_btn.pack(side="left")
        ui_theme.settings_button(btns, "保存" if editing.get("id") else "保存并选择模型", do_save, True).pack(side="right")
        ui_theme.flat_button(btns, "取消", win.destroy, bg=ui_theme.CARD, fg=ui_theme.MUTED, border=ui_theme.LINE,
                             hover_bg=ui_theme.FIELD_BG, font=ui_theme.FONT_SMALL, padx=14, pady=6).pack(side="right", padx=(8, 0))
        win.bind("<Escape>", lambda e: win.destroy())
        win.protocol("WM_DELETE_WINDOW", win.destroy)
        win.grab_set()

    def _add_provider_dialog(self) -> None:
        win = tk.Toplevel(self)
        win.title("添加平台")
        win.configure(bg=ui_theme.CARD, padx=22, pady=18)
        win.transient(self)
        win.resizable(False, False)
        _apply_window_icon(win)
        tk.Label(win, text="选择平台", font=("Microsoft YaHei UI", 12, "bold"), bg=ui_theme.CARD, fg=ui_theme.INK).pack(anchor="w")
        tk.Label(win, text="选择平台，填入 API Key 后就能选择模型。",
                 font=ui_theme.FONT_SMALL, bg=ui_theme.CARD, fg=ui_theme.MUTED, wraplength=480, justify="left").pack(anchor="w", pady=(6, 12))

        for p in model_catalog.PROVIDER_PRESETS:
            row = tk.Frame(win, bg=ui_theme.FIELD_BG, padx=12, pady=9, cursor="hand2")
            row.pack(fill="x", pady=(0, 6))
            lbl = tk.Label(row, text=p["name"], font=ui_theme.FONT_BOLD, bg=ui_theme.FIELD_BG, fg=ui_theme.INK, anchor="w")
            lbl.pack(side="left")
            sub = tk.Label(row, text="›", font=ui_theme.FONT_SMALL, bg=ui_theme.FIELD_BG, fg=ui_theme.MUTED)
            sub.pack(side="right")

            def pick(pp=p):
                preset = dict(pp)
                preset["enabled"] = True
                preset["source"] = "catalog"
                preset["api_key"] = ""
                win.destroy()
                self._edit_provider_dialog(preset)

            for w in (row, lbl, sub):
                w.bind("<Button-1>", lambda e, f=pick: f())
                w.bind("<Enter>", lambda e, ws=(row, lbl, sub): [x.configure(bg=ui_theme.BLUE_BG) for x in ws])
                w.bind("<Leave>", lambda e, ws=(row, lbl, sub): [x.configure(bg=ui_theme.FIELD_BG) for x in ws])

        def custom():
            win.destroy()
            self._edit_provider_dialog(None)
        ui_theme.flat_button(win, "自定义 OpenAI / Anthropic 兼容接口", custom,
                             bg=ui_theme.CARD, fg=ui_theme.BLUE, border=ui_theme.BLUE, hover_bg=ui_theme.BLUE_BG,
                             font=ui_theme.FONT_SMALL, padx=14, pady=6).pack(fill="x", pady=(8, 0))
        win.bind("<Escape>", lambda e: win.destroy())
        win.protocol("WM_DELETE_WINDOW", win.destroy)
        win.grab_set()
        win.update_idletasks()
        try:
            w, h = win.winfo_reqwidth(), win.winfo_reqheight()
            x = self.winfo_rootx() + max(0, (self.winfo_width() - w) // 2)
            y = self.winfo_rooty() + max(0, (self.winfo_height() - h) // 2)
            win.geometry("%dx%d+%d+%d" % (w, h, max(0, x), max(0, y)))
        except Exception:
            pass

    def _edit_model_dialog(self, provider: Dict[str, Any], model_entry: Optional[Dict[str, Any]] = None) -> None:
        editing = dict(model_entry or {})
        if editing.get("id"):
            stored = self.app.rt.models.raw(editing["id"])
            if stored:
                editing = stored
        m_var = tk.StringVar(value=editing.get("model", ""))
        l_var = tk.StringVar(value=editing.get("label", ""))
        ctx_var = tk.StringVar(value=str(editing.get("context_window") or ""))
        out_var = tk.StringVar(value=str(editing.get("max_output") or ""))
        set_cur = tk.BooleanVar(value=bool(editing.get("active")) if model_entry else False)
        tool_var = tk.BooleanVar(value=bool(editing.get("tool_use", True)))

        it = editing.get("input_types")
        if it is None:
            it = model_catalog.guess_by_name(editing.get("model") or "model").get("input_types") or ["text"]
        it_vars = {k: tk.BooleanVar(value=k in it) for k in ("image", "audio", "video", "pdf")}

        t = editing.get("thinking") if isinstance(editing.get("thinking"), dict) else None
        if t is None:
            t = model_catalog.guess_by_name(editing.get("model") or "model").get("thinking")
        budget = (t or {}).get("budget")
        think_on = tk.BooleanVar(value=bool(t and t.get("supported")))
        think_always = tk.BooleanVar(value=bool(t and t.get("always")))
        raw_effs = (t.get("efforts") or []) if t else []
        eff_vars = {k: tk.BooleanVar(value=k in raw_effs)
                    for k in ("minimal", "low", "medium", "high", "xhigh", "max")}
        default_eff_var = tk.StringVar(value=(t.get("default_effort") if t else "") or "")

        cur_eff_map = {"": "跟随默认", "none": "关闭", "minimal": "极简", "low": "低",
                       "medium": "中", "high": "高", "xhigh": "超高", "max": "最强"}
        cur_eff_var = tk.StringVar(value=cur_eff_map.get(str(editing.get("effort") or "").lower(), "跟随默认"))
        rk_var = tk.StringVar(value=editing.get("reasoning_key", "") or "")
        reset_locks = [False]
        auto_base = [None]

        win, body = self._provider_form_dialog(
            ("编辑模型 · " if editing else "添加模型 · ") + (provider.get("name") or ""), width=640)
        tk.Label(body, text="模型 ID（调用接口用的真实名称）", font=ui_theme.FONT_SMALL, bg=ui_theme.CARD, fg=ui_theme.INK).pack(anchor="w", pady=(6, 4))
        m_entry = ui_theme.BorderedField(body, m_var, font=ui_theme.FONT_SMALL).entry
        m_entry.master.pack(fill="x")
        tk.Label(body, text="显示名称（可选，留空则直接显示模型名称）", font=ui_theme.FONT_SMALL, bg=ui_theme.CARD, fg=ui_theme.INK).pack(anchor="w", pady=(10, 4))
        ui_theme.BorderedField(body, l_var, font=ui_theme.FONT_SMALL).frame.pack(fill="x")

        # 上下文与最大输出（上下两行独立布局，避免窄屏挤没右侧输入框）
        lim_left = tk.Frame(body, bg=ui_theme.CARD)
        lim_left.pack(fill="x", pady=(10, 0))
        tk.Label(lim_left, text="上下文窗口（token 数，如 128000）", font=ui_theme.FONT_SMALL, bg=ui_theme.CARD, fg=ui_theme.INK).pack(anchor="w", pady=(0, 4))
        ctx_line = tk.Frame(lim_left, bg=ui_theme.CARD)
        ctx_line.pack(fill="x")
        ctx_frame = ui_theme.BorderedField(ctx_line, ctx_var, font=ui_theme.FONT_SMALL).frame
        ctx_frame.pack(side="left", fill="x", expand=True)
        quick_row = tk.Frame(ctx_line, bg=ui_theme.CARD)
        quick_row.pack(side="left", padx=(10, 0))
        for txt, val in (("64K", "65536"), ("128K", "128000"), ("256K", "262144"), ("1M", "1000000")):
            b = tk.Button(quick_row, text=txt, font=("Microsoft YaHei UI", 8), relief="flat", bd=0, cursor="hand2",
                          bg=ui_theme.FIELD_BG, fg=ui_theme.BLUE, padx=8, pady=3,
                          command=lambda v=val: ctx_var.set(v))
            b.pack(side="left", padx=(0, 4))

        out_line = tk.Frame(body, bg=ui_theme.CARD)
        out_line.pack(fill="x", pady=(8, 0))
        tk.Label(out_line, text="单次最大输出（可选，0 或留空 = 自动）", font=ui_theme.FONT_SMALL, bg=ui_theme.CARD, fg=ui_theme.INK).pack(anchor="w", pady=(0, 4))
        ui_theme.BorderedField(out_line, out_var, font=ui_theme.FONT_SMALL).frame.pack(fill="x")

        # 输入类型与工具
        tk.Label(body, text="支持的输入类型（文本默认包含）", font=ui_theme.FONT_SMALL, bg=ui_theme.CARD, fg=ui_theme.INK).pack(anchor="w", pady=(12, 3))
        it_row = tk.Frame(body, bg=ui_theme.CARD)
        it_row.pack(fill="x")
        tk.Label(it_row, text="☑ 文本", font=ui_theme.FONT_SMALL, bg=ui_theme.CARD, fg=ui_theme.MUTED).pack(side="left", padx=(0, 10))
        for key, label in (("image", "图片"), ("audio", "音频"), ("video", "视频"), ("pdf", "PDF 文件")):
            tk.Checkbutton(it_row, text=label, variable=it_vars[key], bg=ui_theme.CARD, fg=ui_theme.INK,
                           activebackground=ui_theme.CARD, selectcolor=ui_theme.FIELD_BG,
                           font=ui_theme.FONT_SMALL).pack(side="left", padx=(0, 10))
        tk.Checkbutton(body, text="支持工具调用（关闭后走纯文本工具协议）", variable=tool_var, bg=ui_theme.CARD, fg=ui_theme.INK,
                       activebackground=ui_theme.CARD, selectcolor=ui_theme.FIELD_BG, font=ui_theme.FONT_SMALL).pack(anchor="w", pady=(4, 0))

        # 思考能力区
        th_box = tk.Frame(body, bg=ui_theme.FIELD_BG, padx=12, pady=10, highlightthickness=1, highlightbackground=ui_theme.LINE)
        th_box.pack(fill="x", pady=(12, 4))
        th_top = tk.Frame(th_box, bg=ui_theme.FIELD_BG)
        th_top.pack(fill="x")
        tk.Label(th_top, text="思考能力", font=ui_theme.FONT_BOLD, bg=ui_theme.FIELD_BG, fg=ui_theme.INK).pack(side="left")
        tk.Checkbutton(th_top, text="支持思考", variable=think_on, bg=ui_theme.FIELD_BG, fg=ui_theme.INK,
                       activebackground=ui_theme.FIELD_BG, selectcolor=ui_theme.CARD, font=ui_theme.FONT_SMALL).pack(side="left", padx=(20, 10))
        tk.Checkbutton(th_top, text="强制思考不可关", variable=think_always, bg=ui_theme.FIELD_BG, fg=ui_theme.INK,
                       activebackground=ui_theme.FIELD_BG, selectcolor=ui_theme.CARD, font=ui_theme.FONT_SMALL).pack(side="left")

        eff_row = tk.Frame(th_box, bg=ui_theme.FIELD_BG)
        eff_row.pack(fill="x", pady=(6, 2))
        tk.Label(eff_row, text="支持档位：", font=ui_theme.FONT_SMALL, bg=ui_theme.FIELD_BG, fg=ui_theme.MUTED).pack(side="left")
        def _eff_order():
            return [k for k in ("minimal", "low", "medium", "high", "xhigh", "max") if eff_vars[k].get()]

        def _sync_def_choices():
            opts = _eff_order()
            default_cb.configure(values=opts)
            cur_d = default_eff_var.get().strip().lower()
            if opts and cur_d not in opts:
                default_eff_var.set("high" if "high" in opts else opts[0])
            elif not opts:
                default_eff_var.set("")
            default_picker.sync()

        for k, label in (("minimal", "极简"), ("low", "低"), ("medium", "中"), ("high", "高"),
                         ("xhigh", "超高"), ("max", "最强")):
            tk.Checkbutton(eff_row, text=label, variable=eff_vars[k], command=_sync_def_choices,
                           bg=ui_theme.FIELD_BG, fg=ui_theme.INK,
                           activebackground=ui_theme.FIELD_BG, selectcolor=ui_theme.CARD,
                           font=ui_theme.FONT_SMALL).pack(side="left", padx=(0, 8))

        def_row = tk.Frame(th_box, bg=ui_theme.FIELD_BG)
        def_row.pack(fill="x", pady=(6, 2))
        tk.Label(def_row, text="默认档位", font=ui_theme.FONT_SMALL, bg=ui_theme.FIELD_BG, fg=ui_theme.MUTED).pack(side="left", padx=(0, 8))
        default_cb = ttk.Combobox(th_box, textvariable=default_eff_var, width=9, state="readonly", font=ui_theme.FONT_SMALL,
                                  values=_eff_order() or [""])
        default_picker = ui_theme.CapsulePicker(def_row, default_cb, label_fn=lambda s: " " + (s or "自动"),
                                                bg=ui_theme.CARD, border=ui_theme.LINE, hover_bg=ui_theme.BLUE_BG)
        default_picker.wrap.pack(side="left")
        default_picker.sync()
        tk.Label(def_row, text="当前模型档位", font=ui_theme.FONT_SMALL, bg=ui_theme.FIELD_BG, fg=ui_theme.MUTED).pack(side="left", padx=(22, 8))
        cur_cb = ttk.Combobox(th_box, textvariable=cur_eff_var, width=9, state="readonly", font=ui_theme.FONT_SMALL,
                              values=list(cur_eff_map.values()))
        cur_picker = ui_theme.CapsulePicker(def_row, cur_cb, label_fn=lambda s: " " + (s or "跟随默认"),
                                            bg=ui_theme.CARD, border=ui_theme.LINE, hover_bg=ui_theme.BLUE_BG)
        cur_picker.wrap.pack(side="left")
        cur_picker.sync()
        win.bind("<Destroy>", lambda e: (default_picker.close(), cur_picker.close()) if e.widget is win else None, add="+")
        tk.Label(th_box, text="「当前模型档位」就是输入框旁记住的思考强度；选「跟随默认」则用默认档位。",
                 font=("Microsoft YaHei UI", 8), bg=ui_theme.FIELD_BG, fg=ui_theme.MUTED, anchor="w").pack(fill="x", pady=(6, 0))

        def_row2 = tk.Frame(body, bg=ui_theme.CARD)
        def_row2.pack(fill="x", pady=(8, 0))
        tk.Label(def_row2, text="思考内容字段名（可选，默认 reasoning_content，部分中转站叫 reasoning）",
                 font=ui_theme.FONT_SMALL, bg=ui_theme.CARD, fg=ui_theme.MUTED).pack(anchor="w")
        ui_theme.BorderedField(def_row2, rk_var, font=ui_theme.FONT_SMALL).frame.pack(fill="x", pady=(4, 0))

        tk.Label(body, text="模型附加请求参数（可选 JSON，会覆盖同名的通用参数）",
                 font=ui_theme.FONT_SMALL, bg=ui_theme.CARD, fg=ui_theme.MUTED).pack(anchor="w", pady=(10, 4))
        extra_box = self._form_text_box(body, json.dumps(editing["extra_body"], ensure_ascii=False)
                                       if editing.get("extra_body") else "", height=2)
        extra_box.pack(fill="x")

        set_row = tk.Frame(body, bg=ui_theme.CARD)
        set_row.pack(fill="x", pady=(10, 0))
        tk.Checkbutton(set_row, text="保存后设为当前使用的模型", variable=set_cur, bg=ui_theme.CARD, fg=ui_theme.INK,
                       activebackground=ui_theme.CARD, selectcolor=ui_theme.FIELD_BG,
                       font=ui_theme.FONT_SMALL).pack(side="left")

        def collect_form():
            try:
                cv = int(ctx_var.get().strip() or "0")
            except ValueError:
                cv = -1
            try:
                ov = int(out_var.get().strip() or "0")
            except ValueError:
                ov = -1
            effs = [k for k in ("minimal", "low", "medium", "high", "xhigh", "max") if eff_vars[k].get()]
            d_eff = default_eff_var.get().strip().lower()
            if effs and d_eff not in effs:
                d_eff = "high" if "high" in effs else effs[0]
            return {
                "context_window": cv, "max_output": ov,
                "input_types": ["text"] + [k for k in ("image", "audio", "video", "pdf") if it_vars[k].get()],
                "tool_use": bool(tool_var.get()),
                "thinking": {
                    **({"budget": budget} if budget else {}),
                    "supported": bool(think_on.get()),
                    "always": bool(think_always.get()) and bool(think_on.get()),
                    "efforts": effs,
                    "default_effort": d_eff if (effs and think_on.get()) else "",
                },
                "reasoning_key": rk_var.get().strip(),
            }

        initial_form = collect_form()

        def do_reset_auto():
            nonlocal budget
            target_model = m_var.get().strip()
            if not target_model:
                messagebox.showwarning("提示", "请先填写模型 ID。", parent=win)
                return
            merged = model_catalog.merge_metadata(
                target_model, None,
                model_catalog._lookup_in_catalog(
                    model_catalog.lookup_catalog_models(
                        provider.get("catalog_id") or model_catalog.infer_catalog_id(provider),
                        self.app.rt.home, allow_network=False) or {},
                    target_model) if (provider.get("catalog_id") or model_catalog.infer_catalog_id(provider)) else None,
                model_catalog.guess_by_name(target_model))
            ctx_var.set(str(merged.get("context_window") or ""))
            out_var.set(str(merged.get("max_output") or ""))
            for k, var in it_vars.items():
                var.set(k in (merged.get("input_types") or []))
            tool_var.set(True if merged.get("tool_use") is None else bool(merged.get("tool_use")))
            mt = merged.get("thinking") or {}
            budget = mt.get("budget")
            think_on.set(bool(mt.get("supported")))
            think_always.set(bool(mt.get("always")))
            for k, var in eff_vars.items():
                var.set(k in (mt.get("efforts") or []))
            default_eff_var.set(mt.get("default_effort") or "")
            reset_locks[0] = True
            cur_eff_var.set(cur_eff_map.get(str(merged.get("thinking", {}).get("default_effort") or "").lower(), "跟随默认") if merged.get("thinking") else "跟随默认")
            _sync_def_choices()
            cur_picker.sync()
            auto_base[0] = collect_form()
            messagebox.showinfo("恢复自动推断预览", "已填回自动推断建议值，点「保存」后生效；点「取消」不会改变已保存的数据。", parent=win)

        def do_save():
            mname = m_var.get().strip()
            if not mname:
                messagebox.showwarning("提示", "请填写模型名称。", parent=win)
                return
            try:
                ctx_val = int(ctx_var.get().strip() or "0")
                out_val = int(out_var.get().strip() or "0")
            except ValueError:
                messagebox.showwarning("提示", "上下文窗口和最大输出要填整数（或留空）。", parent=win)
                return
            if ctx_val < 0 or out_val < 0:
                messagebox.showwarning("提示", "上下文窗口和最大输出不能是负数。", parent=win)
                return
            extra_raw = extra_box.get("1.0", "end").strip()
            extra_body = {}
            if extra_raw:
                try:
                    extra_body = json.loads(extra_raw)
                except ValueError:
                    messagebox.showwarning("格式错误", "模型附加请求参数不是合法的 JSON。", parent=win)
                    return
                if not isinstance(extra_body, dict):
                    messagebox.showwarning("格式错误", "模型附加请求参数需要是 JSON 对象（{ }）。", parent=win)
                    return
            cur_form = collect_form()
            # 只把用户在弹窗里真正改过的字段记入覆盖锁；未改动字段保留原存储值不被预填猜测值污染。
            if reset_locks[0]:
                ref_form = auto_base[0] or cur_form
                overrides = [f for f in OVERRIDABLE_FIELDS if cur_form.get(f) != ref_form.get(f)]
            else:
                ref_form = initial_form
                overrides = list(editing.get("user_overrides") or [])
                for f in OVERRIDABLE_FIELDS:
                    if f not in overrides and cur_form.get(f) != initial_form.get(f):
                        overrides.append(f)
            pid = provider.get("id") or editing.get("provider_id") or ""
            ptype = provider.get("type") or ("anthropic" if editing.get("provider") == "anthropic" else "")
            mid = editing.get("id")
            if not mid:
                mid = self.app.rt.models.make_model_id(pid or "m", mname)
            item = {
                "id": mid, "label": l_var.get().strip() or mname,
                "provider_id": pid, "model": mname,
                "provider": "anthropic" if ptype == "anthropic" else "openai_compat",
                "enabled": bool(editing.get("enabled", True)),
                "extra_body": extra_body,
                "user_overrides": overrides,
            }
            for f in OVERRIDABLE_FIELDS:
                if not reset_locks[0] and editing.get("id") and cur_form.get(f) == ref_form.get(f):
                    item[f] = editing.get(f)
                else:
                    item[f] = cur_form.get(f)
            r = self.app.rt.save_model(item, user_edit=True)
            if not r.get("ok"):
                messagebox.showerror("保存失败", str(r.get("message", "")), parent=win)
                return
            eff_code = {v: k for k, v in cur_eff_map.items()}.get(cur_eff_var.get(), "")
            if eff_code or editing.get("effort"):
                self.app.rt.models.set_effort(mid, eff_code)
            if set_cur.get():
                self.app._switch_model(mid)
            else:
                self.app.rt.rebuild_llm()
            if pid:
                self._selected_provider_id = pid
            win.destroy()
            self._after_provider_change()
        win._save_for_test = do_save

        btns = tk.Frame(body, bg=ui_theme.CARD)
        btns.pack(fill="x", pady=(16, 0))
        ui_theme.settings_button(btns, "保存", do_save, True).pack(side="right")
        ui_theme.flat_button(btns, "取消", win.destroy, bg=ui_theme.CARD, fg=ui_theme.MUTED, border=ui_theme.LINE,
                             hover_bg=ui_theme.FIELD_BG, font=ui_theme.FONT_SMALL, padx=14, pady=6).pack(side="right", padx=(8, 0))
        if editing.get("id"):
            ui_theme.flat_button(btns, "恢复自动推断", do_reset_auto, bg=ui_theme.CARD, fg=ui_theme.BLUE,
                                 border=ui_theme.LINE, hover_bg=ui_theme.FIELD_BG,
                                 font=ui_theme.FONT_SMALL, padx=12, pady=6).pack(side="left")
        win.bind("<Escape>", lambda e: win.destroy())
        win.protocol("WM_DELETE_WINDOW", win.destroy)
        win.grab_set()

    def _fetch_models_dialog(self, provider: Dict[str, Any]) -> None:
        button = self._fetch_button
        button.configure(text="正在获取…", state="disabled")
        result_box: List[Any] = []
        home = self.app.rt.home

        def work():
            try:
                result_box.append(model_catalog.fetch_remote_models(provider, home=home))
            except Exception as exc:
                result_box.append({"ok": False, "message": str(exc)})

        threading.Thread(target=work, daemon=True).start()

        def poll():
            if not self.winfo_exists():
                return
            if not result_box:
                self.after(200, poll)
                return
            # 用户已切换平台或重新编辑连接时，丢弃旧请求的结果。
            if not button.winfo_exists():
                return
            button.configure(text="添加模型", state="normal")
            res = result_box[0]
            if not res.get("ok") or not res.get("models"):
                messagebox.showwarning("拉取模型列表失败",
                                       "请检查连接，或在「更多」中选择「手动添加模型」。\n" + str(res.get("message") or "服务未返回模型"),
                                       parent=self)
                return
            self._show_import_models_dialog(provider, res["models"], meta_source=res.get("meta_source", ""))
        self.after(200, poll)

    def _show_import_models_dialog(self, provider: Dict[str, Any], remote_models: List[Any],
                                   meta_source: str = "") -> None:
        norm_list: List[Dict[str, Any]] = []
        for item in remote_models or []:
            if isinstance(item, str):
                merged = model_catalog.merge_metadata(item, None, None, model_catalog.guess_by_name(item))
                merged["id"] = item
                norm_list.append(merged)
            elif isinstance(item, dict):
                mid = str(item.get("id") or item.get("model") or "").strip()
                if mid:
                    d = dict(item)
                    d["id"] = mid
                    d["model"] = mid
                    norm_list.append(d)
        pid = provider.get("id")
        existing = {m.get("model") for m in self.app.rt.model_catalog().get("models", [])
                    if m.get("provider_id") == pid}

        win = tk.Toplevel(self)
        win.title("选择要导入的模型")
        win.configure(bg=ui_theme.CARD, padx=22, pady=18)
        win.transient(self)
        win.resizable(False, False)
        _apply_window_icon(win)
        tk.Label(win, text="找到 %d 个对话模型" % len(norm_list), font=("Microsoft YaHei UI", 12, "bold"),
                 bg=ui_theme.CARD, fg=ui_theme.INK).pack(anchor="w")
        tk.Label(win, text="勾选要添加的模型。已设置的模型参数会保留。",
                 font=ui_theme.FONT_SMALL, bg=ui_theme.CARD, fg=ui_theme.MUTED, wraplength=720, justify="left").pack(anchor="w", pady=(6, 10))

        top_bar = tk.Frame(win, bg=ui_theme.CARD)
        top_bar.pack(fill="x", pady=(0, 8))
        q_var = tk.StringVar()
        tk.Label(top_bar, text="搜索", font=ui_theme.FONT_SMALL, bg=ui_theme.CARD, fg=ui_theme.MUTED).pack(side="left", padx=(0, 6))
        tk.Entry(top_bar, textvariable=q_var, font=ui_theme.FONT_SMALL, width=26, bg=ui_theme.FIELD_BG, fg=ui_theme.INK,
                 insertbackground=ui_theme.BLUE, relief="flat", bd=4).pack(side="left")

        mid_wrap = tk.Frame(win, bg=ui_theme.FIELD_BG, height=380, width=760)
        mid_wrap.pack(fill="both", expand=True)
        mid_wrap.pack_propagate(False)
        cv = tk.Canvas(mid_wrap, bg=ui_theme.FIELD_BG, highlightthickness=0)
        sb = ttk.Scrollbar(mid_wrap, orient="vertical", command=cv.yview)
        cv.configure(yscrollcommand=sb.set)
        cv.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")
        inner = tk.Frame(cv, bg=ui_theme.FIELD_BG)
        win_id = cv.create_window((0, 0), window=inner, anchor="nw")
        inner.bind("<Configure>", lambda e: cv.configure(scrollregion=cv.bbox("all")), add="+")
        cv.bind("<Configure>", lambda e: cv.itemconfigure(win_id, width=e.width), add="+")
        for w in (cv, inner):
            w.bind("<MouseWheel>", lambda e: (cv.yview_scroll(int(-e.delta / 120), "units"), "break")[1])

        # 勾选状态独立持久保存，搜索过滤只影响显示哪些行，不会清空已勾选项。
        checked_map = {info["id"]: (info["id"] not in existing) for info in norm_list}
        visible_vars: Dict[str, Any] = {}

        def update_count(*args: Any) -> None:
            n = sum(1 for name, val in checked_map.items() if val and name not in existing)
            import_btn.configure(text="导入所选（%d）" % n)

        def render_rows(*args: Any) -> None:
            for child in inner.winfo_children():
                child.destroy()
            visible_vars.clear()
            q = q_var.get().strip().lower()
            for info in norm_list:
                name = info["id"]
                if q and q not in name.lower():
                    continue
                already = name in existing
                v = tk.BooleanVar(value=checked_map.get(name, False))
                visible_vars[name] = v
                row = tk.Frame(inner, bg=ui_theme.FIELD_BG, pady=3, padx=8)
                row.pack(fill="x")
                cb = tk.Checkbutton(
                    row, text=name + ("（已添加）" if already else ""), variable=v,
                    command=lambda n=name, var=v: (checked_map.__setitem__(n, bool(var.get())), update_count()),
                    font=ui_theme.FONT_SMALL_BOLD if not already else ui_theme.FONT_SMALL,
                    fg=ui_theme.MUTED if already else ui_theme.INK, bg=ui_theme.FIELD_BG,
                    activebackground=ui_theme.FIELD_BG, selectcolor=ui_theme.CARD, anchor="w")
                cb.pack(side="left")
                tags = self._cap_tags(info)
                ctx_txt = self._fmt_ctx(info.get("context_window"))
                lbl_txt = ctx_txt + ("   ｜  " + tags if tags else "")
                rl = tk.Label(row, text=lbl_txt, font=("Microsoft YaHei UI", 8), bg=ui_theme.FIELD_BG, fg=ui_theme.BLUE)
                rl.pack(side="right", padx=(8, 0))
            update_count()

        q_var.trace_add("write", render_rows)

        bottom = tk.Frame(win, bg=ui_theme.CARD)
        bottom.pack(fill="x", pady=(12, 0))

        def select_unadded() -> None:
            for name in checked_map:
                checked_map[name] = name not in existing
            render_rows()

        def clear_all() -> None:
            for name in checked_map:
                checked_map[name] = False
            render_rows()

        info_by_id = {info["id"]: info for info in norm_list}

        def do_import() -> None:
            to_add = []
            for name, checked in checked_map.items():
                if not checked or name in existing:
                    continue
                inf = info_by_id[name]
                to_add.append({
                    "label": inf.get("label") or name, "provider_id": pid, "model": name,
                    "provider": "anthropic" if provider.get("type") == "anthropic" else "openai_compat",
                    "enabled": True,
                    "context_window": inf.get("context_window") or 0,
                    "max_output": inf.get("max_output") or 0,
                    "input_types": inf.get("input_types"),
                    "tool_use": True if inf.get("tool_use") is None else bool(inf.get("tool_use")),
                    "thinking": inf.get("thinking"), "cost": inf.get("cost"),
                })
            result = self.app.rt.import_models(to_add)
            count = int(result.get("count", 0))
            self._selected_provider_id = pid
            win.destroy()
            self._after_provider_change()
            try:
                self.app._set_status("已导入 %d 个模型（点模型旁的「使用」即可切换）" % count)
            except Exception:
                pass
        win._save_for_test = do_import

        ui_theme.flat_button(bottom, "全选未添加", select_unadded, bg=ui_theme.CARD, fg=ui_theme.BLUE,
                             border=ui_theme.LINE, hover_bg=ui_theme.FIELD_BG, font=ui_theme.FONT_SMALL, padx=10, pady=4).pack(side="left")
        ui_theme.flat_button(bottom, "清空选择", clear_all, bg=ui_theme.CARD, fg=ui_theme.MUTED,
                             border=ui_theme.LINE, hover_bg=ui_theme.FIELD_BG, font=ui_theme.FONT_SMALL, padx=10, pady=4).pack(side="left", padx=(6, 0))
        import_btn = ui_theme.flat_button(bottom, "导入所选", do_import, bg=ui_theme.BLUE, fg="#FFFFFF",
                                          border=ui_theme.BLUE, hover_bg=ui_theme.BLUE_HOVER, font=ui_theme.FONT_SMALL,
                                          padx=14, pady=5)
        import_btn.pack(side="right")
        ui_theme.flat_button(bottom, "取消", win.destroy, bg=ui_theme.CARD, fg=ui_theme.MUTED, border=ui_theme.LINE,
                             hover_bg=ui_theme.FIELD_BG, font=ui_theme.FONT_SMALL, padx=14, pady=5).pack(side="right", padx=(8, 0))

        render_rows()
        win.bind("<Escape>", lambda e: win.destroy())
        win.protocol("WM_DELETE_WINDOW", win.destroy)
        win.grab_set()
        try:
            win.update_idletasks()
            w, h = max(780, win.winfo_reqwidth()), win.winfo_reqheight()
            x = self.winfo_rootx() + max(0, (self.winfo_width() - w) // 2)
            y = self.winfo_rooty() + max(0, (self.winfo_height() - h) // 2)
            win.geometry("%dx%d+%d+%d" % (w, min(h, self.winfo_screenheight() - 80), max(0, x), max(0, y)))
        except Exception:
            pass

    # ── 表单 ──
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
        if hasattr(self, "skill_panel") and self.skill_panel.dirty():
            return
        result = apply_setup(self.app.rt.cfg, self._payload())
        if not result.get("ok"):
            messagebox.showerror("设置没保存", str(result.get("message", "") or ""),
                                 parent=self)
            return
        self.app.after_setup(result)
        self._close(checked=True)

    def _close(self, checked=False) -> None:
        if not checked and hasattr(self, "skill_panel") and self.skill_panel.dirty():
            return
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
