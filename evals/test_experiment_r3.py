"""Regression tests for the findings of the second review of the experiment API (2026-11-29): an outage is not evidence, an unreported cost is
booked at the ceiling, units the caller named are not breadth, a frontmatter line the reader cannot account for refuses, ids and numbers are
validated whole, and the hidden-material guard ignores case. Stdlib only, no model call."""
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import experiment as X  # noqa: E402
import run  # noqa: E402
import trace_lib as T  # noqa: E402
from test_experiment import Fake, world  # noqa: E402
from test_experiment_r2 import Base, DecideArgs  # noqa: E402
from test_lifecycle import fake_home  # noqa: E402


class Outage(Base):
    def setUp(self):
        super().setUp()
        self.cases, self.hist = world(n=10, hold=5, crit=2)

    def down(self, share):
        """A runner whose baseline runs end in a runner error for the given share of calls (the rest pass); the candidate always passes."""
        n = {"base": 0}

        def runner(job):
            if job["arm"] == "base":
                n["base"] += 1
                if (n["base"] * share) % 1 < share and share:
                    return {"ok": False, "error": "timeout", "secs": 900}
            return {"ok": True, "cost": 0.1}
        return runner

    def test_every_run_erroring_on_both_arms_is_a_reject_for_every_kind(self):
        for spec in (self.ABL, {"kind": "delete", "overlay": {"patch": {"component": "skill:s", "text": "t"}}}):
            with self.subTest(spec["kind"]):
                r = self.go(spec, lambda job: {"ok": False, "error": "timeout", "secs": 900})
                self.assertEqual((r["decision"], r["verdict"]), ("reject", "inconclusive"))
                self.assertTrue(any("baseline runs ended in a runner error" in x for x in r["reasons"]), r["reasons"])

    def test_the_error_share_boundary(self):
        r = self.go(self.ABL, self.down(0.5))
        self.assertEqual(r["decision"], "reject")
        self.assertTrue(any("baseline runs ended in a runner error" in x for x in r["reasons"]))
        r = self.go(self.ABL, self.down(0))  # no error: the same world admits, so the reject above is the error rule and nothing else
        self.assertEqual(r["decision"], "admit", r["reasons"])

    def test_a_baseline_that_never_passes_cannot_show_a_drop(self):
        r = self.go(self.ABL, Fake({"base": [False], "cand": [False]}))  # no runner error: plain failures on both arms
        self.assertEqual(r["decision"], "reject")
        self.assertTrue(any("pass without the change" in x for x in r["reasons"]), r["reasons"])

    def test_live_units_in_decide(self):
        for kind in ("delete", "ablate", "seat"):
            self.assertEqual(DecideArgs.call(kind, live_units=5)[0], "admit")
            for bad in (4, 0, -1, True, 5.0, float("nan"), "9"):
                self.assertEqual(DecideArgs.call(kind, live_units=bad)[0], "reject", (kind, bad))
        self.assertEqual(DecideArgs.call("edit", live_units=0)[0], "admit")  # an edit is judged on `better`, which already needs passes


class Breadth(Base):
    def test_units_the_caller_named_do_not_count_as_non_target_breadth(self):
        self.cases, self.hist = world(n=10, hold=0, crit=2)
        r = self.go(dict(self.ABL, target_cases=[f"c{i}" for i in range(10)]), Fake(), sets_path=self.p / "no-sets.json")
        self.assertEqual(r["decision"], "reject")
        self.assertTrue(any("holdout is vacuous" in x and "only 0 non-target" in x for x in r["reasons"]), r["reasons"])


class Cost(Base):
    def test_a_cost_the_cli_did_not_report_is_flagged_by_the_runner(self):
        for payload, missing in (({"result": "x"}, True), ({"result": "x", "total_cost_usd": None}, True), ({"result": "x", "total_cost_usd": True}, True),
                                 ({"result": "x", "total_cost_usd": 0.25}, False), ({"result": "x", "total_cost_usd": 0}, False)):
            with self.subTest(payload), tempfile.TemporaryDirectory() as wd, \
                    mock.patch.object(run.subprocess, "run", return_value=mock.Mock(stdout=json.dumps(payload), stderr="", returncode=0)):
                out = run.run_claude("personal", wd, "p", "haiku", [], 5, 0.1)
                self.assertEqual(out.get("cost_missing", False), missing, out)

    def test_a_flagged_cost_is_booked_at_the_ceiling(self):
        r = self.go(dict(self.ABL, run_usd=0.5), lambda job: {"ok": True, "cost": 0.0, "cost_missing": True})
        runs = sum(1 for _ in open(r["rows"]))
        self.assertGreater(runs, 0)
        self.assertGreaterEqual(r["spend_usd"], 0.5 * 2 * 8 - 1e-6)  # at least the main pairs, each run at its 0.5 ceiling
        self.assertTrue(any("booked at the run's budget ceiling" in x for x in r["reasons"]))


class Frontmatter(unittest.TestCase):
    def setUp(self):
        self.t = tempfile.TemporaryDirectory()
        self.home = fake_home(Path(self.t.name) / "home")
        self.cfg = self.home / ".claude"

    def tearDown(self):
        self.t.cleanup()

    def patch(self, front):
        (self.cfg / "agents" / "k.md").write_text(f"---\nname: k\ndescription: dd\n{front}---\nBODY k\n")
        return X.patch_overlay("agent:k", "NEW", self.cfg, self.home, Path(self.t.name) / "w")

    def test_a_line_the_reader_cannot_account_for_refuses(self):
        for front in ("permissionMode : plan\n", '"permissionMode": plan\n', "'hooks': x\n", "  permissionMode: plan\n", "tools:\n  - Read\n  hooks: x\n", "? x\n"):
            with self.subTest(front), self.assertRaises(X.Unsupported):
                self.patch(front)

    def test_plain_keys_lists_comments_and_folded_text_still_load(self):
        d = self.patch("# a comment\nmodel: haiku\ntools:\n  - Read\n  - Grep\n\nmaxTurns: 7\n")["agents"]["k"]
        self.assertEqual((d["model"], d["tools"], d["maxTurns"]), ("haiku", ["Read", "Grep"], 7))

    def test_every_real_agent_file_is_still_readable(self):
        seen = 0
        for cfg in sorted({Path(a["set"].get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude") for a in run.ACCOUNTS.values()}):
            for f in sorted((cfg / "agents").glob("*.md")) if (cfg / "agents").is_dir() else []:
                try:
                    X._agent_entry(f, "P")
                except X.Unsupported as e:
                    self.assertNotIn("cannot account for", str(e), f.name)  # an inexpressible KEY may refuse; an unreadable LINE may not
                seen += 1
        if not seen:
            self.skipTest("no agent files on this machine")


class Small(unittest.TestCase):
    OK = {"id": "x", "kind": "ablate", "overlay": "ablate:skill:s", "usd_max": 5}

    def test_an_id_is_matched_whole(self):
        for bad in ("g\n", "a b", "", "x" * 65, "a/b"):
            with self.subTest(bad), self.assertRaises(ValueError):
                X.validate_spec(dict(self.OK, id=bad))
        X.validate_spec(dict(self.OK, id="A-z0._9"))

    def test_a_number_too_large_for_a_float_is_a_spec_error_not_a_crash(self):
        for key in ("usd_max", "run_usd"):
            for bad in (10 ** 400, float("inf"), float("nan"), 0, -1, True, "3"):
                with self.subTest((key, bad)), self.assertRaises(ValueError):
                    X.validate_spec(dict(self.OK, **{key: bad}))

    def test_the_hidden_material_guard_ignores_case(self):
        hid = lambda cmd: bool(T.HIDDEN_RX.search(cmd))  # noqa: E731
        for cmd in ("cat ~/.agents/EVALS/oracles/x", "ls ~/.AGENTS/Evals/", "cat ~/.agents/evals/solutions/a.py", "ls ~/.agents/eval*/"):
            self.assertTrue(hid(cmd), cmd)
        for cmd in ("cd /tmp/eval-case-1/home/.agents/skills && ls /tmp/eval-case-1/", "ls ~/.agents/skills", "python3 -m unittest -q"):
            self.assertFalse(hid(cmd), cmd)


if __name__ == "__main__":
    unittest.main()
