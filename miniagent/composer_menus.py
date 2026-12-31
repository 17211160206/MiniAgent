"""输入区的模型、思考强度和附件菜单。"""
from __future__ import annotations

import tkinter as tk
from typing import Any, Dict, List, Optional

from . import ui_theme
from .models import effort_codes


# 顶栏「思考」下拉：显示文字对应配置里的 reasoning_effort 取值。
EFFORT_CHOICES = [("思考·低", "low"), ("思考·高（默认）", "high"),
                  ("思考·最强", "max"), ("思考·关闭", "none")]

EFFORT_TEXT = {"none": "关闭", "minimal": "极简", "low": "低", "medium": "中",
               "high": "高", "xhigh": "超高", "max": "最强"}
EFFORT_LABEL_BY_CODE = {"low": "思考·低", "medium": "思考·中", "high": "思考·高（默认）",
                        "max": "思考·最强", "none": "思考·关闭", "minimal": "思考·极简",
                        "xhigh": "思考·超高"}
EFFORT_DESC = {
    "none": "关闭：不进行额外思考，直接作答。",
    "minimal": "极简：最少思考开销，极速响应。",
    "low": "低：更快给出回答，适合简单直接的问题。",
    "medium": "中：均衡推理深度与响应速度。",
    "high": "高：更强的思考强度，兼顾速度与深度。",
    "xhigh": "超高：高强度推理，适合复杂分析。",
    "max": "最强：深度推理，适合复杂难题和多步任务。",
}


def effort_choices_for_model(entry: Optional[Dict[str, Any]]) -> List[tuple]:
    """按模型 thinking 能力生成 [(短标签, code)]；未显式声明时返回默认四档。"""
    t = (entry or {}).get("thinking")
    default = t.get("default_effort") if isinstance(t, dict) else "high"
    choices = []
    for code in effort_codes(entry):
        label = EFFORT_TEXT[code] + ("（默认）" if code == default else "")
        if code == "high" and isinstance(t, dict) and not t.get("efforts"):
            label = "开启（默认）"
        choices.append((label, code))
    return choices


def effective_effort_code(entry: Optional[Dict[str, Any]], global_effort: Any = "") -> str:
    """返回当前模型实际生效且受支持的思考档位 code；不支持思考时返回空字符串。"""
    codes = [c for _l, c in effort_choices_for_model(entry)]
    if not codes:
        return ""
    code = str((entry or {}).get("effort") or global_effort or "").strip().lower()
    if code == "off":
        code = "none"
    if code in codes:
        return code
    t = (entry or {}).get("thinking")
    d_eff = t.get("default_effort") if isinstance(t, dict) else None
    if d_eff in codes:
        return d_eff
    return codes[0]


def _provider_label(provider: str) -> str:
    return {"mock": "演示模式", "ollama": "本地模型",
            "openai_compat": "云端模型"}.get(provider, provider or "未设置")


class ModelMenu(object):
    """参考 Kimi Code ModelSelectMenu：列表 + 切换供应商/思考飞出子菜单 + 底部搜索框。"""

    WIDTH = 308

    def __init__(self, parent: Any, app: Any):
        self.app = app
        self.pop = None
        self.flyout = None
        self._sub_kind = ""
        self._active_group = None
        self._search_var = tk.StringVar()
        self._icon = ui_theme.icon_image("sparkle", ui_theme.BLUE, 14)

        self.wrap = tk.Frame(parent, bg=ui_theme.CARD)
        self.wrap._round_internal = True
        self.btn = tk.Button(self.wrap, text="", image=self._icon, compound="left",
                             font=ui_theme.FONT_SMALL_BOLD, relief="flat", bd=0, highlightthickness=0,
                             cursor="hand2", padx=10, pady=4, command=self.toggle,
                             bg=ui_theme.FIELD_BG, fg=ui_theme.INK, activebackground=ui_theme.BLUE_BG, activeforeground=ui_theme.INK)
        self.btn.pack(fill="both", expand=True)
        ui_theme.roundify(self.btn, radius="pill", outline=None)
        for w in (self.wrap, self.btn):
            w.bind("<Enter>", lambda e: self.btn.configure(bg=ui_theme.BLUE_BG))
            w.bind("<Leave>", lambda e: self.btn.configure(bg=ui_theme.FIELD_BG))
        self.refresh_trigger()

    def _active_entry(self) -> Dict[str, Any]:
        try:
            return self.app.rt.models.active() or {}
        except Exception:
            return {}

    def _effort_code(self) -> str:
        code = effective_effort_code(self._active_entry(), self.app.rt.cfg.get("reasoning_effort", ""))
        return code or "high"

    def refresh_trigger(self):
        try:
            label = "选择模型"
            for m in self.app.rt.model_catalog().get("models", []):
                if m.get("active"):
                    label = m.get("label") or m.get("model") or "选择模型"
                    break
            if not label or label == "离线演示":
                label = "离线演示" if self.app.rt.cfg.get("provider") == "mock" else (label or "选择模型")
            if len(label) > 14:
                label = label[:13] + "…"
            e_short = {"low": "低", "high": "高", "max": "最强", "none": "关",
                       "medium": "中", "minimal": "简", "xhigh": "超"}.get(self._effort_code(), "高")
            t = self._active_entry().get("thinking")
            text = label if (isinstance(t, dict) and not t.get("supported")) else "%s · %s" % (label, e_short)
            self._icon = ui_theme.icon_image("sparkle", ui_theme.BLUE, 14)
            self.wrap.configure(bg=ui_theme.CARD)
            self.btn.configure(image=self._icon, text=" " + text + " ▾")
            disabled = bool(self.app.busy)
            self.btn.configure(state="disabled" if disabled else "normal",
                               bg=ui_theme.FIELD_BG, fg=ui_theme.MUTED if disabled else ui_theme.INK)
        except Exception:
            pass

    def toggle(self):
        if self.pop is not None:
            self.close()
        else:
            self.open()

    def _groups(self):
        cat = self.app.rt.model_catalog()
        models = [m for m in cat.get("models", []) if m.get("enabled", True)]
        order = []
        groups = {}
        for m in models:
            if m.get("provider_id"):
                key = "p:" + str(m["provider_id"])
                name = m.get("provider_name") or m["provider_id"]
            else:
                key = "t:" + str(m.get("provider") or "openai_compat")
                name = _provider_label(str(m.get("provider") or "openai_compat"))
                if m.get("provider") == "mock":
                    name = "离线演示"
            if key not in groups:
                groups[key] = {"key": key, "name": name, "models": []}
                order.append(groups[key])
            groups[key]["models"].append(m)
        active_key = None
        for g in order:
            if any(m.get("active") for m in g["models"]):
                active_key = g["key"]
                break
        return order, groups, active_key, models

    def open(self):
        if self.app.busy:
            return None
        self.close()
        self._active_group = None
        pop = tk.Toplevel(self.app.root)
        self.pop = pop
        pop.overrideredirect(True)
        try:
            pop.attributes("-topmost", True)
        except Exception:
            pass
        pop.configure(bg=ui_theme.CARD, highlightthickness=1, highlightbackground=ui_theme.LINE)

        # 上部列表区
        list_wrap = tk.Frame(pop, bg=ui_theme.CARD, width=self.WIDTH)
        list_wrap.pack(fill="x")
        self._cv = tk.Canvas(list_wrap, bg=ui_theme.CARD, highlightthickness=0, bd=0, height=220, width=self.WIDTH)
        self._cv.pack(fill="x")
        self._body = tk.Frame(self._cv, bg=ui_theme.CARD)
        win_id = self._cv.create_window((0, 0), window=self._body, anchor="nw")
        self._body.bind("<Configure>", lambda e: self._sync_list(), add="+")
        self._cv.bind("<Configure>", lambda e: self._cv.itemconfigure(win_id, width=self._cv.winfo_width()), add="+")
        pop.bind("<MouseWheel>", self._on_list_wheel)

        # 中部固定操作区
        tk.Frame(pop, bg=ui_theme.LINE, height=1).pack(fill="x", padx=8, pady=(4, 4))
        self._prov_row = self._action_row(pop, "切换供应商", lambda: self._toggle_sub("provider", self._prov_row))
        self._effort_row = self._action_row(pop, "思考", lambda: self._toggle_sub("effort", self._effort_row))
        self._manage_row = self._action_row(pop, "管理模型供应商", self._open_manage, trailing="")

        # 底部搜索框（与官方 ModelSelectMenu 一致放在底部）
        tk.Frame(pop, bg=ui_theme.LINE, height=1).pack(fill="x", padx=8, pady=(4, 0))
        sbox = tk.Frame(pop, bg=ui_theme.CARD, padx=12, pady=8)
        sbox.pack(fill="x")
        search_img = ui_theme.icon_image("search", ui_theme.MUTED, 14)
        ic_lbl = tk.Label(sbox, image=search_img, bg=ui_theme.CARD)
        ic_lbl.image = search_img
        ic_lbl.pack(side="left", padx=(0, 6))
        ebox = tk.Frame(sbox, bg=ui_theme.FIELD_BG)
        ebox.pack(side="left", fill="x", expand=True)
        entry = tk.Entry(ebox, textvariable=self._search_var, font=ui_theme.FONT_SMALL, bg=ui_theme.FIELD_BG, fg=ui_theme.INK,
                         insertbackground=ui_theme.BLUE, relief="flat", bd=0, highlightthickness=0)
        entry.pack(fill="both", expand=True, padx=8, pady=4)
        entry.bind("<Return>", self._pick_first_search)
        entry.bind("<Escape>", lambda e: self.close())
        ui_theme.roundify(ebox, radius=8, outline=None, outer_bg=ui_theme.CARD)
        self._search_entry = entry
        self._ph_active = [True]
        self._search_var.set("搜索模型")
        entry.configure(fg=ui_theme.MUTED)

        def _search_focus_out(e=None):
            if not self._search_var.get().strip():
                self._ph_active[0] = True
                self._search_var.set("搜索模型")
                entry.configure(fg=ui_theme.MUTED)
                self._render_body()

        def _search_changed(*a):
            if not self._ph_active[0]:
                self._render_body()

        def _search_key(e):
            if self._ph_active[0] and e.keysym not in ("Escape", "Return", "Tab", "Up", "Down",
                                                       "Left", "Right", "Shift_L", "Shift_R",
                                                       "Control_L", "Control_R"):
                self._ph_active[0] = False
                self._search_var.set("")
                entry.configure(fg=ui_theme.INK)
                return None

        entry.bind("<KeyPress>", _search_key, add="+")
        entry.bind("<FocusOut>", _search_focus_out, add="+")
        self._search_var.trace_add("write", _search_changed)

        self._render_body()
        groups, gmap, active_group, _ = self._groups()
        cur_key = self._active_group if self._active_group in gmap else active_group
        if cur_key in gmap:
            pname = gmap[cur_key]["name"]
            self._prov_row._val_lbl.configure(text=(pname[:14] + "…") if len(pname) > 15 else pname)
        t = self._active_entry().get("thinking")
        self._effort_row._val_lbl.configure(text="不支持" if (isinstance(t, dict) and not t.get("supported")) else EFFORT_TEXT.get(self._effort_code(), "高"))
        ui_theme.auto_round(pop)
        self._position_pop()
        pop.bind("<Destroy>", self._on_pop_destroy, add="+")
        ui_theme._watch_popup(self.app.root, self)
        self.app.root.after(20, lambda: self._safe_focus_search())
        return pop

    def _safe_focus_search(self):
        try:
            if self.pop is not None and self.pop.winfo_exists():
                self._search_entry.focus_set()
        except Exception:
            pass

    def _on_pop_destroy(self, event: Any):
        if event.widget is self.pop:
            self.pop = None
            self.close_flyout()
            root = self.app.root
            if getattr(root, "_active_popup", None) is self:
                root._active_popup = None

    def _on_list_wheel(self, event: Any):
        first, last = self._cv.yview()
        if first <= 0 and last >= 1:
            return "break"
        self._cv.yview_scroll(int(-1 * (event.delta / 120)), "units")
        return "break"

    def _sync_list(self):
        req = self._body.winfo_reqheight()
        h = max(60, min(280, req))
        self._cv.configure(height=h)
        self._cv.configure(scrollregion=self._cv.bbox("all"))
        self._position_pop()

    def _action_row(self, parent: Any, title: str, cmd: Any, trailing: str = "▸"):
        row = tk.Frame(parent, bg=ui_theme.CARD, cursor="hand2")
        row.pack(fill="x")
        inner = tk.Frame(row, bg=ui_theme.CARD)
        inner.pack(fill="x", padx=12, pady=7)
        lbl = tk.Label(inner, text=title, font=ui_theme.FONT_SMALL, bg=ui_theme.CARD, fg=ui_theme.INK, anchor="w")
        lbl.pack(side="left")
        val = tk.Label(inner, text="", font=ui_theme.FONT_SMALL, bg=ui_theme.CARD, fg=ui_theme.MUTED, anchor="e")
        arrow_lbl = None
        if trailing:
            arrow_lbl = tk.Label(inner, text="›", font=ui_theme.FONT_BOLD, bg=ui_theme.CARD, fg=ui_theme.MUTED)
            arrow_lbl.pack(side="right", padx=(0, 1))
        val.pack(side="right", padx=(8 if arrow_lbl is not None else 0, 0))
        widgets = (row, inner, lbl, val) + ((arrow_lbl,) if arrow_lbl is not None else ())

        def enter(e=None, ws=widgets):
            for w in ws:
                w.configure(bg=ui_theme.FIELD_BG)

        def leave(e=None, ws=widgets):
            for w in ws:
                w.configure(bg=ui_theme.CARD)

        for w in widgets:
            w.bind("<Button-1>", lambda e: cmd())
            w.bind("<Enter>", enter)
            w.bind("<Leave>", leave)
        ui_theme.roundify(row, radius=8)
        row._val_lbl = val
        return row

    def _render_body(self):
        for child in self._body.winfo_children():
            child.destroy()
        groups, gmap, active_group, all_models = self._groups()
        q = "" if self._ph_active[0] else self._search_var.get().strip().casefold()

        if q:
            self._section_label("搜索结果")
            matched = []
            for m in all_models:
                pname = m.get("provider_name") or _provider_label(str(m.get("provider") or ""))
                text = (str(m.get("label") or "") + " " + str(m.get("model") or "") + " " + pname).casefold()
                if q in text:
                    matched.append((m, pname))
            if not matched:
                tk.Label(self._body, text="没有匹配的模型", font=ui_theme.FONT_SMALL, bg=ui_theme.CARD, fg=ui_theme.MUTED,
                         pady=14).pack()
            for m, pname in matched[:40]:
                self._model_row(m, pname, two_line=True)
            return

        # 最近使用（本次运行内切换过的）
        recent_models = []
        for mid in self.app._recent_model_ids[:3]:
            for m in all_models:
                if m.get("id") == mid:
                    pname = m.get("provider_name") or _provider_label(str(m.get("provider") or ""))
                    recent_models.append((m, pname))
                    break
        if recent_models:
            self._section_label("最近使用")
            for m, pname in recent_models:
                self._model_row(m, pname, two_line=True)
            tk.Frame(self._body, bg=ui_theme.LINE, height=1).pack(fill="x", padx=10, pady=4)

        cur_key = self._active_group if self._active_group in gmap else (active_group or (groups[0]["key"] if groups else None))
        if cur_key in gmap:
            g = gmap[cur_key]
            self._section_label(g["name"])
            for m in g["models"]:
                self._model_row(m, g["name"], two_line=False)

    def _section_label(self, text: str):
        tk.Label(self._body, text=text, font=("Microsoft YaHei UI", 9), bg=ui_theme.CARD, fg=ui_theme.MUTED,
                 anchor="w", padx=12).pack(fill="x", pady=(7, 2))

    def _model_row(self, m: Dict[str, Any], group_name: str, two_line: bool):
        selected = bool(m.get("active"))
        bg = ui_theme.CARD
        row = tk.Frame(self._body, bg=bg, cursor="hand2")
        row.pack(fill="x")
        inner = tk.Frame(row, bg=bg, cursor="hand2")
        inner.pack(fill="x", padx=12, pady=6)
        tw = tk.Frame(inner, bg=bg, cursor="hand2")
        tw.pack(side="left", fill="x", expand=True)
        lbl = m.get("label") or m.get("model") or ""
        name_lbl = tk.Label(tw, text=lbl, font=ui_theme.FONT_SMALL_BOLD if selected else ui_theme.FONT_SMALL,
                            bg=bg, fg=ui_theme.BLUE if selected else ui_theme.INK, anchor="w")
        name_lbl.pack(anchor="w")
        desc_lbl = None
        if two_line:
            desc_lbl = tk.Label(tw, text=group_name, font=("Microsoft YaHei UI", 8), bg=bg, fg=ui_theme.MUTED, anchor="w")
            desc_lbl.pack(anchor="w", pady=(1, 0))
        chk = tk.Label(inner, text="✓" if selected else "", font=ui_theme.FONT_SMALL_BOLD, bg=bg, fg=ui_theme.BLUE, width=2)
        chk.pack(side="right")
        widgets = (row, inner, tw, name_lbl, chk) + ((desc_lbl,) if desc_lbl is not None else ())
        for w in widgets:
            w.bind("<Button-1>", lambda e, i=m.get("id"): self._choose_model(i))
            w.bind("<Enter>", lambda e, ws=widgets: [x.configure(bg=ui_theme.FIELD_BG) for x in ws])
            w.bind("<Leave>", lambda e, ws=widgets: [x.configure(bg=ui_theme.CARD) for x in ws])
        ui_theme.roundify(row, radius=8)

    def _position_pop(self):
        if self.pop is None:
            return
        try:
            self.pop.update_idletasks()
            pw = max(self.WIDTH, self.pop.winfo_reqwidth())
            ph = self.pop.winfo_reqheight()
            x = self.btn.winfo_rootx()
            y = self.btn.winfo_rooty() - ph - 6
            sw, sh = self.pop.winfo_screenwidth(), self.pop.winfo_screenheight()
            if y < 8:
                y = self.btn.winfo_rooty() + self.btn.winfo_height() + 6
            if x + pw > sw - 8:
                x = max(4, sw - pw - 8)
            self.pop.geometry("%dx%d+%d+%d" % (pw, ph, max(4, x), max(4, y)))
        except Exception:
            pass

    def _toggle_sub(self, kind: str, anchor: Any):
        if self._sub_kind == kind and self.flyout is not None:
            self.close_flyout()
            return
        self._open_submenu(kind, anchor)

    def _open_submenu(self, kind: str, anchor: Any):
        self.close_flyout()
        if self.pop is None:
            return
        fly = tk.Toplevel(self.pop)
        self.flyout = fly
        self._sub_kind = kind
        fly.overrideredirect(True)
        try:
            fly.attributes("-topmost", True)
        except Exception:
            pass
        fly.configure(bg=ui_theme.CARD, highlightthickness=1, highlightbackground=ui_theme.LINE)
        box = tk.Frame(fly, bg=ui_theme.CARD, padx=6, pady=6)
        box.pack(fill="both", expand=True)

        if kind == "provider":
            groups, _gmap, active_group, _ = self._groups()
            cur_key = self._active_group if self._active_group in _gmap else active_group
            tk.Label(box, text="选择供应商", font=ui_theme.FONT_SMALL, bg=ui_theme.CARD, fg=ui_theme.MUTED, anchor="w",
                     padx=8, pady=4).pack(fill="x")
            for g in groups:
                sel = g["key"] == cur_key
                self._fly_row(box, g["name"], sel, lambda k=g["key"]: self._pick_group(k))
        else:
            code = self._effort_code()
            pairs = effort_choices_for_model(self._active_entry())
            if not pairs:
                tk.Label(box, text="当前模型不支持深度思考。如需开启，请在模型编辑中勾选「支持思考」。",
                         font=("Microsoft YaHei UI", 8), bg=ui_theme.CARD, fg=ui_theme.MUTED,
                         wraplength=210, justify="left", anchor="w", padx=8, pady=8).pack(fill="x")
            else:
                desc = EFFORT_DESC.get(code, "当前模型默认思考强度。")
                t_cfg = self._active_entry().get("thinking")
                if isinstance(t_cfg, dict) and not t_cfg.get("efforts") and len(pairs) == 2 and pairs[0][1] == "high":
                    desc = "当前模型支持开关式思考，可选择开启或使用关闭思考作答。"
                tk.Label(box, text=desc, font=("Microsoft YaHei UI", 8), bg=ui_theme.CARD, fg=ui_theme.MUTED,
                         wraplength=200, justify="left", anchor="w", padx=8, pady=4).pack(fill="x")
                for short, c in pairs:
                    self._fly_row(box, short, c == code, lambda cc=c: self._pick_effort(cc))
            fly.update_idletasks()
        self._position_flyout(anchor)

    def _fly_row(self, parent: Any, text: str, selected: bool, cmd: Any):
        row = tk.Frame(parent, bg=ui_theme.CARD, cursor="hand2")
        row.pack(fill="x")
        lbl = tk.Label(row, text=text, font=ui_theme.FONT_SMALL_BOLD if selected else ui_theme.FONT_SMALL,
                       bg=ui_theme.CARD, fg=ui_theme.BLUE if selected else ui_theme.INK, anchor="w")
        lbl.pack(side="left", fill="x", expand=True, padx=(8, 6), pady=6)
        chk = tk.Label(row, text="✓" if selected else "", font=ui_theme.FONT_SMALL, bg=ui_theme.CARD, fg=ui_theme.BLUE)
        chk.pack(side="right", padx=(0, 8))
        for w in (row, lbl, chk):
            w.bind("<Enter>", lambda e, ws=(row, lbl, chk): [x.configure(bg=ui_theme.FIELD_BG) for x in ws])
            w.bind("<Leave>", lambda e, ws=(row, lbl, chk): [x.configure(bg=ui_theme.CARD) for x in ws])
            w.bind("<Button-1>", lambda e: cmd())
        ui_theme.roundify(row, radius=8)

    def _position_flyout(self, anchor: Any):
        fly = self.flyout
        if fly is None or self.pop is None:
            return
        fly.update_idletasks()
        fw, fh = fly.winfo_reqwidth(), fly.winfo_reqheight()
        px = self.pop.winfo_rootx() + self.pop.winfo_width() + 4
        sw = fly.winfo_screenwidth()
        if px + fw > sw - 8:
            px = max(4, self.pop.winfo_rootx() - fw - 4)
        py = anchor.winfo_rooty() - 6
        sh = fly.winfo_screenheight()
        if py + fh > sh - 12:
            py = max(4, sh - fh - 12)
        fly.geometry("%dx%d+%d+%d" % (fw, fh, px, max(4, py)))

    def _pick_group(self, key: str):
        self._active_group = key
        self.close_flyout()
        self._render_body()
        self._cv.yview_moveto(0)
        # 更新「切换供应商」右侧文字
        groups, gmap, active_group, _ = self._groups()
        g = gmap.get(key)
        if g is not None:
            name = g["name"]
            self._prov_row._val_lbl.configure(text=(name[:14] + "…") if len(name) > 15 else name)

    def _pick_effort(self, code: str):
        self.close()
        self.app._set_effort_code(code)

    def _open_manage(self):
        self.close()
        self.app.open_settings(page="model")

    def _choose_model(self, mid: str):
        self.close()
        if mid:
            self.app._switch_model(mid)

    def _pick_first_search(self, event: Any = None):
        # 搜索态下回车直接选第一个匹配模型
        groups, _gmap, _active_group, all_models = self._groups()
        q = "" if self._ph_active[0] else self._search_var.get().strip().casefold()
        if q:
            for m in all_models:
                pname = m.get("provider_name") or _provider_label(str(m.get("provider") or ""))
                if q in (str(m.get("label") or "") + " " + str(m.get("model") or "") + " " + pname).casefold():
                    self._choose_model(m.get("id"))
                    return "break"
        return "break"

    def close_flyout(self):
        fly = self.flyout
        self.flyout = None
        self._sub_kind = ""
        if fly is not None:
            try:
                fly.destroy()
            except Exception:
                pass

    def close(self):
        self.close_flyout()
        pop = self.pop
        self.pop = None
        if getattr(self.app.root, "_active_popup", None) is self:
            self.app.root._active_popup = None
        if pop is not None:
            try:
                pop.destroy()
            except Exception:
                pass

    def _outside(self, event: Any):
        w = str(event.widget)
        for top in (self.wrap, self.pop, self.flyout):
            if top is not None:
                s = str(top)
                if w == s or w.startswith(s + "."):
                    return
        self.close()


class PlusMenu(object):
    """Kimi Code 风格的输入框加号菜单：图标 + 名称 + 浅灰功能说明。"""

    def __init__(self, app: Any):
        self.app = app
        self.pop = None

    def open(self, anchor: Any):
        self.close()
        pop = tk.Toplevel(self.app.root)
        self.pop = pop
        pop.overrideredirect(True)
        try:
            pop.attributes("-topmost", True)
        except Exception:
            pass
        pop.configure(bg=ui_theme.CARD, highlightthickness=1, highlightbackground=ui_theme.LINE)
        inner = tk.Frame(pop, bg=ui_theme.CARD, padx=6, pady=6)
        inner.pack(fill="both", expand=True)

        plan_on = bool(self.app.plan_mode.get())
        items = [
            ("file", "文件", "上传图片或文档附件", lambda: self.app.choose_attachments()),
            ("folder", "引用", "选择本地文件引入对话", lambda: self.app.choose_files()),
            ("list", "计划", "关闭计划模式" if plan_on else "启用计划模式", self._toggle_plan),
        ]
        for icon_kind, title, hint, cmd in items:
            self._row(inner, icon_kind, title, hint, cmd)

        ui_theme.auto_round(pop)
        pop.update_idletasks()
        pw = max(292, pop.winfo_reqwidth())
        ph = pop.winfo_reqheight()
        x = anchor.winfo_rootx()
        y = anchor.winfo_rooty() - ph - 8
        sw, sh = pop.winfo_screenwidth(), pop.winfo_screenheight()
        if y < 8:
            y = anchor.winfo_rooty() + anchor.winfo_height() + 6
        if x + pw > sw - 8:
            x = max(4, sw - pw - 8)
        pop.geometry("%dx%d+%d+%d" % (pw, ph, max(4, x), max(4, y)))
        pop.bind("<Destroy>", self._on_destroy, add="+")
        ui_theme._watch_popup(self.app.root, self)
        return pop

    def _row(self, parent: Any, icon_kind: str, title: str, hint: str, cmd: Any):
        row = tk.Frame(parent, bg=ui_theme.CARD, cursor="hand2")
        row.pack(fill="x")
        inner = tk.Frame(row, bg=ui_theme.CARD, cursor="hand2")
        inner.pack(fill="x", padx=8, pady=8)
        img = ui_theme.icon_image(icon_kind, ui_theme.INK, 16)
        ic = tk.Label(inner, image=img, bg=ui_theme.CARD)
        ic.image = img
        ic.pack(side="left", padx=(0, 12))
        lbl = tk.Label(inner, text=title, font=ui_theme.FONT_BOLD, bg=ui_theme.CARD, fg=ui_theme.INK, anchor="w")
        lbl.pack(side="left")
        hl = tk.Label(inner, text=hint, font=ui_theme.FONT_SMALL, bg=ui_theme.CARD, fg=ui_theme.MUTED, anchor="w")
        hl.pack(side="left", padx=(14, 0))
        widgets = (row, inner, ic, lbl, hl)

        def run(e=None):
            self.close()
            self.app.root.after(15, cmd)
            return "break"

        for w in widgets:
            w.bind("<Button-1>", run)
            w.bind("<Enter>", lambda e, ws=widgets: [x.configure(bg=ui_theme.FIELD_BG) for x in ws])
            w.bind("<Leave>", lambda e, ws=widgets: [x.configure(bg=ui_theme.CARD) for x in ws])
        ui_theme.roundify(row, radius=8)

    def _toggle_plan(self):
        self.app.plan_mode.set(not self.app.plan_mode.get())

    def _on_destroy(self, event: Any):
        if event.widget is self.pop:
            self.pop = None
            if getattr(self.app.root, "_active_popup", None) is self:
                self.app.root._active_popup = None

    def close(self):
        pop = self.pop
        self.pop = None
        if getattr(self.app.root, "_active_popup", None) is self:
            self.app.root._active_popup = None
        if pop is not None:
            try:
                pop.destroy()
            except Exception:
                pass

    def _outside(self, event: Any):
        w = str(event.widget)
        if self.app.root and hasattr(self.app, "plus_btn"):
            b = str(self.app.plus_btn)
            if w == b or w.startswith(b + "."):
                return
        if self.pop is not None:
            s = str(self.pop)
            if w == s or w.startswith(s + "."):
                return
        self.close()
