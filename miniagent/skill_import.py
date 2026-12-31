"""先在临时目录检查技能，确认完整后再移入个人目录。"""
import tempfile
import uuid
import filecmp
import zipfile
from pathlib import Path

from .skills import parse_skill


def _same(old, new):
    if old.is_file() and new.is_file():
        return filecmp.cmp(old, new, shallow=False)
    if not old.is_dir() or not new.is_dir():
        return False
    def files(folder):
        return {p.relative_to(folder) for p in folder.rglob("*") if p.is_file()}
    names = files(new)
    return names == files(old) and all(filecmp.cmp(old / p, new / p, shallow=False) for p in names)


def _stage(source, stage, max_files=500, max_mb=32):
    total = [0, 0]

    def copy(stream, rel):
        parts = rel.replace("\\", "/").split("/")
        if any(not p or any(c in p for c in '<>:"|?*') or p.endswith((".", " ")) or
               Path(p).is_reserved() for p in parts):
            raise ValueError("不安全的文件路径 " + rel)
        target = stage.joinpath(*parts)
        target.parent.mkdir(parents=True, exist_ok=True)
        total[0] += 1
        if total[0] > max_files:
            raise ValueError(f"技能包最多 {max_files} 个文件")
        with target.open("xb") as out:
            while True:
                block = stream.read(65536)
                if not block:
                    break
                total[1] += len(block)
                if total[1] > max_mb * 1024 ** 2:
                    raise ValueError(f"技能包最多 {max_files} 个文件、{max_mb} MB")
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
                if item.external_attr >> 28 == 10:
                    raise ValueError("不支持符号链接")
                if not item.is_dir():
                    with archive.open(item) as stream:
                        copy(stream, item.filename)
    elif source.suffix.lower() in (".md", ".markdown"):
        with source.open("rb") as stream:
            copy(stream, source.name)
    else:
        raise ValueError("请选择 Markdown 或 ZIP 文件")


def install(skills, source, confirm_update=None):
    root = skills.user_dir
    root.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=str(root.parent)) as tmp:
        stage = Path(tmp) / 'payload'
        stage.mkdir()
        _stage(source, stage)
        entries = list(stage.rglob("SKILL.md"))
        if not entries and source.suffix.lower() in (".md", ".markdown") and source.is_file():
            entries = [stage / source.name]
        if len(entries) != 1:
            raise ValueError("每次导入一个包含 SKILL.md 的技能包")
        entry = entries[0]
        skill = parse_skill(entry.read_text("utf-8-sig"), str(entry))
        if entry.name.lower() == "skill.md":
            import re
            if not re.fullmatch("[a-z0-9]+(-[a-z0-9]+)*", skill.name) or len(skill.name) > 64 or Path(skill.name).is_reserved():
                raise ValueError("请使用标准技能名（小写字母、数字和单连字符）")
            target = root / skill.name
            incoming = entry.parent
        else:
            target = root / entry.name
            incoming = entry
        previous = skills._skills.get(skill.name)
        backup = old = None
        if previous:
            old = Path(previous.path)
            if old.name.lower() == "skill.md" and old.parent not in (root, Path(skills.directory)):
                old = old.parent
            personal = old.parent == root
            if _same(old, incoming):
                return skill.name
            if not confirm_update:
                raise ValueError("已存在同名技能，请通过技能管理导入更新")
            if not confirm_update(skill.name, personal):
                return None
        if target.exists() and target != old:
            raise ValueError("目标路径已被其他文件占用，请重命名后再导入")
        if old and old.parent == root:
            # 先归档原版，再切换到已验证的新版本。安装失败时恢复原位。
            backup = root.parent / "skills-archive" / uuid.uuid4().hex / old.name
            backup.parent.mkdir(parents=True)
            old.rename(backup)
        try:
            incoming.rename(target)
        except OSError:
            if backup:
                backup.rename(old)
            raise
        return skill.name
