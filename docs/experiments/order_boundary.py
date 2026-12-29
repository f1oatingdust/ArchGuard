"""合成实验。执行 make 后可从任意目录运行本文件。

只记录本次执行中包装过的调用，投影时丢弃顺序。业务写入仅记录事件，
临时文件只用于向 CLI 传递合成事实。没有源码提取。
轨迹判据只识别单次快照、至多一次写入的几个例子，不能替代生产 R3。
"""

import json
import subprocess
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
KEY = ("review", "skill-A", 1)  # 操作、资源、尝试编号
OK, FAIL, WRITE = "snapshot.ok", "snapshot.fail", "write.start"


def snapshot_first(snapshot, write):
    snapshot()
    write()


def write_first(snapshot, write):
    write()
    snapshot()


def observe(implementation):
    stack, calls, events = [], set(), []

    def traced(symbol, action):
        def invoke(*args):
            if stack:
                calls.add((stack[-1], symbol))
            stack.append(symbol)
            try:
                action(*args)
            finally:
                stack.pop()
        return invoke

    snapshot = traced("Snapshot.take", lambda: events.append((KEY, OK)))
    write = traced("Disk.write", lambda: events.append((KEY, WRITE)))
    commit = traced("Store.commit", implementation)
    review = traced("Review.run", lambda: commit(snapshot, write))
    review()
    facts = dict(revision="demo", nodes=sorted({n for edge in calls for n in edge}),
                 calls=sorted(calls), gaps=[])
    return facts, events


def graph_decision(facts):
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / "facts.json"
        path.write_text(json.dumps(facts))
        result = subprocess.run(
            [ROOT / "archguard", "check", "--contract", ROOT / "contract.json",
             "--facts", path, "--json"], capture_output=True, text=True, timeout=5)
        if result.returncode != 0:
            raise RuntimeError((result.returncode, result.stdout, result.stderr))
        return json.loads(result.stdout)["decision"]


def trace_decision(events, *, failure_case=False, complete=True, ordered=True):
    if not complete or not ordered:
        return "unknown"
    local = [name for key, name in events if key == KEY]
    outcomes = [(i, name) for i, name in enumerate(local) if name in (OK, FAIL)]
    writes = [i for i, name in enumerate(local) if name == WRITE]
    if len(outcomes) != 1 or len(writes) > 1:
        return "unknown"
    position, outcome = outcomes[0]
    if writes and (outcome == FAIL or writes[0] < position):
        return "block"
    if (failure_case and outcome == FAIL) or (not failure_case and writes):
        return "pass"
    return "unknown"


def expect(actual, expected):
    if actual != expected:
        raise AssertionError((actual, expected))


def main():
    first, good = observe(snapshot_first)
    second, bad = observe(write_first)
    expect(first, second)
    expect(first["calls"], [("Review.run", "Store.commit"),
                            ("Store.commit", "Disk.write"),
                            ("Store.commit", "Snapshot.take")])
    for facts, events, expected in [(first, good, "pass"), (second, bad, "block")]:
        structural = graph_decision(facts)
        behavior = trace_decision(events)
        expect((structural, behavior), ("pass", expected))
        print(" -> ".join(name for _, name in events), "check", structural, "trace", behavior)

    # 其他操作、其他资源或前次尝试的成功事件均不能为本次写入提供证据。
    for other in [("update", "skill-A", 1), ("review", "skill-B", 1), ("review", "skill-A", 0)]:
        expect(trace_decision([good[0], (other, FAIL), good[1]]), "pass")
        expect(trace_decision([(other, OK), (KEY, WRITE)]), "unknown")
        expect(trace_decision([(other, OK), *bad]), "block")
    failed = [(KEY, FAIL)]
    expect(trace_decision(failed, failure_case=True), "pass")
    expect(trace_decision(failed, failure_case=True, complete=False), "unknown")
    expect(trace_decision([*failed, (KEY, WRITE)], failure_case=True), "block")
    expect(trace_decision([(KEY, OK)]), "unknown")
    expect(trace_decision(bad, ordered=False), "unknown")
    expect(trace_decision([*good, (KEY, FAIL)]), "unknown")
    expect(trace_decision([*good, (KEY, WRITE)]), "unknown")
    print("operation/resource/attempt isolation, snapshot failure and incomplete evidence OK")


if __name__ == "__main__":
    main()
