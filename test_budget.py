"""Check compact UTF-8 budgets independently of the OCaml serializer."""
import json
import subprocess
import tempfile
from pathlib import Path


def run(request, budget, code=0, facts="facts.json"):
    result = subprocess.run(
        ["./archguard", "task-context", "contract.json", facts, "memory.json",
         request, str(budget)], capture_output=True, text=True)
    data = json.loads(result.stdout)
    assert result.returncode == code, (result, data)
    if code:
        assert "context" not in data
    else:
        raw = json.dumps(data["context"], ensure_ascii=False, separators=(",", ":"))
        assert len(raw.encode()) == data["bytes"] <= budget
        assert data["decision"] == "pass"
    return data


rules = [
    "Every path from entry to sink must pass through provider.",
    "Entry must reach provider and provider must reach sink.",
]
for request in sorted(Path("cases").glob("*.in.json")):
    task = json.loads(request.read_text())
    full = run(request, 4096)
    records = full["context"]["memory"]
    assert [r["id"] for r in records] == ["policy", "check"]
    minimum = run(request, 0, 2)["minimum_bytes"]
    assert run(request, minimum - 1, 2)["reason"] == "budget_too_small"
    for budget, count in [(minimum, 0), (full["bytes"] - 1, 1), (full["bytes"], 2)]:
        result = run(request, budget)
        assert result["context"] == dict(task=task, rules=rules, memory=records[:count])
        assert result["omitted"] == 2 - count
    print(task["task"], "minimum/full bytes", minimum, full["bytes"], "OK")

with tempfile.TemporaryDirectory() as directory:
    request = Path("cases/safe.in.json")
    tmp = Path(directory) / "input.json"
    tmp.write_text(json.dumps(dict(json.loads(request.read_text()), revision="r0")))
    run(tmp, 512, 3)
    run(request, -1, 3)
    facts = json.loads(Path("facts.json").read_text())
    tmp.write_text(json.dumps(dict(facts, gaps=["missing"])))
    run(request, 512, 2, tmp)
    facts["calls"].append(["Review.run", "Disk.write"])
    tmp.write_text(json.dumps(facts))
    assert run(request, 512, 1, tmp)["issues"][0]["kind"] == "R1"
print("task binding, negative budget, incomplete and blocked baselines OK")
