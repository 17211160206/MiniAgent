# -*- coding: utf-8 -*-
"""界面圆角引擎（ui_theme.roundify / FlatButton）的坐标、层级与换肤回归测试。"""
import os
import shutil
import tempfile
import tkinter as tk
import unittest
from unittest.mock import patch

from miniagent import ui_theme as u


class RoundThemeTests(unittest.TestCase):
    def setUp(self):
        self.root = tk.Tk()
        self.root.geometry("500x400")

    def tearDown(self):
        try:
            for timer in self.root.tk.splitlist(self.root.tk.call("after", "info")):
                try:
                    self.root.tk.call("after", "cancel", timer)
                except tk.TclError:
                    pass
            self.root.destroy()
        except tk.TclError:
            pass

    def test_corners_exact_position_top_zorder_and_idempotent(self):
        box = tk.Frame(self.root, bg=u.CARD, highlightthickness=1, highlightbackground=u.LINE)
        box.place(x=20, y=20, width=160, height=60)
        u.roundify(box, radius=12, outline=u.LINE)
        self.root.update()

        info = box._round_cfg
        self.assertEqual(info["r"], 12)
        r = info["r"]
        expected = [(0, 0), (160 - r, 0), (160 - r, 60 - r), (0, 60 - r)]
        actual = [(c.winfo_x(), c.winfo_y()) for c in info["corners"]]
        self.assertEqual(actual, expected)
        for c in info["corners"]:
            self.assertEqual((c.winfo_width(), c.winfo_height()), (r, r))

        kids = box.winfo_children()
        positions = [kids.index(c) for c in info["corners"]]
        # 四个角贴图都排在非圆角部件的普通子控件后面（Z 序最上层）
        others = [i for i, w in enumerate(kids) if not u.round_part(w)]
        self.assertTrue(all(p > max(others, default=-1) for p in positions))

        u.roundify(box, radius=12, outline=u.LINE)
        self.assertEqual(len([w for w in box.winfo_children() if u.round_part(w)]), 8)

    def test_corner_image_opaque_fill_and_outer_colors(self):
        f = tk.Frame(self.root, bg=u.BG)
        f.place(x=0, y=0, width=200, height=80)
        b = tk.Button(f, text="确定", bg=u.BLUE, padx=10, pady=6)
        b.pack(padx=20, pady=20)
        u.roundify(b, radius=8, outline=None)
        self.root.update()
        info = b._round_cfg
        c0 = info["corners"][0]
        self.assertTrue(c0._img, "角贴图应持有图片引用")
        # 左上角贴图的左上像素应为父背景色，右下角像素（圆心方向）为按钮底色。
        c0_img = c0._img
        tl = c0_img.get(0, 0)
        br = c0_img.get(info["r"] - 1, info["r"] - 1)
        hex_of = lambda t: "#%02x%02x%02x" % (int(t[0]), int(t[1]), int(t[2])) if isinstance(t, (tuple, list)) else str(t)
        self.assertEqual(hex_of(tl).lower(), u.BG.lower())
        self.assertEqual(hex_of(br).lower(), u.BLUE.lower())

    def test_flat_button_survives_theme_switch_without_stale_outer_bg(self):
        bar = tk.Frame(self.root, bg=u.CARD)
        bar.pack(fill="x")
        btn = u.FlatButton(bar, "上下文", lambda: None, bg=u.CARD, fg=u.MUTED)
        btn.pack(padx=10, pady=10)
        self.root.update()
        self.assertEqual(tk.Widget.cget(btn, "bg"), u.CARD)

        u.retheme_widgets(self.root, "light")
        self.root.update()
        light_card = u.PALETTES["light"]["CARD"]
        self.assertEqual(tk.Widget.cget(btn, "bg").lower(), light_card.lower())
        self.assertEqual(btn._btn._round_cfg["outer"].lower(), light_card.lower())

        u.retheme_widgets(self.root, "dark")
        self.root.update()
        dark_card = u.PALETTES["dark"]["CARD"]
        self.assertEqual(tk.Widget.cget(btn, "bg").lower(), dark_card.lower())
        self.assertEqual(btn._btn._round_cfg["outer"].lower(), dark_card.lower())


class ComposerRoundButtonTests(unittest.TestCase):
    """对齐 Kimi Code 源码 Composer 按钮的交互逻辑测试。"""

    def test_button_states_and_press_scale_image(self):
        root = tk.Tk()
        try:
            parent = tk.Frame(root, bg=u.CARD)
            parent.pack()
            btn = u.RoundActionButton(parent, kind="send", command=lambda: None)
            btn.pack()
            root.update()
            self.assertEqual(btn.cget("text"), "")
            normal_img = btn.cget("image")

            # disabled 时图片变化且不启用 hover 变色
            btn.configure(state="disabled")
            dis_img = btn.cget("image")
            self.assertNotEqual(normal_img, dis_img)

            # 按下时触发 scale(.92) 视觉（圆底变小，生成不同 key 的图片）
            btn.configure(state="normal")
            btn._pressed = True
            btn._update_visual()
            pressed_img = btn.cget("image")
            self.assertNotEqual(normal_img, pressed_img)
            btn._pressed = False
            btn._update_visual()
            self.assertEqual(btn.cget("image"), normal_img)
        finally:
            root.destroy()

    def test_desktop_send_and_esc_armed_flow(self):
        import desktop as d
        ws = tempfile.mkdtemp(prefix="round_btn_ws_")
        self.addCleanup(shutil.rmtree, ws, ignore_errors=True)
        # 隔离 HOME/USERPROFILE，避免配置、日志和全局默认库碰到真实用户目录。
        with patch.dict(os.environ, {"USERPROFILE": ws, "HOME": ws}):
            self._run_send_esc_flow(d, ws)

    def _run_send_esc_flow(self, d, ws):
        cfg = d.Config(path=os.path.join(ws, "config.json"))
        cfg.set("provider", "mock")
        cfg.set("workspace", ws)
        rt = d.Runtime(cfg, home=ws)
        rt.build()
        root = tk.Tk()
        root.geometry("1000x700+20+20")
        app = d.DesktopApp(root, rt, ws, False)
        root.deiconify()
        try:
            # 1. 空输入无附件 -> send disabled（Kimi Code canSend=false）
            app.input.delete("1.0", "end")
            app._sync_send_buttons(force=True)
            self.assertEqual(str(app.send_button.cget("state")), "disabled")

            # 2. 有文字 -> send 亮起可用，command 仍是 send
            app.input.insert("1.0", "帮我配箱")
            app._sync_send_buttons(force=True)
            self.assertEqual(str(app.send_button.cget("state")), "normal")
            self.assertTrue(app.stop_button.winfo_manager() == "")

            # 3. 进入 busy -> 显示 stop 圆钮且在 send 左边，stop 不在 armed 态
            app.busy = True
            app._sync_send_buttons(force=True)
            root.update()
            self.assertTrue(bool(app.stop_button.winfo_manager()))
            self.assertLess(app.stop_button.winfo_x(), app.send_button.winfo_x())
            self.assertFalse(app.interrupt_armed)

            # 4. 按第一次 ESC：只进入 armed（显示 ESC），不立即中断任务
            app._on_escape_interrupt()
            self.assertTrue(app.interrupt_armed)
            self.assertFalse(app.stop_requested.is_set())
            self.assertEqual(str(app.stop_button.cget("text")), "ESC")

            # 5. 超时自动复位 armed
            app._on_interrupt_arm_timeout()
            self.assertFalse(app.interrupt_armed)
            self.assertEqual(str(app.stop_button.cget("text")), "")

            # 6. 2 秒内连按两次 ESC：真正触发停止
            app._on_escape_interrupt()
            app._on_escape_interrupt()
            self.assertFalse(app.interrupt_armed)
            self.assertTrue(app.stop_requested.is_set())

            # 7. 任务结束后（_set_idle）恢复干净状态，stop 隐藏、armed 复位
            app.stop_requested.clear()
            app._set_idle()
            self.assertFalse(app.busy)
            self.assertFalse(app.interrupt_armed)
            self.assertEqual(app.stop_button.winfo_manager(), "")

            # 8. 鼠标直接点击 stop 按钮立即中断，不需要二次确认
            app.busy = True
            app._sync_send_buttons(force=True)
            app.stop_button.invoke()
            self.assertTrue(app.stop_requested.is_set())
        finally:
            app.closing = True
            root.update_idletasks()
            for timer in root.tk.splitlist(root.tk.call("after", "info")):
                try:
                    root.tk.call("after", "cancel", timer)
                except tk.TclError:
                    pass
            root.destroy()
            rt.shutdown()

    def test_welcome_card_hover_borders_are_independent(self):
        import desktop as d
        ws = tempfile.mkdtemp(prefix="welcome_hover_ws_")
        self.addCleanup(shutil.rmtree, ws, ignore_errors=True)
        with patch.dict(os.environ, {"USERPROFILE": ws, "HOME": ws}):
            cfg = d.Config({"provider": "mock", "workspace": ws}, path=os.path.join(ws, "config.json"))
            rt = d.Runtime(cfg, home=ws)
            rt.build()
            root = tk.Tk()
            try:
                app = d.DesktopApp(root, rt, ws, False)
                app._build_welcome()
                root.update()
                grid = app._welcome_frame.winfo_children()[2]
                cards = [w for w in grid.winfo_children()
                         if isinstance(w, tk.Frame) and getattr(w, "_round_cfg", None)]
                self.assertEqual(len(cards), 4)
                blue, line = d.BLUE, cards[0]._round_cfg["outline"]
                for idx, card in enumerate(cards):
                    card.event_generate("<Enter>")
                    root.update()
                    self.assertEqual([c._round_cfg.get("line") for c in cards],
                                     [blue if j == idx else line for j in range(4)])
                    card.event_generate("<Leave>")
                    root.update()
                    self.assertEqual([c._round_cfg.get("line") for c in cards], [line] * 4)
            finally:
                app.closing = True
                for timer in root.tk.splitlist(root.tk.call("after", "info")):
                    try:
                        root.tk.call("after", "cancel", timer)
                    except tk.TclError:
                        pass
                root.destroy()
                rt.shutdown()


if __name__ == "__main__":
    unittest.main()
