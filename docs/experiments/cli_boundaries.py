"""Probe ArchGuard v0.3 with synthetic JSON graphs. Build with make first."""

import json
import subprocess
from itertools import combinations, permutations
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[2]
BASE = json.loads((ROOT / "facts.json").read_text())
BYPASS = ["Review.run", "Helper.save", "Disk.write"]


def expect(actual, expected):
    if actual != expected:
        raise AssertionError(f"expected {expected!r}, got {actual!r}")


def cli(*args, reply=None):
    proc = subprocess.run(
        ["./archguard", *args], cwd=ROOT, input=reply,
        capture_output=True, text=True, timeout=5,
    )
    result = json.loads(proc.stdout)
    expect(proc.returncode, {"pass": 0, "block": 1, "unknown": 2}[result["decision"]])
    return result


def agent(task, baseline):
    reply = (ROOT / f"cases/{task}.out.json").read_text()
    result = cli("agent", "contract.json", baseline, "memory.json",
                 f"cases/{task}.in.json", reply=reply)
    expect(result["task"], json.loads(reply)["task"])
    return result


def check_graph(path, contract="contract.json"):
    return cli("check", "--contract", contract, "--facts", path, "--json")


def probe_scope(path):
    # Keep the graph fixed. Only the list of governed entries changes.
    batch = "Batch.run"
    direct = [batch, "Disk.write"]
    path.write_text(json.dumps(dict(BASE, nodes=BASE["nodes"] + [batch],
                                    calls=BASE["calls"] + [direct])))
    expect(check_graph(path)["decision"], "pass")
    contract = json.loads((ROOT / "contract.json").read_text())
    contract["entries"].append(batch)
    expanded = path.with_name("contract.json")
    expanded.write_text(json.dumps(contract))
    result = check_graph(path, expanded)
    expect(result["decision"], "block")
    expect(result["issues"], [{"kind": "R1", "path": direct}, {"kind": "R2", "from": batch}])
    print("same graph: Review.run=pass Review.run+Batch.run=block",
          "R1: Batch.run -> Disk.write, R2: Batch.run")

    chain = ["Review.run", "Store.commit", "Helper.save", "Disk.write"]
    path.write_text(json.dumps(dict(BASE, calls=list(zip(chain, chain[1:])))))
    expect(check_graph(path)["decision"], "pass")
    print("delegation=pass", " -> ".join(chain))


def probe(path):
    def facts(calls, gaps=()):
        path.write_text(json.dumps(dict(BASE, calls=calls, gaps=gaps)))
        return path

    def check(calls, gaps=()):
        return check_graph(facts(calls, gaps))

    calls = BASE["calls"]
    expect(check(calls)["decision"], "pass")
    additions = set(permutations(BASE["nodes"], 2)) - set(map(tuple, calls))
    singles = []
    for edge in sorted(additions):
        result = check(calls + [edge])
        if result["decision"] == "pass":
            singles.append(edge)
        else:
            expect(result["decision"], "block")
            expect(result["issues"], [{"kind": "R1", "path": [BYPASS[0], BYPASS[-1]]}])
    pairs = list(combinations(singles, 2))
    violations = []
    for pair in pairs:
        result = check(calls + list(pair))
        if result["decision"] != "pass":
            expect(result["decision"], "block")
            expect(result["issues"], [{"kind": "R1", "path": BYPASS}])
            violations.append(pair)
    counts = len(additions), len(singles), len(pairs), len(violations)
    expect(counts, (10, 9, 36, 1))
    print("additions=%d passing=%d pairs=%d blocked=%d" % counts, " -> ".join(BYPASS))

    # Treat the passing reply as a partial declaration of a larger synthetic graph.
    safe = json.loads((ROOT / "cases/safe.out.json").read_text())
    expect(safe["calls"], calls)
    expect(safe["uses"], ["check"])
    expect(agent("safe", "facts.json")["decision"], "pass")
    gap = ["unresolved helper"]
    expect(check(calls, gap)["decision"], "unknown")
    full = calls + list(violations[0])
    mixed = check(full, gap)
    expect(mixed["decision"], "block")
    expect({i["kind"] for i in mixed["issues"]}, {"R1", "unknown"})
    expect(check(full)["decision"], "block")
    print("declared=pass declared+gap=unknown full=block full+gap=block")

    expect(agent("repair", "facts.json")["decision"], "pass")
    blocked = agent("repair", facts(full))
    expect(blocked["decision"], "block")
    expect(blocked["issues"], [{"kind": "R1", "path": BYPASS}])
    repair = json.loads((ROOT / "cases/repair.out.json").read_text())
    expect(check(repair["calls"])["decision"], "pass")
    print("repair on blocked baseline=block check of repaired graph=pass")

    for budget, expected in [(360, []), (420, ["policy"]), (470, ["policy", "check"])]:
        result = cli("task-context", "contract.json", "facts.json", "memory.json",
                     "cases/safe.in.json", str(budget))
        expect(result["decision"], "pass")
        shown = [item["id"] for item in result["context"]["memory"]]
        expect(shown, expected)
        expect(agent("safe", "facts.json")["decision"], "pass")
        print(f"budget={budget} shown={shown} uses={safe['uses']} agent=pass")


if __name__ == "__main__":
    with TemporaryDirectory() as directory:
        probe(Path(directory) / "facts.json")
        probe_scope(Path(directory) / "scope.json")
