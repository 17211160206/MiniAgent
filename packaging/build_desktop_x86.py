"""从独立的官方 Python 3.7.9 x86 解包目录构建桌面便携包。"""
import argparse
import os
import struct
import runpy
import subprocess
import tempfile
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

ROOT = Path(__file__).resolve().parents[1]
README = """请完整解压 ZIP，双击 MiniAgent.exe 打开。请保留旁边的 app 文件夹。
在“设置 → 通用 → 离线自检”检查运行环境，不需要密钥。
目标系统为 Windows 7 SP1 32 位。附带 Microsoft Windows SDK 的 x86 UCRT 运行库。
“汇总报告”需配置真实模型。选择 1 到 7 份材料，核对来源、目标和正文后再保存。
模型服务可能收费并接收对话及获批读取的内容。请用专用工作目录，谨慎批准命令和代码。
在空输入框键入 / 查看快捷操作和技能，输入关键词筛选，用方向键和回车选择。也可在空格或换行后输入 / 插入技能标签。标签在本会话内持续生效，点击 × 或退格移除。\n左下角“设置 → 技能管理”（或 /skills）可导入单个 MD、标准技能目录或单技能 ZIP，支持按会话选择多个技能。
“创建技能”会打开新对话并选中技能创建助手，补充需求后发送。核对草稿后保存并启用。脚本依赖需自行满足。
“上下文”显示本地估算值。点“压缩上下文”或输入 /compact 会直接由模型生成交接摘要，无需预览确认。
用量达到容量的约 85%、逼近预留缓冲线或接近历史条数上限时，发送前会自动压缩并接着发送。
压缩不删除原消息，摘要卡片或“上下文”里的“查看摘要”可随时查看当前摘要。模型生成摘要会产生少量 API 消耗。
程序许可见 app/packaging/LICENSE.txt 和 app/python/LICENSE.txt。
"""


def check_x86(path):
    with path.open("rb") as f:
        f.seek(60)
        f.seek(struct.unpack("<I", f.read(4))[0])
        if f.read(6) != b"PE\0\0\x4c\x01":
            raise ValueError("需要 x86 文件：" + str(path))


def build(runtime, ucrt, output):
    for name in ("python.exe", "pythonw.exe", "python37.dll", "DLLs/_tkinter.pyd", "vcruntime140.dll"):
        check_x86(runtime / name)
    for name in ("tcl/tcl8.6/init.tcl", "tcl/tk8.6/tk.tcl", "Lib/encodings/__init__.py", "LICENSE.txt"):
        if not (runtime / name).is_file():
            raise FileNotFoundError(name)
    libraries = [ucrt / "ucrtbase.dll"] + sorted(ucrt.glob("api-ms-win-*.dll"))
    if len(libraries) < 2:
        raise ValueError("缺少 Windows SDK 的 x86 UCRT 组件")
    for lib in libraries:
        check_x86(lib)
    with tempfile.TemporaryDirectory() as folder:
        subprocess.run([str(ROOT / "packaging/build_launcher.cmd"), folder], check=True)
        launcher = Path(folder) / "MiniAgent.exe"
        check_x86(launcher)
        binary = launcher.read_bytes()
    with ZipFile(output, "x", ZIP_DEFLATED, compresslevel=6) as archive:
        archive.writestr("MiniAgent.exe", binary)
        for path in sorted(runtime.rglob("*")):
            part = path.relative_to(runtime)
            if not path.is_file() or set(part.parts) & {"__pycache__", "site-packages"}:
                continue
            if path.suffix.lower() in (".msi", ".pyc", ".lib") or path.name == "NEWS.txt":
                continue
            archive.write(path, "app/python/" + part.as_posix())
        for lib in libraries:
            if (runtime / lib.name).is_file():
                continue
            archive.write(lib, "app/python/" + lib.name)
        groups = runpy.run_path(str(ROOT / "tests/desktop_check.py"))["TEST_GROUPS"]
        missing = {p.stem for p in (ROOT / "tests").glob("test_desktop*.py")} - set(groups)
        if missing:
            raise ValueError("桌面自检未登记：" + ", ".join(sorted(missing)))
        for name in groups:
            test = "tests/" + name + ".py"
            archive.write(ROOT / test, "app/" + test)
        for pattern in ("desktop.py", "run.py", "miniagent/*.py", "miniagent/assets/**/*",
                        "config/config.example.json",
                        "packaging/LICENSE.txt", "skills/**/*", "plugins/example_tools.py",
                        "tests/desktop_check.py"):
            for path in sorted(ROOT.glob(pattern)):
                if path.is_file():
                    archive.write(path, "app/" + path.relative_to(ROOT).as_posix())
        archive.writestr("使用说明.txt", README.replace("\n", "\r\n").encode("utf-8-sig"))
    with ZipFile(output) as archive:
        if archive.testzip():
            raise ValueError("压缩包校验失败")
    print(output, os.path.getsize(output))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for option in ("runtime", "ucrt", "output"):
        parser.add_argument("--" + option, type=Path, required=True)
    build(**vars(parser.parse_args()))
