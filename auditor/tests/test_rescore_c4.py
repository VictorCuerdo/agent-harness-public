"""Candidate 4 follow-up: a saved run that run.py --rescore did not grade under the grader leaf (NOT GRADED) is neither a pass nor a fail for the
executor's rescore invariance. Not graded by both graders: skipped, not a flip and not a shape difference. Graded by one grader only: the candidate is
not shown invariant (fail-safe), with that reason.
  python3 -B -m unittest discover -s ~/.agents/auditor/tests -p 'test_rescore_c4.py'"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import exec_fakes  # noqa: E402,F401 - first: puts the auditor dir on sys.path
import executor as E  # noqa: E402
from test_executor import Base  # noqa: E402

OUT = """| case | account | ok | notes |
|---|---|---|---|
| a.case | personal | PASS | ok |
| u.case | personal | NOT GRADED | check kind untrusted: no selftest fixture proves this check |
| b.case | personal | FAIL | no |

**rescored 1/2 passed** (model/topology checks and the runner oracle guard are not re-applied)
not graded under the leaf: 1 (their check kind is not inspect or observe; see check_kinds.py --report)
"""


class NotGraded(Base):
    def test_the_rescore_parse_keeps_a_not_graded_row_as_none(self):
        ev = E.Evals(self.home, run=lambda argv, timeout, cwd=None: (0, OUT))
        self.assertEqual(ev.rescore(ev.dir, "r1"), [("a.case", "personal", True), ("u.case", "personal", None), ("b.case", "personal", False)])

    def flips(self, live, fixed):
        self.ev.rescores = {"r1": (live, fixed)}
        return self.ex().rescore_flips("/elsewhere", "hard.demo_case", "false_fail")

    def test_not_graded_by_both_is_skipped(self):
        n, why = self.flips([("hard.demo_case", "personal", False), ("u.case", "personal", None)],
                            [("hard.demo_case", "personal", True), ("u.case", "personal", None)])
        self.assertEqual((n, why), (1, None))

    def test_graded_by_one_grader_only_is_not_invariance(self):
        for live, fixed in ((None, True), (False, None), (None, False)):
            with self.subTest(live=live, fixed=fixed):
                n, why = self.flips([("hard.demo_case", "personal", False), ("u.case", "personal", live)],
                                    [("hard.demo_case", "personal", True), ("u.case", "personal", fixed)])
                self.assertEqual(why, "rescore of u.case (personal) is graded by one grader only")

    def test_the_faulted_case_not_graded_on_both_sides_is_no_flip(self):
        n, why = self.flips([("hard.demo_case", "personal", None)], [("hard.demo_case", "personal", None)])
        self.assertEqual((n, why), (0, "rescore flips no saved run of the faulted case"))


if __name__ == "__main__":
    unittest.main()
