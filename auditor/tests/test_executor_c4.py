"""Candidate 4 (Amendment A2.29): an experiment whose guard sets do not fit the cap is a distinguishable outcome, never a reject. It leaves the proposal
open, writes no hypothesis-ledger row, is reported with its numbers, and the cycle goes on to its next candidate. No builder session is paid before the
pre-check runs. The rule for a run that started and reached its ceiling is unchanged (test_executor.TextCandidate covers it).
  python3 -B -m unittest discover -s ~/.agents/auditor/tests -p 'test_executor_c4.py'"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import exec_fakes as X  # noqa: E402
import executor as E  # noqa: E402
import gates  # noqa: E402
from test_executor import Base  # noqa: E402


class Unaffordable(Base):
    def test_text_candidate_is_prechecked_before_any_builder_session_and_stays_open(self):
        self.ev.reserve = 40.0  # the guard sets alone cost more than any cap (experiment_usd_max is 8)
        p = self.pattern()
        rc = self.ex().cycle()
        self.assertEqual(rc, E.OK, self.out)
        self.assertEqual(self.builder.prompts, [])  # nothing paid before the pre-check
        self.assertEqual(self.ev.specs, [])  # no experiment started
        self.assertEqual(len(self.ev.prechecks), 1)
        q = self.prop(p["id"])
        self.assertEqual(q["state"], "pending")  # open
        self.assertNotIn(q.get("route"), ("ceo",))
        self.assertEqual(gates.hyp_rows(self.ctx), [])  # no hypothesis-ledger row
        self.assertFalse(gates.hyp_blocked(self.ctx, q))
        self.assertIn("$40.0", q["note"])
        self.assertTrue(any("$40.0" in o and "no hypothesis row" in o for o in self.out), self.out)
        st = E.status(self.ex())
        self.assertIn("not run, open", st)
        self.assertIn(p["id"], st)
        self.assertEqual(X.loop_rows(), [])  # no spend reserved

    def test_the_cycle_goes_on_to_its_next_candidate(self):
        self.ev.reserve = 40.0
        p1 = self.pattern()
        p2 = self.pattern()
        self.ex().cycle()
        self.assertEqual(sorted(s["id"].rsplit("-precheck", 1)[0] for s in self.ev.prechecks), sorted([p1["id"], p2["id"]]))  # both in the same cycle
        self.assertEqual(self.builder.prompts, [])
        n = len(self.ev.prechecks)
        self.ex().cycle()  # nothing changed: neither is retried while the cap cannot hold its reserve
        self.assertEqual(len(self.ev.prechecks), n)

    def test_it_is_retried_when_the_cap_can_hold_it(self):
        self.ev.reserve = 40.0
        p = self.pattern()
        self.ex().cycle()
        self.ev.reserve = 1.0
        ex = self.ex()
        s = ex.state()
        s["props"][p["id"]]["unaffordable"]["reserve_usd"] = 1.0  # the cap rose (a new week, or the owner raised it): the recorded reserve now fits
        ex.save(s)
        ex.cycle()
        self.assertEqual(self.prop(p["id"])["state"], "applied")
        self.assertEqual(len(self.builder.prompts), 1)
        self.assertNotIn("unaffordable", ex.state()["props"][p["id"]])

    def test_an_accepted_proposal_whose_cap_shrank_returns_to_pending_holding_no_slot(self):
        p = self.pattern()
        ex = self.ex()
        ex.run_experiment = lambda p, c: E.OK  # stop after acceptance to shrink the cap in between
        ex.cycle()
        self.assertEqual(self.prop(p["id"])["state"], "accepted")
        self.ev.reserve = 40.0
        self.ex().cycle()
        q = self.prop(p["id"])
        self.assertEqual((q["route"], q["state"]), ("auto", "pending"))
        self.assertEqual(gates.auto_capacity(self.ctx, gates.load_proposals(self.ctx))["in_flight"], 0)
        self.assertIsNone(self.halt(), self.out)  # never handed to apply
        self.assertNotIn("apply", [c[0] for c in self.ff.calls])
        self.assertEqual(gates.hyp_rows(self.ctx), [])
        self.assertEqual(self.ev.specs, [])

    def test_an_unaffordable_result_from_the_child_is_not_ledgered(self):
        self.ev.exp = lambda s: {**X.result(s, "unaffordable", "inconclusive", 0.0, ["unaffordable: the guard sets alone cost about 40.00 USD"]),
                                 "unaffordable": {"reserve_usd": 40.0, "usd_max": s["usd_max"], "holdout_units": 4, "critical_units": 3, "repeats": 3}}
        p = self.pattern()
        self.ex().cycle()
        q = self.prop(p["id"])
        self.assertEqual((q["route"], q["state"]), ("auto", "pending"))
        self.assertEqual(gates.hyp_rows(self.ctx), [])

    def test_a_run_that_started_and_reached_its_ceiling_is_still_rejected(self):
        self.ev.exp = lambda s: X.result(s, "reject", "inconclusive", s["usd_max"], ["spend ceiling reached after 3 pairs"])
        p = self.pattern()
        self.ex().cycle()
        self.assertEqual(self.prop(p["id"])["state"], "rejected_experiment")
        self.assertEqual([r["state"] for r in gates.hyp_rows(self.ctx)], ["rejected_experiment"])


if __name__ == "__main__":
    unittest.main()
