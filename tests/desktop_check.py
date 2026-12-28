"""便携包离线自检。在独立临时目录执行，不使用用户密钥或真实会话。"""
import io
import logging
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path


def check():
    base = Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(base))
    os.chdir(str(base))
    win = sys.getwindowsversion()
    print("系统 Windows %d.%d build %d  SP%d" % (
        win.major, win.minor, win.build, win.service_pack_major))
    print("Python %s / %s 位" % (sys.version.split()[0], 32 if sys.maxsize < 2**32 else 64))
    if sys.maxsize >= 2**32:
        raise RuntimeError("便携包需要 32 位 Python")
    import tkinter
    import sqlite3
    import ssl
    print("Tk %s / SQLite %s / %s" % (tkinter.TkVersion, sqlite3.sqlite_version, ssl.OPENSSL_VERSION))
    passed = True
    with tempfile.TemporaryDirectory() as home:
        os.environ.update(USERPROFILE=home, HOME=home)
        for key in list(os.environ):
            if key.startswith("MINIAGENT_") or key == "OPENAI_API_KEY":
                os.environ.pop(key)
        for name, title in (("workspace", "原生窗口、会话与工作目录"),
                            ("images", "图片附件"),
                            ("protocol", "多轮对话和工具协议"),
                            ("plan", "计划、审批和停止"),
                            ("skills_context", "技能管理与上下文压缩"),
                            ("office", "Word 和 Excel 读写"),
                            ("markdown", "Markdown 渲染与网页预览")):
            suite = unittest.TestLoader().discover("tests", pattern="test_desktop_%s.py" % name)
            start = time.monotonic()
            result = unittest.TextTestRunner(stream=io.StringIO()).run(suite)
            ok = result.wasSuccessful() and result.testsRun > 0 and not result.skipped
            print("%s  %s  %d 项  %.2f 秒" % ("通过" if ok else "失败", title,
                                            result.testsRun, time.monotonic() - start))
            for test, trace in result.failures + result.errors:
                print("  %s  %s" % (test.id(), trace.strip().splitlines()[-1].split(":")[0]))
            passed = passed and ok
    return passed


if __name__ == "__main__":
    # Win7 记事本依赖 BOM 判断中文报告的编码。
    if not sys.stdout.isatty():
        sys.stdout.reconfigure(encoding="utf-8-sig")
    logging.disable(logging.CRITICAL)
    try:
        success = check()
    except Exception as exc:
        print("自检中止", type(exc).__name__, getattr(exc, "winerror", ""))
        success = False
    print("RESULT=OK" if success else "RESULT=FAIL")
    sys.exit(0 if success else 1)
