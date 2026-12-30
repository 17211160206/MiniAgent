"""本机定时任务。只用 Tk 主循环，不另起服务。"""
import logging
import os
import re
import sqlite3
import time
import tkinter as tk
from contextlib import closing
from datetime import datetime, timedelta
from tkinter import ttk, messagebox

from . import db, ui_theme as ui

FMT = "%Y-%m-%d %H:%M"
ONCE, DAILY, WEEKLY = "仅一次", "每天", "每周"
DAYS = "一二三四五六日"
WAIT_LIMIT = 300
HOURS = "零 一 二 三 四 五 六 七 八 九 十 十一 十二".split()


def parse(text, now):
    """仅匹配明确的时间和动作，普通对话仍交给模型。"""
    match = re.fullmatch(
        r"(?:请)?(今天|明天|每天|每周[一二三四五六日天])?\s*(上午|下午|晚上|中午|早上)?"
        r"(\d{1,2}|十[一二]?|[零一二两三四五六七八九])(?:[:：](\d{2})|点(?:(半|\d{1,2})分?)?)"
        r"[\s，,]*(提醒我|帮我|执行)\s*(.+)", text, re.S)
    if not match:
        return
    day, period, hour, minute, part, verb, body = match.groups()
    hour = int(hour) if hour.isdigit() else HOURS.index(hour.replace("两", "二"))
    minute = 30 if part == "半" else int(minute or part or 0)
    if hour > 23 or minute > 59 or (period and not 1 <= hour <= 12):
        return
    if period in ("下午", "晚上") and hour < 12 or period == "中午" and hour <= 2:
        hour += 12
    elif period == "晚上" and hour == 12:
        hour = 0
    due = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
    cycle = ONCE
    if day and day.startswith("每周"):
        cycle = WEEKLY
        due += timedelta(days=(DAYS.index(day[-1].replace("天", "日")) - now.weekday()) % 7)
        if due <= now:
            due += timedelta(days=7)
    elif day == "明天":
        due += timedelta(days=1)
    else:
        if day == DAILY:
            cycle = DAILY
        if due <= now and day != "今天":
            due += timedelta(days=1)
    return due, cycle, "提醒" if verb == "提醒我" else "执行", body.strip()


def advance(due, cycle, now):
    if cycle == ONCE or due > now:
        return due
    # 按本地日历计算，跨天休眠后只保留下一个时间点。
    days = 7 if cycle == WEEKLY else 1
    due += timedelta(days=((now.date() - due.date()).days // days) * days)
    return due if due > now else due + timedelta(days=days)


def sql(query, args=()):
    with closing(db._connect()) as conn, conn:
        conn.row_factory = sqlite3.Row
        cur = conn.execute(query, args)
        return cur.fetchall() if cur.description else cur.rowcount


def create(due, cycle, kind, body, workspace):
    sql("INSERT INTO schedules(due,cycle,kind,body,workspace,enabled,note) VALUES(?,?,?,?,?,1,'')",
        (due.timestamp(), cycle, kind, body, workspace))


def claim(row, now, note):
    # 先抢占本次时间点，多个窗口同时检查也只会触发一次。
    future = advance(datetime.fromtimestamp(row["due"]), row["cycle"], now)
    return sql("UPDATE schedules SET due=?,enabled=?,note=? WHERE id=? AND enabled=1 AND due=?",
               (future.timestamp(), int(row["cycle"] != ONCE), note, row["id"], row["due"]))


def style_ttk(win):
    style = ttk.Style(win)
    style.configure("Schedule.Treeview", background=ui.CARD, fieldbackground=ui.CARD,
                    foreground=ui.INK, bordercolor=ui.LINE, lightcolor=ui.CARD,
                    darkcolor=ui.CARD, rowheight=28, font=ui.FONT_SMALL)
    style.map("Schedule.Treeview", background=[("selected", ui.BLUE_BG)],
              foreground=[("selected", ui.INK)])
    style.configure("Schedule.Treeview.Heading", background=ui.FIELD_BG,
                    foreground=ui.MUTED, bordercolor=ui.LINE, relief="flat",
                    font=ui.FONT_SMALL_BOLD)
    style.map("Schedule.Treeview.Heading", background=[("active", ui.BLUE_BG)])
    style.configure("Schedule.TEntry", fieldbackground=ui.FIELD_BG, foreground=ui.INK,
                    bordercolor=ui.LINE, lightcolor=ui.LINE, darkcolor=ui.LINE)
    style.map("Schedule.TEntry", fieldbackground=[("disabled", ui.FIELD_BG)],
              foreground=[("disabled", ui.MUTED)])
    style.configure("Schedule.TCombobox", fieldbackground=ui.FIELD_BG, background=ui.CARD,
                    foreground=ui.INK, arrowcolor=ui.MUTED, bordercolor=ui.LINE,
                    lightcolor=ui.LINE, darkcolor=ui.LINE, selectbackground=ui.BLUE_BG,
                    selectforeground=ui.INK)
    style.map("Schedule.TCombobox", fieldbackground=[("readonly", ui.FIELD_BG)],
              foreground=[("readonly", ui.INK)],
              selectbackground=[("readonly", ui.BLUE_BG)],
              selectforeground=[("readonly", ui.INK)])
    style.configure("Schedule.Vertical.TScrollbar", gripcount=0, background=ui.LINE,
                    troughcolor=ui.CARD, bordercolor=ui.CARD, lightcolor=ui.LINE,
                    darkcolor=ui.LINE, arrowcolor=ui.MUTED)


class Scheduler:
    def __init__(self, app):
        self.app = app
        self.win = None
        self.running = False
        self.started = time.time()
        self.waiting = set()

    def offer(self, text):
        preset = parse(text, datetime.now())
        if not preset:
            return False
        self.editor(preset, text)
        return True

    def tick(self):
        if self.app.closing:
            return
        try:
            self.check(datetime.now())
        except Exception:
            logging.exception("检查定时任务失败")
        finally:
            if not self.app.closing:
                self.app.root.after(10000, self.tick)

    def check(self, now):
        a = self.app
        rows = sql("SELECT * FROM schedules WHERE enabled=1 AND due<=? ORDER BY due,id",
                   (now.timestamp(),))
        self.waiting.intersection_update((r["id"], r["due"]) for r in rows)
        for row in rows:
            key = (row["id"], row["due"])
            # 忙时短暂排队，不能在用户隔天清空草稿后突然执行旧任务。
            expired = key in self.waiting and now.timestamp() - row["due"] >= WAIT_LIMIT
            missed = (expired or row["due"] < self.started or
                      (now.timestamp() - row["due"] >= 60 and key not in self.waiting))
            reminder = row["kind"] == "提醒"
            if not missed and not reminder:
                # 不切走正在编辑、上传或等待确认的会话。
                if (a.busy or self.running or a.doc_uploading or a.attachments or a.doc_attachments
                        or a.input.get("1.0", "end-1c") or a.root.grab_current()):
                    if key not in self.waiting:
                        self.waiting.add(key)
                        self.refresh()
                    continue
            self.waiting.discard(key)
            note = "等待超时" if expired else "已错过" if missed else "已提醒" if reminder else "已触发"
            if not claim(row, now, note):
                continue
            self.refresh()
            if missed or reminder:
                title = "错过的定时任务" if missed else "到点提醒"
                body = datetime.fromtimestamp(row["due"]).strftime(FMT) + "\n" + row["body"]
                if expired:
                    body = "等待空闲超过 5 分钟，本次未执行。\n" + body
                if not a.notify(title, body, missed):
                    if a.tray_hidden:
                        a._restore_window()
                    messagebox.showinfo(title, body, parent=a.root)
            else:
                try:
                    self.start(row)
                except Exception as exc:
                    sql("UPDATE schedules SET note='启动失败' WHERE id=?", (row["id"],))
                    self.refresh()
                    if not a.notify("定时任务启动失败", "请在定时任务中检查工作目录和配置。", True):
                        if a.tray_hidden:
                            a._restore_window()
                        messagebox.showerror("定时任务启动失败", str(exc), parent=a.root)

    def start(self, row):
        a = self.app
        path = row["workspace"]
        if not os.path.isdir(path):
            raise ValueError("找不到工作目录：" + path)
        sid = db.create_session("定时任务", workspace=path)
        if not sid:
            raise ValueError("无法新建会话")
        a._load_session(sid)
        if a.current_sid != sid or db.workspace_key(a.rt.cfg.get("workspace", ".")) != db.workspace_key(path):
            raise ValueError("工作目录不匹配")
        self.running = True
        try:
            a.draft_before_send = ""
            a._send_message(row["body"], [], [])
            if not a.busy:
                raise ValueError("未能发起任务")
        except Exception:
            self.running = False
            raise

    def open(self):
        if self.win and self.win.winfo_exists():
            self.win.lift()
            self.refresh()
            return
        win = self.win = tk.Toplevel(self.app.root)
        win.title("定时任务")
        win.configure(bg=ui.CARD, padx=14, pady=14)
        style_ttk(win)
        tk.Label(win, text="仅在 MiniAgent 运行时触发。忙时最多等 5 分钟，错过时只提醒，不补跑。",
                 bg=ui.CARD, fg=ui.MUTED, font=ui.FONT_SMALL).pack(anchor="w", pady=(0, 10))
        bar = tk.Frame(win, bg=ui.CARD)
        bar.pack(side="bottom", fill="x", pady=(12, 0))
        for label, command in (("新建任务", self.editor), ("暂停 / 恢复", self.toggle),
                               ("删除", self.delete)):
            ui.flat_button(bar, label, command, bg=ui.FIELD_BG, fg=ui.BLUE).pack(side="left", padx=4)
        tree = self.tree = ttk.Treeview(win, columns=("date", "cycle", "kind", "body", "note"),
                                        show="headings", height=10, selectmode="browse",
                                        style="Schedule.Treeview")
        for col, title, width in zip(tree["columns"], ("下次执行", "重复", "类型", "内容", "上次状态"),
                                     (145, 75, 55, 240, 90)):
            tree.heading(col, text=title, anchor="w")
            tree.column(col, width=width, anchor="w")
        scroll = ttk.Scrollbar(win, command=tree.yview, style="Schedule.Vertical.TScrollbar")
        tree.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        tree.pack(fill="both", expand=True)
        tree.bind("<Double-1>", self.details)
        self.refresh()

    def refresh(self):
        if not self.win or not self.win.winfo_exists():
            return
        self.tree.delete(*self.tree.get_children())
        for row in sql("SELECT * FROM schedules ORDER BY enabled DESC,due"):
            due = datetime.fromtimestamp(row["due"])
            date = due.strftime(FMT) if row["enabled"] else "已暂停"
            if not row["enabled"] and row["cycle"] == ONCE and row["note"] not in ("已暂停", "项目已移除"):
                date = "已结束"
            if (row["id"], row["due"]) in self.waiting:
                date = "等待空闲"
            cycle = row["cycle"] + (DAYS[due.weekday()] if row["cycle"] == WEEKLY else "")
            self.tree.insert("", "end", iid=str(row["id"]), values=(
                date, cycle, row["kind"], " ".join(row["body"].split())[:50], row["note"] or "—"))

    def selected(self):
        selected = self.tree.selection()
        if selected:
            rows = sql("SELECT * FROM schedules WHERE id=?", (selected[0],))
            if rows:
                return rows[0]

    def details(self, event):
        row = self.selected()
        if row:
            messagebox.showinfo("定时任务", row["body"] + "\n\n" + row["workspace"], parent=self.win)

    def toggle(self):
        row = self.selected()
        if not row:
            return
        due = datetime.fromtimestamp(row["due"])
        now = datetime.now()
        if not row["enabled"]:
            due = advance(due, row["cycle"], now)
            if due <= now:
                return messagebox.showinfo("定时任务", "时间已过，请新建任务。", parent=self.win)
        self.waiting.discard((row["id"], row["due"]))
        sql("UPDATE schedules SET enabled=?,due=?,note=? WHERE id=?",
            (1-row["enabled"], due.timestamp(), "已暂停" if row["enabled"] else "", row["id"]))
        self.refresh()

    def delete(self):
        row = self.selected()
        if row and messagebox.askyesno("删除定时任务", "确定删除？已经开始的任务不会停止。\n" +
                                      row["body"][:100], parent=self.win):
            sql("DELETE FROM schedules WHERE id=?", (row["id"],))
            self.waiting.discard((row["id"], row["due"]))
            self.refresh()

    def editor(self, preset=None, original=None):
        a = self.app
        due, cycle, kind, body = preset or (datetime.now() + timedelta(minutes=10), ONCE, "提醒", "")
        path = db.normalize_workspace(a.rt.cfg.get("workspace", "."))
        win = tk.Toplevel(a.root)
        win.title("新建定时任务")
        win.configure(bg=ui.CARD, padx=18, pady=16)
        style_ttk(win)
        win.transient(self.win if self.win and self.win.winfo_exists() else a.root)
        win.grab_set()
        def label(text):
            tk.Label(win, text=text, font=ui.FONT_SMALL, bg=ui.CARD, fg=ui.MUTED,
                     wraplength=420, justify="left").pack(anchor="w", pady=(6, 4))
        label("首次执行时间（本机时间，按此日期确定星期几）")
        field = ttk.Entry(win, style="Schedule.TEntry")
        field.insert(0, due.strftime(FMT))
        field.pack(fill="x")
        repeat = ttk.Combobox(win, values=(ONCE, DAILY, WEEKLY), state="readonly",
                              style="Schedule.TCombobox")
        repeat.set(cycle)
        repeat.pack(fill="x", pady=6)
        action = ttk.Combobox(win, values=("提醒", "执行"), state="readonly",
                              style="Schedule.TCombobox")
        action.set(kind)
        action.pack(fill="x")
        label("内容")
        prompt = tk.Text(win, height=4, width=48, wrap="word", font=ui.FONT,
                         bg=ui.FIELD_BG, fg=ui.INK, insertbackground=ui.BLUE,
                         relief="flat", highlightthickness=1,
                         highlightbackground=ui.LINE, highlightcolor=ui.BLUE,
                         selectbackground=ui.SELECT_BG, selectforeground=ui.INK)
        prompt.insert("1.0", body)
        prompt.pack(fill="x")
        label("提醒仅在本机弹出。执行会新建会话并调用模型，可能产生费用。\n"
              "写文件和运行命令需确认。仅在软件运行时触发。\n执行目录：" + path)
        def save():
            text = prompt.get("1.0", "end-1c").strip()
            try:
                date = datetime.strptime(field.get().strip(), FMT)
            except ValueError:
                return messagebox.showerror("时间格式", "请按 2027-01-01 09:00 的格式填写。", parent=win)
            if date <= datetime.now() or not text:
                return messagebox.showerror("定时任务", "请填写未来时间和任务内容。", parent=win)
            try:
                create(date, repeat.get(), action.get(), text, path)
            except sqlite3.Error as exc:
                return messagebox.showerror("保存失败", str(exc), parent=win)
            if original and a.input.get("1.0", "end-1c").strip() == original:
                a.input.delete("1.0", "end")
            win.destroy()
            self.open()
        ui.flat_button(win, "确认创建", save, bg=ui.BLUE, fg="#FFFFFF",
                       hover_bg=ui.BLUE_HOVER).pack(anchor="e", pady=(10, 0))
