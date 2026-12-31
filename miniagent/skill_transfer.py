"""个人技能换机备份。预览和安装使用同一份已校验的临时文件。"""
import json
import os
import re
import tempfile
import uuid
import zipfile
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from .skill_import import _stage, _same
from .skills import _linked, parse_skill


def personal(lib):
    return [s for _, s in sorted(lib._skills.items()) if lib.user_dir in Path(s.path).parents]


def external_paths(item):
    return bool(re.search(r"(?i)[a-z]:[\\/](?!/)|\\\\[^\\\s]+\\|/(?:home|Users|Volumes|mnt)/|~/", item.body))


def _source(lib, item):
    entry = Path(item.path)
    return entry if entry.parent in (lib.user_dir, Path(lib.directory)) else entry.parent


def _files(path):
    if _linked(path):
        raise ValueError("技能中包含链接，无法安全打包：" + path.name)
    if path.is_dir():
        for child in path.iterdir():
            yield from _files(child)
    elif path.is_file():
        yield path
    else:
        raise ValueError("无法读取：" + path.name)


def export(lib, names, dest, single=False):
    dest = Path(dest)
    items = [s for s in personal(lib) if s.name in names]
    if not items or len(items) != len(names) or (single and len(items) != 1):
        raise ValueError("请选择有效的个人技能")
    if _linked(lib.user_dir) or lib.user_dir.resolve() in dest.resolve().parents:
        raise ValueError("请选择个人技能目录以外的保存位置")
    if lib.directory and Path(lib.directory).resolve() in dest.resolve().parents:
        raise ValueError("请选择内置技能目录以外的保存位置")
    manifest = {"format": "miniagent-skills", "version": 1, "skills": []}
    entries = []
    size = 0
    for item in items:
        source = _source(lib, item)
        files = list(_files(source))
        entry = Path(item.path)
        if parse_skill(entry.read_text("utf-8-sig"), str(entry)).name != item.name:
            raise ValueError("技能已更改，请刷新技能库后重试：" + item.name)
        amount = sum(f.stat().st_size for f in files)
        if amount > 32 * 1024 ** 2 or len(files) > 500:
            raise ValueError(item.name + " 超过单项限制（500 个文件、32 MB）")
        size += amount
        prefix = "" if single else "skills/"
        entries.extend((f, prefix + f.relative_to(lib.user_dir).as_posix()) for f in files)
        manifest["skills"].append({"name": item.name, "path": prefix + source.name,
                                   "enabled": item.name not in lib.disabled})
    if len(entries) > 5000 or size > 128 * 1024 ** 2:
        raise ValueError("备份最多 5000 个文件、128 MB，请分批导出")
    # 同目录写完再替换，避免保存失败破坏旧备份。
    with tempfile.TemporaryDirectory(dir=str(dest.parent)) as tmp:
        output = Path(tmp) / dest.name
        if single and source.is_file():
            output.write_bytes(source.read_bytes())
        else:
            with zipfile.ZipFile(str(output), "w", zipfile.ZIP_DEFLATED) as z:
                if not single:
                    z.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False))
                for file, rel in entries:
                    z.write(str(file), rel)
        os.replace(output, dest)


def is_backup(path):
    if Path(path).suffix.lower() != ".zip":
        return False
    with zipfile.ZipFile(str(path)) as z:
        if "manifest.json" not in z.namelist():
            return False
        # 清单损坏时仍走备份校验，不能把它当单个技能直接启用。
        if any(n.replace(chr(92), "/").startswith("skills/") for n in z.namelist()):
            return True
        if z.getinfo("manifest.json").file_size > 1024 ** 2:
            raise ValueError("备份清单过大")
        try:
            meta = json.loads(z.read("manifest.json").decode("utf-8-sig"))
        except ValueError:
            return False
        return isinstance(meta, dict) and meta.get("format") == "miniagent-skills"


@dataclass
class Entry:
    name: str
    source: Path
    enabled: bool
    status: str
    previous: Path
    external: bool


@contextmanager
def preview(lib, path):
    root = lib.user_dir
    root.mkdir(parents=True, exist_ok=True)
    if _linked(root) or lib.errors:
        raise ValueError("请先检查个人技能目录或处理技能加载错误")
    with tempfile.TemporaryDirectory(dir=str(root.parent)) as tmp:
        stage = Path(tmp)
        _stage(Path(path), stage, 5001, 129)
        meta = stage / "manifest.json"
        if meta.stat().st_size > 1024 ** 2:
            raise ValueError("备份清单过大")
        data = json.loads(meta.read_text("utf-8-sig"))
        if (not isinstance(data, dict) or data.get("format") != "miniagent-skills"
                or data.get("version") != 1 or not isinstance(data.get("skills"), list)
                or not data["skills"]):
            raise ValueError("无法识别备份格式或版本")
        rows, seen, paths = [], set(), set()
        for spec in data["skills"]:
            if not isinstance(spec, dict) or not isinstance(spec.get("enabled"), bool):
                raise ValueError("技能清单不完整")
            rel = spec.get("path")
            # 只从已解包的直接子项中选择，不把清单路径当作写入地址。
            if not isinstance(rel, str) or not re.fullmatch(r"skills/[^/\\:]+", rel):
                raise ValueError("无效的技能路径")
            source = stage / rel
            if rel.split("/")[1].endswith((".", " ")) or not source.exists() or source in paths:
                raise ValueError("技能文件缺失或重复：" + rel)
            entry = source / "SKILL.md" if source.is_dir() else source
            if entry.suffix.lower() not in (".md", ".markdown") or not entry.is_file():
                raise ValueError("缺少技能正文：" + rel)
            files = list(_files(source))
            if len(files) > 500 or sum(f.stat().st_size for f in files) > 32 * 1024 ** 2:
                raise ValueError("技能过大：" + rel)
            skill = parse_skill(entry.read_text("utf-8-sig"), str(entry))
            name = skill.name
            if name != spec.get("name") or name.casefold() in seen:
                raise ValueError("技能名称不一致或重复：" + name)
            seen.add(name.casefold())
            paths.add(source)
            old = lib._skills.get(name)
            previous = _source(lib, old) if old else None
            target = root / source.name
            if target.exists() and target != previous:
                raise ValueError("本机已有其他文件占用：" + source.name)
            status = "新增"
            if previous:
                list(_files(previous))
                if _same(previous, source):
                    status = "相同跳过"
                else:
                    status = "同名" if previous.parent == root else "内置同名"
            rows.append(Entry(name, source, spec["enabled"], status, previous, external_paths(skill)))
        if paths != set((stage / "skills").iterdir()):
            raise ValueError("备份中的技能与清单不一致，请重新导出")
        yield rows


def restore(lib, rows):
    root = lib.user_dir
    archive = root.parent / "skills-archive" / uuid.uuid4().hex
    undo = []
    disabled = lib.disabled.copy()
    try:
        for row in rows:
            if row.status == "相同跳过":
                continue
            old = row.previous
            if old and old.parent == root:
                archive.mkdir(parents=True, exist_ok=True)
                backup = archive / old.name
                old.rename(backup)
                undo.append((backup, old))
            target = root / row.source.name
            if target.exists():
                raise ValueError("文件已存在：" + target.name)
            row.source.rename(target)
            undo.append((target, row.source))
            if row.enabled:
                disabled.discard(row.name)
            else:
                disabled.add(row.name)
        # 最后一次性写入启停状态，之前任一步失败都反向恢复原文件。
        if disabled != lib.disabled:
            with tempfile.TemporaryDirectory(dir=str(root.parent)) as tmp:
                state = Path(tmp) / "disabled.json"
                state.write_text(json.dumps(sorted(disabled)), "utf8")
                os.replace(state, lib.state)
    except Exception:
        for src, dst in reversed(undo):
            src.rename(dst)
        raise
    lib.load()
