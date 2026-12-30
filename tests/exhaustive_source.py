"""Optional end-to-end check of every call graph on three functions and one write.

The oracle enumerates simple paths. The actual CLI parses generated Python
without running it (in particular, recursive functions never execute).
"""

import itertools
import json
import subprocess
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory

CLI = Path(__file__).resolve().parents[1] / "archguard"
FUNCTIONS = ENTRY, GATE, HELPER = ("app.run", "app.commit", "app.save")
WRITE = "pathlib.Path.write_text"
EDGES = list(itertools.product(FUNCTIONS, (*FUNCTIONS, WRITE)))
POLICY = {"schema": 1, "profile": "production", "resource": "skill.txt", "files": ["app.py"],
          "contract": {"id": "skill.persist", "entries": [ENTRY], "provider": GATE,
                       "sinks": [WRITE]}}


def paths(edges, src, dst):
    if src == dst:
        return [(src,)]
    middle = [v for v in FUNCTIONS if v not in (src, dst)]
    found = []
    for size in range(len(middle) + 1):
        for route in itertools.permutations(middle, size):
            path = (src, *route, dst)
            if all(edge in edges for edge in itertools.pairwise(path)):
                found.append(path)
    return found


def expected(edges):
    bypass = next((p for p in paths(edges, ENTRY, WRITE) if GATE not in p), ())
    missing = {src for src, dst in [(ENTRY, GATE), (GATE, WRITE)] if not paths(edges, src, dst)}
    unowned = any(not paths(edges, ENTRY, src) and paths(edges, src, WRITE) for src in FUNCTIONS)
    code = 1 if bypass or missing else 2 if unowned else 0
    return code, bypass, missing, unowned


def source(edges):
    lines = ["from pathlib import Path"]
    for src in FUNCTIONS:
        lines += [f"def {src.split('.')[1]}():", "    pass"]
        for a, dst in edges:
            if a == src:
                stmt = 'Path("skill.txt").write_text("ok")' if dst == WRITE else dst.split('.')[1] + "()"
                lines.append("    " + stmt)
    return "\n".join(lines)


def check_batch(masks):
    outcomes = Counter()
    with TemporaryDirectory() as tmp:
        root = Path(tmp) / "src"
        root.mkdir()
        (root / "routes.json").write_text(json.dumps({"entries": [ENTRY]}))
        (Path(tmp) / "policy.json").write_text(json.dumps(POLICY))
        for mask in masks:
            edges = [edge for i, edge in enumerate(EDGES) if mask & (1 << i)]
            (root / "app.py").write_text(source(edges))
            proc = subprocess.run([CLI, "scan", "--policy", "policy.json", "--root", "src", "--json"],
                                  cwd=tmp, capture_output=True, timeout=10)
            data = json.loads(proc.stdout)
            issues = data.get("issues", [])
            actual = (proc.returncode,
                      next((tuple(i["path"]) for i in issues if i["kind"] == "R1"), ()),
                      {i["from"] for i in issues if i["kind"] == "R2"},
                      any(i["kind"] == "unknown" for i in issues))
            observed = {(s["src"], s["dst"]) for s in data.get("coverage", {}).get("sites", [])}
            target = expected(edges)
            if (actual != target or observed != set(edges)
                    or data["decision"] != ("pass", "block", "unknown")[target[0]]):
                raise AssertionError((mask, edges, target, data, proc.stderr))
            outcomes[data["decision"]] += 1
    return outcomes


if __name__ == "__main__":
    total = 1 << len(EDGES)
    with ThreadPoolExecutor(max_workers=4) as pool:
        counts = sum(pool.map(check_batch, (range(i, total, 4) for i in range(4))), Counter())
    if counts.total() != total:
        raise AssertionError(counts)
    print(f"{total} source graphs OK", dict(sorted(counts.items())))
