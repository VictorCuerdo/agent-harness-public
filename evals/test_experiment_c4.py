"""Candidate 4: A2.29 (an unaffordable guard set is its own outcome, decided before any session, and the pre-check runs alone) and the A2.32 lows of the
experiment (a run cut short is not evidence that a case never spawns a seat; critical_n does not count units recorded as not reachable; a case whose own
agent is the patched seat is guarded whatever its traces show). Stdlib only, no model call."""
import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import experiment as X  # noqa: E402
from test_experiment_a212 import SEAT, Guard, save_run  # noqa: E402


def cut(runs, case, acct, tag, error="timeout", subtype=None):
    """A saved run whose own record says it did not finish (the runner writes wd.meta.json beside the trace)."""
    save_run(runs, case, acct, tag)
    d = Path(runs) / "2026-11-28T000000Z" / f"{case}__{acct}__{tag}"
    (d / "wd.meta.json").write_text(json.dumps({"account": acct, "error": error, "subtype": subtype}))


class Unaffordable(Guard):
    def seams(self):
        return dict(cases=self.cases, history=self.hist, faults=self.p / "none.jsonl", accounts_available=["personal"], trace_dir=self.runs)

    def test_the_precheck_alone_gives_the_numbers_and_starts_nothing(self):
        spec = {"id": "e1", "usd_max": 2.0, "seed": 1, **self.PATCH}
        n = X.precheck(spec, **self.seams())
        self.assertEqual((n["affordable"], n["holdout_units"], n["critical_units"], n["repeats"], n["arms"], n["usd_max"]), (False, 4, 4, 3, 2, 2.0))
        fake, res = self.run_it({**self.PATCH, "usd_max": 2.0})
        self.assertEqual(fake.calls, [])
        self.assertEqual(res["unaffordable"]["reserve_usd"], n["reserve_usd"])  # the same computation as the run's
        self.assertTrue(X.precheck({**spec, "usd_max": 50}, **self.seams())["affordable"])

    def test_an_unaffordable_run_is_its_own_decision_with_its_numbers(self):
        fake, res = self.run_it({**self.PATCH, "usd_max": 2.0})
        self.assertEqual((res["decision"], res["verdict"], res["spend_usd"], res["pairs"]), (X.UNAFFORDABLE, "inconclusive", 0.0, 0))
        self.assertNotEqual(res["decision"], "reject")
        self.assertEqual({k: res["unaffordable"][k] for k in ("usd_max", "holdout_units", "critical_units", "repeats")}, {"usd_max": 2.0, "holdout_units": 4,
                                                                                                                       "critical_units": 4, "repeats": 3})
        self.assertEqual(json.loads((self.p / "out.json").read_text())["decision"], X.UNAFFORDABLE)  # what the executor reads

    def test_the_cli_precheck_prints_the_numbers(self):
        sp = self.p / "spec.json"
        sp.write_text(json.dumps({"id": "e1", "usd_max": 2.0, "seed": 1, "kind": "ablate", "overlay": "ablate:skill:s"}))
        import io
        from contextlib import redirect_stdout
        buf = io.StringIO()
        old = X._guard_plan
        X._guard_plan = lambda s, **kw: old(s, cases=self.cases, history=self.hist, faults=self.p / "none.jsonl", accounts_available=["personal"], trace_dir=self.runs)
        self.addCleanup(setattr, X, "_guard_plan", old)
        with redirect_stdout(buf):
            rc = X.main(["precheck", "--spec", str(sp)])
        self.assertEqual(rc, 0)
        d = json.loads(buf.getvalue())
        self.assertEqual((d["id"], d["affordable"], d["critical_units"]), ("e1", False, 5))


class Reach(Guard):
    def test_a_run_cut_short_is_not_evidence_that_the_case_never_spawns(self):
        for n in range(3):
            cut(self.runs, "k_none", "personal", f"cut{n:05d}", error="timeout" if n else None, subtype=None if n else "error_max_turns")
        ev = X.trace_evidence(self.runs)
        self.assertEqual(ev[("k_none", "personal")], (set(), 0))
        fake, res = self.run_it()
        self.assertIn("k_none", {c for c, _ in map(tuple, res["guard"]["critical_units"])})

    def test_a_spawn_seen_in_a_run_cut_short_still_counts(self):
        save_run(self.runs, "k_thin", "personal", "spw00000", (SEAT,))
        d = self.runs / "2026-11-28T000000Z" / "k_thin__personal__spw00000"
        (d / "wd.meta.json").write_text(json.dumps({"error": "timeout"}))
        self.assertEqual(X.trace_evidence(self.runs)[("k_thin", "personal")], ({SEAT}, 2))

    def test_a_finished_run_still_counts(self):
        save_run(self.runs, "k_none", "personal", "fin00000")
        (self.runs / "2026-11-28T000000Z" / "k_none__personal__fin00000" / "wd.meta.json").write_text(json.dumps({"error": None, "subtype": "success"}))
        self.assertEqual(X.trace_evidence(self.runs)[("k_none", "personal")], (set(), 1))

    def test_a_case_whose_own_agent_is_the_seat_is_guarded_whatever_its_traces_show(self):
        for n in range(3):
            save_run(self.runs, "k_own", "personal", f"own{n:05d}")  # traced, finished, never spawned anything: its own agent is the seat
        fake, res = self.run_it()
        self.assertIn("k_own", {c for c, _ in map(tuple, res["guard"]["critical_units"])})
        self.assertNotIn("k_own", {x["case"] for x in res["guard"]["not_reachable"]})

    def test_critical_units_recorded_not_reachable_do_not_count_as_evaluated(self):
        self.cases = [c for c in self.cases if not c["critical"] or c["id"] == "k_other"]  # the only critical case is one the patch cannot reach
        fake, res = self.run_it()
        self.assertEqual(res["guard"]["critical_units"], [])
        self.assertEqual({x["case"] for x in res["guard"]["not_reachable"]}, {"k_other"})
        self.assertIn("no critical cases: the critical guard would be vacuous", res["reasons"])
        self.assertEqual(res["decision"], "reject")


del Guard

if __name__ == "__main__":
    unittest.main()
