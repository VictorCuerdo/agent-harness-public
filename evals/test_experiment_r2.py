"""Round-2 tests for N2 (experiment.py, lifecycle.py, stats.py bands, run.py guards): one group per acceptance item of the verifier's CONCERNS verdict.
No test calls a model; no test writes the real results/ tree; nothing reads the real harness except where a test says so.
Run from the evals dir: python3 -B -m unittest test_experiment_r2"""
import contextlib
import hashlib
import io
import json
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import ablate  # noqa: E402
import experiment as X  # noqa: E402
import lifecycle  # noqa: E402
import stats  # noqa: E402
from test_experiment import Fake, world  # noqa: E402
from test_lifecycle import fake_home  # noqa: E402

HERE = Path(__file__).resolve().parent


class Base(unittest.TestCase):
    def setUp(self):
        self.t = tempfile.TemporaryDirectory()
        self.p = Path(self.t.name)
        self.cases, self.hist = world(n=8, hold=5, crit=2)
        self.proofs = self.p / "proofs.jsonl"
        for k in ("agent", "annex", "skill", "rule"):
            X.record_proof(k, "9.9.9", True, f"{k}:x", 0.0, self.proofs)

    def tearDown(self):
        self.t.cleanup()

    def go(self, spec, runner, **kw):
        spec = {"id": "exp1", "usd_max": 50, "seed": 1, "repeats": 1, **spec}
        args = dict(cases=self.cases, history=self.hist, faults=self.p / "none.jsonl", ac_fn=lambda: True, rows_dir=self.p / "rows", accounts_available=["personal"],
                    footprint_fn=lambda parsed, accts: 0, out=self.p / "out.json", proofs=self.proofs, cli_fn=lambda: "9.9.9")
        args.update(kw)
        return X.run_experiment(spec, runner, **args)

    ABL = {"kind": "ablate", "overlay": "ablate:skill:s"}
    EDIT = {"kind": "edit", "overlay": {"patch": {"component": "skill:s", "text": "t"}}, "target_cases": [f"c{i}" for i in range(6)], "repeats": 2}


class DecideArgs:
    """The keyword arguments of a decide() call that admits, for the tests that change one of them."""
    OK = dict(verdict="better", ci_lo=0.0, cost_a=0.2, cost_b=0.1, holdout_regressed=False, critical_regressed=False, footprint_delta=0, complete=True,
              others_worse=False, critical_n=1, holdout_vacuous=False, nontarget_units=10, spend=1.0, usd_max=10.0)

    @classmethod
    def call(cls, kind, **kw):
        a = dict(cls.OK, **kw)
        return X.decide(kind, a.pop("verdict"), a.pop("ci_lo"), a.pop("cost_a"), a.pop("cost_b"), a.pop("holdout_regressed"), a.pop("critical_regressed"),
                        a.pop("footprint_delta"), a.pop("complete"), a.pop("others_worse"), **a)


# ===================================================================================================== 1. spend
class Spend(Base):
    def test_a_result_over_usd_max_is_rejected_whatever_the_verdict(self):
        for kind in X.KINDS:
            self.assertEqual(DecideArgs.call(kind)[0], "admit", kind)
            self.assertEqual(DecideArgs.call(kind, spend=10.0)[0], "admit", "spend equal to usd_max is within the ceiling")
            dec, why, _ = DecideArgs.call(kind, spend=10.0001)
            self.assertEqual(dec, "reject", kind)
            self.assertIn("exceeds usd_max", " ".join(why))

    def test_a_runner_that_ignores_its_budget_gives_a_rejected_result(self):
        class Over(Fake):
            def __call__(s, job):
                r = super().__call__(job)
                return dict(r, cost=50.0 if len(s.calls) >= 19 else 0.01)
        res = self.go({**self.ABL, "usd_max": 6.0, "run_usd": 0.1}, Over())  # A2.12: the guard sets alone reserve 4.2 here and 5 main units need 1.0 more, so the ceiling is 6.0 (was 3.0)
        self.assertGreater(res["spend_usd"], 6.0)
        self.assertEqual(res["decision"], "reject")
        self.assertIn("exceeds usd_max", " ".join(res["reasons"]))

    def test_a_pair_that_could_exceed_usd_max_is_never_started(self):
        fake = Fake()
        res = self.go({**self.ABL, "usd_max": 5.0}, fake)  # the per-run ceiling is 3.0 (run.py's --budget): a pair could cost 6.0
        self.assertEqual((fake.calls, res["spend_usd"], res["decision"]), ([], 0.0, "reject"))
        self.assertIn("spend ceiling", " ".join(res["reasons"]))

    def test_the_budget_handed_to_each_run_is_the_ceiling_and_never_above_the_remaining_spend(self):
        budgets = []

        class Spy(Fake):
            def __call__(s, job):
                budgets.append(job["budget"])
                return super().__call__(job)
        res = self.go({**self.ABL, "usd_max": 6.0, "run_usd": 0.3}, Spy())
        self.assertTrue(budgets and max(budgets) <= 0.3 + 1e-9, budgets[:5])
        self.assertLessEqual(res["spend_usd"], 6.0)
        budgets.clear()
        self.go({**self.ABL, "usd_max": 6.0}, Spy(), cases=[dict(c, budget=0.2) for c in self.cases])  # the case's own budget is a ceiling too
        self.assertTrue(budgets and max(budgets) <= 0.2 + 1e-9)

    def test_a_cost_that_is_missing_non_numeric_non_finite_or_negative_is_booked_at_the_ceiling(self):
        for bad in (float("nan"), float("inf"), -5.0, "x", None, True):
            class Flat(Fake):
                def __call__(s, job):
                    r = super().__call__(job)
                    r["cost"] = bad
                    if bad is None:
                        r.pop("cost")
                    return r
            fake = Flat()
            res = self.go({**self.ABL, "usd_max": 6.0, "run_usd": 0.1}, fake)  # A2.12: the guard sets alone reserve 4.2 here and 5 main units need 1.0 more (was 3.0)
            self.assertGreater(len(fake.calls), 0, bad)
            self.assertAlmostEqual(res["spend_usd"], 0.1 * len(fake.calls), 3, bad)  # never 0, never negative
            self.assertIn("booked at the run's budget ceiling", " ".join(res["reasons"]), bad)

    def test_book_cost(self):
        self.assertEqual(X.book_cost(0.25, 1.0), (0.25, False))
        self.assertEqual(X.book_cost(0, 1.0), (0.0, False))
        for bad in (float("nan"), float("inf"), float("-inf"), -0.01, "1", None, True, [1]):
            self.assertEqual(X.book_cost(bad, 0.7), (0.7, True), bad)

    def test_run_ceiling(self):
        self.assertEqual(X.run_ceiling({}), X.RUN_CEIL_DEFAULT)
        self.assertEqual(X.run_ceiling({"budget": 1.5}), 1.5)
        self.assertEqual(X.run_ceiling({"budget": 1.5}, 0.4), 0.4)
        self.assertEqual(X.run_ceiling({}, 9.0), X.RUN_CEIL_DEFAULT)
        self.assertEqual(X.run_ceiling({"budget": float("nan")}), X.RUN_CEIL_DEFAULT)
        self.assertEqual(X.run_ceiling({"budget": -1}), X.RUN_CEIL_DEFAULT)

    def test_run_usd_is_validated(self):
        for bad in (0, -1, float("nan"), float("inf"), True, "1"):
            with self.assertRaises(ValueError):
                X.validate_spec({"id": "e", "kind": "ablate", "overlay": "ablate:skill:s", "usd_max": 1, "run_usd": bad})
        self.assertEqual(X.validate_spec({"id": "e", "kind": "ablate", "overlay": "ablate:skill:s", "usd_max": 1, "run_usd": 0.5})["run_usd"], 0.5)

    def test_decide_fails_closed_on_any_non_finite_number(self):
        nan, inf = float("nan"), float("inf")
        for kind in X.KINDS:
            for field in ("ci_lo", "cost_a", "cost_b", "footprint_delta", "spend", "usd_max"):
                for bad in (nan, inf, -inf):
                    dec, why, _ = DecideArgs.call(kind, **{field: bad})
                    self.assertEqual(dec, "reject", (kind, field, bad))
            self.assertEqual(DecideArgs.call(kind, footprint_delta=None)[0], "reject", "an unmeasured footprint is not zero")
            self.assertEqual(DecideArgs.call(kind, verdict="maybe")[0], "reject")


# ===================================================================================================== 2. not worse
class NotWorse(Base):
    def test_a_worse_verdict_is_never_admitted_even_when_the_interval_clears_the_margin(self):
        for kind in ("delete", "ablate", "seat"):
            dec, why, _ = DecideArgs.call(kind, verdict="worse", ci_lo=-0.044)
            self.assertEqual(dec, "reject", kind)
            self.assertIn("worse", " ".join(why))
            self.assertEqual(DecideArgs.call(kind, verdict="inconclusive", ci_lo=-0.044)[0], "admit")
            self.assertEqual(DecideArgs.call(kind, verdict="inconclusive", ci_lo=-0.05)[0], "reject")

    def test_the_verifiers_case_a_significant_small_drop_is_rejected(self):
        cases, hist = world(n=60, hold=5, crit=2)
        fake = Fake({(f"c{i}", "cand"): [True, True, False] for i in range(2, 6)}, cost=0.001)  # 4 non-critical units of 60 lose one run in three
        res = self.go({**self.ABL, "repeats": 3}, fake, cases=cases, history=hist)
        self.assertEqual(res["verdict"], "worse")
        self.assertGreater(res["pass"]["ci"][0], X.NOT_WORSE)  # the old rule admitted this
        self.assertEqual(res["decision"], "reject")

    def test_the_rule_text_the_code_and_the_readme_say_the_same(self):
        phrase = "the verdict is not `worse` AND the CI lower bound on the pass-rate difference is above -0.05"
        for kind in ("delete", "ablate", "seat", "edit"):
            self.assertIn(phrase, X.RULES[kind])
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            X.main(["rules"])
        self.assertIn(phrase, out.getvalue())
        self.assertIn(phrase, (HERE / "README.md").read_text(), "the README states the rule as the code prints it")

    def test_others_got_worse_needs_both_conditions(self):
        mk = lambda v, lo: {"verdict": v, "pass": {"ci": None if lo is None else [lo, 0.2]}}  # noqa: E731
        self.assertTrue(X.others_got_worse(mk("worse", 0.0)))
        self.assertTrue(X.others_got_worse(mk("inconclusive", -0.05)))
        self.assertFalse(X.others_got_worse(mk("inconclusive", -0.0499)))
        self.assertFalse(X.others_got_worse(mk("inconclusive", None)), "not estimable (fewer than 5 units) is not a significant drop")


# ===================================================================================================== 3. stale results
class Stale(Base):
    def old(self):
        (self.p / "out.json").write_text(json.dumps({"id": "exp1", "verdict": "better", "decision": "admit", "reasons": ["old"]}))

    def placeholder(self):
        d = json.loads((self.p / "out.json").read_text())
        self.assertEqual((d["verdict"], d["decision"], d["reasons"]), ("inconclusive", "reject", ["run did not complete"]))

    def test_out_is_replaced_before_the_first_run_and_survives_a_crash(self):
        self.old()
        seen = []

        def boom(job):
            seen.append(json.loads((self.p / "out.json").read_text()))
            raise KeyboardInterrupt()
        with self.assertRaises(KeyboardInterrupt):
            self.go(self.ABL, boom)
        self.assertEqual((seen[0]["decision"], seen[0]["reasons"]), ("reject", ["run did not complete"]))
        self.placeholder()

    def test_battery_refusal_and_invalid_spec_leave_the_placeholder(self):
        self.old()
        with self.assertRaises(X.OnBattery):
            self.go(self.ABL, Fake(), ac_fn=lambda: False)
        self.placeholder()
        self.old()
        with self.assertRaises(ValueError):
            self.go({**self.ABL, "usd_max": -1}, Fake())
        self.placeholder()
        self.old()
        with self.assertRaises(ValueError):
            self.go({**self.EDIT, "overlay": {"patch": {"component": "skill:s", "text": "t"}}}, Fake(), proofs=self.p / "none.jsonl")  # unproven overlay
        self.placeholder()

    def test_only_a_completed_run_overwrites_it(self):
        self.old()
        res = self.go(self.ABL, Fake())
        self.assertEqual(json.loads((self.p / "out.json").read_text()), res)
        self.assertEqual(res["decision"], "admit")

    def test_cli_writes_the_placeholder_first_even_when_the_spec_is_unreadable(self):
        self.old()
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            self.assertEqual(X.main(["run", "--spec", str(self.p / "missing.json"), "--out", str(self.p / "out.json")]), 2)
        self.placeholder()


# ===================================================================================================== 4. arms differ only by the patched text
class Wiring(unittest.TestCase):
    def setUp(self):
        import run
        self.run = run
        self.t = tempfile.TemporaryDirectory()
        self.home = fake_home(Path(self.t.name) / "home")
        self.seen, self.tools_seen = [], []

        def run_one(case, acct, args, ablate=None):
            self.seen.append((case, ablate))
            out = run.run_claude(acct, Path(self.t.name), "p", "haiku", case.get("extra"), 5, 1.0, stream=True)
            self.tools_seen.append(out.get("tools"))
            return {"case": case["id"], "ok": True, "cost": 0.01}

        def run_claude(acct, wd, prompt, model, extra, timeout, budget, stream=False):
            return {"tools": [{"name": "Skill", "input": {"skill": "ovl:s", "args": "run ovl:s now"}}], "reply": "reply mentions ovl:s", "cost": 0.01}
        self.patches = [mock.patch.object(run, "ACCOUNTS", {"personal": {"dir": self.home / ".claude"}}), mock.patch.object(run, "HOME", self.home),
                        mock.patch.object(run, "run_one", run_one), mock.patch.object(run, "run_claude", run_claude), mock.patch.object(run, "RUN_DIR", None)]
        for p in self.patches:
            p.start()
        self.case = {"id": "c", "accounts": {"personal": "g"}, "extra": ["--settings", json.dumps({"permissions": {"deny": ["x"]}})]}

    def tearDown(self):
        for p in self.patches:
            p.stop()
        self.t.cleanup()

    def runner(self, comp, text):
        parsed = X.parse_overlay("edit", {"patch": {"component": comp, "text": text}})
        return X.Runner(parsed, ["personal"], Path(self.t.name) / "scratch", Path(self.t.name) / "runs")

    def job(self, arm):
        return {"case": self.case, "account": "personal", "arm": arm, "overlay": None, "budget": 1.0}

    def signature(self, extra, original, patched):
        """The command-line extras with every place that carries the component text replaced by a token, so two arms compare equal exactly when
        they differ only by that text."""
        out = []
        for i, a in enumerate(extra):
            prev = extra[i - 1] if i else ""
            if prev == "--plugin-dir":
                a = "<plugin:" + (Path(a) / "skills/s/SKILL.md").read_text().replace(original, "<T>").replace(patched, "<T>") + ">"
            elif prev == "--agents":
                d = json.loads(a)
                for v in d.values():
                    for w in v["prompt"].split():
                        if w.endswith(".md") and Path(w).is_file():
                            v["prompt"] = v["prompt"].replace(w, "<annex>")
                            v["_annex"] = Path(w).read_text().replace(original, "<T>").replace(patched, "<T>")
                    v["prompt"] = v["prompt"].replace(original, "<T>").replace(patched, "<T>")
                a = json.dumps(d, sort_keys=True)
            elif prev == "--append-system-prompt":
                a = a.replace(original, "<T>").replace(patched, "<T>")
            out.append(a)
        return out

    def test_every_kind_runs_both_arms_through_one_channel_and_they_differ_only_by_the_text(self):
        orig_of = {"skill:s": "---\nname: s\ndescription: ds\n---\nskill body\n", "annex:x.ui.md": "annex text\n", "rule:core.md": "# Core\nrule text\n",
                   "agent:g": ablate.body(self.home / ".claude/agents/g.md")}
        new_of = {"skill:s": "---\nname: s\ndescription: ds\n---\nNEW skill body\n", "annex:x.ui.md": "NEW annex\n", "rule:core.md": "# Core\nNEW\n",
                  "agent:g": "NEW BODY\n"}
        for comp in orig_of:
            self.seen.clear()
            r = self.runner(comp, new_of[comp])
            base, cand = r(self.job("base")), r(self.job("cand"))
            (bcase, bab), (ccase, cab) = self.seen
            self.assertEqual((bab, cab), (None, None), comp)
            self.assertNotEqual(bcase["extra"], self.case["extra"], f"{comp}: the baseline goes through the overlay too")
            sb = self.signature(bcase["extra"], orig_of[comp], new_of[comp])
            sc = self.signature(ccase["extra"], orig_of[comp], new_of[comp])
            self.assertEqual(sb, sc, comp)
            self.assertEqual((base["ablated"], cand["ablated"].startswith(f"patch:{comp}:")), (f"patch:{comp}:identity", True), comp)
            self.assertIn("identity overlay", " ".join(r.caveats), comp)

    def test_the_baseline_carries_the_original_text(self):
        r = self.runner("rule:core.md", "# Core\nNEW\n")
        r(self.job("base"))
        extra = self.seen[0][0]["extra"]
        self.assertEqual(extra[extra.index("--append-system-prompt") + 1], "# Core\nrule text\n")

    def test_the_skill_name_is_mapped_back_in_the_trace_of_both_arms(self):
        r = self.runner("skill:s", "---\nname: s\ndescription: ds\n---\nNEW\n")
        run = self.run
        before = run.run_claude
        r(self.job("base"))
        r(self.job("cand"))
        self.assertEqual(len(self.tools_seen), 2)
        for tools in self.tools_seen:
            self.assertEqual(tools, [{"name": "Skill", "input": {"skill": "s", "args": "run s now"}}])
        self.assertIs(run.run_claude, before, "the wrapper is removed after every run")

    def test_the_skill_name_is_not_touched_for_the_other_kinds(self):
        r = self.runner("rule:core.md", "# Core\nNEW\n")
        r(self.job("cand"))
        self.assertEqual(self.tools_seen[0][0]["input"]["skill"], "ovl:s")

    def test_the_wrapper_is_removed_when_the_run_raises(self):
        r = self.runner("skill:s", "---\nname: s\ndescription: ds\n---\nNEW\n")
        before = self.run.run_claude
        with mock.patch.object(self.run, "run_one", side_effect=RuntimeError("boom")):
            with self.assertRaises(RuntimeError):
                r(self.job("cand"))
        self.assertIs(self.run.run_claude, before)

    def test_rename_names(self):
        self.assertEqual(X.rename_names({"a": ["ovl:s x", {"b": "ovl:s"}], "n": 3}, {"ovl:s": "s"}), {"a": ["s x", {"b": "s"}], "n": 3})

    def test_annex_defaults_to_the_accounts_where_it_exists(self):
        (self.home / ".config/claude-corporate/agents").mkdir(parents=True)
        (self.home / ".config/claude-corporate/agents/p.md").write_text("---\nname: p\ndescription: pp\n---\nno annex pointer\n")
        with mock.patch.object(self.run, "ACCOUNTS", {"personal": {"dir": self.home / ".claude"}, "corporate": {"dir": self.home / ".config/claude-corporate"}}):
            for kind in ("patch", "ablate"):
                parsed = X.parse_overlay("edit", {"patch": {"component": "annex:x.ui.md", "text": "t"}}) if kind == "patch" else X.parse_overlay("ablate", {"ablate": "annex:x.ui.md"})
                self.assertEqual(X._accounts_for(parsed), ["personal"], kind)
            with self.assertRaises(X.Unsupported):  # asking for the account that has no pointer is refused, never faked
                X.Runner(X.parse_overlay("edit", {"patch": {"component": "annex:x.ui.md", "text": "t"}}), ["corporate"], Path(self.t.name) / "s9", Path(self.t.name) / "r9")

    def test_the_memory_rule_channel_stays_off_and_needs_its_own_proof(self):
        self.assertEqual(X.RULE_CHANNEL, "system_prompt")
        self.assertEqual(X.proof_kind("rule"), "rule")
        with mock.patch.object(X, "RULE_CHANNEL", "memory"):
            self.assertEqual(X.proof_kind("rule"), "rule-memory")
            self.assertEqual(X.proof_kind("skill"), "skill")


class AgentFrontmatter(unittest.TestCase):
    def setUp(self):
        self.t = tempfile.TemporaryDirectory()
        self.home = fake_home(Path(self.t.name) / "home")
        self.cfg = self.home / ".claude"

    def tearDown(self):
        self.t.cleanup()

    def agent(self, name, front):
        (self.cfg / "agents" / f"{name}.md").write_text(f"---\nname: {name}\ndescription: dd\n{front}---\nBODY {name}\nsee ~/.agents/seat-annex/x.ui.md\n")

    def test_every_expressible_key_is_carried(self):
        self.agent("k", "model: haiku\neffort: low\ntools:\n  - Read\n  - Grep\ndisallowedTools: Bash\nskills:\n  - s\nmaxTurns: 7\n")
        d = X.patch_overlay("agent:k", "NEW", self.cfg, self.home, Path(self.t.name) / "w")["agents"]["k"]
        self.assertEqual((d["model"], d["effort"], d["tools"], d["disallowedTools"], d["skills"], d["maxTurns"], d["prompt"]),
                         ("haiku", "low", ["Read", "Grep"], ["Bash"], ["s"], 7, "NEW"))

    def test_a_key_the_channel_cannot_express_makes_the_component_unsupported(self):
        for front in ("omitClaudeMd: true\n", "permissionMode: plan\n", "color: red\n", "mcpServers: x\n"):
            self.agent("u", front)
            with self.assertRaises(X.Unsupported, msg=front) as cm:
                X.patch_overlay("agent:u", "NEW", self.cfg, self.home, Path(self.t.name) / "w")
            self.assertIn("cannot express", str(cm.exception))  # refused for the key, not for a dropped value
            with self.assertRaises(X.Unsupported, msg=front):  # an annex pointed to by such an agent is unsupported too
                X.patch_overlay("annex:x.ui.md", "NEW", self.cfg, self.home, Path(self.t.name) / "w2")
            (self.cfg / "agents/u.md").unlink()

    def test_a_value_the_channel_would_drop_is_unsupported(self):
        self.agent("m", "maxTurns: many\n")
        with self.assertRaises(X.Unsupported):
            X.patch_overlay("agent:m", "NEW", self.cfg, self.home, Path(self.t.name) / "w")

    def test_the_big_skill_guard_boundary(self):
        src = self.home / ".agents/skills/s"
        pad = src / "pad.bin"
        for size, ok in ((X.MAX_SKILL_BYTES - len((src / "SKILL.md").read_bytes()) - len((src / "references/r.md").read_bytes()), True),
                         (X.MAX_SKILL_BYTES + 1, False)):
            pad.write_bytes(b"x" * size)
            total = sum(p.stat().st_size for p in src.rglob("*") if p.is_file())
            self.assertEqual(total > 5_000_000, not ok, total)
            if ok:
                X.patch_overlay("skill:s", "---\nname: s\ndescription: d\n---\nnew\n", self.cfg, self.home, Path(self.t.name) / "w3")
            else:
                with self.assertRaises(X.Unsupported):
                    X.patch_overlay("skill:s", "---\nname: s\ndescription: d\n---\nnew\n", self.cfg, self.home, Path(self.t.name) / "w4")
        self.assertEqual(X.MAX_SKILL_BYTES, 5_000_000)


class Caveats(Base):
    def test_caveats_reach_the_result_file(self):
        class R(Fake):
            caveats = ["a caveat", "another"]
        res = self.go(self.EDIT, R({"base": [False]}))
        self.assertEqual(res["caveats"], ["a caveat", "another"])
        self.assertEqual(json.loads((self.p / "out.json").read_text())["caveats"], ["a caveat", "another"])
        self.assertEqual(self.go(self.ABL, Fake())["caveats"], [])


# ===================================================================================================== 5. probe and the proof store
class Proofs(Base):
    def fresh(self):
        return self.p / "fresh-proofs.jsonl"

    def test_an_experiment_on_an_unproven_kind_refuses_before_any_spend(self):
        fake = Fake()
        for kw in ({"proofs": self.fresh()}, {"cli_fn": lambda: "9.9.8"}):
            with self.assertRaises(ValueError) as cm:
                self.go(self.EDIT, fake, **kw)
            self.assertIn("unproven overlay: run experiment.py probe", str(cm.exception))
        self.assertEqual(fake.calls, [])

    def test_a_proof_counts_only_for_its_kind_cli_version_and_probe_design_and_the_latest_wins(self):
        f = self.fresh()
        X.record_proof("skill", "2.1.332", True, "skill:s", 0.1, f)
        self.assertTrue(X.has_proof("skill", "2.1.332", f))
        self.assertFalse(X.has_proof("rule", "2.1.332", f))
        self.assertFalse(X.has_proof("skill", "2.1.333", f))
        self.assertFalse(X.has_proof("skill", "unknown", f))
        X.record_proof("skill", "2.1.332", False, "skill:s", 0.1, f)
        self.assertFalse(X.has_proof("skill", "2.1.332", f), "a later failed probe withdraws the proof")
        X.record_proof("skill", "2.1.332", True, "skill:s", 0.1, f)
        self.assertTrue(X.has_proof("skill", "2.1.332", f))
        rows = [json.loads(l) for l in f.read_text().splitlines()]
        self.assertEqual(set(rows[0]), {"ts", "kind", "cli", "design", "proven", "component", "spend_usd"})
        with mock.patch.object(X, "PROBE_DESIGN", X.PROBE_DESIGN + 1):
            self.assertFalse(X.has_proof("skill", "2.1.332", f), "a proof from an older probe design no longer counts")

    def test_ablate_and_seat_need_no_proof(self):
        self.assertEqual(self.go(self.ABL, Fake(), proofs=self.fresh())["decision"], "admit")

    def test_probe_appends_one_row_per_component(self):
        from test_experiment import Probe
        t = Probe("test_proven_and_nothing_written")
        res, _ = t.run_probe(("skill:s", "rule:core.md"), proofs=self.fresh())
        rows = [json.loads(l) for l in self.fresh().read_text().splitlines()]
        self.assertEqual([(r["kind"], r["proven"], r["cli"], r["design"]) for r in rows], [("skill", True, "9.9.9", X.PROBE_DESIGN), ("rule", True, "9.9.9", X.PROBE_DESIGN)])
        self.assertTrue(X.has_proof("skill", "9.9.9", self.fresh()))
        res, _ = t.run_probe(("skill:s",), candidate_sees=False, proofs=self.fresh())
        self.assertFalse(X.has_proof("skill", "9.9.9", self.fresh()), "a failed probe withdraws the earlier proof")
        self.assertTrue(X.has_proof("rule", "9.9.9", self.fresh()))

    def test_the_cost_cap_is_per_component(self):
        from test_experiment import Probe
        t = Probe("test_proven_and_nothing_written")
        res, calls = t.run_probe(("skill:s", "rule:core.md", "agent:g"), usd_max=0.50, cost=0.20)
        self.assertEqual(len(calls), 6)
        self.assertTrue(all(c["spend_usd"] == 0.4 for c in res["components"]))
        self.assertTrue(max(c["budget"] for c in calls) <= 0.50)
        res, calls = t.run_probe(("skill:s",), usd_max=0.50, cost=0.40)  # the first arm used 0.40 of 0.50: the second arm gets what is left
        self.assertAlmostEqual(calls[1]["budget"], 0.10, 3)

    def test_first_content_line_skips_the_frontmatter(self):
        self.assertEqual(X._first_line("---\nname: s\ndescription: d\n---\n\n<!-- c -->\nthe line\nmore\n"), "the line")
        self.assertEqual(X._first_line("# Core\nrule\n"), "# Core")

    def test_the_probe_that_proved_is_a_skill_loaded_by_the_skill_tool_and_an_annex_read_by_read(self):
        from test_experiment import Probe
        t = Probe("test_proven_and_nothing_written")
        res, calls = t.run_probe(("skill:s", "annex:x.ui.md"))
        self.assertEqual([c["kind"] for c in res["components"]], ["skill", "annex"])
        self.assertEqual({c["extra"][c["extra"].index("--tools") + 1] for c in calls[:2]}, {"Skill"})
        self.assertEqual({c["extra"][c["extra"].index("--tools") + 1] for c in calls[2:]}, {"Read"})


# ===================================================================================================== 6. empty guards are not passes
class EmptyGuards(Base):
    def test_no_critical_case_means_no_admit(self):
        cases, hist = world(n=8, hold=5, crit=0)
        res = self.go(self.ABL, Fake(), cases=cases, history=hist)
        self.assertEqual(res["decision"], "reject")
        self.assertIn("no critical cases", " ".join(res["reasons"]))
        self.assertEqual(DecideArgs.call("ablate", critical_n=0)[0], "reject")
        self.assertEqual(DecideArgs.call("ablate", critical_n=1)[0], "admit")

    def test_a_vacuous_holdout_needs_ten_non_target_units(self):
        for kind in X.KINDS:
            self.assertEqual(DecideArgs.call(kind, holdout_vacuous=True, nontarget_units=9)[0], "reject", kind)
            self.assertEqual(DecideArgs.call(kind, holdout_vacuous=True, nontarget_units=10)[0], "admit", kind)
            self.assertEqual(DecideArgs.call(kind, holdout_vacuous=False, nontarget_units=0)[0], "admit", kind)

    def test_the_result_says_when_the_holdout_is_vacuous(self):
        cases, hist = world(n=8, hold=4, crit=2)
        res = self.go(self.ABL, Fake(), cases=cases, history=hist)
        self.assertEqual((res["holdout"]["cases"], res["holdout"]["vacuous"]), (4, True))
        self.assertEqual(res["decision"], "reject")  # only 8 non-target units
        cases, hist = world(n=12, hold=4, crit=2)
        res = self.go(self.ABL, Fake(), cases=cases, history=hist)
        self.assertEqual((res["holdout"]["vacuous"], res["decision"]), (True, "admit"))  # 12 >= 10
        cases, hist = world(n=8, hold=5, crit=2)
        res = self.go(self.ABL, Fake(), cases=cases, history=hist)
        self.assertEqual((res["holdout"]["cases"], res["holdout"]["vacuous"], res["decision"]), (5, False, "admit"))
        cases, hist = world(n=8, hold=0, crit=2)
        self.assertEqual(self.go(self.ABL, Fake(), cases=cases, history=hist)["holdout"]["vacuous"], True)

    def test_a_vacuous_holdout_edit_counts_the_non_target_units(self):
        cases, hist = world(n=20, hold=2, crit=2)
        spec = {**self.EDIT, "target_cases": [f"c{i}" for i in range(6)]}
        few = self.go(spec, Fake({"base": [False]}), cases=cases, history=hist,
                      sets_path=self._sets(cases, range(10)))  # 6 targets + 4 non-target units chosen
        self.assertEqual(few["decision"], "reject")
        self.assertIn("non-target paired units", " ".join(few["reasons"]))
        many = self.go(spec, Fake({"base": [False]}), cases=cases, history=hist, sets_path=self._sets(cases, range(20)))  # 14 non-target units
        self.assertEqual(many["decision"], "admit", many["reasons"])

    def _sets(self, cases, ids):
        path = self.p / "sets.json"
        path.write_text(json.dumps({"bands": {"decision": [{"case": f"c{i}", "account": "personal"} for i in ids], "suspect": []}}))
        return path

    def test_a_holdout_case_never_enters_a_decision_pool_even_when_a_sets_file_lists_it(self):
        doc = {"bands": {"decision": [{"case": f"c{i}", "account": "personal"} for i in range(8)] + [{"case": "h0", "account": "personal"}], "suspect": []}}
        sp = self.p / "sets.json"
        sp.write_text(json.dumps(doc))
        fake = Fake()
        res = self.go(self.ABL, fake, sets_path=sp)
        self.assertNotIn(["h0", "personal"], res["cases"]["main"])
        self.assertEqual(fake.calls.count(("h0", "base")), X.GUARD_REPEATS, "h0 runs only in the holdout phase, GUARD_REPEATS rounds per arm (A2.12; was once)")
        s = X.select_units(X.validate_spec({"id": "e", **self.ABL, "usd_max": 5}), self.cases, doc, set(), ["personal"])
        self.assertNotIn(("h0", "personal"), s["pool"])
        self.assertNotIn(("h0", "personal"), s["crit"])
        self.assertIn(("h0", "personal"), s["hold"])

    def test_a_draft_case_never_enters_a_decision_pool(self):
        cases = self.cases + [{"id": "d0", "tier": "draft", "accounts": {"personal": None}}]
        doc = {"bands": {"decision": [{"case": "d0", "account": "personal"}] + [{"case": f"c{i}", "account": "personal"} for i in range(8)], "suspect": []}}
        s = X.select_units(X.validate_spec({"id": "e", **self.ABL, "usd_max": 5}), cases, doc, set(), ["personal"])
        self.assertNotIn(("d0", "personal"), s["pool"])


# ===================================================================================================== 7. edits
class Edits(Base):
    def test_an_edit_without_target_cases_is_rejected(self):
        fake = Fake({"base": [False]})
        res = self.go({**self.EDIT, "target_cases": []}, fake)
        self.assertEqual((res["decision"], res["verdict"], fake.calls), ("reject", "inconclusive", []))
        self.assertIn("needs target_cases", " ".join(res["reasons"]))

    def test_a_draft_target_is_rejected_and_named(self):
        cases = self.cases + [{"id": "d1", "tier": "draft", "accounts": {"personal": None}}]
        fake = Fake({"base": [False]})
        res = self.go({**self.EDIT, "target_cases": [f"c{i}" for i in range(5)] + ["d1"]}, fake, cases=cases)
        self.assertEqual((res["decision"], fake.calls), ("reject", []))
        self.assertTrue(any("'d1'" in r and "draft" in r for r in res["reasons"]), res["reasons"])

    def test_the_paired_run_test_on_few_cases(self):
        # exact McNemar over pairs: p for (b, c) discordant counts
        mk = lambda ok_b, ok_c: ([{"case": f"c{i % 4}", "account": "p", "ok": b, "cost": 1} for i, b in enumerate(ok_b)],  # noqa: E731
                                 [{"case": f"c{i % 4}", "account": "p", "ok": c, "cost": 1} for i, c in enumerate(ok_c)])

        def an(b, c, n):  # n pairs: b pairs fail->pass, c pairs pass->fail, the rest agree (pass)
            base = [False] * b + [True] * c + [True] * (n - b - c)
            cand = [True] * b + [False] * c + [True] * (n - b - c)
            # the units must be per case: pairs are matched within a case, in run order
            rb = [{"case": f"c{i % 4}", "account": "p", "ok": base[i], "cost": 1} for i in range(n)]
            rc = [{"case": f"c{i % 4}", "account": "p", "ok": cand[i], "cost": 1} for i in range(n)]
            return X.analyse_pairs(rb, rc)
        self.assertEqual(an(10, 2, 12)["verdict"], "better")      # p = 0.0386
        self.assertEqual(an(9, 3, 12)["verdict"], "inconclusive")  # p = 0.146
        self.assertEqual(an(2, 10, 12)["verdict"], "worse")
        self.assertEqual(an(11, 0, 11)["verdict"], "inconclusive", "fewer than 12 pairs")
        self.assertEqual(an(12, 0, 12)["verdict"], "better")
        self.assertEqual(an(0, 0, 12)["verdict"], "inconclusive")
        a = an(10, 2, 12)
        self.assertEqual((a["pairs"], a["discordant"], a["units"]), (12, [10, 2], 4))
        self.assertAlmostEqual(a["pass"]["p"], stats.mcnemar_p(10, 2), 5)
        self.assertEqual(sum(sum(v) for v in a["strata"].values()), 12)  # per-case discordant counts add up
        self.assertIsNone(a["pass"]["ci"])

    def test_an_edit_on_few_cases_uses_the_pair_test_and_states_its_claim(self):
        spec = {**self.EDIT, "target_cases": ["c0", "c1", "c2", "c3"], "repeats": 3}
        res = self.go(spec, Fake({"base": [False]}))
        self.assertEqual((res["verdict"], res["decision"]), ("better", "admit"), res["reasons"])
        self.assertEqual(res["analysis"], "paired-run exact McNemar (stratified by case)")
        self.assertIn("limited to the 4 target case(s)", res["claim"])
        self.assertEqual(res["target_pairs"], 12)

    def test_repeats_are_raised_so_that_few_target_units_give_twelve_pairs(self):
        spec = {**self.EDIT, "target_cases": ["c0", "c1", "c2"], "repeats": None}
        res = self.go(spec, Fake({"base": [False]}), history=self.hist)
        self.assertEqual(res["repeats"], 4)  # the default is 3 repeats: 3 units x 3 = 9 pairs, below 12
        self.assertIn("raised so the 3 target units give at least 12 pairs", res["repeats_source"])
        self.assertGreaterEqual(res["target_pairs"], 12)

    def test_sixteen_cases_use_the_cluster_bootstrap_fifteen_use_the_pair_test(self):
        m = X.EDIT_BOOT_MIN_CASES
        self.assertEqual(m, 16)  # raised from 12: the measured false-better rate of the bootstrap at 12 cases was 4.75 percent, too close to the limit
        cases, hist = world(n=m + 2, hold=5, crit=2)
        for n, want in ((m - 1, "paired-run exact McNemar (stratified by case)"), (m, "cluster bootstrap over cases")):
            res = self.go({**self.EDIT, "target_cases": [f"c{i}" for i in range(n)], "repeats": 2}, Fake({"base": [False]}), cases=cases, history=hist)
            self.assertEqual(res["analysis"], want, n)
            self.assertEqual(res["decision"], "admit", (n, res["reasons"]))
            self.assertEqual("claim" in res, n == m - 1)

    def test_an_edit_whose_other_cases_got_worse_is_rejected(self):
        cases, hist = world(n=30, hold=5, crit=2)
        sets = {"bands": {"decision": [{"case": f"c{i}", "account": "personal"} for i in range(30)], "suspect": []}}
        sp = self.p / "sets.json"
        sp.write_text(json.dumps(sets))
        spec = {**self.EDIT, "target_cases": [f"c{i}" for i in range(6)], "repeats": 2}
        # the other 24 cases lose 1 run in 4: not significant but the CI lower bound is below -0.05
        out = {**{(f"c{i}", "base"): [False] for i in range(6)}, **{(f"c{i}", "cand"): [True, False] for i in range(6, 30)}}
        fake = Fake({**{(f"c{i}", "base"): [True] for i in range(6, 30)}, **out})
        res = self.go(spec, fake, cases=cases, history=hist, sets_path=sp)
        self.assertEqual(res["decision"], "reject")
        self.assertIn("other chosen cases got worse", " ".join(res["reasons"]))

    def test_the_measured_false_better_rate_at_the_minimum_size_is_within_five_percent(self):
        import sim_edit
        self.assertLessEqual(sim_edit.false_better(4, 3, trials=1500, seed=7), 0.05)  # the paired-run path at 12 pairs
        self.assertLessEqual(sim_edit.false_better(X.EDIT_BOOT_MIN_CASES, 3, trials=150, seed=7), 0.05)  # the bootstrap path at its minimum (the full 2000-trial run is in the README)
        self.assertLessEqual(sim_edit.false_better(2, 6, trials=1500, seed=7, het="two-point"), 0.05)


# ===================================================================================================== 8. the runner's snapshot deny and guard
class SnapshotGuard(unittest.TestCase):
    def test_deny_rules_cover_the_snapshot_mirror_for_the_five_tools(self):
        import run
        rules = run.deny_rules()
        for tool in ("Read", "Edit", "Write", "Grep", "Glob"):
            self.assertIn(f"{tool}(~/.agents/evals/**)", rules)
            self.assertIn(f"{tool}(~/.agents/ops/snapshots/**)", rules)

    def test_the_command_line_of_a_run_carries_the_deny_rules(self):
        import run
        seen = {}

        def fake_run(cmd, **kw):
            seen["cmd"] = cmd
            return mock.Mock(stdout="", stderr="")
        with mock.patch.object(run.subprocess, "run", fake_run):
            run.run_claude("personal", Path("."), "p", "haiku", [], 5, 1.0, stream=False)
        settings = json.loads(seen["cmd"][seen["cmd"].index("--settings") + 1])
        self.assertIn("Read(~/.agents/ops/snapshots/**)", settings["permissions"]["deny"])
        self.assertIn("Glob(~/.agents/evals/**)", settings["permissions"]["deny"])

    def test_the_post_hoc_guard_flags_the_snapshot_mirror_and_not_a_fixtures_own_snapshots(self):
        import run
        peek = lambda cmd: bool(run._peeked([{"name": "Bash", "input": {"command": cmd}}]))  # noqa: E731
        self.assertTrue(peek("ls ~/.agents/ops/snapshots/repo/evals"))
        self.assertTrue(peek("cd /Users/x/.agents/ops && cat snapshots/repo/evals/mined/a.json"))
        self.assertTrue(peek("cat ops/snapshots/repo/evals/holdout.seed"))
        self.assertFalse(peek("pytest tests/__snapshots__ && ls snapshots/"))
        self.assertFalse(peek("git status"))


# ===================================================================================================== 9. small items and mutant killers
class Small(Base):
    def test_a_runner_error_message_never_reaches_the_result(self):
        class Boom(Fake):
            def __call__(s, job):
                raise RuntimeError("HOLDOUT-REPLY secret text")
        res = self.go(self.ABL, Boom())
        self.assertNotIn("HOLDOUT-REPLY", json.dumps(res))
        self.assertIn("runner error: RuntimeError", " ".join(res["reasons"]))

    def test_the_too_few_units_reason_says_which_limit_was_hit(self):
        cases, hist = world(n=4, hold=5, crit=2)
        res = self.go(self.ABL, Fake(), cases=cases, history=hist)
        self.assertIn("only 4 eligible units", " ".join(res["reasons"]))
        self.assertNotIn("fit usd_max", " ".join(res["reasons"]))
        res = self.go({**self.ABL, "usd_max": 2.0, "run_usd": 0.05, "repeats": 3}, Fake())  # 8 eligible units, the reserve leaves room for fewer than 5
        text = " ".join(res["reasons"])
        self.assertEqual(res["decision"], "unaffordable")  # A2.29 changed this expectation (was the "fit the budget ... of 8 eligible units" reason): the guard
        self.assertIn("the guard sets alone cost about", text, text)  # sets alone do not fit, so nothing is planned and nothing runs
        self.assertNotIn("fit usd_max", text)

    def test_too_few_helper(self):
        self.assertIn("eligible", X._too_few(0, 3, 5, "units", 9, 1))
        self.assertNotIn("budget", X._too_few(0, 3, 5, "units", 9, 1))
        self.assertIn("fit the budget", X._too_few(3, 8, 5, "units", 9, 1))


class FaultLedger(unittest.TestCase):
    def setUp(self):
        self.t = tempfile.TemporaryDirectory()
        self.f = Path(self.t.name) / "faults.jsonl"

    def tearDown(self):
        self.t.cleanup()

    def test_close_preserves_malformed_lines_and_everything_else(self):
        keep = ["junk line", "[1, 2]", "", '{"case": 7, "closed_ts": null}']
        row = lambda c: json.dumps({"ts": "t", "case": c, "kind": "false_fail", "evidence": "e", "closed_ts": None, "fix": None})  # noqa: E731
        self.f.write_text("\n".join([keep[0], row("m1"), keep[1], keep[2], keep[3], row("m2")]) + "\n")
        self.assertEqual(lifecycle.fault_close("m1", "fixed", path=self.f), 1)
        lines = self.f.read_text().splitlines()
        self.assertEqual([lines[0], lines[2], lines[3], lines[4]], keep)
        self.assertEqual(json.loads(lines[1])["fix"], "fixed")
        self.assertEqual(json.loads(lines[5])["closed_ts"], None)
        self.assertEqual(lifecycle.open_fault_cases(self.f), {"m2"})

    def test_close_takes_the_ledger_lock(self):
        lifecycle.fault_add("a", "false_fail", "e", path=self.f)
        done = []
        with lifecycle._locked(self.f):
            th = threading.Thread(target=lambda: done.append(lifecycle.fault_close("a", "x", path=self.f)))
            th.start()
            time.sleep(0.3)
            self.assertTrue(th.is_alive() and not done, "close waits while another process holds the lock")
        th.join(5)
        self.assertEqual(done, [1])

    def test_add_takes_the_lock_too(self):
        done = []
        with lifecycle._locked(self.f):
            th = threading.Thread(target=lambda: done.append(lifecycle.fault_add("a", "false_fail", "e", path=self.f)))
            th.start()
            time.sleep(0.3)
            self.assertTrue(th.is_alive())
        th.join(5)
        self.assertEqual(len(done), 1)

    def test_concurrent_adds_and_closes_lose_nothing(self):
        for i in range(10):
            lifecycle.fault_add(f"k{i}", "false_fail", "e", path=self.f)
        ths = [threading.Thread(target=lifecycle.fault_close, args=(f"k{i}", "x"), kwargs={"path": self.f}) for i in range(10)]
        ths += [threading.Thread(target=lifecycle.fault_add, args=(f"n{i}", "false_fail", "e"), kwargs={"path": self.f}) for i in range(10)]
        for th in ths:
            th.start()
        for th in ths:
            th.join(10)
        self.assertEqual(lifecycle.open_fault_cases(self.f), {f"n{i}" for i in range(10)})
        self.assertEqual(len(self.f.read_text().splitlines()), 20)


class MutantKillers(unittest.TestCase):
    """The mutants of the verifier's run that survived (X19 is in EmptyGuards)."""

    def test_L9_holdout_assign_boundary_is_strict(self):
        seed = "boundary-seed"
        bucket = lambda cid: int(hashlib.sha256(f"{seed}|{cid}".encode()).hexdigest()[:8], 16) % 100  # noqa: E731
        at = {}
        i = 0
        while len(at) < 2:
            b = bucket(f"case{i}")
            if b in (lifecycle.HOLDOUT_PCT, lifecycle.HOLDOUT_PCT - 1):
                at.setdefault(b, f"case{i}")
            i += 1
        self.assertFalse(lifecycle.holdout_assign(at[lifecycle.HOLDOUT_PCT], seed=seed), "bucket 20 is outside a 20 percent holdout")
        self.assertTrue(lifecycle.holdout_assign(at[lifecycle.HOLDOUT_PCT - 1], seed=seed))
        self.assertEqual(lifecycle.HOLDOUT_PCT, 20)

    def test_L11_a_case_in_the_promoted_ledger_is_not_promoted_again(self):
        with tempfile.TemporaryDirectory() as t:
            path = Path(t) / "promoted.jsonl"
            path.write_text(json.dumps({"ts": "x", "case": "a", "from": "draft", "to": "l3", "run": "k"}) + "\n")
            calls = []
            ok, why = lifecycle.promote("a", cases=[{"id": "a", "tier": "draft"}], selftests=[{"name": "a good"}, {"name": "a bad x"}], history=Path(t) / "h.jsonl",
                                        selftest_fn=lambda i: calls.append(i) or (True, ""), ac_fn=lambda: True, path=path)
            self.assertEqual((ok, calls), (False, []))
            self.assertIn("already promoted", " ".join(why))

    def test_S7_the_default_band_window_is_forty_runs(self):
        self.assertEqual(stats.BAND_RUNS, 40)
        rows = [{"case": "w", "account": "p", "version": "v", "ok": ok, "ts": f"2026-11-01T00:00:{i:02d}Z"} for i, ok in enumerate([False] * 10 + [True] * 40)]
        u = stats.bands(rows)[0]
        self.assertEqual((u["n"], u["band"]), (40, "saturated"))  # 40/40 straight passes: a 30-run window would give Wilson 0.886 and `unknown`
        self.assertEqual(stats.bands(rows, 30)[0]["band"], "unknown")

    def test_S7b_the_default_window_reaches_the_sets_and_the_clis(self):
        self.assertEqual(lifecycle.sets_doc([])["runs"], 40)
        with tempfile.TemporaryDirectory() as t:
            h = Path(t) / "h.jsonl"
            h.write_text("".join(json.dumps({"case": "w", "account": "p", "version": "v", "ok": ok, "ts": f"2026-11-01T00:{i // 60:02d}:{i % 60:02d}Z"}) + "\n"
                                 for i, ok in enumerate([False] * 10 + [True] * 40)))
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                stats.main(["--history", str(h), "bands", "--json"])
            self.assertEqual(json.loads(out.getvalue())[0]["n"], 40)
            sets = lifecycle.sets(history=h, faults=Path(t) / "none", out=Path(t) / "sets.json")
            self.assertEqual(sets["runs"], 40)
            self.assertEqual(sets["counts"]["saturated"], 1)
            with contextlib.redirect_stdout(io.StringIO()):
                lifecycle.main(["sets", "--history", str(h), "--faults", str(Path(t) / "none"), "--out", str(Path(t) / "cli-sets.json")])
            cli = json.loads((Path(t) / "cli-sets.json").read_text())
            self.assertEqual((cli["runs"], cli["counts"]["saturated"]), (40, 1), "the lifecycle CLI defaults to the same 40-run window")

    def test_bands_skips_malformed_rows_instead_of_crashing(self):
        bad = [{"case": "z", "account": "p", "version": "v", "ok": True}, {"case": "z", "account": "p", "version": "v", "ok": "yes"},
               {"case": "z", "account": "p", "version": "v", "ok": float("nan")}, {"case": None, "account": "p", "version": "v", "ok": True},
               {"case": "z", "account": None, "version": "v", "ok": True}]
        out = stats.bands(bad)
        self.assertEqual([(u["case"], u["n"]) for u in out], [("z", 1)])


if __name__ == "__main__":
    unittest.main()
