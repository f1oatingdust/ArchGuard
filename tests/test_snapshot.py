"""Offline tests for the protected policy, read-only capture and reconciliation."""

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "frontend"))
import snapshot


POLICY = {
    "schema": 1, "profile": "production", "resource": "skill.txt",
    "files": ["store.py", "review.py"],
    "contract": {"id": "skill.persist", "entries": ["review.run"],
                 "provider": "store.commit", "sinks": ["pathlib.Path.write_text"]},
}


class SnapshotTests(unittest.TestCase):
    def setUp(self):
        area = tempfile.TemporaryDirectory()
        self.addCleanup(area.cleanup)
        base = Path(area.name)
        self.policy = base / "policy.json"
        self.policy.write_text(json.dumps(POLICY))
        self.root = base / "src"
        self.root.mkdir()
        self.routes = self.root / "routes.json"
        self.routes.write_text('{"entries":["review.run"]}')
        self.review = self.root / "review.py"
        self.review.write_bytes(b"raise RuntimeError('must never run')\n")
        (self.root / "store.py").write_bytes(b"")

    def test_strict_policy(self):
        self.assertEqual(snapshot.read_policy(self.policy), POLICY)
        for update in ({"schema": True}, {"schema": 1.0}, {"schema": 2},
                       {"profile": "test"}, {"extra": 0}, {"contract": None},
                       *({"files": value} for value in [
                           [], [None], [["nested"]], ["a.py", "a.py"], ["a/b.py"],
                           ["../store.py"], ["123.py"], ["import.py"], ["a.pyc"]])):
            with self.subTest(update=update), self.assertRaises(ValueError):
                self.policy.write_text(json.dumps(dict(POLICY, **update)))
                snapshot.read_policy(self.policy)
        for update in ({"id": ""}, {"entries": "a.b"}, {"provider": "review.run"},
                       {"entries": ["a.b.c"]}, {"provider": 42}, {"sinks": []},
                       {"sinks": ["a..write"]}, {"sinks": ["a.b", "a.b"]}, {"extra": 1}):
            with self.subTest(update=update), self.assertRaises(ValueError):
                contract = dict(POLICY["contract"], **update)
                self.policy.write_text(json.dumps(dict(POLICY, contract=contract)))
                snapshot.read_policy(self.policy)
        for data in (b"\xff", b"{}", b"null",
                     json.dumps(POLICY).replace('"id":', '"id":"x","id":').encode()):
            with self.subTest(data=data), self.assertRaises(ValueError):
                self.policy.write_bytes(data)
                snapshot.read_policy(self.policy)

    def test_unreadable_policy(self):
        self.policy.unlink()
        with self.assertRaises(ValueError):
            snapshot.read_policy(self.policy)
        self.policy.symlink_to(self.routes)
        with self.assertRaisesRegex(ValueError, "regular file"):
            snapshot.read_policy(self.policy)

    def test_resource_identity(self):
        missing = dict(POLICY)
        del missing["resource"]
        self.policy.write_text(json.dumps(missing))
        with self.assertRaises(ValueError):
            snapshot.read_policy(self.policy)
        for resource in ("skill.txt", "skills/team A/评审.txt"):
            self.policy.write_text(json.dumps(dict(POLICY, resource=resource)))
            self.assertEqual(snapshot.read_policy(self.policy)["resource"], resource)
        for resource in (None, False, [], {}, 1, "", ".", "..", ".idea/../skill", "./skill",
                         "foo/./bar", "a//b", "foo/", "foo/  /bar", "/absolute", "a\\b",
                         "foo\nbar", "a\0b", "n\u007f", "a\u202eb"):
            with self.subTest(resource=resource), self.assertRaises(ValueError):
                self.policy.write_text(json.dumps(dict(POLICY, resource=resource)))
                snapshot.read_policy(self.policy)

    def test_size_limits(self):
        with patch.object(snapshot, "MAX_FILE_BYTES", 32):
            self.review.write_bytes(b"x" * 32)
            self.assertEqual(snapshot.capture(self.root)["gaps"], [])
            self.review.write_bytes(b"x" * 33)
            result = snapshot.capture(self.root)
            self.assertNotIn("review.py", result["sources"])
            self.assertTrue(any("file exceeds" in g for g in result["gaps"]))
            with self.assertRaisesRegex(ValueError, "file exceeds"):
                snapshot.read_policy(self.policy)
            self.routes.write_bytes(self.routes.read_bytes() + b" " * 32)
            self.assertEqual(snapshot.capture(self.root)["entries"], [])
        with patch.object(snapshot, "MAX_SOURCE_BYTES", 5):
            self.review.write_bytes(b"abc")
            store = self.root / "store.py"
            store.write_bytes(b"de")
            self.assertEqual(snapshot.capture(self.root)["gaps"], [])
            store.write_bytes(b"def")
            result = snapshot.capture(self.root)
            self.assertIn("store.py", result["files"])
            self.assertNotIn("store.py", result["sources"])
            self.assertTrue(any("source tree exceeds" in g for g in result["gaps"]))

    def test_strict_routes(self):
        self.routes.unlink()
        self.assertTrue(snapshot.capture(self.root)["gaps"])
        for data in (b"[]", b"\xff", b'{"entries":[]}', b'{"entries":[{}]}',
                     b'{"entries":["review.run"],"entries":["review.run"]}',
                     b'{"entries":["review.run"],"other":false}',
                     b'{"entries":["review.run","review.run"]}',
                     b'{"entries":["review.class"]}', b'{"entries":["x"]}'):
            with self.subTest(data=data):
                self.routes.write_bytes(data)
                result = snapshot.capture(self.root)
                self.assertEqual(result["entries"], [])
                self.assertTrue(any("invalid routes.json" in g for g in result["gaps"]))

    def test_content_identity_and_read_only_capture(self):
        first = snapshot.capture(self.root)
        self.assertEqual(first["gaps"], [])
        self.assertEqual(first["files"], ["review.py", "store.py"])
        self.assertEqual(first["entries"], ["review.run"])
        self.assertEqual(first["sources"]["review.py"], self.review.read_bytes())
        self.assertEqual(snapshot.reconcile(first, POLICY), [])
        self.assertRegex(first["tree"], r"^[0-9a-f]{64}$")
        self.assertEqual(sorted(p.name for p in self.root.iterdir()),
                         ["review.py", "routes.json", "store.py"])
        (self.root / ".git").mkdir()
        (self.root / ".git" / "HEAD").write_text("ignored")
        self.review.unlink()
        self.review.write_bytes(first["sources"]["review.py"])
        self.assertEqual(snapshot.capture(self.root), first)
        self.review.write_bytes(b"\x00\xff")
        self.assertNotEqual(snapshot.capture(self.root)["tree"], first["tree"])
        self.review.write_bytes(first["sources"]["review.py"])
        self.review.rename(self.root / "batch.py")
        self.assertNotEqual(snapshot.capture(self.root)["tree"], first["tree"])
        (self.root / "batch.py").rename(self.review)
        self.routes.write_bytes(self.routes.read_bytes() + b"\n")
        self.assertNotEqual(snapshot.capture(self.root)["tree"], first["tree"])

    def test_bidirectional_coverage(self):
        self.review.rename(self.root / "batch.py")
        self.routes.write_text('{"entries":["batch.run"]}')
        (self.root / "notes").touch()
        result = snapshot.capture(self.root)
        self.assertIn("batch.py", result["sources"])
        self.assertEqual(result["gaps"], ["unexpected file: notes"])
        self.assertCountEqual(snapshot.reconcile(result, POLICY), [
            "unclassified file: batch.py", "missing file: review.py",
            "unclassified entry: batch.run", "missing entry: review.run"])

    def test_unhandled_objects_and_symlinks(self):
        baseline = snapshot.capture(self.root)
        (self.root / ".hidden").touch()
        hidden = snapshot.capture(self.root)
        self.assertNotEqual(baseline["tree"], hidden["tree"])
        (self.root / ".hidden").unlink()
        (self.root / ".hidden").mkdir()
        self.assertNotEqual(hidden["tree"], snapshot.capture(self.root)["tree"])
        (self.root / "not-valid.py").touch()
        (self.root / "nested").mkdir()
        (self.root / "link.py").symlink_to(self.policy)
        os.mkfifo(self.root / "stream.py")
        result = snapshot.capture(self.root)
        self.assertEqual(set(result["sources"]), {"review.py", "store.py"})
        for name in (".hidden", "not-valid.py", "nested", "link.py", "stream.py"):
            self.assertTrue(any(name in g for g in result["gaps"]))
        alias = self.root.parent / "alias"
        alias.symlink_to(self.root, target_is_directory=True)
        for path in (str(alias) + "/", alias / "nested", self.root / "stream.py"):
            self.assertTrue(snapshot.capture(path)["gaps"])
            self.assertEqual(snapshot.capture(path)["sources"], {})

    def test_root_input_errors_and_empty_tree(self):
        for path in ("", self.review, self.root / "missing"):
            with self.assertRaises(ValueError):
                snapshot.capture(path)
        empty = self.root / "empty"
        empty.mkdir()
        self.assertTrue(snapshot.capture(empty)["gaps"])

    def test_swap_before_open(self):
        original_open = os.open

        def swap(name, flags, **kwargs):
            if name == "review.py":
                self.assertTrue(flags & os.O_NONBLOCK)
                self.assertTrue(flags & os.O_NOFOLLOW)
                self.review.unlink()
                os.mkfifo(self.review)
            return original_open(name, flags, **kwargs)

        with patch.object(os, "open", swap):
            result = snapshot.capture(self.root)
        self.assertNotIn("review.py", result["sources"])
        self.assertTrue(any("changed" in g for g in result["gaps"]))

    def test_edit_between_observations(self):
        scan = snapshot._scan
        observations = []

        def mutate(root):
            observations.append(scan(root))
            self.review.write_bytes(b"changed")
            return observations[-1]

        with patch.object(snapshot, "_scan", mutate):
            result = snapshot.capture(self.root)
        self.assertIn("tree changed during capture", result["gaps"])


if __name__ == "__main__":
    unittest.main()
