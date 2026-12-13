"""ops/canary.py and the export's canary check: every hidden eval file carries the marker, and a copy that carries it fails.
Canary-shaped strings are built at run time: written out literally here, this file would itself trip the export check."""
import importlib.util
import subprocess
import sys
import tempfile
import unittest
import uuid
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "ops"))


def load(name):
    spec = importlib.util.spec_from_file_location(name, REPO / "ops" / f"{name}.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


C = load("canary")
PE = load("public_export")
PRIVATE = C.GUID_FILE.is_file()        # the public copy has no hidden files, so nothing to stamp there


def fake_line(g=None):
    return C.TEXT.format(g or str(uuid.uuid4()))


class Stamp(unittest.TestCase):
    def test_after_shebang_and_coding_idempotent(self):
        line = fake_line()
        src = "#!/usr/bin/env python3\n# -*- coding: utf-8 -*-\n\"\"\"Doc.\"\"\"\nx = 1\n"
        out = C.stamp_text(src, ".py", line)
        lines = out.splitlines()
        self.assertEqual(lines[:2], src.splitlines()[:2])
        self.assertEqual(lines[2], "# " + line)
        self.assertEqual(C.stamp_text(out, ".py", line), out)
        compile(out, "x.py", "exec")

    def test_plain_module_and_empty_file(self):
        line = fake_line()
        self.assertTrue(C.stamp_text("import os\n", ".py", line).startswith("# " + line + "\n"))
        self.assertEqual(C.stamp_text("", ".py", line), "# " + line + "\n")

    @unittest.skipUnless(PRIVATE, "public copy: no hidden eval files")
    def test_targets_follow_the_export_rules(self):
        rels = {rel for _, rel in C.targets()}
        self.assertTrue(rels, "no hidden file found")
        rules = PE.load_rules()
        for rel in rels:
            self.assertTrue(PE.dropped(rel, rules), rel)
            self.assertFalse(rel.startswith(("evals/fixtures/", "evals/solutions/")), rel)
        self.assertNotIn("evals/hard_lib.py", rels)          # kept in the public copy

    @unittest.skipUnless(PRIVATE, "public copy: no hidden eval files")
    def test_the_repo_is_stamped(self):
        r = subprocess.run([sys.executable, str(REPO / "ops" / "canary.py"), "check"], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)


class ExportCheck(unittest.TestCase):
    def tree(self, files):
        d = Path(tempfile.mkdtemp(prefix="canary-"))
        self.addCleanup(subprocess.run, ["rm", "-rf", str(d)])
        for rel, text in files.items():
            (d / rel).parent.mkdir(parents=True, exist_ok=True)
            (d / rel).write_bytes(text if isinstance(text, bytes) else text.encode())
        return d

    def kinds(self, root, guid=None):
        return [(rel, kind) for rel, _, kind in PE.check(root, [], [], guid)]

    def test_the_guid_anywhere_fails(self):
        g = str(uuid.uuid4())
        root = self.tree({"README.md": "hello\n", "docs/copied.py": f"x = '{g}'\n", "blob.bin": b"\x00\x01" + g.encode()})
        hits = self.kinds(root, g)
        self.assertIn(("docs/copied.py", "eval canary GUID: hidden eval material in the copy"), hits)
        self.assertIn(("blob.bin", "eval canary GUID: hidden eval material in the copy"), hits)
        self.assertFalse([h for h in hits if h[0] == "README.md"])
        self.assertFalse([h for h in hits if g in h[1]], "the GUID is never printed")

    def test_any_canary_line_fails_even_without_the_guid(self):
        root = self.tree({"a.py": "# " + fake_line() + "\n", "b.md": "the eval canary " + "GUID is in ops/canary.py\n"})
        hits = self.kinds(root)
        self.assertIn(("a.py", "an eval canary line: hidden eval material in the copy"), hits)
        self.assertFalse([h for h in hits if h[0] == "b.md"])

    def test_find(self):
        root = self.tree({"x/y.py": "# " + fake_line() + "\n", "z.txt": "nothing\n"})
        self.assertEqual(C.leaks(root), [("x/y.py", 1)])

    def test_head_names_the_same_guid(self):
        g = PE.canary_guid("HEAD")
        if g is None or not PRIVATE:
            self.skipTest("HEAD has no canary yet")
        self.assertEqual(g, C.guid())


if __name__ == "__main__":
    unittest.main()
