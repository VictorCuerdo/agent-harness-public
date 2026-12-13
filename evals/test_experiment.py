"""Tests for N2 R7 (experiment.py): the patch overlay, the paired analysis, every decision rule with its boundary values, the procedure with a
fake runner, the battery and spend guards, and the probe with a fake `claude`. No test calls a model; no test writes the real results/ tree.
Run from the evals dir: python3 -B -m unittest test_experiment"""
import contextlib
import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import ablate  # noqa: E402
import experiment as X  # noqa: E402
import lifecycle  # noqa: E402
from test_lifecycle import fake_home  # noqa: E402


def snap(root):
    return sorted((str(p), p.read_bytes() if not p.is_symlink() else os.readlink(p).encode()) for p in Path(root).rglob("*") if p.is_file() or p.is_symlink())


class PatchOverlay(unittest.TestCase):
    def setUp(self):
        self.t = tempfile.TemporaryDirectory()
        self.home = fake_home(Path(self.t.name) / "home")
        self.cfg = self.home / ".claude"
        self.work = Path(self.t.name) / "work"
        self.before = snap(self.home)

    def tearDown(self):
        self.assertEqual(snap(self.home), self.before, "the real config dirs and the harness source are never written")
        self.t.cleanup()

    def ov(self, comp, text):
        return X.patch_overlay(comp, text, self.cfg, self.home, self.work)

    def test_agent_body(self):
        o = self.ov("agent:g", "NEW BODY\n")
        d = o["agents"]["g"]
        self.assertEqual((d["prompt"], d["model"], d["description"]), ("NEW BODY\n", "sonnet", "gg"))
        self.assertEqual(o["argv"], [])
        self.assertEqual(o["delta_bytes"], len(b"NEW BODY\n") - len(ablate.body(self.cfg / "agents/g.md").encode()))
        self.assertFalse(self.work.exists(), "an agent patch needs no scratch file")

    def test_annex_redirect(self):
        o = self.ov("annex:x.ui.md", "PATCHED ANNEX\n")
        dest = self.work / "annex" / "x.ui.md"
        self.assertEqual(dest.read_text(), "PATCHED ANNEX\n")
        p = o["agents"]["g"]["prompt"]
        self.assertIn(str(dest), p)
        self.assertNotIn("seat-annex/x.ui.md", p)
        self.assertIn("ORIGINAL BODY LINE", p)  # the rest of the body is kept
        self.assertEqual(o["delta_bytes"], len(b"PATCHED ANNEX\n") - len(b"annex text\n"))

    def test_annex_unsupported_when_nothing_points_at_it_or_the_form_is_unknown(self):
        (self.home / ".agents/seat-annex/y.md").write_text("y\n")
        with self.assertRaises(X.Unsupported):
            self.ov("annex:y.md", "z\n")
        (self.cfg / "agents/h.md").write_text("---\nname: h\ndescription: hh\n---\nsee $HOME/.agents/seat-annex/y.md\n")
        with self.assertRaises(X.Unsupported):
            self.ov("annex:y.md", "z\n")
        self.assertTrue(issubclass(X.Unsupported, ValueError))
        (self.cfg / "agents/h.md").unlink()
        (self.home / ".agents/seat-annex/y.md").unlink()

    def test_skill_plugin_and_original_off(self):
        o = self.ov("skill:s", "---\nname: s\ndescription: NEW DESC\n---\nnew body\n")
        self.assertEqual(o["settings"], {"skillOverrides": {"s": "off"}})
        plug = Path(o["argv"][1])
        self.assertEqual(o["argv"][0], "--plugin-dir")
        self.assertEqual(json.loads((plug / ".claude-plugin/plugin.json").read_text())["name"], X.PLUGIN_NS)
        self.assertIn("NEW DESC", (plug / "skills/s/SKILL.md").read_text())
        self.assertEqual((plug / "skills/s/references/r.md").read_text(), "ref\n")  # companion files are copied
        self.assertFalse((plug / "skills/s").is_symlink() or (plug / "skills/s/references/r.md").is_symlink())
        self.assertTrue(any("ovl:s" in c for c in o["caveats"]))
        with self.assertRaises(ValueError):
            self.ov("skill:s", "no frontmatter\n")

    def test_rule_memory_channel(self):
        with mock.patch.object(X, "RULE_CHANNEL", "memory"):
            o = self.ov("rule:core.md", "# Core\nPATCHED\n")
        self.assertEqual(o["settings"]["claudeMdExcludes"], ["**/core.md"])
        self.assertEqual(o["settings"]["env"], {"CLAUDE_CODE_ADDITIONAL_DIRECTORIES_CLAUDE_MD": "1"})
        self.assertEqual(o["argv"][0], "--add-dir")
        self.assertEqual((Path(o["argv"][1]) / "CLAUDE.md").read_text(), "# Core\nPATCHED\n")
        self.assertTrue(str(Path(o["argv"][1])).startswith(str(self.work)))

    def test_rule_system_prompt_channel_is_the_default(self):
        self.assertEqual(X.RULE_CHANNEL, "system_prompt")
        o = self.ov("rule:core.md", "# Core\nPATCHED\n")
        self.assertEqual(o["argv"], ["--append-system-prompt", "# Core\nPATCHED\n"])
        self.assertTrue(o["caveats"])
        self.assertNotIn("env", o["settings"])

    def test_refusals(self):
        for comp, text in (("rule:CLAUDE.md", "x"), ("rule:settings.json", "x"), ("rule:nope.md", "x"), ("skill:nope", "x"), ("agent:nope", "x"),
                           ("annex:nope.md", "x"), ("skill:a/b", "x"), ("foo:x", "x"), ("agent:g", ""), ("agent:g", "   "), ("agent:g", "x" * (X.MAX_PATCH_BYTES + 1))):
            with self.assertRaises(ValueError, msg=comp):
                self.ov(comp, text)

    def test_merge_and_args(self):
        a, b = self.ov("rule:core.md", "r\n"), self.ov("agent:g", "b\n")
        m = X.merge_overlays(a, b)
        self.assertEqual(set(m), {"settings", "agents", "argv"})
        self.assertEqual(m["settings"]["claudeMdExcludes"], ["**/core.md"])
        extra = X.overlay_args(["--settings", json.dumps({"permissions": {"deny": ["x"]}})], m)
        self.assertEqual(extra.count("--settings"), 1)
        s = json.loads(extra[extra.index("--settings") + 1])
        self.assertEqual(s["permissions"], {"deny": ["x"]})
        self.assertIn("claudeMdExcludes", s)
        self.assertIn("--agents", extra)
        self.assertEqual(extra[-2], "--append-system-prompt")


class Spec(unittest.TestCase):
    base = {"id": "e1", "usd_max": 5}

    def test_valid_forms(self):
        s = X.validate_spec({**self.base, "kind": "ablate", "overlay": "ablate:skill:x"})
        self.assertEqual(s["overlay"], {"type": "ablate", "component": "skill:x"})
        self.assertEqual(X.validate_spec({**self.base, "kind": "ablate", "overlay": {"ablate": "annex:a.md"}})["overlay"]["component"], "annex:a.md")
        s = X.validate_spec({**self.base, "kind": "seat", "overlay": "seat:a13=sonnet"})
        self.assertEqual(s["overlay"]["label"], "seat:a13:model=sonnet")
        self.assertEqual(X.validate_spec({**self.base, "kind": "seat", "overlay": "seat:a3=high"})["overlay"]["label"], "seat:a3:effort=high")
        self.assertEqual(X.validate_spec({**self.base, "kind": "seat", "overlay": {"seat": "a3", "model": "sonnet", "effort": "low"}})["overlay"]["label"],
                         "seat:a3:model=sonnet,effort=low")
        for kind in ("edit", "delete"):
            s = X.validate_spec({**self.base, "kind": kind, "overlay": {"patch": {"component": "skill:x", "text": "t"}}, "target_cases": ["c"], "seed": 7})
            self.assertEqual((s["overlay"]["text"], s["target_cases"], s["seed"], s["usd_max"]), ("t", ["c"], 7, 5.0))
        with tempfile.TemporaryDirectory() as t:
            f = Path(t) / "new.txt"
            f.write_text("from file")
            self.assertEqual(X.validate_spec({**self.base, "kind": "edit", "overlay": {"patch": {"component": "agent:g", "file": str(f)}}})["overlay"]["text"], "from file")

    def test_refusals(self):
        p = {"patch": {"component": "skill:x", "text": "t"}}
        bad = [{}, {**self.base}, {**self.base, "kind": "nope", "overlay": p}, {**self.base, "kind": "edit", "overlay": p, "extra": 1},
               {"id": "bad id", "usd_max": 1, "kind": "edit", "overlay": p}, {"id": "e", "usd_max": 0, "kind": "edit", "overlay": p},
               {"id": "e", "usd_max": True, "kind": "edit", "overlay": p}, {"id": "e", "usd_max": "5", "kind": "edit", "overlay": p},
               {**self.base, "kind": "edit", "overlay": {"patch": {"component": "skill:x"}}}, {**self.base, "kind": "edit", "overlay": {"patch": {"component": "skill:x", "text": "t", "file": "f"}}},
               {**self.base, "kind": "edit", "overlay": {"patch": {"component": "rule:CLAUDE.md", "text": "t"}}}, {**self.base, "kind": "edit", "overlay": {"ablate": "skill:x"}},
               {**self.base, "kind": "ablate", "overlay": p}, {**self.base, "kind": "seat", "overlay": "seat:a13"}, {**self.base, "kind": "seat", "overlay": {"seat": "main", "model": "x"}},
               {**self.base, "kind": "ablate", "overlay": "ablate:skill:x", "target_cases": "c"}, {**self.base, "kind": "ablate", "overlay": "ablate:skill:x", "repeats": 99},
               {**self.base, "kind": "ablate", "overlay": "ablate:skill:x", "seed": 1.5}, {**self.base, "kind": "ablate", "overlay": "ablate:skill:x", "accounts": []},
               {**self.base, "kind": "edit", "overlay": {"patch": {"component": "skill:x", "file": "/nonexistent/zz"}}}]
        for spec in bad:
            with self.assertRaises(ValueError, msg=spec):
                X.validate_spec(spec)


class Analysis(unittest.TestCase):
    @staticmethod
    def rows(pairs, arm_cost=(0.1, 0.1)):
        base, cand = [], []
        for i, (a, b) in enumerate(pairs):
            base.append({"case": f"c{i}", "account": "personal", "ok": bool(a), "cost": arm_cost[0]})
            cand.append({"case": f"c{i}", "account": "personal", "ok": bool(b), "cost": arm_cost[1]})
        return base, cand

    def test_exact_test_known_answers(self):
        an = X.analyse(*self.rows([(0, 1)] * 6))
        self.assertEqual((an["verdict"], an["units"]), ("better", 6))
        self.assertEqual(an["pass"], {"a": 0.0, "b": 1.0, "diff": 1.0, "ci": [1.0, 1.0], "p": 0.03125})  # 2 * 0.5^6
        self.assertEqual(X.analyse(*self.rows([(0, 1)] * 5))["verdict"], "inconclusive")  # p = 0.0625
        self.assertEqual(X.analyse(*self.rows([(1, 0)] * 6))["verdict"], "worse")
        self.assertEqual(X.analyse(*self.rows([(1, 1)] * 6))["pass"]["p"], 1.0)
        self.assertEqual(X.analyse(*self.rows([(0, 1)] * 4))["verdict"], "inconclusive")  # fewer than 5 paired units
        self.assertIsNone(X.analyse(*self.rows([(0, 1)] * 4))["pass"]["ci"])
        self.assertEqual(X.analyse([], [])["pass"]["a"], None)

    def test_repeats_use_the_bootstrap(self):
        base, cand = [], []
        for i in range(6):
            for k in range(3):
                base.append({"case": f"c{i}", "account": "personal", "ok": k == 0})
                cand.append({"case": f"c{i}", "account": "personal", "ok": True})
        an = X.analyse(base, cand, seed=3)
        self.assertEqual(an["verdict"], "better")
        self.assertIsNone(an["pass"]["p"])
        self.assertAlmostEqual(an["pass"]["diff"], 1 - 1 / 3, places=5)
        self.assertEqual(X.analyse(base, cand, seed=3), an, "seeded: deterministic")

    def test_cost_and_tokens(self):
        base, cand = self.rows([(1, 1)] * 6, (0.2, 0.1))
        for r in base + cand:
            r.update(tok_in=10, tok_out=10, tok_cache_read=10, tok_cache_write=10)
        an = X.analyse(base, cand)
        self.assertEqual((an["cost"]["a"], an["cost"]["b"], an["cost"]["diff"]), (0.2, 0.1, -0.1))
        self.assertEqual(an["tokens"]["a"], 40.0)
        self.assertEqual(an["cost"]["ci"], [-0.1, -0.1])

    def test_regressed(self):
        base, cand = self.rows([(1, 1), (1, 0), (0, 1)])
        self.assertTrue(X.regressed(base, cand))
        self.assertFalse(X.regressed(*self.rows([(1, 1), (0, 1), (0, 0)])))
        self.assertFalse(X.regressed([], []))


class Decide(unittest.TestCase):
    def d(self, kind, **kw):
        args = dict(verdict="better", ci_lo=0.0, cost_a=0.2, cost_b=0.1, holdout_regressed=False, critical_regressed=False, footprint_delta=0, complete=True, others_worse=False,
                    critical_n=1, holdout_vacuous=False, nontarget_units=10, spend=1.0, usd_max=10.0)
        args.update(kw)
        return X.decide(kind, args.pop("verdict"), args.pop("ci_lo"), args.pop("cost_a"), args.pop("cost_b"), args.pop("holdout_regressed"),
                        args.pop("critical_regressed"), args.pop("footprint_delta"), args.pop("complete"), args.pop("others_worse"), **args)

    def test_edit(self):
        self.assertEqual(self.d("edit")[0], "admit")
        self.assertEqual(self.d("edit", footprint_delta=300)[0], "admit")
        self.assertEqual(self.d("edit", footprint_delta=301)[0], "reject")
        self.assertEqual(self.d("edit", footprint_delta=-5000)[0], "admit")
        for v in ("inconclusive", "worse"):
            self.assertEqual(self.d("edit", verdict=v)[0], "reject")
        self.assertEqual(self.d("edit", holdout_regressed=True)[0], "reject")
        self.assertEqual(self.d("edit", critical_regressed=True)[0], "reject")
        self.assertEqual(self.d("edit", others_worse=True)[0], "reject")
        self.assertEqual(self.d("edit", complete=False)[0], "reject")
        self.assertEqual(self.d("edit", ci_lo=None)[0], "admit", "an edit is judged on the verdict, not on the not-worse margin")

    def test_delete_and_ablate(self):
        for kind in ("delete", "ablate"):
            self.assertEqual(self.d(kind, verdict="inconclusive", ci_lo=-0.0499)[0], "admit")
            self.assertEqual(self.d(kind, verdict="inconclusive", ci_lo=-0.05)[0], "reject")  # strictly above -0.05
            self.assertEqual(self.d(kind, verdict="inconclusive", ci_lo=-0.2)[0], "reject")
            self.assertEqual(self.d(kind, ci_lo=None)[0], "reject")
            self.assertEqual(self.d(kind, footprint_delta=0)[0], "admit")
            self.assertEqual(self.d(kind, footprint_delta=1)[0], "reject")
            self.assertEqual(self.d(kind, footprint_delta=-1)[0], "admit")
            self.assertEqual(self.d(kind, holdout_regressed=True)[0], "reject")
            self.assertEqual(self.d(kind, critical_regressed=True)[0], "reject")
            self.assertEqual(self.d(kind, complete=False)[0], "reject")

    def test_seat(self):
        self.assertEqual(self.d("seat")[0], "admit")
        self.assertEqual(self.d("seat", cost_a=0.1, cost_b=0.1)[0], "reject")   # cost must FALL
        self.assertEqual(self.d("seat", cost_a=0.1, cost_b=0.1000001)[0], "reject")
        self.assertEqual(self.d("seat", cost_a=0.1, cost_b=0.0999)[0], "admit")
        self.assertEqual(self.d("seat", cost_a=None, cost_b=None)[0], "reject")
        self.assertEqual(self.d("seat", ci_lo=-0.05)[0], "reject")
        self.assertEqual(self.d("seat", ci_lo=-0.0499)[0], "admit")
        self.assertEqual(self.d("seat", holdout_regressed=True)[0], "reject")
        self.assertEqual(self.d("seat", footprint_delta=10**6)[0], "admit", "a seat change has no footprint rule")

    def test_rule_text_and_reasons(self):
        for kind in X.KINDS:
            dec, why, rule = self.d(kind)
            self.assertEqual(rule, X.RULES[kind])
            self.assertTrue(why)
        self.assertIn("grew by 301", " ".join(self.d("edit", footprint_delta=301)[1]))
        with self.assertRaises(ValueError):
            X.decide("nope", "better", 0, 1, 1, False, False, 0)


# ------------------------------------------------------------------------------------------------ procedure with a fake runner
class Fake:
    """Deterministic fake runner. outcomes: {(case, arm): [ok per call]} (default: pass); cost per run; honours the job's remaining budget."""

    def __init__(self, outcomes=None, cost=0.1, cost_arm=None, boom_at=None):
        self.outcomes, self.cost, self.cost_arm, self.boom_at = outcomes or {}, cost, cost_arm or {}, boom_at
        self.calls, self.n = [], {}

    def __call__(self, job):
        key = (job["case"]["id"], job["arm"])
        self.calls.append(key)
        if self.boom_at is not None and len(self.calls) == self.boom_at:
            raise RuntimeError("fake runner failure")
        i = self.n[key] = self.n.get(key, -1) + 1
        seq = self.outcomes.get(key, self.outcomes.get(job["arm"], [True]))
        return {"ok": seq[min(i, len(seq) - 1)], "cost": min(self.cost_arm.get(job["arm"], self.cost), job["budget"]), "notes": "NOTE " + job["case"]["id"],
                "tok_in": 1, "tok_out": 1, "tok_cache_read": 0, "tok_cache_write": 0, "turns": 2, "secs": 1}


def world(n=8, hold=2, crit=2, agent=None):
    cases = [{"id": f"c{i}", "tier": "core", "accounts": {"personal": agent}, "critical": i < crit} for i in range(n)]
    cases += [{"id": f"h{i}", "tier": "holdout", "accounts": {"personal": agent}} for i in range(hold)]
    hist = [{"case": f"c{i}", "account": "personal", "version": "v", "ok": k < 3, "cost": 0.1, "ts": "2026-11-01T00:00:00Z"} for i in range(n) for k in range(5)]
    return cases, hist  # every c_i is 3/5: the decision band


class Procedure(unittest.TestCase):
    def setUp(self):
        self.t = tempfile.TemporaryDirectory()
        self.t_path = Path(self.t.name)
        self.cases, self.hist = world(n=8, hold=5, crit=2)  # 5 holdout cases: the holdout check is not vacuous
        self.proofs = self.t_path / "proofs.jsonl"
        for k in ("agent", "annex", "skill", "rule"):
            X.record_proof(k, "9.9.9", True, f"{k}:x", 0.0, self.proofs)

    def tearDown(self):
        self.t.cleanup()

    def go(self, spec, runner, **kw):
        spec = {"id": "exp1", "usd_max": 50, "seed": 1, "repeats": 1, **spec}
        args = dict(cases=self.cases, history=self.hist, faults=self.t_path / "none.jsonl", ac_fn=lambda: True, rows_dir=self.t_path / "rows",
                    accounts_available=["personal"], footprint_fn=lambda parsed, accts: 0, out=self.t_path / "out.json", proofs=self.proofs, cli_fn=lambda: "9.9.9")
        args.update(kw)
        return X.run_experiment(spec, runner, **args)

    EDIT = {"kind": "edit", "overlay": {"patch": {"component": "skill:s", "text": "t"}}, "target_cases": [f"c{i}" for i in range(6)], "repeats": 2}
    ABL = {"kind": "ablate", "overlay": "ablate:skill:s"}
    SEAT = {"kind": "seat", "overlay": "seat:a13=sonnet"}

    def test_better_edit_is_admitted_and_the_result_has_the_documented_shape(self):
        fake = Fake({(f"c{i}", "base"): [False] for i in range(8)}, cost=0.1)
        res = self.go(self.EDIT, fake, footprint_fn=lambda p, a: 120)
        self.assertEqual((res["verdict"], res["decision"]), ("better", "admit"))
        for k in ("id", "verdict", "pass", "cost", "tokens", "holdout", "critical", "footprint_delta_bytes", "pairs", "spend_usd", "decision", "reasons", "rule"):
            self.assertIn(k, res)
        self.assertEqual(set(res["pass"]), {"a", "b", "diff", "ci", "p"})
        self.assertEqual(set(res["holdout"]), {"n", "passed", "baseline_passed", "regressed", "cases", "vacuous"})
        self.assertEqual(res["rule"], X.RULES["edit"])
        self.assertEqual(res["footprint_delta_bytes"], 120)
        self.assertEqual(json.loads((self.t_path / "out.json").read_text()), res)
        self.assertEqual((res["pairs"], res["units"]), (16, 6))  # (6 targets + 2 from the decision set) x 2 repeats; the edit verdict is taken on the 6 targets
        self.assertEqual(res["holdout"], {"n": 15, "passed": 15, "baseline_passed": 15, "regressed": False, "cases": 5, "vacuous": False})  # A2.12: the guard sets run GUARD_REPEATS (3) times whatever `repeats` is (was: as many as the target)
        self.assertEqual(res["critical"], {"regressed": False})
        self.assertAlmostEqual(res["spend_usd"], 0.1 * len(fake.calls))

    def test_runs_are_paired_back_to_back(self):
        fake = Fake()
        self.go(self.ABL, fake)
        main = fake.calls[:16]
        self.assertTrue(all(main[i][1] == "base" and main[i + 1][1] == "cand" and main[i][0] == main[i + 1][0] for i in range(0, 16, 2)), main)
        self.assertEqual([c for c, _ in fake.calls if c.startswith("h")], [f"h{i}" for i in range(5) for _ in "ab"] * X.GUARD_REPEATS)  # holdout after the main set, both arms, GUARD_REPEATS rounds (A2.12)

    def test_edit_growth_boundary(self):
        for delta, want in ((300, "admit"), (301, "reject")):
            self.assertEqual(self.go(self.EDIT, Fake({"base": [False]}), footprint_fn=lambda p, a, d=delta: d)["decision"], want)

    def test_edit_on_few_cases_needs_twelve_pairs(self):  # round 2: was "five target units"; below 12 cases the unit is the paired run, 12 pairs at least
        spec = {**self.EDIT, "target_cases": ["c0", "c1", "c2", "c3"], "repeats": 2}
        fake = Fake({"base": [False]})
        res = self.go(spec, fake)
        self.assertEqual((res["verdict"], res["decision"], res["spend_usd"]), ("inconclusive", "reject", 0))
        self.assertEqual(fake.calls, [])
        self.assertIn("12 are needed", " ".join(res["reasons"]))

    def test_few_discordant_pairs_are_not_enough_many_are(self):  # round 2: the exact test runs over pairs; 12 pairs with 6 discordant are p = 0.031 (see r2 tests)
        five = self.go({**self.EDIT, "target_cases": [f"c{i}" for i in range(5)], "repeats": 1}, Fake({"base": [False]}))
        self.assertEqual((five["verdict"], five["decision"]), ("inconclusive", "reject"))  # 5 pairs: fewer than 12
        six = self.go(self.EDIT, Fake({"base": [False]}))
        self.assertEqual((six["verdict"], six["decision"]), ("better", "admit"))

    def test_ablate_not_worse_and_worse(self):
        res = self.go(self.ABL, Fake(), footprint_fn=lambda p, a: -400)
        self.assertEqual((res["verdict"], res["decision"]), ("inconclusive", "admit"))  # no difference, lower bound 0 > -0.05
        self.assertEqual(res["pass"]["ci"], [0.0, 0.0])
        worse = self.go(self.ABL, Fake({(f"c{i}", "cand"): [False] for i in range(6)}))
        self.assertEqual((worse["verdict"], worse["decision"]), ("worse", "reject"))
        self.assertEqual(self.go(self.ABL, Fake(), footprint_fn=lambda p, a: 1)["decision"], "reject")

    def test_a_required_external_judge_that_is_missing_rejects_and_is_recorded(self):
        import judge
        old = judge.describe
        try:
            judge.describe = lambda cfg=None: {"source": "internal", "dir": "x", "commit": None, "required": True}
            res = self.go(self.ABL, Fake(), footprint_fn=lambda p, a: -400)
            self.assertEqual(res["decision"], "reject")
            self.assertIn("external frozen judge is required", res["reasons"][0])
            self.assertEqual(res["judge"], {"source": "internal", "commit": None, "required": True})
            judge.describe = lambda cfg=None: {"source": "external", "dir": "x", "commit": "a" * 40, "required": True}
            res = self.go(self.ABL, Fake(), footprint_fn=lambda p, a: -400)
            self.assertEqual((res["decision"], res["judge"]["source"]), ("admit", "external"))
        finally:
            judge.describe = old

    def test_seat_needs_a_cost_drop(self):
        cases, hist = world(n=8, hold=5, crit=2, agent="a13-test-engineering")
        go = lambda fake: self.go(self.SEAT, fake, cases=cases, history=hist)  # noqa: E731
        self.assertEqual(go(Fake(cost_arm={"cand": 0.05}))["decision"], "admit")
        self.assertEqual(go(Fake())["decision"], "reject")
        self.assertEqual(go(Fake(cost_arm={"cand": 0.2}))["decision"], "reject")
        none = self.go(self.SEAT, Fake(), cases=self.cases, history=self.hist)  # main-session cases do not exercise the a13 seat
        self.assertEqual((none["decision"], none["pairs"]), ("reject", 0))

    def test_holdout_and_critical_regressions_reject(self):
        h = self.go(self.ABL, Fake({("h1", "cand"): [False]}))
        self.assertEqual((h["holdout"], h["decision"]), ({"n": 15, "passed": 12, "baseline_passed": 15, "regressed": True, "cases": 5, "vacuous": False}, "reject"))  # A2.12: h1 fails all 3 guard runs
        self.assertIn("holdout regressed", h["reasons"])
        c = self.go(self.ABL, Fake({("c1", "cand"): [False]}))  # c1 is critical and also in the main set
        self.assertTrue(c["critical"]["regressed"])
        self.assertEqual(c["decision"], "reject")
        better_holdout = self.go(self.ABL, Fake({("h1", "base"): [False]}))
        self.assertEqual((better_holdout["holdout"]["regressed"], better_holdout["decision"]), (False, "admit"))

    def test_critical_units_outside_the_main_set_run_once_per_arm(self):
        cases, hist = world(n=8, crit=0)
        cases += [{"id": "k0", "tier": "core", "accounts": {"personal": None}, "critical": True}]
        fake = Fake({("k0", "cand"): [False]})
        res = self.go(self.ABL, fake, cases=cases, history=hist)
        self.assertEqual(fake.calls.count(("k0", "base")), X.GUARD_REPEATS)  # A2.12: GUARD_REPEATS runs per arm (was: once per arm)
        self.assertTrue(res["critical"]["regressed"])

    def test_inconclusive_below_five_units_spends_nothing(self):
        cases, hist = world(n=4)
        fake = Fake()
        res = self.go(self.ABL, fake, cases=cases, history=hist)
        self.assertEqual((res["verdict"], res["decision"], res["pairs"], res["spend_usd"]), ("inconclusive", "reject", 0, 0.0))
        self.assertEqual(fake.calls, [])

    def test_spend_ceiling_never_exceeded_and_gives_inconclusive(self):
        fake = Fake(cost=1.0)  # history says 0.1 per run; the world costs 1.0
        res = self.go({**self.ABL, "usd_max": 9.0, "repeats": 3}, fake)
        self.assertLessEqual(res["spend_usd"], 9.0)
        self.assertEqual((res["verdict"], res["decision"]), ("inconclusive", "reject"))
        self.assertTrue(any("spend ceiling" in r or "units" in r for r in res["reasons"]), res["reasons"])

    def test_planned_repeats_that_do_not_fit_drop_units_then_stop(self):
        fake = Fake()
        res = self.go({**self.ABL, "usd_max": 4.0, "repeats": 3}, fake)  # 2 * 3 * 0.1 = 0.6 per unit; the holdout/critical reserve is 2.4
        self.assertEqual((res["verdict"], res["decision"]), ("inconclusive", "unaffordable"))  # A2.29 changed this expectation (was "reject"): the guard sets do not fit
        self.assertLessEqual(res["spend_usd"], 4.0)

    def test_battery_never_starts(self):
        fake = Fake()
        with self.assertRaises(X.OnBattery):
            self.go(self.ABL, fake, ac_fn=lambda: False)
        self.assertEqual(fake.calls, [])
        self.assertEqual(json.loads((self.t_path / "out.json").read_text())["reasons"], ["run did not complete"])

    def test_battery_appearing_mid_run_stops_cleanly(self):
        state = {"n": 0}

        def ac():
            state["n"] += 1
            return state["n"] <= 5
        fake = Fake()
        res = self.go(self.ABL, fake, ac_fn=ac)
        self.assertEqual((res["verdict"], res["decision"]), ("inconclusive", "reject"))
        self.assertIn("battery power appeared: stopped cleanly", res["reasons"])
        self.assertEqual(len(fake.calls), 8)  # four pairs, then the fifth check found battery

    def test_suspect_cases_and_open_faults_are_never_chosen(self):
        doc = {"bands": {"decision": [{"case": f"c{i}", "account": "personal"} for i in range(8)], "suspect": [{"case": "c5", "account": "personal"}]}}
        sp = self.t_path / "sets.json"
        sp.write_text(json.dumps(doc))
        fp = self.t_path / "faults.jsonl"
        lifecycle.fault_add("c6", "false_fail", "e", path=fp)
        fake = Fake()
        res = self.go({**self.ABL, "target_cases": ["c5", "c7"]}, fake, sets_path=sp, faults=fp)
        chosen = {c for c, _ in fake.calls}
        self.assertNotIn("c5", chosen)
        self.assertNotIn("c6", chosen)
        self.assertIn("c7", chosen)
        self.assertEqual(res["cases"]["excluded"], [["c5", "personal"]])

    def test_holdout_and_unknown_targets_are_refused(self):
        for bad in ("h0", "zz"):
            with self.assertRaises(ValueError):
                self.go({**self.ABL, "target_cases": [bad]}, Fake())

    def test_runner_error_ends_cleanly(self):
        res = self.go(self.ABL, Fake(boom_at=5))
        self.assertEqual((res["verdict"], res["decision"]), ("inconclusive", "reject"))
        self.assertTrue(any("runner error: RuntimeError" in r for r in res["reasons"]))
        self.assertTrue((self.t_path / "out.json").exists())

    def test_rows_file_keeps_no_holdout_detail(self):
        res = self.go(self.ABL, Fake())
        rows = [json.loads(l) for l in Path(res["rows"]).read_text().splitlines()]
        self.assertFalse([r for r in rows if r["case"].startswith("h")], "holdout rows are not in the main rows file")
        self.assertEqual(res["cases"]["holdout"], 5)
        self.assertNotIn("h0", json.dumps({k: v for k, v in res.items() if k != "rows"}))  # "rows" is a temp path, which can contain "h0" by chance
        hold = [json.loads(l) for l in Path(res["rows"]).with_name("exp1.holdout-rows.jsonl").read_text().splitlines()]
        self.assertEqual(len(hold), 10 * X.GUARD_REPEATS)  # A2.12: GUARD_REPEATS rounds per holdout unit and arm (was one)
        self.assertTrue(all("notes" not in r and "arm" in r for r in hold), hold[0])
        self.assertTrue(all(r["notes"].startswith("NOTE c") for r in rows))

    def test_repeats_come_from_the_plan_or_the_default(self):
        res = self.go({**self.ABL, "repeats": None}, Fake(), history=self.hist)
        self.assertEqual((res["repeats"], res["repeats_source"]), (X.DEFAULT_REPEATS, "default (stats plan not estimable)"))
        self.assertEqual(self.go(self.ABL, Fake())["repeats_source"], "spec")

    def test_the_default_doc_is_the_decision_set_of_the_history(self):
        fake = Fake()
        self.go(self.ABL, fake)
        self.assertEqual({c for c, _ in fake.calls if c.startswith("c")}, {f"c{i}" for i in range(8)})


class RealRunnerWiring(unittest.TestCase):
    """experiment.Runner over a fake run.run_one: which arm gets which overlay, and what is left on disk."""

    def setUp(self):
        import run
        self.run = run
        self.t = tempfile.TemporaryDirectory()
        self.home = fake_home(Path(self.t.name) / "home")
        self.seen = []

        def run_one(case, acct, args, ablate=None):
            self.seen.append((case, acct, args, ablate))
            keep = Path(run.RUN_DIR) / "k"
            keep.mkdir(parents=True, exist_ok=True)
            return {"case": case["id"], "ok": True, "keep": "k", "cost": 0.01}
        self.patches = [mock.patch.object(run, "ACCOUNTS", {"personal": {"dir": self.home / ".claude"}}), mock.patch.object(run, "HOME", self.home),
                        mock.patch.object(run, "run_one", run_one), mock.patch.object(run, "RUN_DIR", None)]
        for p in self.patches:
            p.start()
        self.case = {"id": "c", "accounts": {"personal": "g"}, "extra": ["--settings", json.dumps({"permissions": {"deny": ["x"]}})], "budget": 2.0}

    def tearDown(self):
        for p in self.patches:
            p.stop()
        self.t.cleanup()

    def job(self, arm, budget=1.0):
        return {"case": self.case, "account": "personal", "arm": arm, "overlay": None, "budget": budget}

    def test_patch_overlay_goes_to_both_arms_the_baseline_with_the_original_text(self):  # round 2: was "candidate only"; the arms differ only by the patched text
        parsed = X.parse_overlay("edit", {"patch": {"component": "agent:g", "text": "NEW BODY"}})
        r = X.Runner(parsed, ["personal"], Path(self.t.name) / "scratch", Path(self.t.name) / "runs")
        base, cand = r(self.job("base")), r(self.job("cand"))
        (bcase, _, bargs, bab), (ccase, _, _, cab) = self.seen
        self.assertIsNone(bab)
        self.assertIsNone(cab)  # patch rows are labelled by the runner, run_one gets no `ablate`
        self.assertEqual(json.loads(bcase["extra"][bcase["extra"].index("--agents") + 1])["g"]["prompt"], ablate.body(self.home / ".claude/agents/g.md"))  # identity overlay
        self.assertEqual(bcase["budget"], 1.0)  # the job's budget is the run's ceiling
        self.assertIn("--agents", ccase["extra"])
        self.assertEqual(json.loads(ccase["extra"][ccase["extra"].index("--agents") + 1])["g"]["prompt"], "NEW BODY")
        self.assertEqual(json.loads(ccase["extra"][ccase["extra"].index("--settings") + 1])["permissions"], {"deny": ["x"]})
        self.assertTrue(cand["ablated"].startswith("patch:agent:g:"))
        self.assertEqual(base["ablated"], "patch:agent:g:identity")  # an overlay row never counts as a baseline row of the history
        self.assertEqual(self.case["extra"], ["--settings", json.dumps({"permissions": {"deny": ["x"]}})], "the case itself is never mutated")
        self.assertFalse((Path(self.t.name) / "runs" / "k").exists(), "a passing run directory is removed")

    def test_ablate_and_seat_pass_their_labels(self):
        for parsed, want in ((X.parse_overlay("ablate", {"ablate": "skill:s"}), "skill:s"), (X.parse_overlay("seat", "seat:g=sonnet"), "seat:g:model=sonnet")):
            self.seen.clear()
            r = X.Runner(parsed, ["personal"], Path(self.t.name) / "s2", Path(self.t.name) / "runs")
            r(self.job("base"))
            r(self.job("cand"))
            self.assertEqual([x[3] for x in self.seen], [None, want])

    def test_unsupported_patch_fails_before_any_run(self):
        parsed = X.parse_overlay("edit", {"patch": {"component": "annex:x.ui.md", "text": "t"}})
        (self.home / ".claude/agents/g.md").write_text("---\nname: g\ndescription: gg\n---\nno pointer here\n")
        with self.assertRaises(ValueError):
            X.Runner(parsed, ["personal"], Path(self.t.name) / "s3", Path(self.t.name) / "runs")
        self.assertEqual(self.seen, [])

    def test_accounts_where_the_overlay_exists(self):
        self.assertEqual(X._accounts_for(X.parse_overlay("ablate", {"ablate": "skill:s"})), ["personal"])
        self.assertEqual(X._accounts_for(X.parse_overlay("ablate", {"ablate": "skill:zz"})), [])
        self.assertEqual(X._accounts_for(X.parse_overlay("edit", {"patch": {"component": "rule:core.md", "text": "t"}})), ["personal"])


class Cli(unittest.TestCase):
    def test_exit_codes(self):
        with tempfile.TemporaryDirectory() as t:
            t = Path(t)
            (t / "bad.json").write_text("{}")
            (t / "ok.json").write_text(json.dumps({"id": "e", "usd_max": 1, "kind": "ablate", "overlay": "ablate:skill:x"}))
            err = io.StringIO()
            with contextlib.redirect_stderr(err):
                self.assertEqual(X.main(["run", "--spec", str(t / "bad.json"), "--out", str(t / "o.json")]), 2)
                self.assertEqual(X.main(["run", "--spec", str(t / "nope.json"), "--out", str(t / "o.json")]), 2)
                with mock.patch.dict(os.environ, {"ON_AC_CMD": "false"}):
                    self.assertEqual(X.main(["run", "--spec", str(t / "ok.json"), "--out", str(t / "o.json")]), 3)
            self.assertEqual(json.loads((t / "o.json").read_text())["reasons"], ["run did not complete"])  # round 2: the placeholder, never a stale result
            self.assertIn("battery", err.getvalue())
            with mock.patch.dict(os.environ, {"ON_AC_CMD": "true"}):
                self.assertTrue(X._ac_ok())
            with mock.patch.dict(os.environ, {"ON_AC_CMD": "false"}):
                self.assertFalse(X._ac_ok())

    def test_rules_command(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(X.main(["rules"]), 0)
        self.assertEqual(out.getvalue().strip().splitlines(), list(X.RULES.values()))

    def test_footprint_of_the_real_function_on_a_fake_home(self):
        import run
        with tempfile.TemporaryDirectory() as t:
            home = fake_home(t)
            with mock.patch.object(run, "ACCOUNTS", {"personal": {"dir": home / ".claude"}}), mock.patch.object(run, "HOME", home):
                patch = {"type": "patch", "component": "annex:x.ui.md", "text": "x" * 40}
                self.assertEqual(X._footprint(patch, ["personal"]), 40 - len(b"annex text\n"))
                self.assertEqual(X._footprint({"type": "ablate", "component": "annex:x.ui.md"}, ["personal"]), -len(b"annex text\n"))
                self.assertEqual(X._footprint({"type": "seat", "label": "seat:g:model=x"}, ["personal"]), 0)


class Probe(unittest.TestCase):
    """The probe with a fake `claude` that acts as an ideal model: it quotes the line of whatever text the command line delivers to it."""

    def run_probe(self, comps=("rule:core.md",), candidate_sees=True, mutate=False, usd_max=0.50, proofs=None, cost=0.04):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        home = fake_home(Path(t.name) / "home")
        calls = []

        def delivered(extra):
            texts = []
            if "--append-system-prompt" in extra:
                texts.append(extra[extra.index("--append-system-prompt") + 1])
            if "--agents" in extra:
                defs = json.loads(extra[extra.index("--agents") + 1])
                for d in defs.values():
                    texts.append(d["prompt"])
                    for w in d["prompt"].split():
                        if w.endswith(".md") and Path(w).is_file():
                            texts.append(Path(w).read_text())  # an annex the agent was pointed to (the Read tool)
            if "--plugin-dir" in extra:
                texts += [f.read_text() for f in Path(extra[extra.index("--plugin-dir") + 1]).rglob("SKILL.md")]
            return "\n".join(texts)

        def claude(acct, wd, prompt, model, extra, timeout, budget, stream=False):
            calls.append({"extra": extra, "wd": wd, "prompt": prompt, "model": model, "budget": budget})
            head = prompt.split("starts with ")[1].split(" ")[0].strip("'\",") if "starts with" in prompt else ""
            lines = [l for l in delivered(extra).splitlines() if l.startswith(head.strip("'\""))] if head else []
            line = lines[0] if lines else "NONE"
            if not candidate_sees:
                line = line.split(" OVL-MARK")[0]
            if mutate:
                (home / ".agents/shared/core.md").write_text("mutated\n")
            return {"reply": line, "cost": cost, "models": ["claude-haiku"]}
        res = X.probe(list(comps), "personal", "haiku", usd_max, nonce="fixed1", claude_fn=claude, ac_fn=lambda: True, home=home, cfg=home / ".claude",
                      proofs=proofs, cli_fn=lambda: "9.9.9")
        return res, calls

    def test_proven_and_nothing_written(self):
        res, calls = self.run_probe()
        c = res["components"][0]
        self.assertTrue(c["proven"])
        self.assertEqual((c["arms"]["baseline"]["sees_marker"], c["arms"]["candidate"]["sees_marker"]), (False, True))
        self.assertTrue(c["arms"]["baseline"]["sees_original_line"])
        self.assertTrue(res["harness_unchanged"])
        self.assertEqual(res["working_tree_files"], [])
        self.assertEqual(res["spend_usd"], 0.08)
        self.assertEqual(len(calls), 2)
        for call in calls:  # both arms go through the overlay channel
            self.assertIn("--append-system-prompt", call["extra"])
            self.assertEqual(call["extra"][call["extra"].index("--tools") + 1], "")
        self.assertIn("# Core", calls[0]["prompt"])
        self.assertEqual((res["cli"], res["design"]), ("9.9.9", X.PROBE_DESIGN))

    def test_each_kind_gets_only_the_tool_it_needs_and_is_proven_by_its_own_delivery(self):
        res, calls = self.run_probe(("skill:s", "annex:x.ui.md", "agent:g", "rule:core.md"))
        self.assertEqual([c["proven"] for c in res["components"]], [True] * 4, res["components"])
        tools = {}
        for call, comp in zip(calls, [c for c in ("skill", "skill", "annex", "annex", "agent", "agent", "rule", "rule")]):
            tools.setdefault(comp, set()).add(call["extra"][call["extra"].index("--tools") + 1])
            self.assertEqual(call["model"], "haiku")
        self.assertEqual(tools, {"skill": {"Skill"}, "annex": {"Read"}, "agent": {""}, "rule": {""}})
        skill_calls, annex_calls = calls[0:2], calls[2:4]
        self.assertIn("Skill tool", skill_calls[0]["prompt"])
        self.assertTrue(all("--disable-slash-commands" not in c["extra"] for c in skill_calls), "a skill is loaded through slash-command machinery")
        self.assertIn("Read tool", annex_calls[0]["prompt"])
        self.assertTrue(all(c["extra"][c["extra"].index("--agent") + 1] == "g" for c in annex_calls), "the seat that points to the annex runs")
        for c in annex_calls:  # a probed seat never runs its own, dearer model
            self.assertEqual(json.loads(c["extra"][c["extra"].index("--agents") + 1])["g"]["model"], "haiku")

    def test_not_proven_when_the_candidate_does_not_see_the_marker(self):
        self.assertFalse(self.run_probe(candidate_sees=False)[0]["components"][0]["proven"])

    def test_a_mutated_harness_is_detected(self):
        res = self.run_probe(mutate=True)[0]
        self.assertFalse(res["harness_unchanged"])
        self.assertFalse(res["components"][0]["proven"], "a probe that changed the harness proves nothing")

    def test_budget_and_battery(self):
        with tempfile.TemporaryDirectory() as t:
            home = fake_home(Path(t) / "home")
            with self.assertRaises(X.OnBattery):
                X.probe(["rule:core.md"], claude_fn=lambda *a, **k: {}, ac_fn=lambda: False, home=home, cfg=home / ".claude")
            res = X.probe(["rule:core.md"], usd_max=0.05, nonce="n", claude_fn=lambda *a, **k: {"reply": "x", "cost": 0.06}, ac_fn=lambda: True, home=home, cfg=home / ".claude")
            self.assertEqual(res["components"][0]["arms"]["candidate"], {"skipped": "usd_max reached"})
            for bad in (0, -1, 0.51):
                with self.assertRaises(ValueError):
                    X.probe(["rule:core.md"], usd_max=bad, ac_fn=lambda: True, home=home, cfg=home / ".claude")


if __name__ == "__main__":
    unittest.main()
