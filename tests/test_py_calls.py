"""Black-box checks for the closed Python subset. Run with python3 -B tests/test_py_calls.py."""

import runpy
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

frontend = runpy.run_path(str(Path(__file__).resolve().parents[1] / "frontend" / "py_calls.py"))
analyze = frontend["analyze"]
EFFECTS = {"os.rename", "os.replace", "pathlib.Path.write_bytes", "pathlib.Path.write_text"}


class PythonCalls(unittest.TestCase):
    def test_nodes_even_with_no_observed_effect(self):
        self.assertEqual(frontend["SUPPORTED_EFFECTS"], EFFECTS)
        facts = analyze({"review.py": b'"module"\ndef run():\n    "doc"\n    pass\n'})
        self.assertEqual(facts, dict(nodes=sorted(EFFECTS | {"review.run"}),
                                     edges=[], gaps=[], effects=[]))

    def test_reexports_preserve_original_function_and_each_site(self):
        files = {
            "review.py": b"import api as a\nfrom api import save as s\ndef run():\n"
                         b"    a.save()\n    s()\n    a.storage.commit()\n",
            "api.py": b"from store import commit as save\nimport store as storage\n",
            "store.py": b"from pathlib import Path as P\ndef commit():\n"
                        b"    P('skill.txt').write_text('text')\n",
        }
        facts = analyze(files)
        self.assertEqual(facts, analyze(dict(reversed(list(files.items())))))
        self.assertEqual(facts["gaps"], [])
        self.assertEqual(facts["effects"], ["pathlib.Path.write_text"])
        self.assertEqual(facts["nodes"], sorted(EFFECTS | {"review.run", "store.commit"}))
        sites = [dict(src="review.run", dst="store.commit", file="review.py", line=line)
                 for line in (4, 5, 6)]
        sites.append(dict(src="store.commit", dst="pathlib.Path.write_text",
                          file="store.py", line=3, resource="skill.txt"))
        self.assertEqual(facts["edges"], sites)

    def test_direct_and_qualified_calls(self):
        facts = analyze({"r.py": b"""import os, pathlib as p
from os import rename as move
def run():
    save()
    save()
def save():
    move("private-source", "first")
    os.replace("private-source", "second")
    p.Path("skill.txt").write_text("private-body")
    p.Path("log.txt").write_bytes(b"private-body")
"""})
        self.assertEqual(facts["gaps"], [])
        self.assertEqual(facts["effects"], sorted(EFFECTS))
        self.assertEqual([e["dst"] for e in facts["edges"]],
                         ["r.save", "r.save", "os.rename", "os.replace",
                          "pathlib.Path.write_text", "pathlib.Path.write_bytes"])
        self.assertEqual([e["resource"] for e in facts["edges"] if "resource" in e],
                         ["first", "second", "skill.txt", "log.txt"])
        self.assertNotIn("private-", repr(facts))

    def test_resource_change_retains_both_distinct_sites(self):
        facts = analyze({"r.py": b"""from pathlib import Path
def commit():
    Path("skill.txt").write_text("one")
    Path("log.txt").write_text("two")
"""})
        self.assertEqual(facts["gaps"], [])
        self.assertEqual(facts["effects"], ["pathlib.Path.write_text"])
        self.assertEqual([(e["line"], e["resource"]) for e in facts["edges"]],
                         [(3, "skill.txt"), (4, "log.txt")])

    def test_invalid_paths_and_no_op_renames_do_not_establish_a_write(self):
        for call in ("os.replace('same', 'same')", "os.rename('same', 'same')",
                     "os.rename('src', '')", "os.replace('', 'dst')",
                     r"os.replace('src', 'a\x00b')", r"Path('\ud800').write_text('x')",
                     "Path('').write_bytes(b'x')", "Path('.').write_text('x')"):
            with self.subTest(call=call):
                source = "import os\nfrom pathlib import Path\ndef run(): " + call
                facts = analyze({"r.py": source.encode()})
                self.assertEqual(facts["gaps"], ["r.py:3: unresolved or unsupported call"])
                self.assertEqual(facts["effects"], [])
                self.assertEqual(facts["edges"], [])

    def test_move_sources_and_destinations_require_canonical_relative_paths(self):
        for path in ("./skill", "private/../skill", "private//skill", "private/./skill",
                     "/private/skill", "private/skill/", "private/  /skill", "private\\skill",
                     "private\nskill"):
            for method in ("rename", "replace"):
                for src, dst in ((path, "skill"), ("tmp", path)):
                    with self.subTest(method=method, src=src, dst=dst):
                        source = f"import os\ndef run(): os.{method}({src!r}, {dst!r})"
                        facts = analyze({"r.py": source.encode()})
                        self.assertEqual(facts["gaps"], ["r.py:2: unresolved or unsupported call"])
                        self.assertEqual(facts["edges"], [])
        valid = "import os\ndef run(): os.replace('tmp/stage', 'skills/技能.txt')"
        facts = analyze({"r.py": valid.encode()})
        self.assertEqual(facts["gaps"], [])
        self.assertEqual(facts["edges"][0]["resource"], "skills/技能.txt")

    def test_gap_does_not_hide_unrelated_bypass(self):
        facts = analyze({"r.py": b"""from os import rename
def run():
    unresolved()()
    helper()
def helper():
    rename("a", "b")
    other()
"""})
        self.assertEqual([g.split(":")[:2] for g in facts["gaps"]], [["r.py", "3"], ["r.py", "7"]])
        self.assertEqual([(e["src"], e["dst"]) for e in facts["edges"]],
                         [("r.run", "r.helper"), ("r.helper", "os.rename")])

    def test_lexical_shadowing_applies_before_assignment(self):
        for assignment in ("os = other", "del os", "import other as os",
                           "def os(): pass", "for os in items: pass"):
            with self.subTest(assignment=assignment):
                source = ("import os\ndef run():\n    os.rename('a', 'b')\n    "
                          + assignment + "\n    helper()\ndef helper(): pass\n")
                facts = analyze({"r.py": source.encode()})
                self.assertTrue(facts["gaps"])
                self.assertEqual(facts["effects"], [])
                self.assertEqual([e["dst"] for e in facts["edges"]], ["r.helper"])

    def test_shadowing_in_another_scope_does_not_hide_the_known_edge(self):
        source = b"""import os
def run():
    def nested(): os = other
    [None for os in values]
    os.rename("a", "b")
def unsupported(x):
    os = None
"""
        facts = analyze({"r.py": source})
        self.assertEqual(len(facts["gaps"]), 3)
        self.assertEqual(facts["edges"], [dict(src="r.run", dst="os.rename", file="r.py",
                                              line=5, resource="b")])

    def test_module_shadowing(self):
        for declaration in ("def os(): pass", "os = other", "from module import *",
                            "import pathlib as os", "os.rename = other", "import os"):
            with self.subTest(declaration=declaration):
                source = "import os\n" + declaration + "\ndef run(): os.rename('a', 'b')"
                facts = analyze({"r.py": source.encode()})
                self.assertTrue(facts["gaps"])
                self.assertEqual(facts["effects"], [])
        facts = analyze({"r.py": b"import os\ndef run(): os.rename('a','b')", "os.py": b"pass"})
        self.assertTrue(facts["gaps"])
        self.assertEqual(facts["effects"], [])

    def test_cycles_and_self_import_do_not_become_resolved_edges(self):
        files = {
            "a.py": b"from b import save\ndef run(): save()",
            "b.py": b"import a\nimport os\ndef save(): os.replace('a','b')",
            "c.py": b"import c",
            "d.py": b"import a",
        }
        facts = analyze(files)
        self.assertEqual({gap.split(":")[0] for gap in facts["gaps"]}, set(files))
        self.assertEqual([e["dst"] for e in facts["edges"]], ["os.replace"])

    def test_unsupported_syntax_and_unknown_imports(self):
        cases = [
            "from .store import save", "from store import missing", "import store.sub",
            "import external", "from os import remove", "from pathlib import *",
            "@decorator\ndef run(): pass", "class C: pass", "async def run(): pass",
            "def run(x): pass", "def run() -> str: pass", "def run(:",
            "def run(): pass\ndef run(): pass", "def run(): return foo()",
            "def run(): lookup()()", "def run():\n    if condition: foo()",
            "def run(): alias = save", "def run(): import os", "def run(): exec('x')",
            "def __debug__(): pass", "import os as __debug__",
        ]
        for text in cases:
            with self.subTest(text=text):
                facts = analyze({"r.py": text.encode(), "store.py": b"pass"})
                self.assertRegex(facts["gaps"][0], r"^r\.py:[1-9][0-9]*: ")
                self.assertEqual(facts["edges"], [])

    def test_only_literal_terminal_signatures(self):
        for call in ("os.replace(a, 'b')", "os.rename('a')", "os.rename('a','b', **kw)",
                     "P('x').write_bytes('text')", "P('x').write_text(b'bytes')",
                     "P(path).write_text('x')", "P('x').write_text(data)", "P('x').open()",
                     "save('text')", "other.Path('x').write_text('x')"):
            with self.subTest(call=call):
                source = "import os\nfrom pathlib import Path as P\ndef save(): pass\ndef run(): " + call
                facts = analyze({"r.py": source.encode()})
                self.assertTrue(facts["gaps"][0].startswith("r.py:4:"))
                self.assertEqual(facts["edges"], [])
                self.assertEqual(facts["effects"], [])

    def test_no_execution_or_import_of_target(self):
        with TemporaryDirectory() as root:
            marker = Path(root) / "unexpected-write"
            source = f"from pathlib import Path\nPath({str(marker)!r}).write_text('x')\n"
            facts = analyze({"r.py": b"import other", "other.py": source.encode()})
            self.assertFalse(marker.exists())
            self.assertEqual(facts["gaps"], ["other.py:2: unsupported declaration (Expr)"])

    def test_diagnostics_contain_no_source_snippets(self):
        source = b"""import private_module
from os import private_symbol
def private_function(): pass
def private_function(): pass
"""
        facts = analyze({"r.py": source, "bad.py": b"private_literal = ('unfinished'"})
        self.assertEqual(len(facts["gaps"]), 4)
        self.assertNotIn("private", repr(facts["gaps"]))

    def test_invalid_module_names_and_encoding(self):
        for key in ("pkg/worker.py", "worker.txt", "a.b.py", "class.py", "__init__.py"):
            with self.subTest(key=key):
                self.assertTrue(analyze({key: b"pass"})["gaps"])
        for data in (b"\x00", b"\xff", b"# coding: missing-encoding\npass"):
            with self.subTest(data=data):
                self.assertTrue(analyze({"r.py": data})["gaps"])


if __name__ == "__main__":
    unittest.main()
