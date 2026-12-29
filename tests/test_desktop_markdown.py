# -*- coding: utf-8 -*-
"""Markdown 渲染与网页预览回归（离线，不使用真实浏览器）。"""
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import desktop as d
from miniagent import mdpreview
from miniagent.mdblocks import parse_inline, parse_markdown, plain_inline

SAMPLE = """# 一级标题
## 二级标题

普通 **粗体**、*斜体*、***粗斜***、~~删除线~~、`行内` 和 [链接](https://example.com) 与 $E=mc^2$。

- 无序一
  - 嵌套二
- [x] 完成
- [ ] 未完成

1. 第一
2. 第二

> 引用
> > 嵌套引用

```python
def hello():
    # 注释
    return "hi"
```

| 左 | 中 | 右 |
|:---|:---:|---:|
| a | **b** | c |

---

$$\\int_0^1 x^2 dx$$

```mermaid
graph TD
  A --> B
```

脚注[^1]

[^1]: 脚注内容
"""


class ParseTests(unittest.TestCase):
    def test_blocks(self):
        blocks = parse_markdown(SAMPLE)
        types = [b["type"] for b in blocks]
        for expected in ("heading", "paragraph", "list", "quote", "code",
                         "table", "hr", "math", "footnotes"):
            self.assertIn(expected, types)
        heading = blocks[0]
        self.assertEqual((heading["level"], heading["text"]), (1, "一级标题"))
        table = next(b for b in blocks if b["type"] == "table")
        self.assertEqual(table["aligns"], ["left", "center", "right"])
        self.assertEqual(table["rows"], [["a", "**b**", "c"]])
        langs = [b["lang"] for b in blocks if b["type"] == "code"]
        self.assertEqual(langs, ["python", "mermaid"])
        self.assertIn("\\int_0^1", next(b for b in blocks if b["type"] == "math")["text"])
        quote = next(b for b in blocks if b["type"] == "quote")
        self.assertEqual([line["depth"] for line in quote["lines"]], [1, 2])
        tasks = [item["task"] for b in blocks if b["type"] == "list"
                 for item in b["items"] if item["task"] is not None]
        self.assertEqual(tasks, [True, False])
        foot = next(b for b in blocks if b["type"] == "footnotes")
        self.assertEqual(foot["items"], [{"label": "1", "text": "脚注内容"}])

    def test_inline(self):
        tokens = parse_inline("**粗** *斜* ***双*** ~~删~~ `码` [字](https://a.com) "
                              "$x^2$ [^1] <https://b.com>")
        kinds = [t[0] for t in tokens if t[0] != "text"]
        for kind in ("strong", "em", "strong_em", "strike", "code", "link",
                     "math", "footnote", "autolink"):
            self.assertIn(kind, kinds)
        self.assertEqual(plain_inline("**粗** `code` [名](https://x)"), "粗 code 名")


class PreviewTests(unittest.TestCase):
    def test_html_is_escaped_and_complete(self):
        page = mdpreview.render_html(SAMPLE + "\n<script>alert(1)</script>")
        self.assertIn('<div class="mermaid">graph TD', page)
        self.assertIn("assets/mermaid.min.js", page)
        self.assertIn("assets/katex/katex.min.css", page)
        self.assertIn("renderMathInElement", page)
        self.assertNotIn("<script>alert(1)</script>", page)
        self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt;", page)
        self.assertIn("$$\\int_0^1 x^2 dx$$", page)
        self.assertIn("<table>", page)


class RenderTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        env = patch.dict(os.environ, {"USERPROFILE": tmp.name, "HOME": tmp.name})
        env.start()
        self.addCleanup(env.stop)

    def make_app(self):
        # 在主线程回收已经销毁的 Tk 窗口，避免后续网络线程触发 Tcl 析构。
        import gc
        self.addCleanup(gc.collect)
        cfg = d.Config()
        cfg.set("provider", "mock")
        cfg.set("workspace", str(self.base))
        cfg.set("plugins_dir", str(self.base / "plugins"))
        cfg.set("skills_dir", str(self.base / "skills"))
        rt = d.Runtime(cfg, home=str(self.base))
        rt.build()
        self.addCleanup(rt.shutdown)
        root = d.tk.Tk()
        root.withdraw()

        def cleanup():
            root.update_idletasks()
            for timer in root.tk.splitlist(root.tk.call("after", "info")):
                try:
                    root.tk.call("after", "cancel", timer)
                except d.tk.TclError:
                    pass
            root.destroy()
        self.addCleanup(cleanup)
        return d.DesktopApp(root, rt, str(self.base), False)

    def test_rich_render_tags(self):
        app = self.make_app()
        app._rich_answer(SAMPLE)
        t = app.text
        for tag in ("h1", "h2", "f_b", "f_i", "f_bi", "strike", "f_code",
                    "codeblock", "tok_keyword", "tok_comment", "tok_string"):
            self.assertTrue(t.tag_ranges(tag), "缺少标签 " + tag)
        self.assertTrue(app._link_by_url)
        text = t.get("1.0", "end")
        self.assertIn("一级标题", text)
        self.assertIn("引用", text)
        self.assertIn("脚注内容", text)
        children = t.winfo_children()
        self.assertTrue(any(getattr(c, "report_table", False) for c in children))
        self.assertGreaterEqual(len(children), 3)  # 表格 + 公式卡片 + Mermaid 卡片

    def test_open_preview_writes_file(self):
        app = self.make_app()
        opened = []
        with patch.object(d.os, "startfile", side_effect=opened.append, create=True):
            app.open_preview(SAMPLE)
        self.assertEqual(len(opened), 1)
        path = opened[0]
        self.assertTrue(os.path.isfile(path))
        page = Path(path).read_text(encoding="utf8")
        self.assertIn('<div class="mermaid">', page)
        self.assertTrue(os.path.isfile(os.path.join(os.path.dirname(path),
                                                    "assets", "mermaid.min.js")))

    def test_selection_visible_and_copy(self):
        app = self.make_app()
        root = app.root
        root.attributes("-alpha", 0)
        root.deiconify()
        root.update()
        app._rich_answer("这是模型输出的一段文字。\n\n**加粗内容**\n\n```python\ndef f():\n    pass\n```")
        names = list(app.text.tag_names())
        self.assertGreater(names.index("sel"), names.index("agent"))
        self.assertGreater(names.index("sel"), names.index("codeblock"))
        self.assertGreater(names.index("sel"), names.index("f_b"))
        self.assertTrue(app.text.bind("<Control-c>"))
        app.text.tag_add("sel", "1.0", "1.6")
        root.clipboard_clear()
        app._copy_selection()
        root.update()
        self.assertEqual(root.clipboard_get(), "这是模型输出")
        app.text.tag_remove("sel", "1.0", "end")
        app._copy_selection()
        app._select_all()
        self.assertTrue(app.text.tag_ranges("sel"))

    def test_user_bubble_layout(self):
        app = self.make_app()
        root = app.root
        root.attributes("-alpha", 0)
        root.deiconify()
        root.update()
        text = "这是一段比较长的用户输入，在小窗口里换行后应该保持左对齐，不要第二行跑到右边。"
        app._append_user(text)
        bubbles = app._user_bubbles
        self.assertEqual(len(bubbles), 1)
        item = bubbles[0]
        frame, view = item["frame"], item["view"]
        self.assertEqual(view.cget("state"), "disabled")
        self.assertEqual(view.get("1.0", "end-1c"), text)
        self.assertEqual(str(frame.cget("bg")), d.ME_BUBBLE)
        self.assertEqual(str(app.text.tag_cget("me_row", "justify")), "right")
        root.update()
        right_gap = app.text.winfo_width() - frame.winfo_x() - frame.winfo_width()
        self.assertLessEqual(abs(right_gap - 22), 10)
        # 可以直接选中、Ctrl+C 复制，不弹左下角提示
        view.tag_add("sel", "1.0", "1.4")
        root.clipboard_clear()
        app._copy_from_widget(view)
        self.assertEqual(root.clipboard_get(), text[:4])
        self.assertTrue(view.bind("<Control-c>"))
        before = app.status_var.get()
        app.text.tag_remove("sel", "1.0", "end")
        app._copy_selection()
        self.assertEqual(app.status_var.get(), before)
        # 缩小窗口后气泡宽度跟着变
        wide = frame.winfo_width()
        root.geometry("700x500")
        root.update()
        root.update_idletasks()
        self.assertLessEqual(frame.winfo_width(), wide)

    def test_top_title_uses_available_width(self):
        app = self.make_app()
        root = app.root
        root.attributes("-alpha", 0)
        root.deiconify()
        root.update()
        sid = d.db.create_session("这是一个很长的会话标题用来测试顶栏不会只显示九个字" * 8)
        app._load_session(sid)
        root.update()
        shown = app.title_var.get()
        self.assertGreater(len(shown), 10)
        self.assertTrue(shown.endswith("…"))
        self.assertLessEqual(app.title_label.winfo_width(), app.top_bar.winfo_width())
        root.geometry("880x600")
        root.update()
        self.assertGreater(len(app.title_var.get()), 5)

    def test_confirm_dialog_layout_and_finish(self):
        import threading
        app = self.make_app()
        rec = {"event": threading.Event(), "allow": False, "can_remember": False}
        text = ("正在读取文件 demo.md\n工具：read_file\n工作目录：C:\tmp\n\n"
                "{\n  \"path\": \"demo.md\"\n}\n\n读取的内容可能随对话发送给当前模型。")
        dlg = d.ConfirmDialog(app.root, rec, text, None)
        app.root.update()
        self.assertIn("MiniAgent", dlg.title())
        self.assertTrue(dlg.decline_btn.winfo_exists())
        self.assertTrue(dlg.accept_btn.winfo_exists())
        detail = dlg._detail.get("1.0", "end")
        self.assertIn('"path": "demo.md"', detail)
        self.assertIn("read_file", detail)
        self.assertTrue(dlg._detail.tag_ranges("code"))
        dlg._finish(True)
        self.assertTrue(rec["allow"])
        self.assertTrue(rec["event"].is_set())

    def test_permission_modes(self):
        app = self.make_app()
        reg = app.rt.registry
        read = reg.get("read_file")
        write = reg.get("write_file")
        run = reg.get("run_command")
        self.assertFalse(hasattr(app, "mode_box"))
        app.permission_mode = "ask"
        self.assertFalse(app._needs_approval(read, {"path": "文件.txt"}, False))
        self.assertTrue(app._needs_approval(write, {"path": "a.txt", "content": "x"}, True))
        app.permission_mode = "auto"
        self.assertFalse(app._needs_approval(write, {"path": "a.txt", "content": "x"}, True))
        self.assertTrue(app._needs_approval(write, {"path": ".env", "content": "x"}, True))
        self.assertTrue(app._needs_approval(read, {"path": ".ssh/id_rsa"}, True))
        self.assertFalse(app._needs_approval(run, {"command": "echo hi"}, True))
        self.assertTrue(app._needs_approval(run, {"command": "rm -rf ."}, True))
        app.permission_mode = "never"
        self.assertFalse(app._needs_approval(write, {"path": ".env", "content": "x"}, True))
        self.assertFalse(app._needs_approval(run, {"command": "rm -rf ."}, True))
        app.permission_mode = "ask"
        app._set_permission_ui()
        app.perm_var.set("必要时询问")
        app._on_permission_pick()
        self.assertEqual(app.permission_mode, "auto")
        self.assertEqual(app.rt.cfg.get("permission_mode"), "auto")
        saved = Path(app.rt.config_path).read_text(encoding="utf8")
        self.assertIn('"permission_mode": "auto"', saved)

    def test_shift_enter_inserts_newline(self):
        app = self.make_app()

        class Event(object):
            def __init__(self, state):
                self.state = state

        with patch.object(app, "send") as send:
            self.assertIsNone(app._on_return(Event(0x0001)))
            send.assert_not_called()
            self.assertEqual(app._on_return(Event(0)), "break")
            send.assert_called_once()

    def test_paste_image_from_clipboard(self):
        import struct
        from miniagent import winclipboard
        dib = struct.pack("<IiiHHIIiiII", 40, 1, 1, 1, 24, 0, 4, 0, 0, 0, 0) + b"\x00\x00\xff\x00"
        bmp = winclipboard.dib_to_bmp(dib)
        self.assertEqual(bmp[:2], b"BM")
        self.assertEqual(struct.unpack_from("<I", bmp, 10)[0], 54)
        app = self.make_app()
        self.assertTrue(app.input.bind("<Control-v>"))
        with patch.object(winclipboard, "clipboard_image_bmp", return_value=bmp):
            self.assertEqual(app._paste_image(), "break")
        self.assertEqual(len(app.attachments), 1)
        self.assertEqual(app.attachments[0]["label"], "剪贴板图片")
        self.assertGreater(len(Path(app.attachments[0]["path"]).read_bytes()), 0)
        with patch.object(winclipboard, "clipboard_image_bmp", return_value=None):
            self.assertIsNone(app._paste_image())

    def test_setup_wizard_defaults_to_deepseek(self):
        app = self.make_app()
        wizard = d.SetupWizard(app.root, app, first_run=True)
        app.root.update()
        self.assertEqual(wizard.model_var.get(), "deepseek-flash")
        self.assertEqual(wizard.base_var.get(), "https://api.deepseek.com/v1")
        self.assertEqual(wizard._payload()["preset"], "cloud")
        self.assertEqual(str(wizard.key_entry.cget("state")), "normal")
        wizard._close()

    def test_thought_block_stream_and_toggle(self):
        app = self.make_app()
        root = app.root
        root.attributes("-alpha", 0)
        root.deiconify()
        root.update()
        app._render("thought_delta", "第一步思考，")
        app._render("thought_delta", "第二步思考。")
        self.assertTrue(app._thought_open)
        app._render("delta", "答案")
        root.update()
        self.assertFalse(app._thought_open)
        block = app._thought_blocks[-1]
        text = app.text.get("1.0", "end")
        self.assertIn("第一步思考，第二步思考。", text)
        self.assertIn("已思考", text)
        # 思考结束后默认折叠
        self.assertTrue(block["collapsed"])
        self.assertEqual(str(app.text.tag_cget(block["body_tag"], "elide")), "1")
        # 点一次展开，再点折叠
        app._toggle_thought(block)
        self.assertEqual(str(app.text.tag_cget(block["body_tag"], "elide")), "0")
        app._toggle_thought(block)
        self.assertEqual(str(app.text.tag_cget(block["body_tag"], "elide")), "1")

    def test_tool_cards_show_status_and_output(self):
        app = self.make_app()
        root = app.root
        root.attributes("-alpha", 0)
        root.deiconify()
        root.update()
        app._render("tool_call", {"name": "run_command",
                                  "arguments": {"command": "echo hi"}, "risky": False})
        self.assertEqual(len(app._pending_tools), 1)
        card = app._pending_tools[0]
        labels = [w.cget("text") for w in card["frame"].winfo_children()
                  if isinstance(w, d.tk.Label)]
        self.assertIn("$ echo hi", labels)
        app._render("tool_result", {"name": "run_command", "output": "hi\n", "seconds": 0.1})
        self.assertFalse(app._pending_tools)
        self.assertEqual(str(card["status"].cget("text")), "✓")
        self.assertIn("0.1", card["badge"].cget("text"))
        card["toggle"].invoke()
        root.update()
        self.assertIn("hi", card["details"].get("1.0", "end"))
        app._render("tool_call", {"name": "read_file", "arguments": {"path": "x"},
                                  "risky": False})
        app._render("tool_result", {"name": "read_file", "output": "错误：文件不存在"})
        self.assertEqual(str(app._tool_cards[-1]["status"].cget("text")), "✗")
