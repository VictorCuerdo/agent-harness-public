"""The frozen judge (judge.py): internal by default, external only at the pinned commit with no local edits, fail closed otherwise."""
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import judge  # noqa: E402


def git(d, *a):
    return subprocess.run(["git", "-C", str(d), *a], check=True, capture_output=True, text=True).stdout.strip()


def make_judge():
    d = Path(tempfile.mkdtemp(prefix="judge-"))
    git(d, "init", "-q")
    git(d, "config", "user.email", "t@example.invalid")
    git(d, "config", "user.name", "t")
    (d / "critical.json").write_text(json.dumps({"version": 1, "ids": ["freno.classify"]}))
    (d / "holdout.seed").write_text("judge-seed\n")
    git(d, "add", "-A")
    git(d, "commit", "-q", "-m", "judge v1")
    return d, git(d, "rev-parse", "HEAD")


class Judge(unittest.TestCase):
    def setUp(self):
        judge._CACHE.clear()

    def test_no_block_is_the_internal_judge(self):
        r = judge.resolve({})
        self.assertEqual((r["source"], r["commit"], r["required"]), ("internal", None, False))
        self.assertEqual(judge.critical_path({}), judge.INTERNAL_CRITICAL)
        self.assertEqual(judge.seed_path({}), judge.INTERNAL_SEED)

    def test_required_without_a_block_stays_internal_and_says_required(self):
        r = judge.resolve({"judge": {"required": True}})
        self.assertEqual((r["source"], r["required"]), ("internal", True))

    def test_external_at_the_pinned_commit_is_used(self):
        d, sha = make_judge()
        cfg = {"judge": {"dir": str(d), "commit": sha, "required": True}}
        r = judge.resolve(cfg)
        self.assertEqual((r["source"], r["commit"], r["required"]), ("external", sha, True))
        self.assertEqual(judge.critical_path(cfg), d / "critical.json")
        self.assertEqual(judge.seed_path(cfg), d / "holdout.seed")

    def test_a_checkout_at_another_commit_is_refused(self):
        d, sha = make_judge()
        (d / "critical.json").write_text(json.dumps({"version": 1, "ids": ["freno.classify", "x"]}))
        git(d, "commit", "-q", "-am", "moved")
        with self.assertRaises(judge.JudgeError):
            judge.resolve({"judge": {"dir": str(d), "commit": sha}})

    def test_a_local_edit_is_refused(self):
        d, sha = make_judge()
        (d / "critical.json").write_text(json.dumps({"version": 1, "ids": []}))
        with self.assertRaises(judge.JudgeError):
            judge.resolve({"judge": {"dir": str(d), "commit": sha}})

    def test_an_untracked_file_is_refused(self):
        d, sha = make_judge()
        (d / "extra_case.json").write_text("{}")
        with self.assertRaises(judge.JudgeError):
            judge.resolve({"judge": {"dir": str(d), "commit": sha}})

    def test_a_short_or_missing_pin_is_refused(self):
        d, sha = make_judge()
        for pin in ("", sha[:12], "z" * 40):
            with self.subTest(pin=pin), self.assertRaises(judge.JudgeError):
                judge._CACHE.clear()
                judge.resolve({"judge": {"dir": str(d), "commit": pin}})

    def test_a_missing_directory_is_refused(self):
        with self.assertRaises(judge.JudgeError):
            judge.resolve({"judge": {"dir": "/nonexistent/judge-dir", "commit": "a" * 40}})


if __name__ == "__main__":
    unittest.main()
