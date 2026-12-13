"""ops/check_handoff.py enforces the handoff-protocol rules on a packet, without a model."""
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "ops"))
import check_handoff as H  # noqa: E402

GOOD = """FROM: a2-build | CHAIN: root -> a2-build
TASK: add rate limit to the upload endpoint
DID: api/upload.py, tests/test_upload.py
NEED: a3 audit of the limit values
VERDICT: N/A
"""


class CheckHandoff(unittest.TestCase):
    def test_a_well_formed_packet_passes(self):
        self.assertEqual(H.problems(GOOD), [])

    def test_a_missing_field_is_reported(self):
        self.assertIn("missing or empty field NEED", H.problems(GOOD.replace("NEED: a3 audit of the limit values\n", "")))

    def test_an_invented_verdict_is_reported(self):
        self.assertTrue(any("not one of" in p for p in H.problems(GOOD.replace("VERDICT: N/A", "VERDICT: LGTM"))))

    def test_blocking_from_a_seat_other_than_a3_is_reported(self):
        self.assertTrue(any("only by a3" in p for p in H.problems(GOOD.replace("VERDICT: N/A", "VERDICT: BLOCKING"))))
        a3 = GOOD.replace("FROM: a2-build | CHAIN: root -> a2-build", "FROM: a3-qa-compliance | CHAIN: root -> a3-qa-compliance")
        self.assertEqual(H.problems(a3.replace("VERDICT: N/A", "VERDICT: BLOCKING. pager.py:7 off by one")), [])

    def test_a_chain_deeper_than_two_is_reported(self):
        deep = GOOD.replace("root -> a2-build", "root -> a1 -> researcher -> researcher")
        self.assertTrue(any("hops" in p for p in H.problems(deep)))
        self.assertEqual(H.problems(GOOD.replace("root -> a2-build", "root -> a1 -> researcher")), [])

    def test_did_needs_a_path_or_an_explicit_nothing_written(self):
        vague = GOOD.replace("DID: api/upload.py, tests/test_upload.py", "DID: made the changes")
        self.assertTrue(any("DID" in p for p in H.problems(vague)))
        self.assertEqual(H.problems(GOOD.replace("DID: api/upload.py, tests/test_upload.py", "DID: reviewed only, nothing written")), [])

    def test_cli_exit_codes(self):
        run = lambda text: subprocess.run([sys.executable, str(ROOT / "ops" / "check_handoff.py"), "-"], input=text, capture_output=True, text=True)  # noqa: E731
        self.assertEqual(run(GOOD).returncode, 0)
        bad = run(GOOD.replace("VERDICT: N/A", "VERDICT: SHIP IT"))
        self.assertEqual(bad.returncode, 1)
        self.assertIn("-: VERDICT", bad.stdout)


if __name__ == "__main__":
    unittest.main()
