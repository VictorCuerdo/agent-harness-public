"""A2.12 (approved by the owner 2026-11-30): the guard sets (holdout, critical) run GUARD_REPEATS times on each arm whatever the target's repeat count, each unit
judged pass^3; for an `agent:` or `annex:` patch they are the cases that reach the patched seat, every other critical case is recorded "not reachable by this
patch" with its evidence (no evidence = reachable); the guard cost is computed before the first session and an experiment that cannot afford it is inconclusive
with the numbers. Every other kind of component is unchanged. Stdlib only, no model call."""
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import experiment as X  # noqa: E402
from test_experiment import Fake  # noqa: E402
from test_experiment_r2 import Base  # noqa: E402

SEAT = "a13-test-engineering"


def save_run(runs, case, acct, tag, spawns=()):
    d = Path(runs) / "2026-11-28T000000Z" / f"{case}__{acct}__{tag}"
    d.mkdir(parents=True)
    (d / "wd.tools.json").write_text(json.dumps([{"name": "Agent", "id": "t", "input": {"subagent_type": s}} for s in spawns] + [{"name": "Bash", "input": {"command": "ls"}}]))


class Guard(Base):
    def setUp(self):
        super().setUp()
        mk = lambda i, agent, crit=False, tier="core": {"id": i, "tier": tier, "accounts": {"personal": agent}, "critical": crit}  # noqa: E731
        self.cases = ([mk(f"c{i}", SEAT if i < 4 else "a2-builder") for i in range(8)]
                      + [mk("k_own", SEAT, True), mk("k_other", "a2-builder", True), mk("k_spawn", None, True), mk("k_thin", "a2-builder", True), mk("k_none", None, True)]
                      + [mk(f"h{i}", SEAT, tier="holdout") for i in range(4)] + [mk("h_other", "a2-builder", tier="holdout")])
        self.hist = [{"case": c["id"], "account": "personal", "version": "v", "ok": k < 3 or c["critical"], "cost": 0.1, "ts": "2026-11-01T00:00:00Z"}
                     for c in self.cases if c["tier"] != "holdout" for k in range(5)]  # critical cases pass 5/5: they are guard units only, never in the decision band
        self.runs = self.p / "runs"
        for case, spawns in (("k_other", ()), ("k_spawn", (SEAT,)), ("h_other", ())):
            for n in range(3):
                save_run(self.runs, case, "personal", f"{case[:3]}{n:05d}", spawns)
        for n in range(2):  # too few traced runs to prove anything
            save_run(self.runs, "k_thin", "personal", f"thn{n:05d}")
        self.PATCH = {"kind": "edit", "overlay": {"patch": {"component": f"agent:{SEAT}", "text": "t"}}, "target_cases": [f"c{i}" for i in range(6)], "repeats": 5}

    def run_it(self, spec=None, fake=None, **kw):
        fake = fake or Fake()
        return fake, self.go(spec or self.PATCH, fake, trace_dir=self.runs, **kw)

    def test_an_agent_patch_guards_the_cases_that_reach_the_seat_and_records_the_rest_with_evidence(self):
        fake, res = self.run_it()
        crit = {c for c, _ in map(tuple, res["guard"]["critical_units"])}
        self.assertEqual(crit, {"k_own", "k_spawn", "k_thin", "k_none"})  # own agent; a traced spawn; thin evidence and no evidence both count as reachable
        gone = {x["case"]: x for x in res["guard"]["not_reachable"]}
        self.assertEqual(set(gone), {"k_other"})
        self.assertEqual(gone["k_other"]["reason"], "not reachable by this patch")
        self.assertIn("3 saved traced run(s)", gone["k_other"]["evidence"])
        self.assertIn(SEAT, gone["k_other"]["evidence"])
        self.assertEqual((res["guard"]["holdout_units"], res["guard"]["holdout_not_reachable"]), (4, 1))
        self.assertNotIn("h_other", json.dumps(res), "holdout ids never reach a result")
        self.assertNotIn(("k_other", "base"), fake.calls)
        self.assertNotIn(("h_other", "base"), fake.calls)

    def test_the_guard_units_run_three_times_per_arm_whatever_the_target_repeats(self):
        for repeats in (2, 5):
            with self.subTest(repeats):
                fake, res = self.run_it({**self.PATCH, "repeats": repeats})
                for unit in ("k_own", "k_spawn", "h0", "h3"):
                    for arm in ("base", "cand"):
                        self.assertEqual(fake.calls.count((unit, arm)), 3, (unit, arm))
                self.assertEqual(fake.calls.count(("c0", "base")), repeats)  # a target keeps its own repeat count
                self.assertEqual((res["guard"]["repeats"], res["guard"]["judged"]), (3, "pass^3"))

    def test_the_cost_is_computed_before_the_first_session_and_a_budget_that_cannot_afford_it_is_inconclusive(self):
        fake, res = self.run_it({**self.PATCH, "usd_max": 2.0})
        self.assertEqual(fake.calls, [])
        self.assertEqual((res["verdict"], res["decision"], res["spend_usd"]), ("inconclusive", "unaffordable", 0.0))  # A2.29 changed this expectation (was "reject")
        why = " ".join(res["reasons"])
        self.assertIn("the guard sets alone cost about", why)
        self.assertIn("usd_max is 2.0", why)
        self.assertRegex(why, r"4 critical units")  # k_own, k_spawn, k_thin, k_none: the numbers the owner can act on
        self.assertRegex(why, r"4 holdout")

    def test_a_regression_on_a_reachable_critical_case_still_rejects_and_one_on_a_dropped_case_never_runs(self):
        fake, res = self.run_it(fake=Fake({("k_own", "cand"): [True, True, False]}))
        self.assertTrue(res["critical"]["regressed"])
        self.assertEqual(res["decision"], "reject")
        self.assertIn("critical set regressed", res["reasons"])
        fake, res = self.run_it(fake=Fake({("k_other", "cand"): [False]}))
        self.assertEqual((res["critical"]["regressed"], fake.calls.count(("k_other", "cand"))), (False, 0))

    def test_a_holdout_unit_that_loses_pass3_regresses_the_holdout(self):
        fake, res = self.run_it(fake=Fake({("h1", "cand"): [True, False, True]}))
        self.assertTrue(res["holdout"]["regressed"])
        self.assertIn("holdout regressed", res["reasons"])

    def test_pass3_judging(self):
        row = lambda c, ok: {"case": c, "account": "a", "ok": ok}  # noqa: E731
        all3 = [row("x", True)] * 3
        self.assertTrue(X.guard_regressed(all3, [row("x", True), row("x", True), row("x", False)]))
        self.assertFalse(X.guard_regressed(all3, all3))
        self.assertFalse(X.guard_regressed([row("x", True), row("x", False), row("x", True)], [row("x", False)] * 3), "a baseline that is not pass^3 cannot regress")
        self.assertTrue(X.guard_regressed(all3, [row("x", True)] * 2), "a candidate with fewer than three runs does not show pass^3: not shown, so a regression")
        self.assertFalse(X.guard_regressed(all3, [row("y", False)] * 3), "units are matched by case and account")

    def test_other_component_kinds_keep_every_guard_case(self):
        for spec in ({**self.PATCH, "overlay": {"patch": {"component": "skill:s", "text": "t"}}}, {"kind": "ablate", "overlay": "ablate:skill:s"}):
            with self.subTest(spec["kind"]):
                fake, res = self.run_it(spec)
                self.assertEqual({c for c, _ in map(tuple, res["guard"]["critical_units"])}, {"k_own", "k_other", "k_spawn", "k_thin", "k_none"})
                self.assertEqual((res["guard"]["not_reachable"], res["guard"]["holdout_not_reachable"]), ([], 0))
                for unit in ("k_other", "h_other"):
                    self.assertEqual(fake.calls.count((unit, "cand")), 3)

    def test_an_annex_patch_reaches_the_agents_that_mention_it(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        cfg = Path(tmp.name)
        (cfg / "agents").mkdir()
        (cfg / "agents" / "a2-builder.md").write_text("---\nname: a2-builder\n---\nread ~/.agents/seat-annex/a2-builder.ui.md first\n")
        (cfg / "agents" / "a1.md").write_text("---\nname: a1\n---\nno annex here\n")
        import run
        old = run.ACCOUNTS["personal"]["dir"]
        run.ACCOUNTS["personal"]["dir"] = str(cfg)
        self.addCleanup(run.ACCOUNTS["personal"].__setitem__, "dir", old)
        names = X.seat_names({"type": "patch", "component": "annex:a2-builder.ui.md"}, ["personal"])
        self.assertEqual(names, {"personal": {"a2-builder"}})
        self.assertIsNone(X.seat_names({"type": "patch", "component": "skill:s"}, ["personal"]))
        self.assertIsNone(X.seat_names({"type": "seat", "label": "a13=sonnet"}, ["personal"]))
        self.assertEqual(X.seat_names({"type": "ablate", "component": f"agent:{SEAT}"}, ["personal"]), {"personal": {SEAT}})

    def test_trace_evidence_counts_runs_and_spawns(self):
        ev = X.trace_evidence(self.runs)
        self.assertEqual(ev[("k_spawn", "personal")], ({SEAT}, 3))
        self.assertEqual(ev[("k_thin", "personal")], (set(), 2))
        self.assertEqual(X.trace_evidence(self.p / "nothing"), {})


if __name__ == "__main__":
    unittest.main()
