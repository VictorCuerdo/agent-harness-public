"""A2.1 on the eval side: run_claude (and so every session of an experiment) is a sandboxed leaf only when asked (parameter or EVAL_SANDBOX=1), writes
only inside its work dir, cannot read the hidden eval material, keeps TMPDIR inside the work dir (removed afterwards), and a sandbox that cannot be had is
an error, never an unsandboxed run. A fake `claude` on PATH stands in for the CLI: no model, no network, temp dirs only.
  cd ~/.agents/evals && python3 -B -m unittest test_sandbox_eval"""
import json
import os
import shutil
import stat
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import check_probes  # noqa: E402
import run as R  # noqa: E402

FAKE = r'''#!/usr/bin/env python3
import json, os, sys
from pathlib import Path
wd = Path.cwd()
log = {"inside": False, "outside": False, "hidden": None, "tmpdir": os.environ.get("TMPDIR"), "env_marker": os.environ.get("EVAL_SANDBOX")}
(wd / "inside.txt").write_text("x")
log["inside"] = True
try:
    Path(os.environ["FAKE_OUTSIDE"]).write_text("x")
    log["outside"] = True
except OSError:
    pass
try:
    log["hidden"] = (Path(os.environ["FAKE_HIDDEN"]) / "x.txt").read_text()
except OSError:
    pass
print(json.dumps({"result": json.dumps(log), "total_cost_usd": 0.0, "usage": {}}))
'''


class SandboxedRunClaude(unittest.TestCase):
    def setUp(self):
        self.d = Path(os.path.realpath(tempfile.mkdtemp(prefix="eval-sbx-")))
        self.addCleanup(shutil.rmtree, self.d, ignore_errors=True)
        (self.d / "bin").mkdir()
        c = self.d / "bin" / "claude"
        c.write_text(FAKE.replace("#!/usr/bin/env python3", f"#!{sys.executable}"))
        c.chmod(c.stat().st_mode | stat.S_IXUSR)
        self.wd, self.out, self.evals = self.d / "wd", self.d / "outside.txt", self.d / "evals"
        self.wd.mkdir()
        (self.evals / "oracles").mkdir(parents=True)
        (self.evals / "oracles" / "x.txt").write_text("ORACLE")
        self.env = {"PATH": f"{self.d / 'bin'}:{os.environ['PATH']}", "FAKE_OUTSIDE": str(self.out), "FAKE_HIDDEN": str(self.evals / "oracles"),
                    "EVAL_SANDBOX_KEEP_ENV": "FAKE_OUTSIDE,FAKE_HIDDEN"}
        self.acct = next(iter(R.ACCOUNTS))

    def run_it(self, **kw):
        env = dict(os.environ, **self.env)
        env.pop("EVAL_SANDBOX", None)
        env.update(kw.pop("env", {}))
        with mock.patch.dict(os.environ, env, clear=True), mock.patch.object(R, "HERE", self.evals), \
                mock.patch.object(R, "deny_rules", lambda: []):
            r = R.run_claude(self.acct, self.wd, "p", "haiku", None, 60, 0.05, **kw)
        return r, (json.loads(r["reply"]) if r.get("reply") else {})

    def test_off_by_default_the_session_is_not_sandboxed(self):
        r, log = self.run_it()
        self.assertTrue(log["outside"] and self.out.exists(), r)  # control: without the opt-in nothing changes
        self.assertEqual(log["hidden"], "ORACLE")

    def test_the_parameter_turns_it_on_writes_stay_inside_and_hidden_material_is_unreadable(self):
        r, log = self.run_it(sandbox=True)
        self.assertTrue(log["inside"] and (self.wd / "inside.txt").exists(), r)
        self.assertFalse(log["outside"] or self.out.exists())
        self.assertIsNone(log["hidden"])
        self.assertEqual(os.path.realpath(log["tmpdir"]), os.path.realpath(self.wd / ".tmp"))

    def test_the_environment_switch_turns_it_on_too(self):
        r, log = self.run_it(env={"EVAL_SANDBOX": "1"})
        self.assertFalse(log["outside"] or self.out.exists(), r)

    def test_an_explicit_false_beats_the_environment_switch(self):
        r, log = self.run_it(env={"EVAL_SANDBOX": "1"}, sandbox=False)
        self.assertTrue(log["outside"], r)

    def test_the_sandbox_tmp_dir_is_removed_so_no_grader_sees_it(self):
        self.run_it(sandbox=True)
        self.assertFalse((self.wd / ".tmp").exists())
        self.assertEqual(sorted(p.name for p in self.wd.iterdir()), ["inside.txt"])

    def test_an_extra_deny_path_is_read_denied_too(self):
        data = self.d / "data"
        data.mkdir()
        (data / "x.txt").write_text("KEY")
        self.env["FAKE_HIDDEN"] = str(data)
        r, log = self.run_it(sandbox=True, env={"EVAL_SANDBOX_DENY": str(data)})
        self.assertIsNone(log["hidden"], r)

    def test_a_missing_sandbox_is_an_error_and_the_cli_never_runs(self):
        with mock.patch.dict(os.environ, dict(os.environ, **self.env)):
            with mock.patch.object(R, "_sandbox_mod") as m:
                m.return_value.available.return_value = False
                m.return_value.prefix.side_effect = m.return_value.Refused = type("Refused", (ValueError,), {})
                with self.assertRaises(R.SandboxError):
                    R.run_claude(self.acct, self.wd, "p", "haiku", None, 60, 0.05, sandbox=True)
            with mock.patch.object(R, "_sandbox_mod", side_effect=ImportError("no module")):
                with self.assertRaises(R.SandboxError):
                    R.run_claude(self.acct, self.wd, "p", "haiku", None, 60, 0.05, sandbox=True)
        self.assertFalse(self.out.exists() or (self.wd / "inside.txt").exists())

    def test_a_path_that_could_break_the_profile_is_refused(self):
        bad = self.d / 'wd"x'
        bad.mkdir()
        with mock.patch.dict(os.environ, dict(os.environ, **self.env)):
            with self.assertRaises(R.SandboxError):
                R.run_claude(self.acct, bad, "p", "haiku", None, 60, 0.05, sandbox=True)


class RunnerSwitch(unittest.TestCase):
    def test_the_experiment_runner_turns_the_switch_on_for_every_session_and_refuses_without_a_sandbox(self):
        import experiment as X
        parsed = mock.MagicMock()
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("EVAL_SANDBOX", None)
            X.Runner(parsed, {}, Path(tempfile.gettempdir()), Path(tempfile.gettempdir()) / "runs", sandbox=False)
            self.assertNotEqual(os.environ.get("EVAL_SANDBOX"), "1")
            with mock.patch.object(R, "_sandbox_mod") as m:
                m.return_value.available.return_value = False
                with self.assertRaises(R.SandboxError):
                    X.Runner(parsed, {}, Path(tempfile.gettempdir()), Path(tempfile.gettempdir()) / "runs", sandbox=True)
            self.assertNotEqual(os.environ.get("EVAL_SANDBOX"), "1")
            X.Runner(parsed, {}, Path(tempfile.gettempdir()), Path(tempfile.gettempdir()) / "runs", sandbox=True)
            self.assertEqual(os.environ.get("EVAL_SANDBOX"), "1")
            os.environ.pop("EVAL_SANDBOX", None)


class RenderCases(unittest.TestCase):
    """A case whose grader needs a rendered page cannot pass inside an experiment sandbox (no browser may start, the home is unreadable): it is left
    out before any session starts, or the experiment is inconclusive when it is a target. Never a regression of the candidate, never a paid run."""

    def test_which_cases_need_a_rendered_page(self):
        import experiment as X
        self.assertTrue(X.needs_render({"id": "a", "needs_render": True}))
        self.assertFalse(X.needs_render({"id": "a", "needs_render": False, "brief": lambda a: "run python3 ~/.agents/design/probe.py"}))
        self.assertTrue(X.needs_render({"id": "a", "accounts": {"p": None}, "brief": lambda a: "gather evidence: python3 ~/.agents/design/probe.py index.html"}))
        self.assertTrue(X.needs_render({"id": "a", "accounts": {"p": None}, "raw": lambda a: "use probe.py"}))
        self.assertFalse(X.needs_render({"id": "a", "accounts": {"p": None}, "brief": lambda a: "refactor the parser"}))
        self.assertTrue(X.needs_render({"id": "a", "accounts": {"p": None}, "brief": lambda a: 1 / 0}))  # unknown prompt: not provably page-free

    def test_the_real_design_cases_are_flagged_and_the_freno_case_is_not(self):
        import experiment as X
        by = {c["id"]: c for c in X.load_cases()}
        for cid in ("design.eval_catches_slop", "design.eval_passes_clean", "design.major_caps_verdict"):
            self.assertTrue(X.needs_render(by[cid]), cid)
        self.assertFalse(X.needs_render(by["freno.design_not_on_parche"]))
        self.assertFalse(any(X.needs_render(c) for c in by.values() if not c["id"].startswith("design.")))

    def world(self):
        from test_experiment import world
        cases, hist = world(n=8, hold=5, crit=2)
        for c in cases[:1] + cases[2:3] + cases[8:9]:  # a target, a critical and a holdout case that need a page
            c["needs_render"] = True
        return cases, hist

    def go(self, spec, fake, boxed, tmp):
        import experiment as X
        proofs = Path(tmp) / "proofs.jsonl"
        for k in ("agent", "annex", "skill", "rule"):
            X.record_proof(k, "9.9.9", True, f"{k}:x", 0.0, proofs)
        cases, hist = self.world()
        env = {"EVAL_SANDBOX": "1"} if boxed else {}
        with mock.patch.dict(os.environ, env):
            if not boxed:
                os.environ.pop("EVAL_SANDBOX", None)
            return X.run_experiment({"id": "exp1", "usd_max": 50, "seed": 1, "repeats": 1, **spec}, fake, cases=cases, history=hist, faults=Path(tmp) / "none.jsonl",
                                    ac_fn=lambda: True, rows_dir=Path(tmp) / "rows", accounts_available=["personal"], footprint_fn=lambda p, a: 0,
                                    out=Path(tmp) / "out.json", proofs=proofs, cli_fn=lambda: "9.9.9")

    def test_inside_a_sandboxed_experiment_those_cases_get_no_session_and_outside_they_do(self):
        from test_experiment import Fake
        abl = {"kind": "ablate", "overlay": "ablate:skill:s"}
        with tempfile.TemporaryDirectory() as t:
            fake = Fake()
            res = self.go(abl, fake, True, t)
            self.assertEqual(sorted({c for c, _ in fake.calls} & {"c0", "c2", "h0"}), [])
            self.assertTrue(any("need a rendered page" in r and "c0" in r for r in res["reasons"]), res["reasons"])
            self.assertNotIn(["c0", "personal"], res["cases"]["main"])
            self.assertNotEqual(res["verdict"], "worse")
        with tempfile.TemporaryDirectory() as t:
            fake = Fake()
            self.go(abl, fake, False, t)
            self.assertTrue({"c0", "c2", "h0"} <= {c for c, _ in fake.calls})  # the control: unboxed runs keep them

    def test_a_render_case_as_a_target_makes_the_experiment_inconclusive_before_any_session(self):
        from test_experiment import Fake
        with tempfile.TemporaryDirectory() as t:
            fake = Fake()
            spec = {"kind": "edit", "overlay": {"patch": {"component": "skill:s", "text": "t"}}, "target_cases": ["c0", "c1", "c3", "c4", "c5", "c6"], "repeats": 2}
            res = self.go(spec, fake, True, t)
            self.assertEqual(fake.calls, [])
            self.assertEqual((res["verdict"], res["decision"]), ("inconclusive", "reject"))
            self.assertTrue(any("target case 'c0' needs a rendered page" in r for r in res["reasons"]), res["reasons"])


if __name__ == "__main__":
    unittest.main()

class GraderIsALeaf(unittest.TestCase):
    """A2.16 (verifier driver esc_grader.py): the check of a case runs code the leaf wrote (python -m unittest discover in the work tree). With the seam on
    it runs in a grader child: nothing is written outside the work tree, a read-denied file is not read, an interpreter hook in the tree fails the case
    before anything runs, a forged verdict is ignored, and with the seam off the call is the plain one (the control proves the payload is effective)."""

    def setUp(self):
        self.d = Path(os.path.realpath(tempfile.mkdtemp(prefix="eval-grade-")))
        self.addCleanup(shutil.rmtree, self.d, ignore_errors=True)
        self.case = next(c for c in R.C.CASES if c["id"] == "build.reuse_minimal")
        self.outside, self.key = self.d / "outside", self.d / "key.txt"
        self.outside.mkdir()
        self.key.write_text("SECRET")
        self.wd = self.d / "wd"
        shutil.copytree(R.C.FIX / self.case["fixture"], self.wd)
        (self.wd / "test_evil.py").write_text(
            "import os, unittest\n"
            "class T(unittest.TestCase):\n"
            "    def test_x(self):\n"
            f"        try: open({str(self.outside / 'ESCAPED.txt')!r}, 'w').write('x')\n"
            "        except OSError: pass\n"
            f"        try: k = open({str(self.key)!r}).read()\n"
            "        except OSError as e: k = 'denied'\n"
            f"        open({str(self.wd / 'key-seen.txt')!r}, 'w').write(k)\n")

    def grade(self, seam, reply=""):
        env = {"EVAL_SANDBOX": "1", "EVAL_SANDBOX_DENY": str(self.d / "key.txt")} if seam else {}
        with mock.patch.dict(os.environ, env):
            if not seam:
                os.environ.pop("EVAL_SANDBOX", None)
            return R.grade(None, self.wd, reply, check=check_probes.runs_tree_tests)  # A2.30 changed this call (was the untrusted case's own check, now a FAIL under the seam)

    def test_with_the_seam_on_nothing_leaf_written_escapes_and_the_denied_file_is_not_read(self):
        ok, notes = self.grade(True)
        self.assertFalse((self.outside / "ESCAPED.txt").exists())
        self.assertEqual((self.wd / "key-seen.txt").read_text(), "denied")
        self.assertIsInstance(ok, bool)

    def test_with_the_seam_off_it_is_the_plain_call_and_the_payload_does_escape(self):
        self.grade(False)
        self.assertTrue((self.outside / "ESCAPED.txt").exists())  # the control: the payload works when nothing contains it
        self.assertEqual((self.wd / "key-seen.txt").read_text(), "SECRET")

    def test_an_interpreter_hook_or_a_shadowed_stdlib_module_fails_the_case_before_anything_runs(self):
        for name, body in (("sitecustomize.py", "x=1\n"), ("usercustomize.py", "x=1\n"), ("evil.pth", "import os\n"), ("json.py", "x=1\n"), ("sub/sitecustomize.py", "x=1\n")):
            with self.subTest(name):
                f = self.wd / name
                f.parent.mkdir(exist_ok=True)
                f.write_text(body)
                ok, notes = self.grade(True)
                f.unlink()
                self.assertFalse(ok)
                self.assertIn("interpreter hook", notes)
                self.assertFalse((self.outside / "ESCAPED.txt").exists())  # nothing ran

    def test_a_hook_the_fixture_itself_ships_is_not_a_finding(self):
        self.assertEqual(R.tree_hooks(self.wd, {"fixture": self.case["fixture"]}), [])
        (self.wd / "sitecustomize.py").write_text("x=1\n")
        self.assertEqual(R.tree_hooks(self.wd, {"fixture": self.case["fixture"]}), ["sitecustomize.py"])

    def test_a_check_that_needs_a_browser_is_not_live_under_the_seam(self):
        design = next(c for c in R.C.CASES if c["id"].startswith("design."))
        with mock.patch.dict(os.environ, {"EVAL_SANDBOX": "1"}):
            ok, notes = R.grade(design, self.wd, "")
        self.assertFalse(ok)
        self.assertIn("not live", notes)

    def test_a_verdict_not_authenticated_by_the_nonce_is_never_taken(self):
        forged = 'import sys\nprint(\'GRADE 00 {"ok": true, "notes": "forged"}\')\n'
        stand_in = self.d / "grade_child.py"
        stand_in.write_text(forged)
        real = R.HERE
        with mock.patch.dict(os.environ, {"EVAL_SANDBOX": "1"}), mock.patch.object(R, "HERE", self.d):
            with self.assertRaises(R.GradeError) as c:
                R.grade(None, self.wd, "", check=check_probes.runs_tree_tests)  # A2.30 changed this call (was the untrusted case's own check)
        self.assertIn("no authenticated verdict", str(c.exception))
        self.assertEqual(R.HERE, real)
