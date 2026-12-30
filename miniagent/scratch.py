"""每轮独立的工作区临时目录，仅在工具需要时创建。"""
import os
import stat
import tempfile
import threading
from functools import wraps

_local = threading.local()
RULE = ("临时脚本、缓存、分析中间文件一律放到工作区 .tmp 下本轮专属目录，"
        "Python 用 tempfile.gettempdir() 或 os.environ['MINIAGENT_TMP']，"
        "cmd 用 \"%MINIAGENT_TMP%\"，文件工具用 %MINIAGENT_TMP%/文件名。"
        "不要直接写 .tmp 根目录，也不要把用户原有文件移入临时目录。"
        "最终交付及跨轮需要的文件保存在本轮临时目录之外。"
        "清理临时文件只能用 delete_temp_files 工具，不要自行执行删除命令："
        "任务完成并确认交付文件有效后，主动调用它清理不再需要的临时文件；"
        "若后续还需要使用、任务未完成或中断取消，则保留临时文件，不要清理。")


def _checked(path):
    info = os.lstat(path)
    # 不把临时数据写入目录联接指向的位置。
    if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & 1024:
        raise OSError("临时路径包含链接：" + path)
    return info


class Scratch:
    def __init__(self, workspace):
        self.root = os.path.join(os.path.abspath(workspace), ".tmp")
        self.path = None
        self.identity = None

    def directory(self):
        if not self.path:
            try:
                os.mkdir(self.root)
            except FileExistsError:
                pass
            _checked(self.root)
            self.path = tempfile.mkdtemp(prefix="task-", dir=self.root)
            self.identity = os.stat(self.path)
        elif not os.path.isdir(self.path):
            # 本轮目录被 delete_temp_files 整体清理后，按需重建。
            _checked(self.root)
            os.mkdir(self.path)
            self.identity = os.stat(self.path)
        self.verify()
        return self.path

    def verify(self):
        _checked(self.root)
        _checked(self.path)
        if not os.path.samestat(self.identity, os.stat(self.path)):
            raise OSError("临时目录已被替换：" + self.path)


def scoped(method):
    @wraps(method)
    def run(agent, *args, **kwargs):
        previous = getattr(_local, "scratch", None)
        current = Scratch(agent.cfg.get("workspace", "."))
        _local.scratch = current
        try:
            return method(agent, *args, **kwargs)
        finally:
            _local.scratch = previous
    return run


def current():
    return getattr(_local, "scratch", None)


def directory():
    item = current()
    return item.directory() if item else None


def child_env():
    folder = directory()
    if folder:
        return dict(os.environ, TEMP=folder, TMP=folder, TMPDIR=folder,
                    MINIAGENT_TMP=folder, PYTHONDONTWRITEBYTECODE="1")


def contains(path):
    current = getattr(_local, "scratch", None)
    if not current or not current.path:
        return False
    base = os.path.normcase(current.path)
    path = os.path.normcase(os.path.abspath(path))
    return path == base or path.startswith(base + os.sep)
