"""Black-box checks of the local source workflow, run outside the checkout."""

import json
import shutil
import subprocess
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SAMPLE = ROOT / "examples" / "skill"
SINK = "pathlib.Path.write_text"
BRANCH_A = """from store import commit
import helper as audit


def run():
    commit()
    audit.save()
"""
BRANCH_B = """from pathlib import Path


def save():
    Path("skill.txt").write_text("extra")
"""


class SourceCLI(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.work = Path(tmp.name)
        self.base = shutil.copytree(SAMPLE / "src", self.work / "base")
        self.head = shutil.copytree(self.base, self.work / "head")
        self.policy = Path(shutil.copy(SAMPLE / "policy.json", self.work))

    def cli(self, code, command, *args):
        run = subprocess.run(
            [ROOT / "archguard", command, *args, "--json"], cwd=self.work,
            capture_output=True, text=True, timeout=10,
        )
        self.assertEqual(run.returncode, code, (run.args, run.stdout, run.stderr))
        self.assertEqual(run.stderr, "")
        report = json.loads(run.stdout)
        self.assertEqual(report["decision"], ("pass", "block", "unknown", "error")[code])
        if code != 3:
            self.assertEqual((report["schema"], report["kind"]), (1, command))
        return report

    def scan(self, code, root=None):
        report = self.cli(code, "scan", "--policy", self.policy, "--root", root or self.head)
        if code != 3:
            for name in ("tree", "policy", "checker", "frontend"):
                self.assertRegex(report["subject"][name], r"^[0-9a-f]{64}$")
            self.assertEqual(report["rules"]["R3"], "not_run")
            if code == 2:
                self.assertTrue(any(i["kind"] == "unknown" and i["reason"]
                                    for i in report["issues"]), report)
        return report

    def compare(self, code, proposed=None):
        args = ["--policy", self.policy, "--base", self.base, "--head", self.head]
        if proposed:
            args.extend(["--proposed-policy", proposed])
        return self.cli(code, "compare", *args)

    def test_merge_and_repair(self):
        baseline = self.scan(0, self.base)
        self.assertEqual(baseline["issues"], [])
        self.assertEqual(baseline["rules"], dict(R1="pass", R2="pass", R3="not_run"))
        coverage = baseline["coverage"]
        self.assertCountEqual(coverage["files"], ["helper.py", "review.py", "store.py"])
        self.assertEqual(coverage["entries"], ["review.run"])
        self.assertEqual(coverage["effects"], [SINK])
        (self.head / "review.py").write_text(BRANCH_A)
        a = self.scan(0)
        shutil.copy(self.base / "review.py", self.head)
        (self.head / "helper.py").write_text(BRANCH_B)
        b = self.scan(0)
        (self.head / "review.py").write_text(BRANCH_A)
        merged = self.compare(1)
        self.assertFalse(merged["policy_changed"])
        self.assertEqual(merged["base"]["subject"], baseline["subject"])
        blocked = merged["head"]
        self.assertEqual(blocked["decision"], "block")
        self.assertEqual(blocked["rules"], dict(R1="block", R2="pass", R3="not_run"))
        self.assertEqual(len({r["subject"]["tree"] for r in [baseline, a, b, blocked]}), 4)
        issue, = blocked["issues"]
        self.assertEqual(issue["kind"], "R1")
        self.assertEqual(issue["path"], ["review.run", "helper.save", SINK])
        sites = issue["sites"]
        expected = list(zip(issue["path"], issue["path"][1:]))
        self.assertEqual([(i["src"], i["dst"]) for i in sites], expected)
        self.assertEqual([i["file"] for i in sites], ["review.py", "helper.py"])
        self.assertTrue(all(i["line"] >= 1 for i in sites))
        lines = [(self.head / i["file"]).read_text().splitlines()[i["line"] - 1] for i in sites]
        self.assertEqual([line.strip() for line in lines],
                         ["audit.save()", 'Path("skill.txt").write_text("extra")'])

        # Reuse the same directory names with new contents to reject stale reports.
        shutil.copytree(self.head, self.base, dirs_exist_ok=True)
        shutil.copy(SAMPLE / "src" / "review.py", self.head)
        repaired = self.compare(0)
        self.assertEqual(repaired["base"]["decision"], "block")
        self.assertEqual(repaired["base"]["subject"]["tree"], blocked["subject"]["tree"])
        self.assertEqual(repaired["head"]["decision"], "pass")
        self.assertEqual(repaired["head"]["subject"]["tree"], b["subject"]["tree"])

    def test_new_route_requires_classification_then_enforces_both_rules(self):
        review = self.head / "review.py"
        entries = ["review.run", "review.batch"]
        (self.head / "routes.json").write_text(json.dumps({"entries": entries}))
        managed = review.read_text()
        review.write_text('from pathlib import Path\n' + managed +
                          '\ndef batch():\n    Path("skill.txt").write_text("batch")\n')
        self.scan(2)
        policy = json.loads(self.policy.read_text())
        policy["contract"]["entries"] = entries
        self.policy.write_text(json.dumps(policy))
        issues = self.scan(1)["issues"]
        self.assertEqual({i["kind"] for i in issues}, {"R1", "R2"})
        self.assertIn({"kind": "R2", "from": "review.batch"}, issues)
        review.write_text(managed + "\ndef batch():\n    pass\n")
        self.assertEqual(self.scan(1)["issues"], [{"kind": "R2", "from": "review.batch"}])

    def test_shortest_witness_per_entry_and_parallel_call_sites(self):
        policy = json.loads(self.policy.read_text())
        entries = ["review.batch", "review.run"]
        policy["contract"].update(entries=entries, sinks=[SINK, "os.replace"])
        self.policy.write_text(json.dumps(policy))
        (self.head / "routes.json").write_text(json.dumps({"entries": entries}))
        (self.head / "helper.py").write_text(BRANCH_B)
        (self.head / "review.py").write_text(
            "import os\n" + BRANCH_A + "    audit.save()\n"
            "\ndef batch():\n    run()\n    os.replace('tmp', 'skill.txt')\n")
        report = self.scan(1)
        self.assertEqual(report["rules"]["R2"], "pass")
        batch, run = report["issues"]
        self.assertEqual(batch["path"], ["review.batch", "os.replace"])
        self.assertEqual(run["path"], ["review.run", "helper.save", SINK])
        duplicates = [s for s in report["coverage"]["sites"]
                      if s["src"] == "review.run" and s["dst"] == "helper.save"]
        self.assertEqual([s["line"] for s in duplicates], [8, 9])
        self.assertEqual(run["sites"][0], duplicates[0])

    def test_new_write_method_requires_explicit_scope(self):
        (self.head / "helper.py").write_text(
            'import os\ndef save():\n    os.replace("pending", "skill.txt")\n')
        unclassified = self.scan(2)
        self.assertIn("os.replace", unclassified["coverage"]["effects"])
        policy = json.loads(self.policy.read_text())
        policy["contract"]["sinks"].append("os.replace")
        self.policy.write_text(json.dumps(policy))
        classified = self.scan(0)
        self.assertEqual(unclassified["subject"]["tree"], classified["subject"]["tree"])

    def test_write_target_is_bound_to_the_protected_resource(self):
        store = self.head / "store.py"
        private_name = "unrelated-private-note.txt"
        private_text = "private-content-marker"
        updated = store.read_text().replace('"reviewed"', f'"{private_text}"')
        self.assertIn(private_text, updated)
        store.write_text(updated)
        self.assertNotIn(private_text, json.dumps(self.scan(0)))

        redirected = updated.replace("skill.txt", private_name)
        line = next(n for n, text in enumerate(redirected.splitlines(), 1) if private_name in text)
        store.write_text(redirected)
        report = self.scan(2)
        self.assertEqual(report["rules"], dict(R1="unknown", R2="unknown", R3="not_run"))
        for secret in (private_name, private_text):
            self.assertNotIn(secret, json.dumps(report))
        reasons = [i["reason"] for i in report["issues"] if i["kind"] == "unknown"]
        self.assertRegex("\n".join(reasons), rf"store\.py:{line}\b")

        proposed = self.work / "proposed.json"
        policy = json.loads(self.policy.read_text())
        policy["resource"] = private_name
        proposed.write_text(json.dumps(policy))
        comparison = self.compare(2, proposed)
        self.assertTrue(comparison["policy_changed"])
        self.assertEqual(comparison["base"]["decision"], "pass")
        self.assertEqual(comparison["head"]["decision"], "unknown")
        self.assertEqual(comparison["proposed"]["decision"], "pass")
        head = comparison["head"]["subject"]
        alternative = comparison["proposed"]["subject"]
        self.assertEqual(head["tree"], alternative["tree"])
        self.assertNotEqual(head["policy"], alternative["policy"])
        for secret in (private_name, private_text):
            self.assertNotIn(secret, json.dumps(comparison))

    def test_uncovered_writes_dynamic_call_and_missing_file(self):
        helper = self.head / "helper.py"
        for source in [
            'import pathlib\ndef save():\n    pass\ndef other():\n'
            '    pathlib.Path("skill.txt").write_text("orphan")\n',
            'def save():\n    lookup()()\n',
        ]:
            with self.subTest(source=source):
                helper.write_text(source)
                self.scan(2)
        shutil.copy(self.base / "helper.py", helper)
        helper.rename(self.work / "moved.py")
        self.scan(2)

    def test_unregistered_caller_sharing_a_managed_writer(self):
        store = self.head / "store.py"
        store.write_text('from pathlib import Path\n'
                         'def commit():\n    persist()\n'
                         'def persist():\n    Path("skill.txt").write_text("shared")\n')
        review = self.head / "review.py"
        partial = 'from store import persist\n' + review.read_text() + '\ndef other():\n'
        review.write_text(partial + '    pass\n')
        self.scan(0)
        review.write_text(partial + '    persist()\n')
        report = self.scan(2)
        self.assertTrue(any("review.other" in i["reason"] for i in report["issues"]), report)

    def test_known_bypass_and_gap_coexist(self):
        (self.head / "review.py").write_text(BRANCH_A)
        (self.head / "helper.py").write_text(BRANCH_B + "\ndef unresolved():\n    lookup()()\n")
        report = self.scan(1)
        self.assertEqual({i["kind"] for i in report["issues"]}, {"R1", "unknown"})
        self.assertEqual(report["rules"], dict(R1="block", R2="unknown", R3="not_run"))

    def test_proposed_policy_cannot_approve_itself(self):
        proposed = self.work / "proposed.json"
        policy = json.loads(self.policy.read_text())
        policy["files"].reverse()
        proposed.write_text(json.dumps(policy))
        self.assertFalse(self.compare(0, proposed)["policy_changed"])
        policy["contract"]["provider"] = "helper.save"
        proposed.write_text(json.dumps(policy))
        self.assertEqual(self.compare(2, proposed)["proposed"]["decision"], "block")
        policy["contract"]["provider"] = "review.dispatch"
        proposed.write_text(json.dumps(policy))
        (self.head / "review.py").write_text(
            BRANCH_A.replace("def run():", "def run():\n    dispatch()\n\ndef dispatch():"))
        original = (self.base / "helper.py").read_text()
        for code, expected, helper in [(2, "pass", original), (1, "block", BRANCH_B)]:
            with self.subTest(protected_head=expected):
                (self.head / "helper.py").write_text(helper)
                report = self.compare(code, proposed)
                self.assertTrue(report["policy_changed"])
                self.assertEqual(report["base"]["decision"], "pass")
                self.assertEqual(report["head"]["decision"], expected)
                self.assertEqual(report["proposed"]["decision"], "pass")
                head = report["head"]["subject"]
                alternative = report["proposed"]["subject"]
                self.assertEqual(head["tree"], alternative["tree"])
                self.assertNotEqual(head["policy"], alternative["policy"])

    def test_parallel_read_only_and_no_project_execution(self):
        baseline = self.scan(0)
        for name in ("memory.json", "facts.json", "proposal.json", "snapshot.py"):
            (self.work / name).write_text("invalid and unrelated")

        def contents():
            return {p: p.read_bytes() for p in self.work.rglob("*") if p.is_file()}

        before = contents()
        with ThreadPoolExecutor(max_workers=4) as pool:
            for result in pool.map(self.scan, [0] * 4):
                self.assertEqual(result, baseline)
        self.assertEqual(contents(), before)
        marker = self.work / "executed"
        (self.head / "helper.py").write_text(
            f'from pathlib import Path\nPath({str(marker)!r}).write_text("ran")\n'
            'def save():\n    pass\n')
        self.scan(2)
        self.assertFalse(marker.exists())

    def test_invalid_cli_and_policy_are_errors(self):
        self.cli(3, "not-a-command")
        self.cli(3, "scan", "--policy", self.policy)
        policy = json.loads(self.policy.read_text())
        policy["contract"]["sinks"] = ["unsupported.write"]
        self.policy.write_text(json.dumps(policy))
        self.scan(3)
        self.policy.write_text("{")
        self.scan(3)
        self.policy.unlink()
        self.scan(3)

    def test_missing_root(self):
        self.scan(3, self.work / "absent")


if __name__ == "__main__":
    unittest.main()
