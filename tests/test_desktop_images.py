# -*- coding: utf-8 -*-
"""图片附件与多模态消息回归测试（不联网）。"""
import os
import struct
import tempfile
import unittest
import zlib
from pathlib import Path
from unittest.mock import patch

from miniagent import attachments, db
from miniagent import llm as llm_mod
from miniagent.agent import Agent
from miniagent.llm import LLMResponse, MockLLM
from miniagent.memory import Memory
from miniagent.tools import Registry


def make_png(path: Path, w: int = 200, h: int = 120) -> None:
    rows = []
    for y in range(h):
        rows.append(b"\x00" + b"".join(bytes([(x + y) % 256, x % 256, 200]) for x in range(w)))
    raw = b"".join(rows)

    def chunk(tag, data):
        return (struct.pack(">I", len(data)) + tag + data
                + struct.pack(">I", zlib.crc32(tag + data) & 0xffffffff))

    path.write_bytes(b"\x89PNG\r\n\x1a\n"
                     + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
                     + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))


class ImageTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        env = patch.dict(os.environ, {"USERPROFILE": tmp.name, "HOME": tmp.name})
        env.start()
        self.addCleanup(env.stop)
        db.init_db()
        self.sid = db.create_session("测试")
        self.image = self.base / "照片.png"
        make_png(self.image)

    def test_save_markers_and_delete(self):
        item = attachments.save_image(self.sid, str(self.image))
        self.assertTrue(Path(item["path"]).is_file())
        self.assertTrue(os.path.abspath(item["path"]).startswith(os.path.abspath(str(self.base))))
        if os.name == "nt":
            self.assertTrue(item["thumb"])
        stored = attachments.add_markers("看看这张", [item["name"]])
        text, names = attachments.split_markers(stored)
        self.assertEqual(text, "看看这张")
        self.assertEqual(names, [item["name"]])
        self.assertTrue(attachments.display_image(self.sid, item["name"]))
        url = attachments.image_data_url(item["path"])
        self.assertTrue(url.startswith("data:image/png;base64,"))
        db.delete_session(self.sid)
        self.assertFalse(os.path.exists(os.path.dirname(item["path"])))

    def test_agent_sends_multimodal_message(self):
        memory = Memory(str(self.base), session=self.sid)
        llm = MockLLM({}, script=[LLMResponse("好的")])
        agent = Agent({}, Registry(), llm, memory)
        url = attachments.image_data_url(str(self.image))
        agent.chat("看图", stream=False, images=[url])
        last = llm.seen_messages[-1]
        self.assertEqual(last["role"], "user")
        self.assertIsInstance(last["content"], list)
        self.assertEqual(last["content"][0], {"type": "text", "text": "看图"})
        self.assertEqual(last["content"][1]["type"], "image_url")
        self.assertEqual(last["content"][1]["image_url"]["url"], url)
        # 下一轮请求里历史退回纯文本
        next_llm = MockLLM({}, script=[LLMResponse("收到")])
        agent.llm = next_llm
        agent.chat("还有", stream=False)
        self.assertEqual(next_llm.seen_messages[-3]["content"], "看图")
        self.assertEqual(next_llm.seen_messages[-1]["content"], "还有")

    def test_latest_saved_image_and_document(self):
        item = attachments.save_image(self.sid, str(self.image))
        mem = Memory(str(self.base), session=self.sid)
        agent = Agent({}, Registry(), MockLLM({}), mem)
        mem.add("user", "[[file:old|a]]")
        mem.add("user", "看图", {"images": [item["name"]]})
        mem.add("user", "[[file:new|b]]")
        history = agent.build_messages("继续")
        self.assertIsInstance(history[1]["content"], str)
        self.assertEqual(history[2]["content"][-1]["type"], "image_url")
        self.assertEqual(history[3]["content"][-1]["file_id"], "new")
        mem._messages[-1]["expires"] = 1
        self.assertIsInstance(agent.build_messages("继续")[3]["content"], str)

    def test_ollama_messages(self):
        msgs = [{"role": "user", "content": [
            {"type": "text", "text": "看图"},
            {"type": "image_url", "image_url": {"url": "data:image/png;base64,QUJD"}}]}]
        out = llm_mod._to_ollama_messages(msgs)
        self.assertEqual(out[0]["content"], "看图")
        self.assertEqual(out[0]["images"], ["QUJD"])

    def test_reject_bad_files(self):
        bad = self.base / "a.txt"
        bad.write_text("x", encoding="utf8")
        with self.assertRaises(ValueError):
            attachments.save_image(self.sid, str(bad))
        with self.assertRaises(ValueError):
            attachments.save_image(self.sid, str(self.base / "missing.png"))
