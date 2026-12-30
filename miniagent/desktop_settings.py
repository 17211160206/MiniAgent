"""设置窗口、供应商管理和离线自检。"""
from __future__ import annotations

import os
import subprocess
import sys
import threading
import tkinter as tk
from tkinter import messagebox, ttk
from typing import Any, Dict, List, Optional

from . import autostart, ui_theme
from .config import Config, home_dir as _home_dir
from .onboarding import PRESETS, apply_setup, check_setup, test_connection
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
        state = check_setup(cfg)

        self.preset_var = tk.StringVar(value="cloud")
        self.model_var = tk.StringVar(value=str(cfg.get("model", "") or ""))
        self.base_var = tk.StringVar(value=str(cfg.get("api_base", "") or ""))
        self.key_var = tk.StringVar(value="")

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
        tk.Label(outer, text="填入 DeepSeek API Key 即可开始对话。" if first_run else "管理多个模型供应商与模型，点模型旁的「使用」即可切换。",
                 font=ui_theme.FONT_SMALL, bg=page_bg, fg=ui_theme.MUTED, anchor="w",
                 justify="left").pack(fill="x", pady=(5, 14))

        buttons = tk.Frame(outer, bg=page_bg)
        buttons.pack(fill="x", side="bottom", pady=(14, 2))
        self.test_btn = ui_theme.settings_button(buttons, "测试连接", self._on_test)
        self.test_btn.pack(side="left")
        ui_theme.settings_button(buttons, "保存并开始" if first_run else "保存快速配置",
                                 self._on_save, True).pack(side="right")

        if first_run:
            form_body = outer
        else:
            wrap_sc = tk.Frame(outer, bg=page_bg)
            wrap_sc.pack(fill="both", expand=True)
            wrap_sc.rowconfigure(0, weight=1)
            wrap_sc.columnconfigure(0, weight=1)
            self._model_cv = tk.Canvas(wrap_sc, bg=page_bg, highlightthickness=0, bd=0)
            sb = ttk.Scrollbar(wrap_sc, orient="vertical", command=self._model_cv.yview)
            self._model_cv.configure(yscrollcommand=sb.set)
            self._model_cv.grid(row=0, column=0, sticky="nsew")
            sb.grid(row=0, column=1, sticky="ns")
            form_body = tk.Frame(self._model_cv, bg=page_bg)
            self._model_form_body = form_body
            win_id = self._model_cv.create_window((0, 0), window=form_body, anchor="nw")

            def _sync_model_scroll(event: Any = None) -> None:
                self._model_cv.configure(scrollregion=self._model_cv.bbox("all"))
                self._model_cv.itemconfigure(win_id, width=self._model_cv.winfo_width())
            form_body.bind("<Configure>", _sync_model_scroll, add="+")
            self._model_cv.bind("<Configure>", _sync_model_scroll, add="+")

        card = tk.Frame(form_body, bg=ui_theme.FIELD_BG, padx=14, pady=11, highlightthickness=1,
                        highlightbackground=ui_theme.LINE)
        card.pack(fill="x", pady=(0, 16))
        cicon = tk.Label(card, image=ui_theme.icon_image("sparkle", ui_theme.BLUE, 18), bg=ui_theme.FIELD_BG)
        cicon.pack(side="left", anchor="n", pady=2)
        ctext = tk.Frame(card, bg=ui_theme.FIELD_BG)
        ctext.pack(side="left", fill="x", expand=True, padx=(10, 0))
        tk.Label(ctext, text="云端模型 · DeepSeek", font=ui_theme.FONT_BOLD, bg=ui_theme.FIELD_BG, fg=ui_theme.BLUE,
                 anchor="w").pack(fill="x")
        tk.Label(ctext, text="默认使用 DeepSeek，测试或保存前请核对下方服务地址。",
                 font=ui_theme.FONT_SMALL, bg=ui_theme.FIELD_BG, fg=ui_theme.MUTED, anchor="w").pack(fill="x", pady=(2, 0))

        detail = tk.Frame(form_body, bg=ui_theme.CARD, padx=16, pady=10, highlightthickness=1, highlightbackground=ui_theme.LINE)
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
        same_base = self.base_var.get().rstrip("/") == _preset("cloud")["config"]["api_base"].rstrip("/")
        if same_base and state.get("api_key_set"):
            self.key_hint.set("服务地址不变时可留空，换地址请重新填写 Key。")
        else:
            self.key_hint.set("Key 只保存在你自己的用户目录里，不会写进项目文件夹，可在 platform.deepseek.com 申请。")
        tk.Label(detail, textvariable=self.key_hint, font=ui_theme.FONT_SMALL, bg=ui_theme.CARD,
                 fg=ui_theme.MUTED, anchor="w", justify="left", wraplength=430).grid(
            row=3, column=0, columnspan=2, sticky="w", pady=(2, 0))

        if not first_run:
            prov_head = tk.Frame(form_body, bg=ui_theme.CARD)
            prov_head.pack(fill="x", pady=(22, 4))
            tk.Label(prov_head, text="供应商与模型", font=ui_theme.FONT_BOLD, bg=ui_theme.CARD, fg=ui_theme.INK).pack(side="left")
            add_prov = ui_theme.flat_button(prov_head, "＋ 添加供应商", self._add_provider_dialog,
                                            bg=ui_theme.BLUE, fg="#FFFFFF", border=ui_theme.BLUE, hover_bg=ui_theme.BLUE_HOVER,
                                            font=ui_theme.FONT_SMALL, padx=12, pady=5)
            add_prov.pack(side="right")
            tk.Label(form_body, text="一个供应商只需填一次接口地址和 Key，下面可以挂多个模型；修改当前供应商的 Key 或地址后自动生效。",
                     font=ui_theme.FONT_SMALL, bg=ui_theme.CARD, fg=ui_theme.MUTED, anchor="w", justify="left",
                     wraplength=680).pack(fill="x", pady=(0, 10))
            self.provider_list_frame = tk.Frame(form_body, bg=ui_theme.CARD)
            self.provider_list_frame.pack(fill="x")
            self.refresh_provider_list()

        # 快速配置只回填官方地址，避免把 DeepSeek 密钥交给当前的第三方供应商。
        never = not bool(cfg.get("onboarding.done", False))
        self._apply_preset_fields(reset=bool(first_run or never or not same_base))

        # 按实际内容定高，避免不同电脑字体/缩放下把底部按钮裁掉
        self.update_idletasks()
        if first_run:
            width = min(self.winfo_screenwidth() - 24, max(560, self.winfo_reqwidth()))
            height = max(0, self.winfo_reqheight())
        else:
            width = min(self.winfo_screenwidth() - 24, 886)
            height = min(max(420, self.winfo_screenheight() - 80), 530)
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
        logo_lbl = tk.Label(brand_row, image=ui_theme.logo_image(32), bg=rail_bg)
        logo_lbl.image = ui_theme.logo_image(32)
        logo_lbl.pack(side="left")
        tk.Label(brand_row, text="设置", font=("Microsoft YaHei UI", 14, "bold"),
                 bg=rail_bg, fg=ui_theme.INK, anchor="w").pack(side="left", padx=(10, 0))
        self._nav_icon_kinds = {}
        entries = (("general", "通用", "gear"), ("appearance", "外观", "sun"),
                   ("model", "模型服务", "chip"), ("limits", "任务保护", "gear"),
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
            elif key == "limits":
                self._limits(page)
            else:
                self._general(page)
            self.pages[key] = page
        for name, page in self.pages.items():
            if name != key:
                page.pack_forget()
        if key != "model":
            self.key_entry.configure(show="*")
            self.key_visibility.configure(text="显示")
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

    def _limits(self, page):
        from .task_limits import FIELDS, settings
        cfg = self.app.rt.cfg
        tk.Label(page, text="任务保护", font=ui_theme.SETTINGS_TITLE, bg=ui_theme.CARD,
                 fg=ui_theme.INK).pack(anchor="w")
        def hint(text):
            tk.Label(page, text=text, bg=ui_theme.CARD, fg=ui_theme.MUTED, justify="left",
                     wraplength=440, font=ui_theme.FONT_SMALL).pack(anchor="w", pady=8)
        hint("普通对话每次发送单独计算。轮数和费用填 0 表示不限。\n连续失败和重复操作保护始终开启。")
        fields = {}
        for key, title in FIELDS:
            row = tk.Frame(page, bg=ui_theme.CARD)
            row.pack(fill="x", pady=4)
            tk.Label(row, text=title, width=24, anchor="w", bg=ui_theme.CARD,
                     fg=ui_theme.INK, font=ui_theme.FONT).pack(side="left")
            entry = ttk.Entry(row, width=18)
            entry.insert(0, str(cfg.get("task_limits", {}).get(key, 0)))
            entry.pack(side="left")
            fields[key] = entry
        hint("单价单位为元 / 百万 Token，切换模型后请核对。缓存没有优惠时填输入单价。\n"
             "按接口上报用量估算，每次模型返回后检查，最后一次可能超额。仅计对话模型请求，不含工具等其他费用。")
        def save():
            old = cfg.get("task_limits", {})
            try:
                cfg.set("task_limits", settings({k: e.get().strip() or "0" for k, e in fields.items()}))
                cfg.save(self.app.rt.config_path)
            except (ValueError, OSError) as exc:
                cfg.set("task_limits", old)
                messagebox.showerror("无法保存", str(exc), parent=self)
                return
            messagebox.showinfo("任务保护", "已保存，下次发送时生效。", parent=self)
        ui_theme.flat_button(page, "保存设置", save, bg=ui_theme.BLUE, fg="#FFFFFF",
                             hover_bg=ui_theme.BLUE_HOVER).pack(anchor="w", pady=6)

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
    def refresh_provider_list(self) -> None:
        box = getattr(self, "provider_list_frame", None)
        if box is None or not box.winfo_exists():
            return
        for child in box.winfo_children():
            child.destroy()
        models = self.app.rt.model_catalog().get("models", [])
        providers = self.app.rt.models.providers()
        for prov in providers:
            self._build_provider_card(box, prov, [m for m in models if m.get("provider_id") == prov.get("id")])
        loose = [m for m in models if not m.get("provider_id")]
        if loose:
            self._build_loose_models_card(box, loose)
        self._bind_model_wheel(self._model_form_body)

    def _bind_model_wheel(self, widget: Any) -> None:
        for child in widget.winfo_children():
            if isinstance(child, (tk.Frame, tk.Label)) or type(child).__name__ == "FlatButton":
                child.bind("<MouseWheel>", self._on_model_wheel, add="+")
            self._bind_model_wheel(child)

    def _on_model_wheel(self, event: Any) -> Any:
        cv = getattr(self, "_model_cv", None)
        if cv is not None and cv.winfo_exists():
            cv.yview_scroll(int(-1 * (event.delta / 120)) if event.delta else 0, "units")
        return "break"

    def _mini_btn(self, parent: Any, text: str, command: Any, primary: bool = False) -> Any:
        return ui_theme.flat_button(
            parent, text, command, bg=ui_theme.BLUE if primary else ui_theme.CARD,
            fg="#FFFFFF" if primary else ui_theme.INK, border=ui_theme.BLUE if primary else ui_theme.LINE,
            hover_bg=ui_theme.BLUE_HOVER if primary else ui_theme.FIELD_BG,
            font=ui_theme.FONT_SMALL, padx=9, pady=3)

    def _build_provider_card(self, parent: Any, prov: Dict[str, Any], models: List[Dict[str, Any]]) -> None:
        card = tk.Frame(parent, bg=ui_theme.CARD, padx=14, pady=10, highlightthickness=1, highlightbackground=ui_theme.LINE)
        card.pack(fill="x", pady=(0, 10))
        head = tk.Frame(card, bg=ui_theme.CARD)
        head.pack(fill="x")
        tk.Label(head, text=prov.get("name", ""), font=ui_theme.FONT_BOLD, bg=ui_theme.CARD, fg=ui_theme.INK).pack(side="left")
        fmt = prov.get("type", "openai")
        tag_bg, tag_fg = (ui_theme.BLUE_BG, ui_theme.BLUE) if fmt == "openai" else (ui_theme.FIELD_BG, ui_theme.CYAN if ui_theme.CYAN else ui_theme.BLUE)
        tk.Label(head, text="  OpenAI  " if fmt == "openai" else "  Anthropic  ",
                 font=("Microsoft YaHei UI", 8, "bold"), bg=tag_bg, fg=tag_fg,
                 padx=6, pady=2).pack(side="left", padx=(10, 0))
        key_state = "已设 Key" if prov.get("api_key") else "未设 Key"
        tk.Label(head, text=key_state, font=ui_theme.FONT_SMALL, bg=ui_theme.CARD,
                 fg=ui_theme.SIDE_DIM if not prov.get("api_key") else ui_theme.MUTED).pack(side="right")

        tk.Label(card, text=prov.get("api_base", ""), font=ui_theme.FONT_SMALL, bg=ui_theme.CARD, fg=ui_theme.MUTED,
                 anchor="w").pack(fill="x", pady=(3, 8))

        ops = tk.Frame(card, bg=ui_theme.CARD)
        ops.pack(fill="x")
        pid = prov.get("id")
        self._mini_btn(ops, "测试连接", lambda p=prov, b=None: self._test_provider(p)).pack(side="left")
        self._mini_btn(ops, "编辑", lambda p=prov: self._edit_provider_dialog(p)).pack(side="left", padx=(6, 0))
        self._mini_btn(ops, "删除", lambda p=prov: self._delete_provider(p)).pack(side="left", padx=(6, 0))
        self._mini_btn(ops, "拉取模型", lambda p=prov: self._fetch_models_dialog(p)).pack(side="left", padx=(14, 6))
        self._mini_btn(ops, "＋ 模型", lambda p=prov: self._edit_model_dialog(p), True).pack(side="left")

        self._pack_model_rows(card, models)

    def _build_loose_models_card(self, parent: Any, models: List[Dict[str, Any]]) -> None:
        card = tk.Frame(parent, bg=ui_theme.CARD, padx=14, pady=10, highlightthickness=1, highlightbackground=ui_theme.LINE)
        card.pack(fill="x", pady=(0, 10))
        tk.Label(card, text="未分组 / 原有模型", font=ui_theme.FONT_BOLD, bg=ui_theme.CARD, fg=ui_theme.INK).pack(anchor="w")
        tk.Label(card, text="从旧版配置保留的独立模型，可在上方快速配置修改，或添加供应商集中管理。",
                 font=ui_theme.FONT_SMALL, bg=ui_theme.CARD, fg=ui_theme.MUTED).pack(anchor="w", pady=(2, 6))
        self._pack_model_rows(card, models)

    def _pack_model_rows(self, card: Any, models: List[Dict[str, Any]]) -> None:
        for m in models:
            row = tk.Frame(card, bg=ui_theme.FIELD_BG, padx=10, pady=5)
            row.pack(fill="x", pady=(5, 0))
            mid = m.get("id")
            label = m.get("label") or m.get("model")
            active = bool(m.get("active"))
            text = label if label == m.get("model") else "%s  ·  %s" % (label, m.get("model"))
            tk.Label(row, text=("✓ " if active else "    ") + text, font=ui_theme.FONT_SMALL if not active else ui_theme.FONT_BOLD,
                     bg=ui_theme.FIELD_BG, fg=ui_theme.BLUE if active else ui_theme.INK, anchor="w").pack(side="left")
            if m.get("enabled", True) and not active:
                self._mini_btn(row, "使用", lambda i=mid: self.app._switch_model(i)).pack(side="right")
            elif active:
                tk.Label(row, text="当前使用", font=ui_theme.FONT_SMALL, bg=ui_theme.BLUE_BG, fg=ui_theme.BLUE,
                         padx=8, pady=3).pack(side="right", padx=(0, 1))
            if not m.get("provider_id"):
                if len(self.app.rt.models.entries()) > 1:
                    self._mini_btn(row, "删除", lambda i=mid: self._delete_model(i)).pack(side="right", padx=(6, 8))
            else:
                pid = m.get("provider_id")
                prov = self.app.rt.models.get_provider(pid) or {"id": pid, "name": pid, "type": "openai"}
                self._mini_btn(row, "删除", lambda i=mid: self._delete_model(i)).pack(side="right", padx=(6, 8))
                self._mini_btn(row, "编辑", lambda pr=prov, e=m: self._edit_model_dialog(pr, e)).pack(side="right")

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
        if not messagebox.askyesno("删除供应商",
                                   "确定删除供应商「%s」及其名下的模型吗？\n不会删除你的会话记录。" % name,
                                   parent=self):
            return
        result = self.app.rt.remove_provider(prov.get("id"))
        if not result.get("ok"):
            messagebox.showwarning("删除失败", str(result.get("message", "")), parent=self)
        self._after_provider_change()

    def _test_provider(self, prov: Dict[str, Any]) -> None:
        fmt = prov.get("type", "openai")
        probe = _ProbeConfig(self.app.rt.cfg, {
            "provider": "anthropic" if fmt == "anthropic" else "openai_compat",
            "api_base": prov.get("api_base", ""),
            "api_key": prov.get("api_key", ""),
            "model": "connection-test",
        })
        result_box = []

        def work():
            try:
                result_box.append(test_connection(probe, timeout=8))
            except Exception as exc:
                result_box.append({"ok": False, "message": str(exc)})

        threading.Thread(target=work, daemon=True).start()

        def poll():
            if not self.winfo_exists():
                return
            if not result_box:
                self.after(200, poll)
                return
            r = result_box[0]
            (messagebox.showinfo if r.get("ok") else messagebox.showwarning)(
                "连接成功" if r.get("ok") else "连不上供应商",
                str(r.get("message", "")), parent=self)
        self.after(200, poll)

    def _provider_form_dialog(self, title: str, width: int = 470) -> tuple:
        win = tk.Toplevel(self)
        win.title(title)
        win.configure(bg=ui_theme.CARD)
        win.transient(self)
        win.resizable(False, False)
        _apply_window_icon(win)
        body = tk.Frame(win, bg=ui_theme.CARD, padx=22, pady=18)
        body.pack(fill="both", expand=True)
        tk.Label(body, text=title, font=("Microsoft YaHei UI", 12, "bold"), bg=ui_theme.CARD, fg=ui_theme.INK).pack(anchor="w")
        return win, body

    def _edit_provider_dialog(self, prov: Optional[Dict[str, Any]] = None) -> None:
        editing = dict(prov or {})
        defaults = {"openai": "https://api.openai.com/v1", "anthropic": "https://api.anthropic.com"}
        fmt0 = "anthropic" if editing.get("type") == "anthropic" else "openai"
        name_var = tk.StringVar(value=editing.get("name", ""))
        type_var = tk.StringVar(value=fmt0)
        base_var = tk.StringVar(value=editing.get("api_base", "") or defaults[fmt0])
        key_var = tk.StringVar(value="")

        win, body = self._provider_form_dialog("编辑供应商" if editing else "添加供应商")
        tk.Label(body, text="供应商名称", font=ui_theme.FONT_SMALL, bg=ui_theme.CARD, fg=ui_theme.INK).pack(anchor="w", pady=(12, 4))
        ui_theme.BorderedField(body, name_var, font=ui_theme.FONT_SMALL).frame.pack(fill="x")

        tk.Label(body, text="接口格式", font=ui_theme.FONT_SMALL, bg=ui_theme.CARD, fg=ui_theme.INK).pack(anchor="w", pady=(12, 4))
        fmt_row = tk.Frame(body, bg=ui_theme.CARD)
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

        tk.Label(body, text="服务地址（Base URL）", font=ui_theme.FONT_SMALL, bg=ui_theme.CARD, fg=ui_theme.INK).pack(anchor="w", pady=(12, 4))
        ui_theme.BorderedField(body, base_var, font=ui_theme.FONT_SMALL).frame.pack(fill="x")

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

        status_var = tk.StringVar(value="")
        status_lbl = tk.Label(body, textvariable=status_var, font=ui_theme.FONT_SMALL, bg=ui_theme.CARD, fg=ui_theme.MUTED,
                              wraplength=420, justify="left", anchor="w")
        status_lbl.pack(fill="x", pady=(10, 0))

        def do_save():
            name = name_var.get().strip()
            if not name:
                messagebox.showwarning("提示", "请先填写供应商名称。", parent=win)
                return
            base = base_var.get().strip() or defaults[type_var.get()]
            key = key_var.get().strip()
            item = {"name": name, "type": type_var.get(), "api_base": base,
                    "api_key": key, "enabled": bool(editing.get("enabled", True))}
            if editing.get("id"):
                item["id"] = editing["id"]
            result = self.app.rt.save_provider(item)
            if not result.get("ok"):
                messagebox.showerror("保存失败", str(result.get("message", "")), parent=win)
                return
            win.destroy()
            self._after_provider_change()
        win._save_for_test = do_save

        btns = tk.Frame(body, bg=ui_theme.CARD)
        btns.pack(fill="x", pady=(18, 0))
        ui_theme.settings_button(btns, "保存", do_save, True).pack(side="right")
        ui_theme.flat_button(btns, "取消", win.destroy, bg=ui_theme.CARD, fg=ui_theme.MUTED, border=ui_theme.LINE,
                             hover_bg=ui_theme.FIELD_BG, font=ui_theme.FONT_SMALL, padx=14, pady=6).pack(side="right", padx=(8, 0))
        win.bind("<Return>", lambda e: do_save())
        win.bind("<Escape>", lambda e: win.destroy())
        win.protocol("WM_DELETE_WINDOW", win.destroy)
        win.grab_set()

    def _add_provider_dialog(self) -> None:
        self._edit_provider_dialog(None)

    def _edit_model_dialog(self, provider: Dict[str, Any], model_entry: Optional[Dict[str, Any]] = None) -> None:
        import re as _re
        import uuid as _uuid
        editing = dict(model_entry or {})
        m_var = tk.StringVar(value=editing.get("model", ""))
        l_var = tk.StringVar(value="" if not editing else editing.get("label", ""))
        set_cur = tk.BooleanVar(value=not editing or bool(editing.get("active")))

        win, body = self._provider_form_dialog("编辑模型" if editing else "添加模型 · " + provider.get("name", ""))
        tk.Label(body, text="模型名称（调用接口用的模型 ID）", font=ui_theme.FONT_SMALL, bg=ui_theme.CARD, fg=ui_theme.INK).pack(anchor="w", pady=(12, 4))
        ui_theme.BorderedField(body, m_var, font=ui_theme.FONT_SMALL).frame.pack(fill="x")
        tk.Label(body, text="显示名称（可选，留空则直接显示模型名称）", font=ui_theme.FONT_SMALL, bg=ui_theme.CARD, fg=ui_theme.INK).pack(anchor="w", pady=(12, 4))
        ui_theme.BorderedField(body, l_var, font=ui_theme.FONT_SMALL).frame.pack(fill="x")
        tk.Checkbutton(body, text="保存后设为当前使用的模型", variable=set_cur, bg=ui_theme.CARD, fg=ui_theme.INK,
                       activebackground=ui_theme.CARD, activeforeground=ui_theme.INK, selectcolor=ui_theme.FIELD_BG,
                       font=ui_theme.FONT_SMALL).pack(anchor="w", pady=(12, 0))

        def do_save():
            mname = m_var.get().strip()
            if not mname:
                messagebox.showwarning("提示", "请填写模型名称。", parent=win)
                return
            pid = provider.get("id")
            mid = editing.get("id")
            if not mid:
                slug = _re.sub(r"[^A-Za-z0-9._-]", "-", mname)[:24].strip("-") or "m"
                mid = (pid + "-" + slug)[:46]
                existing_ids = {e["id"] for e in self.app.rt.models.entries()}
                while mid in existing_ids:
                    mid = (mid[:40] + "-" + _uuid.uuid4().hex[:5])
            result = self.app.rt.save_model({
                "id": mid, "label": l_var.get().strip() or mname,
                "provider_id": pid, "model": mname,
                "provider": "anthropic" if provider.get("type") == "anthropic" else "openai_compat",
                "enabled": bool(editing.get("enabled", True)),
            })
            if not result.get("ok"):
                messagebox.showerror("保存失败", str(result.get("message", "")), parent=win)
                return
            if set_cur.get():
                self.app._switch_model(mid)
            win.destroy()
            self._after_provider_change()
        win._save_for_test = do_save

        btns = tk.Frame(body, bg=ui_theme.CARD)
        btns.pack(fill="x", pady=(18, 0))
        ui_theme.settings_button(btns, "保存", do_save, True).pack(side="right")
        ui_theme.flat_button(btns, "取消", win.destroy, bg=ui_theme.CARD, fg=ui_theme.MUTED, border=ui_theme.LINE,
                             hover_bg=ui_theme.FIELD_BG, font=ui_theme.FONT_SMALL, padx=14, pady=6).pack(side="right", padx=(8, 0))
        win.bind("<Return>", lambda e: do_save())
        win.bind("<Escape>", lambda e: win.destroy())
        win.protocol("WM_DELETE_WINDOW", win.destroy)
        win.grab_set()

    def _fetch_models_dialog(self, provider: Dict[str, Any]) -> None:
        from miniagent.llm import create_llm
        fmt = provider.get("type", "openai")
        probe = _ProbeConfig(self.app.rt.cfg, {
            "provider": "anthropic" if fmt == "anthropic" else "openai_compat",
            "api_base": provider.get("api_base", ""),
            "api_key": provider.get("api_key", ""),
            "model": "list",
        })
        box = []

        def work():
            try:
                box.append(create_llm(probe).list_models())
            except Exception as exc:
                box.append(exc)

        threading.Thread(target=work, daemon=True).start()

        def poll():
            if not self.winfo_exists():
                return
            if not box:
                self.after(200, poll)
                return
            res = box[0]
            if isinstance(res, Exception) or not res:
                messagebox.showwarning("拉取模型列表失败",
                                       "没有从供应商拉到模型列表，可以点「＋ 模型」手动添加。\n" + (str(res) if res else "服务未返回模型"),
                                       parent=self)
                return
            self._show_import_models_dialog(provider, res)
        self.after(200, poll)

    def _show_import_models_dialog(self, provider: Dict[str, Any], remote_models: List[str]) -> None:
        existing = {m.get("model") for m in self.app.rt.model_catalog().get("models", [])
                    if m.get("provider_id") == provider.get("id")}
        win, body = self._provider_form_dialog("选择要导入的模型", 520)
        tk.Label(body, text="已勾选尚未添加的模型，点击「导入所选」加入「%s」。" % provider.get("name", ""),
                 font=ui_theme.FONT_SMALL, bg=ui_theme.CARD, fg=ui_theme.MUTED, wraplength=460, justify="left").pack(anchor="w", pady=(8, 8))
        wrap = tk.Frame(body, bg=ui_theme.CARD)
        wrap.pack(fill="both", expand=True)
        cv = tk.Canvas(wrap, bg=ui_theme.CARD, highlightthickness=0, height=260)
        sb = ttk.Scrollbar(wrap, orient="vertical", command=cv.yview)
        cv.configure(yscrollcommand=sb.set)
        cv.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")
        inner = tk.Frame(cv, bg=ui_theme.CARD)
        cv.create_window((0, 0), window=inner, anchor="nw")
        inner.bind("<Configure>", lambda e: cv.configure(scrollregion=cv.bbox("all")))
        inner.columnconfigure(0, weight=1)

        vars_ = []
        for name in sorted(set(str(x).strip() for x in remote_models if str(x).strip())):
            v = tk.BooleanVar(value=name not in existing)
            cb = tk.Checkbutton(inner, text=name + ("（已存在）" if name in existing else ""), variable=v,
                                bg=ui_theme.CARD, fg=ui_theme.MUTED if name in existing else ui_theme.INK, activebackground=ui_theme.CARD,
                                activeforeground=ui_theme.INK, selectcolor=ui_theme.FIELD_BG, font=ui_theme.FONT_SMALL, anchor="w")
            cb.grid(sticky="ew", padx=2, pady=2)
            vars_.append((v, name))

        def do_import():
            count = 0
            for v, name in vars_:
                if not v.get() or name in existing:
                    continue
                import re as _re
                slug = _re.sub(r"[^A-Za-z0-9._-]", "-", name)[:24].strip("-") or "m"
                mid = (provider.get("id", "p") + "-" + slug)[:46]
                import uuid as _uuid
                existing_ids = {e["id"] for e in self.app.rt.models.entries()}
                while mid in existing_ids:
                    mid = (mid[:40] + "-" + _uuid.uuid4().hex[:5])
                r = self.app.rt.save_model({
                    "id": mid, "label": name, "provider_id": provider.get("id"),
                    "model": name, "enabled": True,
                    "provider": "anthropic" if provider.get("type") == "anthropic" else "openai_compat",
                })
                if r.get("ok"):
                    count += 1
            win.destroy()
            self._after_provider_change()
            messagebox.showinfo("导入完成", "已导入 %d 个模型，点击模型旁的「使用」即可切换。" % count, parent=self)
        win._save_for_test = do_import

        btns = tk.Frame(body, bg=ui_theme.CARD)
        btns.pack(fill="x", pady=(12, 0))
        ui_theme.settings_button(btns, "导入所选", do_import, True).pack(side="right")
        ui_theme.flat_button(btns, "取消", win.destroy, bg=ui_theme.CARD, fg=ui_theme.MUTED, border=ui_theme.LINE,
                             hover_bg=ui_theme.FIELD_BG, font=ui_theme.FONT_SMALL, padx=14, pady=6).pack(side="right", padx=(8, 0))
        win.grab_set()

    # ── 表单 ──
    def _apply_preset_fields(self, reset: bool) -> None:
        item = _preset("cloud")
        conf = item["config"]
        if reset:
            self.model_var.set(str(conf.get("model", "") or ""))
            self.base_var.set(str(conf.get("api_base", "") or ""))
            self.key_var.set("")
        self.key_entry.configure(state="normal")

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
