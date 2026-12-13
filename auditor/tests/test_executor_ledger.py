"""The probe's bookings follow EXECUTOR_LEDGER_DIR on the write side too, into the loop's OWN ledger (A2.6): a reservation row before the session and a
settlement row after it, both sealed. Before this test existed, the subprocess probe tests read the weekly spend from the temp ledger but booked every
fake session into the real one (1,504 rows in one day of test and mutation runs). Temp home, fake CLI, no model call."""
import json
import unittest

import test_executor_r2 as R
import exec_fakes as X


class ProbeLedger(R.B):
    fake_claude = R.H3.fake_claude
    probe = R.H3.probe

    def booked(self):
        return X.loop_rows()

    def test_every_probe_session_is_booked_in_the_redirected_ledger(self):
        r, rows, calls = self.probe()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        got = [x for x in self.booked() if x.get("purpose") == "executor-probe"]
        self.assertEqual([x["kind"] for x in got], ["reserve", "settle", "reserve", "settle"], got)  # two sessions (A2.23: the restricted leg and the open leg): each its reservation, then its settlement, in the temp ledger
        self.assertTrue(all({"ts", "phase", "kind", "purpose", "model", "usd", "status", "mac"} <= set(x) for x in got))
        self.assertTrue(all(isinstance(x["usd"], float) and 0 <= x["usd"] <= 0.20 for x in got), got)
        self.assertEqual(self.bud.rows, [])  # the decision layer's ledger is read-only for the executor

    def test_an_escape_run_is_booked_there_too(self):
        r, rows, _ = self.probe(FAKE_ESCAPE="1", FAKE_DENY="0")
        self.assertTrue([x for x in self.booked() if x.get("purpose") == "executor-probe"])


if __name__ == "__main__":
    unittest.main()
