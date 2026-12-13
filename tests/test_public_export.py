"""ops/public_export.py: the public copy carries no eval answers, fails closed on a leak, never pushes."""
import importlib.util
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
PE = REPO / "ops" / "public_export.py"
spec = importlib.util.spec_from_file_location("public_export", PE)
X = importlib.util.module_from_spec(spec)
spec.loader.exec_module(X)


def run(*args):
    return subprocess.run([sys.executable, str(PE), *map(str, args)], cwd=REPO, capture_output=True, text=True, timeout=900)


def git(cwd, *args):
    return subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True).stdout.strip()


class Rules(unittest.TestCase):
    def test_dirs_globs_and_exceptions(self):
        rules = ["!evals/hard_lib.py", "evals/oracles/", "evals/hard_*.py", "evals/fixtures/h_*/", "EXPORT_REPORT.md"]
        self.assertEqual(X.dropped("evals/oracles/a/b.py", rules), "evals/oracles/")
        self.assertEqual(X.dropped("evals/hard_loop.py", rules), "evals/hard_*.py")
        self.assertIsNone(X.dropped("evals/hard_lib.py", rules))
        self.assertEqual(X.dropped("evals/fixtures/h_build_x/src/a.py", rules), "evals/fixtures/h_*/")
        self.assertIsNone(X.dropped("evals/fixtures/billing/a.py", rules))
        self.assertIsNone(X.dropped("docs/EXPORT_REPORT.md.txt", rules))
        self.assertIsNone(X.dropped("evals/oracles.py", rules))

    def test_the_shipped_rules_drop_the_answers(self):
        rules = X.load_rules()
        for p in ("evals/oracles/h_x/test_oracle.py", "evals/solutions/a/b.py", "evals/CATALOG.md", "EXPORT_REPORT.md",
                  "evals/fuzz/a.json", "evals/hard_loop.py", "evals/fixtures/h_rev_sqli/x.py"):
            self.assertTrue(X.dropped(p, rules), p)
        for p in ("evals/run.py", "evals/cases.py", "evals/hard_lib.py", "evals/fixtures/billing/x.py", "lib/harness.py"):
            self.assertIsNone(X.dropped(p, rules), p)


class Export(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.t = Path(tempfile.mkdtemp(prefix="pubx-")).resolve()
        cls.lic = cls.t / "LICENSE.txt"
        cls.lic.write_text("test licence\n")
        cls.out = cls.t / "public"
        cls.r = run("--ref", "HEAD", "--out", cls.out, "--license-file", cls.lic)

    def test_clean_export(self):
        self.assertEqual(self.r.returncode, 0, self.r.stdout + self.r.stderr)
        self.assertEqual((self.out / "LICENSE").read_text(), "test licence\n")
        self.assertFalse((self.out / "evals" / "oracles").exists())
        self.assertFalse((self.out / "evals" / "solutions").exists())
        self.assertFalse((self.out / "EXPORT_REPORT.md").exists())
        self.assertTrue((self.out / "evals" / "run.py").is_file())
        self.assertEqual(git(self.out, "rev-list", "--count", "HEAD"), "1")          # no private history
        self.assertEqual(git(self.out, "log", "-1", "--format=%an"), "agent-harness")
        self.assertEqual(git(self.out, "remote"), "")                                  # never a remote, never a push
        self.assertEqual(git(self.out, "tag", "--list"), "")                           # HEAD is not a release: no tag

    def test_release_ref_is_tagged_in_the_copy(self):
        clone = self.t / "src"                        # tags are made in a throwaway clone, never in this repo
        subprocess.run(["git", "clone", "-q", "--no-tags", "--depth", "1", f"file://{REPO}", str(clone)], check=True)
        subprocess.run(["git", "-C", str(clone), "-c", "user.name=t", "-c", "user.email=t@example.invalid", "tag", "harness-v7"], check=True)
        out = self.t / "rel"
        r = subprocess.run([sys.executable, str(clone / "ops" / "public_export.py"), "--out", str(out)],
                           cwd=clone, capture_output=True, text=True, timeout=900)          # no --ref: the newest tag
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(git(out, "tag", "--list"), "harness-v7")
        self.assertEqual(git(out, "log", "-1", "--format=%s"), "agent-harness harness-v7")

    def test_into_updates_as_one_commit(self):
        self.assertEqual(self.r.returncode, 0, self.r.stdout)
        clone = self.t / "clone"
        subprocess.run(["git", "clone", "-q", str(self.out), str(clone)], check=True)
        (clone / "stray.txt").write_text("not in the export\n")
        subprocess.run(["git", "-C", str(clone), "add", "stray.txt"], check=True)
        r = run("--ref", "HEAD", "--into", clone, "--license-file", self.lic)
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertFalse((clone / "stray.txt").exists())                               # the export no longer has it
        self.assertTrue((clone / ".git").is_dir())

    def test_deny_term_fails_closed_without_printing_it(self):
        deny = self.t / "deny.txt"
        deny.write_text("frenoclassify-not-a-word\nFreno\n")
        out = self.t / "denied"
        r = run("--ref", "HEAD", "--out", out, "--license-file", self.lic, "--deny-file", deny)
        self.assertEqual(r.returncode, 2, r.stdout)
        self.assertIn("deny term #2", r.stdout)
        self.assertNotIn("Freno", r.stdout.replace("deny term", ""))
        self.assertFalse((out / ".git").exists())                                      # nothing committed


class Refusals(unittest.TestCase):
    def setUp(self):
        self.t = Path(tempfile.mkdtemp(prefix="pubr-")).resolve()

    def test_the_committed_licence_is_the_default(self):
        out = self.t / "o"
        r = run("--ref", "HEAD", "--out", out, "--no-commit")
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertEqual((out / "LICENSE").read_bytes(), (REPO / "LICENSE").read_bytes())
        self.assertIn("Apache License", (out / "LICENSE").read_text())

    def test_never_inside_the_repo_or_over_files(self):
        self.assertEqual(run("--ref", "HEAD", "--out", REPO / "public", "--no-license").returncode, 1)
        busy = self.t / "busy"
        busy.mkdir()
        (busy / "x").write_text("x")
        self.assertEqual(run("--ref", "HEAD", "--out", busy, "--no-license").returncode, 1)
        self.assertEqual(run("--ref", "HEAD", "--into", self.t, "--no-license").returncode, 1)   # not a clone

    def test_unknown_ref(self):
        self.assertEqual(run("--ref", "no-such-tag", "--out", self.t / "o", "--no-license").returncode, 1)


if __name__ == "__main__":
    unittest.main()
