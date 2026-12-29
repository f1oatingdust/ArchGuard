"""v0.3 实验。只解析临时目录中的合成样例，不导入或运行被检模块。

范围限于一个模块、无参顶层函数、直接调用和 pass。行号只用于展示。
脚本里的文件清单、契约与写入端由实验指定，不推断真实副作用。
"""

import ast
import json
import subprocess
import tempfile
from pathlib import Path

CLI = Path(__file__).resolve().parents[2] / "archguard"
MANIFEST = {"app.py"}
CONTRACT = dict(id="skill.persist", entries=["review"], provider="commit", sinks=["write"])
GOOD = """def review():
    commit()
def commit():
    write()
def write():
    pass
"""
WITH_HELPER = GOOD.replace("    commit()", "    commit()\n    helper()") + "def helper():\n"
BYPASS = WITH_HELPER + "    write()\n"


def scan(root):
    observed = {p.relative_to(root).as_posix() for p in root.rglob("*.py")}
    gaps = [f"missing {p}" for p in sorted(MANIFEST - observed)]
    gaps += [f"unlisted {p}" for p in sorted(observed - MANIFEST)]
    nodes, sites = {}, {}
    if "app.py" in observed:
        try:
            tree = ast.parse((root / "app.py").read_text(encoding="utf-8"))
        except SyntaxError as exc:
            gaps.append(f"syntax app.py:{exc.lineno}")
        else:
            for fn in tree.body:
                if (not isinstance(fn, ast.FunctionDef) or fn.decorator_list or fn.returns
                        or getattr(fn, "type_params", ()) or any(ast.iter_child_nodes(fn.args))
                        or fn.name in nodes):
                    gaps.append(f"unsupported declaration app.py:{fn.lineno}")
                    nodes.clear()
                    break
                nodes[fn.name] = fn

    for name, fn in nodes.items():
        # 整个函数都在子集内才保留出边，避免把被局部赋值遮蔽的名字当成确定调用。
        edges = {}
        for stmt in fn.body:
            if isinstance(stmt, ast.Pass):
                continue
            call = stmt.value if isinstance(stmt, ast.Expr) else None
            if (not isinstance(call, ast.Call) or call.args or call.keywords
                    or not isinstance(call.func, ast.Name) or call.func.id not in nodes):
                gaps.append(f"unsupported statement app.py:{stmt.lineno}")
                break
            edges.setdefault((name, call.func.id), stmt.lineno)
        else:
            sites.update(edges)
    return dict(revision="fixture", nodes=list(nodes), calls=list(sites), gaps=gaps), sites


def probe(label, files, code, reason=None):
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        for name, text in files.items():
            (root / name).write_text(text, encoding="utf-8")
        facts, sites = scan(root)
        (root / "contract.json").write_text(json.dumps(CONTRACT))
        (root / "facts.json").write_text(json.dumps(facts))
        run = subprocess.run(
            [CLI, "check", "--contract", "contract.json", "--facts", "facts.json", "--json"],
            cwd=root, capture_output=True, text=True, timeout=5)

    report = json.loads(run.stdout)
    if run.returncode != code or report["decision"] != ("pass", "block", "unknown")[code]:
        raise AssertionError((label, run, facts))
    issues = report.get("issues", [])
    gaps = [item["reason"] for item in issues if item["kind"] == "unknown"]
    if (reason is None and gaps) or (reason is not None and reason not in gaps):
        raise AssertionError((label, reason, report))
    if files.get("app.py", "").startswith(WITH_HELPER):
        required = {("review", "commit"), ("commit", "write"), ("review", "helper")}
        if not required.issubset(facts["calls"]):
            raise AssertionError((label, facts))
    details = []
    if code == 1:
        paths = [i["path"] for i in issues if i["kind"] == "R1"]
        if paths != [["review", "helper", "write"]]:
            raise AssertionError((label, report))
        for src, dst in zip(paths[0], paths[0][1:]):
            line = sites[src, dst]
            if files["app.py"].splitlines()[line - 1].strip() != f"{dst}()":
                raise AssertionError((src, dst, line))
            details.append(f"{src} → {dst} (app.py:{line})")
    print(label, report["decision"], *details, *gaps)


if __name__ == "__main__":
    probe("合法路径", {"app.py": GOOD}, 0)
    probe("合法路径与旁路并存", {"app.py": BYPASS}, 1)
    probe("动态调用", {"app.py": WITH_HELPER + "    lookup()()\n"}, 2,
          "unsupported statement app.py:9")
    probe("局部别名", {"app.py": WITH_HELPER + "    save = write\n    save()\n"}, 2,
          "unsupported statement app.py:9")
    probe("缺文件", {}, 2, "missing app.py")
    probe("清单外源码", {"app.py": GOOD, "extra.py": "pass\n"}, 2, "unlisted extra.py")
    probe("入口删除", {"app.py": GOOD.replace("review", "renamed")}, 2, "unresolved: review")
    probe("旁路与缺口并存", {"app.py": BYPASS + "def hook(): external()\n"}, 1,
          "unsupported statement app.py:10")
    probe("语法错误", {"app.py": "def broken(:\n"}, 2, "syntax app.py:1")
