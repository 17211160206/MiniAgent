"""在项目根目录运行 python -B tests/bench_harness.py，离线对比工具往返。"""
import statistics
import sys
import tempfile
import time
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from miniagent.builtin import register_builtins
from miniagent.context import estimate
from miniagent.tools import Registry


def run():
    with tempfile.TemporaryDirectory() as tmp:
        registry = Registry()
        register_builtins(registry, SimpleNamespace(cfg={"workspace": tmp}, memory=None))
        batch = "edits" in registry.get("edit_file").parameters["properties"]
        path = Path(tmp) / "demo.py"
        original = "".join("option_%03d = 100\n" % i for i in range(100))
        path.write_bytes(original.encode())
        calls = []

        def invoke(name, **args):
            result = registry.execute(name, args)
            calls.append(estimate(dict(name=name, arguments=args)) + estimate(result))
            return result

        start = time.perf_counter()
        files = invoke("grep_text", pattern="option_", **({"mode": "files"} if batch else {}))
        target = files.splitlines()[-1].split(":")[0]
        edits = [dict(old_string="option_%03d = 100" % i, new_string="option_%03d = 200" % i)
                 for i in (10, 50, 90)]
        for i in (10, 50, 90):
            invoke("read_file", path=target, offset=i, limit=1)
        if batch:
            invoke("edit_file", path=target, edits=edits)
        else:
            for edit in edits:
                invoke("edit_file", path=target, **edit)
        elapsed = (time.perf_counter() - start) * 1000
        for edit in edits:
            original = original.replace(edit["old_string"], edit["new_string"])
        return len(calls), sum(calls), elapsed, path.read_bytes() == original.encode()


if __name__ == "__main__":
    results = [run() for _ in range(10)]
    print("calls=%d estimated_tokens=%d median_ms=%.2f success=%d/10" %
          (results[0][0], results[0][1], statistics.median(r[2] for r in results), sum(r[3] for r in results)))
