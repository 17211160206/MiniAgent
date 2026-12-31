# -*- coding: utf-8 -*-
"""多供应商双栏设置页、模型编辑弹窗与动态思考菜单集成测试（隔离临时 HOME，不联网）。"""

from __future__ import annotations

import os
import shutil
import tempfile
import tkinter as tk
import unittest
from unittest.mock import patch

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
import sys
sys.path.insert(0, ROOT)

import desktop as d  # noqa: E402


def _collect_labels(widget, out=None):
    out = out if out is not None else []
    for c in widget.winfo_children():
        if isinstance(c, tk.Label):
            out.append(str(c.cget("text")))
        _collect_labels(c, out)
    return out


def _widgets(parent, kind):
    for child in parent.winfo_children():
        if isinstance(child, kind):
            yield child
        yield from _widgets(child, kind)


def _cleanup_app(app, rt, root):
    app.closing = True
    for timer in root.tk.splitlist(root.tk.call("after", "info")):
        try:
            root.tk.call("after", "cancel", timer)
        except tk.TclError:
            pass
    try:
        root.destroy()
    except Exception:
        pass
    rt.shutdown()


class ModelProviderUITests(unittest.TestCase):
    def _make_env(self):
        ws = tempfile.mkdtemp(prefix="mprov_ui_ws_")
        self.addCleanup(shutil.rmtree, ws, ignore_errors=True)
        env_patcher = patch.dict(os.environ, {"USERPROFILE": ws, "HOME": ws})
        env_patcher.start()
        self.addCleanup(env_patcher.stop)
        cfg = d.Config({"provider": "mock", "model": "演示模式", "api_base": "", "api_key": "",
                        "workspace": ws, "onboarding": {"done": True}},
                       path=os.path.join(ws, "config.json"))
        rt = d.Runtime(cfg, home=ws)
        rt.build()
        root = tk.Tk()
        root.withdraw()
        # Tk 默认只打印回调错误，测试仍会通过，需在清理阶段一并核对。
        callback_errors = []
        root.report_callback_exception = lambda typ, err, tb: callback_errors.append(str(err))
        self.addCleanup(self.assertEqual, callback_errors, [])
        app = d.DesktopApp(root, rt, ws, False)
        return app, rt, root

    def test_preset_connection_opens_model_selection(self):
        app, rt, root = self._make_env()
        try:
            win = app.open_settings(page="model")
            win._edit_provider_dialog({"source": "catalog", "name": "测试平台", "type": "openai",
                                       "api_base": "https://example.org/v1"})
            popup = next(w for w in win.winfo_children() if isinstance(w, tk.Toplevel))
            root.update()
            toggle = next(b for b in _widgets(popup, tk.Button) if b.cget("text") == "高级设置 ▾")
            protocol = next(w for w in _widgets(popup, tk.Label) if w.cget("text") == "接口协议格式")
            self.assertFalse(protocol.master.winfo_manager())
            toggle.invoke()
            self.assertEqual(protocol.master.winfo_manager(), "pack")
            toggle.invoke()
            key = next(w for w in _widgets(popup, tk.Entry) if w.cget("show") == "*")
            key.insert(0, "sk-example")
            with patch.object(win, "_fetch_models_dialog") as fetch:
                popup._save_for_test()
                fetch.assert_called_once()
                self.assertEqual(fetch.call_args[0][0]["api_key"], "sk-example")
        finally:
            _cleanup_app(app, rt, root)

    def test_more_menu_uses_theme_and_closes_before_action(self):
        app, rt, root = self._make_env()
        try:
            root.deiconify()
            win = app.open_settings(page="model")
            rt.save_provider({"id": "demo", "name": "测试平台", "type": "openai",
                              "api_base": "https://example.org/v1"})
            win._selected_provider_id = "demo"
            win.refresh_provider_list()
            root.update()
            button = next(b for b in _widgets(win.provider_detail_frame, d.ui_theme.FlatButton)
                          if b.cget("text") == "更多 ▾")
            button.invoke()
            root.update()
            menu = win._action_menu
            self.assertIsInstance(menu, d.ui_theme.ActionMenu)
            labels = {w.cget("text"): w for w in _widgets(menu.pop, tk.Label)}
            self.assertEqual(labels["删除平台"].cget("fg"), d.ui_theme.RED)
            with patch.object(win, "_edit_provider_dialog") as edit:
                labels["编辑连接"].event_generate("<Button-1>")
                root.after(30, root.quit)
                root.mainloop()
                self.assertIsNone(menu.pop)
                edit.assert_called_once()
            with patch.object(win, "_test_provider") as test:
                next(b for b in _widgets(win.provider_detail_frame, d.ui_theme.FlatButton)
                     if b.cget("text") == "测试连接").invoke()
                test.assert_called_once()
        finally:
            _cleanup_app(app, rt, root)

    def test_model_wheel_stays_in_hovered_list(self):
        app, rt, root = self._make_env()
        try:
            root.deiconify()
            win = app.open_settings(page="model")
            platforms = [{"id": "p%d" % i, "name": "平台%d" % i, "type": "openai"}
                         for i in range(40)]
            models = [{"id": "m%d" % i, "model": "model%d" % i, "provider_id": "p0"}
                      for i in range(40)]
            with patch.object(rt, "model_catalog", return_value={"models": models}), \
                    patch.object(rt.models, "providers", return_value=platforms), \
                    patch.object(rt.models, "get_provider", return_value=platforms[0]):
                win._selected_provider_id = "p0"
                win.refresh_provider_list()
                root.update()
                left, right = win._prov_left_cv, win._model_list_cv
                top = win.provider_workspace.winfo_rooty()
                next(_widgets(right, tk.Label)).event_generate("<MouseWheel>", delta=-120)
                root.update()
                self.assertGreater(right.yview()[0], 0)
                self.assertEqual(left.yview()[0], 0)
                position = right.yview()
                next(_widgets(left, tk.Label)).event_generate("<MouseWheel>", delta=-120)
                root.update()
                self.assertGreater(left.yview()[0], 0)
                self.assertEqual(right.yview(), position)
                self.assertEqual(win.provider_workspace.winfo_rooty(), top)
        finally:
            _cleanup_app(app, rt, root)

    def test_settings_master_detail_and_model_edit_dialog(self):
        app, rt, root = self._make_env()
        try:
            prov = rt.save_provider({"id": "or", "name": "聚合测试平台", "type": "openai",
                                     "api_base": "https://openrouter.example.com/v1",
                                     "api_key": "sk-test"})["provider"]
            r = rt.import_models([
                {"provider_id": "or", "model": "vendor/model-pro", "label": "Pro 模型",
                 "context_window": 1000000, "max_output": 32000,
                 "input_types": ["text", "image", "pdf"],
                 "thinking": {"supported": True, "efforts": ["low", "medium", "high"],
                              "default_effort": "medium"}},
                {"provider_id": "or", "model": "plain-chat", "label": "纯文本模型",
                 "context_window": 32768, "input_types": ["text"],
                 "thinking": {"supported": False}},
            ])
            self.assertEqual(r["count"], 2)
            win = app.open_settings(page="model")
            self.assertIsNotNone(win)
            win._selected_provider_id = "or"
            win.refresh_provider_list()
            root.update()

            left_labels = _collect_labels(win.provider_list_frame)
            self.assertIn("聚合测试平台", left_labels)
            right_labels = _collect_labels(win.provider_detail_frame)
            self.assertIn("Pro 模型", right_labels)
            self.assertTrue(any("1M" in t for t in right_labels), right_labels)
            self.assertTrue(any("图片" in t and "PDF" in t for t in right_labels), right_labels)

            # 打开模型编辑弹窗，修改上下文后保存，验证落库与手动锁定标记
            m_pub = next(m for m in rt.model_catalog()["models"] if m["model"] == "vendor/model-pro")
            win._edit_model_dialog(prov, m_pub)
            popups = [w for w in win.winfo_children() if isinstance(w, tk.Toplevel)]
            self.assertTrue(popups)
            mwin = popups[-1]

            def all_tk_entries(widget):
                for c in widget.winfo_children():
                    if c.winfo_class() == "Entry":
                        yield c
                    yield from all_tk_entries(c)

            targets = [e for e in all_tk_entries(mwin) if e.get() == "1000000"]
            self.assertTrue(targets, "应找到当前值为 1000000 的上下文输入框")
            targets[0].delete(0, "end")
            targets[0].insert(0, "64000")
            mwin._save_for_test()
            root.update()

            saved = rt.models.raw(m_pub["id"])
            self.assertEqual(saved["context_window"], 64000)
            self.assertIn("context_window", saved["user_overrides"])

            # 导入勾选弹窗：传入富列表可成功导入新模型，已存在的不重复
            before_count = len(rt.model_catalog()["models"])
            win._show_import_models_dialog(prov, [
                {"id": "vendor/model-pro", "context_window": 1000000},
                {"id": "brand-new-model", "context_window": 256000,
                 "input_types": ["text"], "thinking": {"supported": False}},
            ], meta_source="测试")
            root.update()
            imwin = [w for w in win.winfo_children() if isinstance(w, tk.Toplevel)][-1]
            timers = set(imwin._caption_timers)
            imwin._save_for_test()
            self.assertFalse(timers.intersection(root.tk.splitlist(root.tk.call("after", "info"))))
            root.update()
            self.assertEqual(len(rt.model_catalog()["models"]), before_count + 1)
            new_m = next(m for m in rt.model_catalog()["models"] if m["model"] == "brand-new-model")
            self.assertEqual(new_m["context_window"], 256000)
            self.assertEqual(rt.models.raw(new_m["id"])["user_overrides"], [])
            win._close(checked=True)
        finally:
            _cleanup_app(app, rt, root)

    def _settings(self):
        app, rt, root = self._make_env()
        self.addCleanup(_cleanup_app, app, rt, root)
        prov = rt.save_provider({"id": "custom", "name": "测试", "type": "openai",
                                 "api_base": "https://example.com/v1", "api_key": "test"})["provider"]
        rt.import_models([{"provider_id": "custom", "model": "example-chat", "context_window": 32768,
                           "thinking": {"supported": True, "budget": {"min": 1024}}}])
        model = next(m for m in rt.model_catalog()["models"] if m["model"] == "example-chat")
        return root, rt, app.open_settings(page="model"), prov, model

    def test_unchanged_form_keeps_auto_fields(self):
        root, rt, win, prov, model = self._settings()
        win._edit_model_dialog(prov, model)
        popup = next(_widgets(win, tk.Toplevel))
        popup._save_for_test()
        saved = rt.models.raw(model["id"])
        self.assertFalse(saved.get("user_overrides"))
        self.assertEqual(saved["thinking"]["budget"], {"min": 1024})

    def test_reset_cancel_keeps_overrides(self):
        root, rt, win, prov, model = self._settings()
        item = rt.models.raw(model["id"])
        item["user_overrides"] = ["context_window"]
        rt.save_model(item)
        before = rt.models.raw(model["id"])
        self.assertIn("context_window", before["user_overrides"])
        win._edit_model_dialog(prov, model)
        popup = next(_widgets(win, tk.Toplevel))
        buttons = {b.cget("text").strip(): b for b in _widgets(popup, tk.Button)}
        with patch("miniagent.desktop_settings.messagebox.showinfo") as preview:
            buttons["恢复自动推断"].invoke()
            preview.assert_called_once()
        buttons["取消"].invoke()
        self.assertEqual(rt.models.raw(model["id"]), before)

    def test_search_keeps_unchecked_models(self):
        root, rt, win, prov, model = self._settings()
        win._show_import_models_dialog(prov, [{"id": "alpha"}, {"id": "beta"}], meta_source="测试")
        popup = next(_widgets(win, tk.Toplevel))
        next(b for b in _widgets(popup, tk.Checkbutton) if b.cget("text") == "alpha").invoke()
        search = next(_widgets(popup, tk.Entry))
        search.insert(0, "beta")
        root.update()
        self.assertEqual([b.cget("text") for b in _widgets(popup, tk.Checkbutton)], ["beta"])
        search.delete(0, "end")
        root.update()
        popup._save_for_test()
        names = [m["model"] for m in rt.model_catalog()["models"]]
        self.assertIn("beta", names)
        self.assertNotIn("alpha", names)

    def test_scaled_editor_buttons_fit(self):
        root, rt, win, prov, model = self._settings()
        old = root.tk.call("tk", "scaling")
        try:
            root.tk.call("tk", "scaling", 192 / 72)
            win._edit_model_dialog(prov, model)
            popup = next(_widgets(win, tk.Toplevel))
            # 测试根窗口被隐藏，解除从属关系让 Tk 真正计算弹窗布局。
            popup.transient("")
            popup.deiconify()
            # 等弹窗延时定位完成，滚到底部验证操作按钮能完整显示。
            ready = tk.BooleanVar(master=root)
            root.after(100, ready.set, True)
            root.wait_variable(ready)
            canvas = popup._scroll_canvas
            canvas.yview_moveto(1)
            root.update()
            buttons = {b.cget("text").strip(): b for b in _widgets(popup, tk.Button)}
            for label in ("保存", "取消", "恢复自动推断"):
                b = buttons[label]
                self.assertGreaterEqual(b.winfo_width(), b.winfo_reqwidth(), label)
                self.assertGreaterEqual(b.winfo_rooty(), canvas.winfo_rooty())
                self.assertLessEqual(b.winfo_rooty() + b.winfo_height(),
                                     canvas.winfo_rooty() + canvas.winfo_height())
        finally:
            root.tk.call("tk", "scaling", old)

    def test_model_menu_dynamic_thinking_and_effort_memory(self):
        app, rt, root = self._make_env()
        try:
            p = rt.save_provider({"id": "ds", "name": "测试云", "type": "openai",
                                  "api_base": "https://api.deepseek.com/v1", "api_key": "k"})["provider"]
            rt.save_model({"id": "mA", "provider_id": p["id"], "model": "m-a", "label": "模型A",
                           "thinking": {"supported": True, "efforts": ["low", "high"],
                                        "default_effort": "high", "always": False}})
            rt.save_model({"id": "mB", "provider_id": p["id"], "model": "m-b", "label": "模型B",
                           "thinking": {"supported": False}})
            rt.save_model({"id": "mC", "provider_id": p["id"], "model": "m-c", "label": "模型C"})

            app._switch_model("mA")
            mm = app.model_menu
            mm.open()
            root.update()
            mm._toggle_sub("effort", mm._effort_row)
            root.update()
            fly_labels = _collect_labels(mm.flyout)
            # A 只支持 low / high / 关闭，不应出现「最强」或「极简」
            self.assertIn("低", fly_labels)
            self.assertIn("高（默认）", fly_labels)
            self.assertIn("关闭", fly_labels)
            self.assertNotIn("最强", fly_labels)

            mm._pick_effort("low")
            self.assertEqual(rt.models.raw("mA")["effort"], "low")
            self.assertEqual(rt.cfg.get("reasoning_effort"), "low")

            app._switch_model("mB")
            self.assertNotIn("·", str(mm.btn.cget("text")))  # 不支持思考的模型按钮不带思考后缀
            mm.open()
            mm._toggle_sub("effort", mm._effort_row)
            root.update()
            self.assertTrue(any("不支持深度思考" in t for t in _collect_labels(mm.flyout)))
            mm.close()

            # 无 thinking 声明的旧模型 C：不受限制且用默认四档
            app._switch_model("mC")
            self.assertIn("思考·", str(app.effort_var.get()))
            app._set_effort_code("max")
            self.assertEqual(rt.cfg.get("reasoning_effort"), "max")

            # 切回 A 恢复 A 自己的 low 记忆
            app._switch_model("mA")
            self.assertEqual(rt.cfg.get("reasoning_effort"), "low")
        finally:
            _cleanup_app(app, rt, root)


if __name__ == "__main__":
    unittest.main()
