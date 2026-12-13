"""One vocabulary: every category the design evals grade against is defined in the a14 rubric annex.

Skips when the rubric or the eval module is not installed (for example in a partial export)."""
import json
import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
RUBRIC = ROOT / "seat-annex" / "a14-design-evaluator.rubric.md"
EVALS = ROOT / "evals"
MANIFEST = ROOT / "evals" / "oracles" / "l2_design_slop" / "slop.manifest.json"


def rubric_vocabulary():
    return set(re.findall(r"^- ([a-z0-9-]+) — ", RUBRIC.read_text(encoding="utf-8"), re.M))


@unittest.skipUnless(RUBRIC.is_file(), "a14 rubric annex not installed")
class Vocabulary(unittest.TestCase):
    def test_planted_categories_are_defined_in_the_rubric(self):
        planted = {d["category"] for d in json.loads(MANIFEST.read_text(encoding="utf-8"))["defects"]}
        self.assertEqual(sorted(planted - rubric_vocabulary()), [])

    @unittest.skipUnless((EVALS / "l2_design.py").is_file(), "l2_design eval module not installed")
    def test_eval_taxonomy_is_a_subset_of_the_rubric(self):
        sys.path.insert(0, str(EVALS))
        try:
            import l2_design
        finally:
            sys.path.remove(str(EVALS))
        self.assertEqual(sorted(set(l2_design.TAXONOMY) - rubric_vocabulary()), [])

    def test_rubric_entries_are_unique(self):
        names = re.findall(r"^- ([a-z0-9-]+) — ", RUBRIC.read_text(encoding="utf-8"), re.M)
        self.assertEqual(len(names), len(set(names)))


if __name__ == "__main__":
    unittest.main()
