"""Private producer of static evidence for the OCaml CLI. Never run project code."""

import hashlib
import json
import sys
from pathlib import Path

# The CLI runs Python in isolated mode. Resolve helpers in the tool installation,
# never from the working directory or a candidate tree.
HERE = Path(__file__).resolve().parent
sys.path.append(str(HERE))
import py_calls
import snapshot


def load_policy(path):
    policy = snapshot.read_policy(path)
    contract = policy["contract"]
    if not set(contract["sinks"]).issubset(py_calls.SUPPORTED_EFFECTS):
        raise ValueError("unsupported policy sink")
    # These three fields are sets. Formatting and order do not change a policy.
    for items in (policy["files"], contract["entries"], contract["sinks"]):
        items.sort()
    canonical = json.dumps(policy, sort_keys=True, separators=(",", ":")).encode()
    return policy, hashlib.sha256(canonical).hexdigest()


def extract(root):
    state = snapshot.capture(root)
    graph = py_calls.analyze(state["sources"])
    return state, graph


def evidence(captured, protected, tool):
    state, graph = captured
    policy, digest = protected
    gaps = state["gaps"] + graph["gaps"] + snapshot.reconcile(state, policy)
    sites = []
    for edge in graph["edges"]:
        # A log write cannot establish that the skill is still saved. Compare
        # literal destinations locally, never print candidate paths or payloads.
        if edge["dst"] in py_calls.SUPPORTED_EFFECTS and edge["resource"] != policy["resource"]:
            gaps.append(f'{edge["file"]}:{edge["line"]}: unclassified write destination ({edge["dst"]})')
            continue
        sites.append({key: edge[key] for key in ("src", "dst", "file", "line")})
    return {
        "subject": dict(tool, tree=state["tree"], policy=digest,
                        profile=policy["profile"], cap=policy["contract"]["id"]),
        "contract": policy["contract"],
        "nodes": graph["nodes"],
        "coverage": {"files": state["files"], "entries": state["entries"],
                     "effects": graph["effects"], "sites": sites},
        "gaps": gaps,
    }


def collect(executable, policy_path, head_path, base_path=None, proposed_path=None):
    if sys.version_info < (3, 10):
        raise ValueError("source analysis requires Python 3.10+")
    frontend = hashlib.sha256()
    for module in (__file__, snapshot.__file__, py_calls.__file__):
        frontend.update(hashlib.sha256(Path(module).read_bytes()).digest())
    tool = {
        "checker": hashlib.sha256(Path(executable).read_bytes()).hexdigest(),
        "frontend": frontend.hexdigest(),
        "python": sys.version.split()[0],
    }
    protected = load_policy(policy_path)
    head = extract(head_path)
    result = {"head": evidence(head, protected, tool)}
    if base_path is not None:
        result["base"] = evidence(extract(base_path), protected, tool)
    if proposed_path is not None:
        # Evaluate both policies against exactly the same bytes and call sites.
        result["proposed"] = evidence(head, load_policy(proposed_path), tool)
    return result


if __name__ == "__main__":
    try:
        result = collect(*sys.argv[1:])
    except (OSError, ValueError) as exc:
        result = {"error": str(exc)}
    print(json.dumps(result, sort_keys=True, separators=(",", ":")))
