import json
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from miniagent import skill_transfer as transfer
from miniagent.skills import Skills


class TransferTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self.src, self.dst = [Skills(str(self.base / "builtin")) for _ in range(2)]
        for lib, folder in zip((self.src, self.dst), ("old", "new")):
            lib.home = str(self.base / folder)
            lib.user_dir.mkdir(parents=True)
        pkg = self.src.user_dir / "daily"
        pkg.mkdir()
        (pkg / "SKILL.md").write_text("---\nname: daily\ndescription: 日报\n---\n使用 D:\\模板", "utf8")
        (pkg / "模板.docx").write_bytes(b"\x00\xff")
        (self.src.user_dir / "note.md").write_text("记录", "utf8")
        self.src.load()
        self.src.toggle("daily")
        self.path = self.base / "换机.zip"
        transfer.export(self.src, ["daily", "note"], self.path)

    def test_transfer_and_repeat(self):
        self.assertTrue(transfer.is_backup(self.path))
        with transfer.preview(self.dst, self.path) as rows:
            self.assertTrue(rows[0].external)
            self.assertEqual([r.status for r in rows], ["新增", "新增"])
            transfer.restore(self.dst, rows)
        self.assertEqual(self.dst.names(), ["note"])
        self.assertEqual(self.dst.disabled, {"daily"})
        self.assertEqual((self.dst.user_dir / "daily/模板.docx").read_bytes(), b"\x00\xff")
        with transfer.preview(self.dst, self.path) as rows:
            self.assertEqual([r.status for r in rows], ["相同跳过"] * 2)

    def test_conflict_and_rollback(self):
        old = self.dst.user_dir / "note.md"
        old.write_text("保留", "utf8")
        self.dst.load()
        with transfer.preview(self.dst, self.path) as rows:
            self.assertEqual(rows[1].status, "同名")
            with patch("miniagent.skill_transfer.os.replace", side_effect=OSError("磁盘已满")):
                with self.assertRaises(OSError):
                    transfer.restore(self.dst, rows)
            self.assertEqual(old.read_text("utf8"), "保留")
            self.assertFalse((self.dst.user_dir / "daily").exists())
            transfer.restore(self.dst, rows)
        self.assertEqual(old.read_text("utf8"), "记录")
        self.assertTrue(any(p.read_text("utf8") == "保留" for p in self.base.glob("new/skills-archive/*/note.md")))

    def test_single_compatible(self):
        for name, suffix in (("daily", ".zip"), ("note", ".md")):
            target = self.base / (name + suffix)
            transfer.export(self.src, [name], target, single=True)
            self.assertFalse(transfer.is_backup(target))
            self.assertEqual(self.dst.install(target), name)

    def test_bad_archive(self):
        with zipfile.ZipFile(self.path, "w") as z:
            z.writestr("manifest.json", "{}")
            z.writestr("skills/daily/SKILL.md", "bad")
        self.assertTrue(transfer.is_backup(self.path))
        with self.assertRaises(ValueError), transfer.preview(self.dst, self.path):
            self.fail()
        for rel in ("skills/..", "skills/.", "skills/a/b", "skills/missing"):
            with zipfile.ZipFile(self.path, "w") as z:
                z.writestr("manifest.json", json.dumps({"format": "miniagent-skills", "version": 1,
                           "skills": [{"path": rel, "name": "daily", "enabled": True}]}))
            with self.assertRaises(ValueError), transfer.preview(self.dst, self.path):
                self.fail()
        self.assertEqual(list(self.dst.user_dir.iterdir()), [])

    def test_override(self):
        built = Path(self.dst.directory)
        built.mkdir()
        (built / "note.md").write_text("内置", "utf8")
        self.dst.load()
        with transfer.preview(self.dst, self.path) as rows:
            self.assertEqual(rows[1].status, "内置同名")
            transfer.restore(self.dst, rows[1:])
        self.assertEqual(self.dst.overrides, {"note"})
        self.assertEqual((built / "note.md").read_text("utf8"), "内置")
        self.assertEqual(self.dst.names(), ["note"])
