"""A2.6: the ledger ends with at least what a paid session reported, whatever its status. Normal end: the settlement at the reported cost. Error, kill or
timeout: max(cap, reported cost) when that cost is finite; no readable cost: the reservation stands at its cap. A settlement larger than its
reservation counts in full, and the weekly gate sees it on the next call.
  python3 -B -m unittest ~/.agents/auditor/tests/test_executor_overspend.py"""
import json
import os
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import exec_fakes as X  # noqa: E402
import executor as E  # noqa: E402
from test_executor_a2 import B  # noqa: E402


class SettleSession(B):
    def booked(self, ex, ph):
        return [r for r in X.loop_rows() if r["phase"] == ph]

    def test_an_error_with_a_reported_cost_above_the_cap_ends_booked_at_the_reported_cost(self):
        ex = self.ex()
        ph = ex.reserve("executor-probe", "m", 0.20)
        ex.settle_session(ph, "executor-probe", "m", 0.1796, 0.20 - 0.15, "claude error", 3.0)  # cap 0.05 here: the cost went over it
        self.assertEqual([(r["kind"], r["usd"], r["status"]) for r in self.booked(ex, ph)], [("reserve", 0.2, "reserved"), ("settle", 0.1796, "error")])
        # a settlement smaller than its reservation replaces it; one larger than it counts in full (no min against the cap anywhere)
        ex2 = self.ex()
        ph2 = ex2.reserve("executor-probe", "m", 0.05)
        ex2.settle_session(ph2, "executor-probe", "m", 0.1796, 0.05, "claude error", 3.0)
        self.assertEqual(ex2.week_spend(), (round(0.1796 + 0.1796, 4), 0))  # both phases, each at what it reported (the first was reserved at 0.20, settled at 0.1796)

    def test_an_error_below_the_cap_or_with_no_cost_stays_at_the_cap(self):
        for name, usd in (("below the cap", 0.03), ("at the cap", 0.05), ("no cost", None), ("nan", float("nan")), ("inf", float("inf")), ("zero", 0.0)):
            with self.subTest(name):
                ex = self.ex()
                before = ex.week_spend()[0]
                ph = ex.reserve("executor-probe", "m", 0.05)
                ex.settle_session(ph, "executor-probe", "m", usd, 0.05, "timeout", 1.0)
                self.assertEqual([r["kind"] for r in self.booked(ex, ph)], ["reserve"])
                self.assertEqual(round(ex.week_spend()[0] - before, 4), 0.05)

    def test_a_normal_end_settles_at_the_reported_cost_whatever_it_is(self):
        for usd in (0.01, 0.05, 0.31):
            with self.subTest(usd):
                ex = self.ex()
                before = ex.week_spend()[0]
                ph = ex.reserve("executor-probe", "m", 0.05)
                ex.settle_session(ph, "executor-probe", "m", usd, 0.05, None, 1.0)
                self.assertEqual(round(ex.week_spend()[0] - before, 4), usd)

    def test_the_weekly_gate_sees_the_overspend_on_the_next_gate_call(self):
        self.cfg(loop_usd_per_week=1.0)
        ex = self.ex()
        ex.on_ac = lambda: True
        ex.gate(spend=True)  # open
        ph = ex.reserve("executor-probe", "m", 0.05)
        ex.settle_session(ph, "executor-probe", "m", 1.2, 0.05, "claude error", 1.0)
        self.assertEqual(ex.week_spend(), (1.2, 0))
        with self.assertRaises(E.Stop) as c:
            ex.gate(spend=True)
        self.assertIn("weekly loop spend", str(c.exception))
        self.assertEqual(ex.spend_left(), 0.0)

    def test_replaying_the_settlement_never_lowers_the_total(self):
        ex = self.ex()
        ph = ex.reserve("executor-probe", "m", 0.05)
        ex.settle_session(ph, "executor-probe", "m", 0.18, 0.05, "claude error", 1.0)
        total = ex.week_spend()[0]
        f = next(Path(os.environ["EXECUTOR_LEDGER_DIR"]).glob("ledger-*.jsonl"))
        lines = f.read_text().splitlines(keepends=True)
        f.write_text("".join(lines) + lines[-1])  # a byte copy of the sealed settlement
        spent, bad = self.ex().week_spend()
        self.assertTrue(bad >= 1 and self.ex().spend_left() == 0.0)  # a copied row breaks the chain: the week reads as spent
        self.assertGreaterEqual(max(spent, 25.0 if bad else 0.0), total)
        f.write_text("".join(lines))
        again = self.ex()
        again.settle_session(ph, "executor-probe", "m", 0.18, 0.05, "claude error", 1.0)  # a second settlement of the same phase through the API
        self.assertGreaterEqual(again.week_spend()[0], total)

    def test_a_builder_session_that_errors_above_its_cap_is_booked_at_its_reported_cost(self):
        self.pattern()
        self.ex(builder=lambda w, pr, m, cap: (cap + 3.0, "claude error")).cycle()
        rows = [r for r in X.loop_rows() if r["purpose"] == "executor-builder"]
        self.assertEqual([r["kind"] for r in rows], ["reserve", "settle"])
        self.assertEqual(rows[1]["usd"], round(rows[0]["usd"] + 3.0, 5))
        self.assertGreaterEqual(X.loop_spend("executor-builder"), rows[0]["usd"] + 3.0 - 1e-6)

    def test_a_builder_that_errors_below_its_cap_or_with_no_cost_keeps_the_reservation(self):
        self.pattern()
        self.ex(builder=lambda w, pr, m, cap: (0.01, "claude error")).cycle()
        self.assertEqual([r["kind"] for r in X.loop_rows() if r["purpose"] == "executor-builder"], ["reserve"])

    def test_an_experiment_that_reports_more_than_its_cap_is_booked_at_what_it_reported(self):
        ex = self.ex()
        ph = ex.reserve("experiment-executor", "mixed", 2.0)
        ex._settle_exp(ph, {"rc": 0, "result": {"spend_usd": 3.5}, "reported": 3.5}, 0.0, 2.0)
        self.assertEqual(X.loop_spend("experiment-executor"), 3.5)
        ph = ex.reserve("experiment-executor", "mixed", 2.0)
        ex._settle_exp(ph, {"rc": 1, "reported": 0.7}, 0.0, 2.0)  # below the cap, no valid cost: stays at the cap
        ex._settle_exp(ph, {"rc": 1}, 0.0, 2.0)
        self.assertEqual(X.loop_spend("experiment-executor"), 5.5)

    def test_a_probe_session_that_errors_above_its_cap_is_booked_at_the_reported_cost(self):
        def session(work, argv, usd, root=None, **kw):
            return {"usd": 0.1796, "error": "claude error", "result": {"is_error": True, "total_cost_usd": 0.1796}}
        ex = self.ex()
        ex.on_ac = lambda: True
        with mock.patch.object(E, "claude_session", session), mock.patch.object(E, "cli_missing_flags", lambda *a, **k: []), mock.patch.object(E, "PROBE_USD_MAX", 0.05):
            E.probe_sandbox(ex, out=lambda s: None, model="haiku")
        rows = [r for r in X.loop_rows() if r["purpose"] == "executor-probe"]
        self.assertEqual([(r["kind"], r["usd"]) for r in rows], [("reserve", 0.05), ("settle", 0.1796)])


if __name__ == "__main__":
    unittest.main()
