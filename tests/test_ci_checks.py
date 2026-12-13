"""The two model-free CI checks: the tracked-file credential scan and the export completeness report."""
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "ops"))
import check_export  # noqa: E402
import scan_tracked  # noqa: E402

# Built at runtime so this file never holds a credential-shaped literal itself.
FAKE = "ghp_" + "A1b2C3d4" * 5


def repo(files):
    d = Path(tempfile.mkdtemp())
    subprocess.run(["git", "init", "-q", str(d)], check=True)
    for rel, text in files.items():
        (d / rel).parent.mkdir(parents=True, exist_ok=True)
        (d / rel).write_text(text)
    subprocess.run(["git", "-C", str(d), "add", "-A"], check=True)
    return d


class ScanTracked(unittest.TestCase):
    def test_a_tracked_token_is_reported_by_kind_and_line_never_by_value(self):
        d = repo({"a.txt": "ok\ntoken here " + FAKE + "\n"})
        self.assertEqual(scan_tracked.hits(d), [("a.txt", 2, "github-token")])

    def test_an_untracked_file_is_not_scanned(self):
        d = repo({"a.txt": "clean\n"})
        (d / "b.txt").write_text(FAKE)
        self.assertEqual(scan_tracked.hits(d), [])

    def test_the_allowlist_covers_only_its_path_and_its_kind(self):
        d = repo({"ops/scan_allow.txt": "fixtures/* github-token\n",
                  "fixtures/x.txt": FAKE + "\n",
                  "src/y.txt": FAKE + "\n"})
        self.assertEqual(scan_tracked.hits(d), [("src/y.txt", 1, "github-token")])

    def test_this_repository_is_clean(self):
        self.assertEqual(scan_tracked.hits(), [])


class CheckExport(unittest.TestCase):
    def test_an_import_with_no_tracked_module_is_reported(self):
        d = repo({"pkg/a.py": "import json\nimport b\nimport ghost\n", "pkg/b.py": ""})
        self.assertEqual(check_export.missing(d), {"ghost": {"pkg/a.py"}})


if __name__ == "__main__":
    unittest.main()
