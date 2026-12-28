"""先在临时目录检查技能，确认完整后再移入个人目录。"""
import tempfile
import zipfile
from pathlib import Path

from .skills import parse_skill


def install(skills, source):
    root = skills.user_dir
    root.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=str(root.parent)) as tmp:
        stage = Path(tmp) / 'payload'
        stage.mkdir()
        total = [0, 0]

        def copy(stream, rel):
            parts = rel.replace("\\", "/").split("/")
            if any(not p or ":" in p or p.endswith((".", " ")) or
                   Path(p).is_reserved() for p in parts):
                raise ValueError("不安全的文件路径 " + rel)
            target = stage.joinpath(*parts)
            target.parent.mkdir(parents=True, exist_ok=True)
            total[0] += 1
            with target.open("xb") as out:
                while True:
                    block = stream.read(65536)
                    if not block:
                        break
                    total[1] += len(block)
                    if total[0] > 500 or total[1] > 32 * 1024 ** 2:
                        raise ValueError("技能包最多 500 个文件、32 MB")
                    out.write(block)

        if source.is_dir():
            if not (source / "SKILL.md").is_file():
                raise ValueError("请选择包含 SKILL.md 的目录")
            for path in source.rglob("*"):
                if path.is_file():
                    with path.open("rb") as stream:
                        copy(stream, str(path.relative_to(source)))
        elif source.suffix.lower() == ".zip":
            with zipfile.ZipFile(str(source)) as archive:
                for item in archive.infolist():
                    if not item.is_dir():
                        with archive.open(item) as stream:
                            copy(stream, item.filename)
        elif source.suffix.lower() in (".md", ".markdown"):
            with source.open("rb") as stream:
                copy(stream, source.name)
        else:
            raise ValueError("请选择 Markdown 或 ZIP 文件")
        entries = list(stage.rglob("SKILL.md"))
        if not entries and source.suffix.lower() in (".md", ".markdown") and source.is_file():
            entries = [stage / source.name]
        if len(entries) != 1:
            raise ValueError("每次导入一个包含 SKILL.md 的技能包")
        entry = entries[0]
        skill = parse_skill(entry.read_text("utf-8-sig"), str(entry))
        if skill.name in skills._skills:
            raise ValueError("已存在同名技能，请先移除旧版本")
        if entry.name.lower() == "skill.md":
            import re
            if not re.fullmatch("[a-z0-9]+(-[a-z0-9]+)*", skill.name) or len(skill.name) > 64 or Path(skill.name).is_reserved():
                raise ValueError("请使用标准技能名（小写字母、数字和单连字符）")
            target = root / skill.name
            if target.exists():
                raise ValueError("技能目录已存在")
            entry.parent.rename(target)
        else:
            target = root / entry.name
            if target.exists():
                raise ValueError("文件同名，请重命名后再导入")
            entry.rename(target)
        return skill.name
