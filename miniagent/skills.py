# -*- coding: utf-8 -*-
"""技能系统：一个 .md 文件 = 一个技能（YAML frontmatter + 指令正文）。

约定（与主流 Agent 一致的极简版）：
    ---
    name: 代码审查
    description: 审查 Python 代码并给出修改清单
    ---
    正文：模型加载后要遵守的指令 / 步骤 / 示例
"""

from __future__ import annotations

import json
from pathlib import Path
import os
import re
from typing import Dict, List, Optional

from .tools import tool
from .util import LOG, read_text

_FM_RE = re.compile(r"^---\s*\n(.*?)\n---\s*\n?(.*)$", re.S)
TEXT_RESOURCES = (".md", ".markdown", ".txt", ".csv", ".json", ".yaml", ".yml", ".py")


def _linked(path):
    # 老版 Windows Python 的 resolve 不能可靠识别目录联接。
    return path.is_symlink() or bool(getattr(path.lstat(), "st_file_attributes", 0) & 1024)


class Skill(object):
    def __init__(self, name: str, description: str, body: str, path: str):
        self.name = name
        self.description = description
        self.body = body
        self.path = path

    def __repr__(self) -> str:  # pragma: no cover
        return "<Skill %s>" % self.name


class Skills(object):
    def __init__(self, directory: str):
        self.directory = os.path.abspath(directory) if directory else ""
        self.home = ''
        self.disabled = set()
        self.errors = []
        self._skills: Dict[str, Skill] = {}
        self.overrides = set()

    def load(self) -> int:
        self._skills = {}
        self.overrides.clear()
        if not self.home and not os.path.isdir(self.directory):
            LOG.info("技能目录不存在: %s", self.directory)
            return 0
        self.errors = []
        self.disabled = set()
        if self.home and self.state.exists():
            try:
                self.disabled = set(json.loads(self.state.read_text("utf8")))
            except (ValueError, OSError, TypeError):
                self.errors.append("技能启用状态损坏，已暂停加载。请检查 " + str(self.state))
                return 0
        for root in (self.directory, str(self.user_dir) if self.home else ""):
            if os.path.isdir(root):
                self._scan(root)
        return len(self._skills)

    @property
    def state(self):
        return Path(self.home) / "disabled-skills.json"

    @property
    def user_dir(self):
        return Path(self.home) / "user-skills"

    def _scan(self, root):
        for fn in sorted(os.listdir(root)):
            entry = Path(root) / fn
            if entry.is_dir():
                entry = entry / "SKILL.md"
                if not entry.is_file():
                    continue
            fn = entry.name
            if not fn.lower().endswith((".md", ".markdown")):
                continue
            path = str(entry)
            try:
                skill = parse_skill(read_text(path), path)
                previous = self._skills.get(skill.name)
                if previous:
                    if Path(previous.path) == entry:
                        continue
                    if Path(root) == self.user_dir and self.user_dir not in Path(previous.path).parents:
                        # 用户版本优先，整包切换，不混用两份技能的资源。
                        self.overrides.add(skill.name)
                    elif previous.body == skill.body and previous.description == skill.description:
                        continue
                    else:
                        self.errors.append("同一目录存在多个版本，已使用 %s，忽略 %s" % (previous.path, path))
                        continue
                self._skills[skill.name] = skill
            except Exception as exc:
                self.errors.append("%s · %s" % (path, exc))
                LOG.warning("技能 %s 解析失败: %s", fn, exc)
        LOG.info("已加载 %d 个技能", len(self._skills))
        return len(self._skills)

    def resource(self, path, name=None):
        """只开放已启用、独占子目录的技能包，不开放整个技能库。"""
        target = Path(os.path.abspath(path))
        for key in ([name] if name else self.names()):
            skill = self.get(key)
            if not skill:
                continue
            entry = Path(skill.path)
            base = entry.parent
            if entry.name.lower() != "skill.md" or base in (Path(self.directory), self.user_dir):
                continue
            try:
                parts = target.relative_to(base).parts
            except ValueError:
                continue
            try:
                if _linked(base) or _linked(entry):
                    return None
                current = base
                for part in parts:
                    current = current / part
                    if (":" in part or part.endswith((" ", ".")) or current.is_reserved()
                            or _linked(current)):
                        return None
                if current.is_dir() or (current.is_file() and current.suffix.lower() in TEXT_RESOURCES):
                    return current
            except OSError:
                return None
        return None

    def instructions(self, name):
        skill = self.get(name)
        if not skill:
            return ""
        base = Path(skill.path).parent
        info = "正文已完整加载，无需再列目录或读取 SKILL.md。"
        if self.resource(base, name):
            try:
                extras = sorted(p.name for p in base.iterdir() if p.name.lower() != "skill.md")
                if extras:
                    info = ("资源目录: %s，包含 %s。用 skill_reference(name=%s, path=包内相对路径)"
                            "查看目录或读取文本。输出文件保存到工作目录。" %
                            (base, "、".join(extras[:30]), name))
            except OSError:
                info = "使用 skill_reference 查看包内资料。"
        return "# 技能: %s\n%s\n%s" % (name, info, skill.body)

    def toggle(self, name):
        self.state.parent.mkdir(parents=True, exist_ok=True)
        updated = self.disabled ^ {name}
        tmp = self.state.with_suffix(".tmp")
        tmp.write_text(json.dumps(sorted(updated)), "utf8")
        os.replace(str(tmp), str(self.state))
        self.disabled = updated

    def install(self, source, confirm_update=None):
        from .skill_import import install
        name = install(self, Path(source), confirm_update)
        if name is None:
            return None
        self.load()
        if name in self.disabled:
            self.toggle(name)
        return name

    def names(self) -> List[str]:
        return sorted(set(self._skills) - self.disabled)

    def get(self, name: str) -> Optional[Skill]:
        return None if name in self.disabled else self._skills.get(name)

    def catalog(self) -> str:
        if not self._skills:
            return ""
        return "\n".join("- %s: %s" % (n, s.description) for n, s in sorted(self._skills.items()) if n not in self.disabled)

    def register_tool(self, registry, agent=None) -> None:
        """注册 use_skill 工具：模型按需加载技能正文。"""
        skills = self

        @tool(description="加载技能正文。单文件技能只用 use_skill，技能包另有资料时再用 skill_reference")
        def use_skill(name: str) -> str:
            """按名称加载技能正文。
            :param name: 技能名称
            """
            s = skills.get(name)
            if not s:
                return "没有这个技能: %s。可用: %s" % (name, ", ".join(skills.names()) or "（空）")
            return skills.instructions(name)

        registry.register_func(use_skill, source="skill")

        @tool(description="仅用于技能包，列目录或按包内相对路径读取资料，如 references/rules.md。正文用 use_skill")
        def skill_reference(name: str, path: str = ".") -> str:
            """读取技能目录里的参考文件。
            :param name: 技能名称
            :param path: 包内相对路径
            """
            skill = skills.get(name)
            if not skill:
                return "没有这个技能或未启用：%s。可用：%s" % (name, ", ".join(skills.names()) or "（空）")
            if Path(skill.path).name.lower() != "skill.md":
                return "该技能为单文件技能，无包内资源，正文请用 use_skill 加载。"
            file = skills.resource(Path(skill.path).parent / path, name)
            if not file:
                return "错误：请指定技能包内存在的目录或文本资料"
            if file.is_dir():
                root = Path(skill.path).parent
                names = sorted(p.name + ("/" if p.is_dir() else "") for p in file.iterdir())
                header = "包根目录：%s\n当前目录：%s" % (root, file.relative_to(root).as_posix())
                if len(names) > 300:
                    header += "\n[已截断，显示前 300 条，共 %d 条]" % len(names)
                return header + "\n" + ("\n".join(names[:300]) or "（空目录）")
            with file.open(encoding="utf-8-sig") as stream:
                text = stream.read(24001)
                return text if len(text) <= 24000 else text[:24000] + "\n[已截断，可用 read_file 分段读取]"

        registry.register_func(skill_reference, source="skill")


def parse_skill(text: str, path: str = "") -> Skill:
    text = text.lstrip("\ufeff").replace("\r\n", "\n")
    name = os.path.splitext(os.path.basename(path))[0] if path else "skill"
    description = ""
    body = text or ""
    m = _FM_RE.match(text or "")
    if m:
        meta_raw, body = m.group(1), m.group(2)
        meta: Dict[str, str] = {}
        key = ""
        for line in meta_raw.splitlines():
            if line.startswith(" ") and key == "description":
                meta[key] += " " + line.strip()
                continue
            if ":" in line:
                if line.startswith(" "):
                    continue
                k, v = line.split(":", 1)
                key = k.strip().lower()
                meta[key] = v.strip().strip(chr(34) + chr(39))
                if meta[key] in (">", "|", ">-", "|-"):
                    meta[key] = ""
        name = meta.get("name") or name
        description = meta.get("description", "").strip()
    if os.path.basename(path).lower() == "skill.md" and (not m or not meta.get("name") or not description.strip()):
        raise ValueError("SKILL.md 需要 name 和 description")
    body = body.strip()
    if not body:
        raise ValueError("技能正文不能为空")
    if not description:
        first = body.splitlines()[0] if body else ""
        description = first[:120]
    return Skill(name=name, description=description, body=body, path=path)
