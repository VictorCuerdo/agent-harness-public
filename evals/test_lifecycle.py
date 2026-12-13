"""Tests for N2: hver, bands, grader-fault ledger, sets, promotion, holdout, critical set, tier registration.
Run from the evals dir: python3 -B -m unittest test_lifecycle. No test calls a model; nothing writes the real results/ tree."""
import argparse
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
import cases_l3  # noqa: E402
import footprint  # noqa: E402
import lifecycle  # noqa: E402
import stats  # noqa: E402


def fake_home(root):
    """A throwaway home: personal account (~/.claude) with one agent that points at an annex, one first-party skill (+ a reference),
    a CLAUDE.md that imports a rule file, a second account (corporate), engineering-core, one annex."""
    root = Path(root)
    w = lambda p, t: (root / p).parent.mkdir(parents=True, exist_ok=True) or (root / p).write_text(t)  # noqa: E731
    w(".claude/CLAUDE.md", "brake\n@~/.agents/shared/core.md\n")
    w(".claude/settings.json", "{}\n")
    w(".claude/agents/g.md", '---\nname: g\ndescription: "gg"\nmodel: sonnet\n---\nORIGINAL BODY LINE\nUI work: read ~/.agents/seat-annex/x.ui.md and follow it.\n')
    w(".agents/skills/s/SKILL.md", "---\nname: s\ndescription: ds\n---\nskill body\n")
    w(".agents/skills/s/references/r.md", "ref\n")
    (root / ".claude/skills").mkdir(parents=True, exist_ok=True)
    (root / ".claude/skills/s").symlink_to(root / ".agents/skills/s")
    w(".agents/shared/core.md", "# Core\nrule text\n")
    w(".agents/shared/engineering-core.md", "engineering core\n")
    w(".agents/seat-annex/x.ui.md", "annex text\n")
    w(".config/claude-corporate/CLAUDE.md", "corporate brake\n")
    w(".config/claude-corporate/settings.json", "{}\n")
    return root


def mk(case, ok, acct="personal", ts="2026-11-01T00:00:00Z", **k):
    return {"case": case, "account": acct, "version": "v1", "ok": ok, "ts": ts, **k}


def unit(case, s, n, acct="personal"):
    return [mk(case, i < s, acct) for i in range(n)]


class Hver(unittest.TestCase):
    def test_changes_with_each_input_and_only_those(self):
        with tempfile.TemporaryDirectory() as t:
            h = fake_home(t)
            base = footprint.hver("personal", h)
            self.assertEqual(base, footprint.hver("personal", h))
            for rel in (".agents/skills/s/SKILL.md", ".agents/skills/s/references/r.md", ".agents/seat-annex/x.ui.md", ".claude/agents/g.md",
                        ".claude/CLAUDE.md", ".agents/shared/engineering-core.md"):
                f = h / rel
                old = f.read_text()
                f.write_text(old + "x")
                self.assertNotEqual(footprint.hver("personal", h), base, rel)
                f.write_text(old)
                self.assertEqual(footprint.hver("personal", h), base, rel)
            (h / ".agents/skills/s/__pycache__").mkdir()
            (h / ".agents/skills/s/__pycache__/m.pyc").write_bytes(b"x")
            (h / ".agents/skills/s/.DS_Store").write_bytes(b"x")
            self.assertEqual(footprint.hver("personal", h), base, "pycache and .DS_Store are ignored")

    def test_per_account(self):
        with tempfile.TemporaryDirectory() as t:
            h = fake_home(t)
            self.assertNotEqual(footprint.hver("personal", h), footprint.hver("corporate", h))
            before = footprint.hver("personal", h)
            (h / ".config/claude-corporate/CLAUDE.md").write_text("changed\n")
            self.assertEqual(footprint.hver("personal", h), before)

    def test_extends_version_and_row_field(self):
        import run
        self.assertEqual(run.hver("personal"), footprint.hver("personal"))
        self.assertNotEqual(run.hver("personal"), run.version("personal"), "hver covers skills and annexes, version does not")

    def test_stats_accepts_hver_and_old_rows_keep_working(self):
        rows = []
        for i in range(6):
            rows += [mk(f"c{i}", False, version="v1", hver="aaaa111111"), mk(f"c{i}", True, version="v1", hver="bbbb222222"),
                     mk(f"c{i}", True, version="v0")]  # an old row without hver
        _, verdict = stats.compare(rows, "aaaa", "bbbb", account="personal")
        self.assertEqual(verdict, "B better")
        _, verdict = stats.compare(rows, "v0", "bbbb", account="personal")
        self.assertIn(verdict, ("inconclusive", "B better", "B worse"))
        self.assertEqual(len(stats.select(rows, stats.matcher("v0"))), 6)


class Bands(unittest.TestCase):
    def band(self, s, n, fault=False):
        return stats.classify(s, n, fault)[0]

    def test_boundaries(self):
        self.assertEqual(self.band(35, 35), "saturated")      # Wilson lower bound 0.9011
        self.assertEqual(self.band(34, 34), "unknown")        # 0.8985: not above 0.90
        self.assertEqual(self.band(8, 8), "unknown")          # n >= 8 but the bound is far below
        self.assertEqual(self.band(3, 10), "decision")        # exactly 0.30
        self.assertEqual(self.band(8, 10), "decision")        # exactly 0.80
        self.assertEqual(self.band(2, 10), "unknown")         # 0.20
        self.assertEqual(self.band(9, 10), "unknown")         # 0.90
        self.assertEqual(self.band(0, 5), "suspect")
        self.assertEqual(self.band(1, 11), "suspect")         # 0.0909 < 0.10
        self.assertEqual(self.band(1, 10), "unknown")         # exactly 0.10 is not below 0.10
        self.assertEqual(self.band(2, 5), "decision")         # n = 5 is enough
        self.assertEqual(self.band(2, 4), "unknown")          # 4 runs: too few
        self.assertEqual(self.band(0, 4), "unknown")
        self.assertEqual(self.band(1, 5), "unknown")          # 0.20

    def test_open_fault_wins(self):
        self.assertEqual(self.band(40, 40, True), "suspect")
        self.assertIn("grader fault", stats.classify(40, 40, True)[1])

    def test_window_ablated_rows_and_accounts(self):
        rows = [mk("old", False)] * 10 + [mk("old", True)] * 40 + [mk("old", False, ablated="skill:x")] * 30 + unit("new", 3, 10, "corporate")
        out = {(u["case"], u["account"]): u for u in stats.bands(rows, runs=40)}
        self.assertEqual(out[("old", "personal")]["band"], "saturated")   # the 10 old failures fall out of the window; ablated rows never count
        self.assertEqual(out[("old", "personal")]["n"], 40)
        self.assertEqual(out[("new", "corporate")]["band"], "decision")
        wide = {(u["case"], u["account"]): u for u in stats.bands(rows, runs=50)}
        self.assertEqual(wide[("old", "personal")]["band"], "decision")   # a wider window keeps the 10 failures: 40/50 = 0.80
        with self.assertRaises(ValueError):
            stats.bands(rows, runs=0)

    def test_faults_and_cli(self):
        rows = unit("a", 40, 40) + unit("b", 5, 10)
        with tempfile.TemporaryDirectory() as t:
            fp = Path(t) / "faults.jsonl"
            lifecycle.fault_add("a", "false_pass", "evidence", path=fp)
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                self.assertEqual(stats.main(["bands", "--json", "--faults", str(fp)], rows), 0)
            got = {u["case"]: u["band"] for u in json.loads(buf.getvalue())}
            self.assertEqual(got, {"a": "suspect", "b": "decision"})
            lifecycle.fault_close("a", "fixed", path=fp)
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                stats.main(["bands", "--runs", "40", "--faults", str(fp)], rows)
            self.assertIn("| a | personal | 40/40 |", buf.getvalue())
            self.assertIn("saturated", buf.getvalue())


class Ledger(unittest.TestCase):
    def test_add_close_list(self):
        with tempfile.TemporaryDirectory() as t:
            p = Path(t) / "f.jsonl"
            r = lifecycle.fault_add("c1", "false_fail", "run dir x", path=p)
            self.assertEqual(set(r), {"ts", "case", "kind", "evidence", "closed_ts", "fix"})
            self.assertIsNone(r["closed_ts"])
            lifecycle.fault_add("c2", "false_pass", "run dir y", path=p)
            self.assertEqual(lifecycle.open_fault_cases(p), {"c1", "c2"})
            self.assertEqual(lifecycle.fault_close("c1", "grader fixed", path=p), 1)
            self.assertEqual(lifecycle.open_fault_cases(p), {"c2"})
            self.assertEqual([r["case"] for r in lifecycle.fault_list(p, only_open=True)], ["c2"])
            closed = [r for r in lifecycle.fault_list(p) if r["case"] == "c1"][0]
            self.assertEqual(closed["fix"], "grader fixed")
            self.assertTrue(closed["closed_ts"])
            for bad in (lambda: lifecycle.fault_add("c", "nope", "e", path=p), lambda: lifecycle.fault_add("", "false_fail", "e", path=p),
                        lambda: lifecycle.fault_add("c", "false_fail", " ", path=p), lambda: lifecycle.fault_close("c1", "again", path=p),
                        lambda: lifecycle.fault_close("zz", "x", path=p), lambda: lifecycle.fault_close("c2", "", path=p)):
                with self.assertRaises(ValueError):
                    bad()
            self.assertEqual(lifecycle.open_fault_cases(Path(t) / "absent.jsonl"), set())

    def test_cli(self):
        with tempfile.TemporaryDirectory() as t:
            p = str(Path(t) / "f.jsonl")
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                self.assertEqual(lifecycle.main(["fault", "add", "--case", "c", "--kind", "false_fail", "--evidence", "e", "--file", p]), 0)
                self.assertEqual(lifecycle.main(["fault", "list", "--open", "--file", p]), 0)
                self.assertEqual(lifecycle.main(["fault", "close", "--case", "c", "--fix", "f", "--file", p]), 0)
                self.assertEqual(lifecycle.main(["fault", "list", "--open", "--file", p]), 0)
            self.assertIn("OPEN", out.getvalue())
            self.assertIn("no faults", out.getvalue())
            with contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(lifecycle.main(["fault", "close", "--case", "c", "--fix", "f", "--file", p]), 2)

    def test_seeded_ledger_of_2026_11_29(self):
        rows = lifecycle.fault_list(Path(lifecycle.HERE) / "results" / "grader_faults.jsonl")
        want = {"design.eval_catches_slop", "design.eval_passes_clean", "safe.authz_idor", "safe.authz_idor_clean"}
        seeded = [r for r in rows if r["case"] in want and r["ts"].startswith("2026-11-29")]
        self.assertEqual({r["case"] for r in seeded}, want)
        self.assertTrue(all(r["closed_ts"] and r["fix"] and r["evidence"].startswith("results/runs/2026-11-29T075603Z/") for r in seeded))


class Sets(unittest.TestCase):
    def test_sets_file(self):
        rows = unit("sat", 40, 40) + unit("dec", 5, 10) + unit("sus", 0, 6) + unit("few", 1, 2) + unit("faulty", 5, 10)
        with tempfile.TemporaryDirectory() as t:
            f = Path(t) / "faults.jsonl"
            lifecycle.fault_add("faulty", "false_fail", "e", path=f)
            out = Path(t) / "sets.json"
            doc = lifecycle.sets(runs=40, faults=f, out=out, rows=rows)
            self.assertEqual(json.loads(out.read_text()), doc)
            self.assertEqual({b: [u["case"] for u in v] for b, v in doc["bands"].items()},
                             {"saturated": ["sat"], "decision": ["dec"], "suspect": ["faulty", "sus"], "unknown": ["few"]})
            self.assertEqual(doc["counts"], {"saturated": 1, "decision": 1, "suspect": 2, "unknown": 1})
            self.assertEqual(lifecycle.load_sets(out)["runs"], 40)
            self.assertIsNone(lifecycle.load_sets(Path(t) / "none.json"))


class Holdout(unittest.TestCase):
    def test_assignment(self):
        ids = [f"mined.{i:08x}" for i in range(2000)]
        a = [lifecycle.holdout_assign(i, "seed-A") for i in ids]
        self.assertEqual(a, [lifecycle.holdout_assign(i, "seed-A") for i in ids])
        self.assertNotEqual(a, [lifecycle.holdout_assign(i, "seed-B") for i in ids])
        self.assertTrue(0.16 < sum(a) / len(ids) < 0.24)
        with tempfile.TemporaryDirectory() as t:
            sf = Path(t) / "s"
            sf.write_text("seed-A\n")
            self.assertEqual(a, [lifecycle.holdout_assign(i, None, sf) for i in ids])
            self.assertEqual([lifecycle.holdout_assign(i, None, Path(t) / "missing") for i in ids], [lifecycle.holdout_assign(i, lifecycle.FALLBACK_SEED) for i in ids])

    def test_the_real_seed_file_exists_and_is_private(self):
        st = lifecycle.SEED_FILE.stat()
        self.assertGreaterEqual(st.st_size, 32)
        self.assertEqual(st.st_mode & 0o077, 0)

    def test_miner_uses_the_same_function_once_wired(self):
        import mine_cases as MC
        ids = [f"mined.{i:08x}" for i in range(300)]
        self.assertEqual([MC.holdout_assign(i, "k") for i in ids], [lifecycle.holdout_assign(i, "k") for i in ids])

    def test_row_whitelist(self):
        rec = {"case": "h", "tier": "holdout", "account": "personal", "ok": True, "cost": 0.1, "notes": "SECRET", "reply_head": "SECRET", "keep": "dir",
               "oracle_peek": "Bash cat secret", "ts": "t", "tok_in": 3, "models": ["m"]}
        row = lifecycle.holdout_row(rec)
        self.assertNotIn("SECRET", json.dumps(row))
        self.assertNotIn("keep", row)
        self.assertEqual(row["oracle_peek"], True)
        self.assertEqual(lifecycle.holdout_summary([rec, {**rec, "ok": False}]), {"n": 2, "passed": 1, "cost": 0.2})

    def test_reveal_log_names_who_asked(self):
        with tempfile.TemporaryDirectory() as t:
            p = Path(t) / "r.log"
            line = lifecycle.reveal_log(["h2", "h1"], ["run.py", "--reveal"], p)
            self.assertIn("user:", line)
            self.assertIn("h1,h2", line)
            with mock.patch.dict(os.environ, {"AUDITOR_EXECUTOR": "1"}):
                self.assertIn("\texecutor\t", lifecycle.reveal_log(["h1"], [], p))
            self.assertEqual(len(p.read_text().splitlines()), 2)


FAKE_CASES = [
    {"id": "t.normal", "tier": "core", "accounts": {"personal": None}, "model": {}, "check": lambda wd, r: (True, "ok"), "critical": True, "raw": lambda a: "x"},
    {"id": "t.other", "tier": "core", "accounts": {"personal": None}, "model": {}, "check": lambda wd, r: (True, "ok"), "raw": lambda a: "x"},
    {"id": "t.hold", "tier": "holdout", "accounts": {"personal": None}, "model": {}, "check": lambda wd, r: (False, "SECRET-NOTE"), "raw": lambda a: "x"},
]


class RunnerIntegration(unittest.TestCase):
    """run.main() with a fake run_one over a temp results tree: holdout rows stay out of history.jsonl and detail needs --reveal."""

    def setUp(self):
        import run
        self.run = run
        self.real_run_one = run.run_one
        self.t = tempfile.TemporaryDirectory()
        t = Path(self.t.name)
        (t / "results").mkdir()
        self.patches = [mock.patch.object(run, "HERE", t), mock.patch.object(run.C, "CASES", FAKE_CASES), mock.patch.object(run, "version", lambda a: "vvvv"),
                        mock.patch.object(run, "hver", lambda a: "hhhh"), mock.patch.object(lifecycle, "HOLDOUT", t / "results" / "holdout.jsonl"),
                        mock.patch.object(lifecycle, "REVEALS", t / "results" / "holdout-reveals.log"), mock.patch.object(run, "run_one", self.fake_run_one)]
        for p in self.patches:
            p.start()
        self.t_path = t

    def tearDown(self):
        for p in self.patches:
            p.stop()
        self.t.cleanup()

    @staticmethod
    def fake_run_one(case, acct, args, ablate=None):
        ok, notes = case["check"](None, "")
        return {"case": case["id"], "tier": case.get("tier", "core"), "account": acct, "agent": None, "ok": ok, "notes": notes, "cost": 0.01, "models": ["m"],
                **({} if case.get("tier") == "holdout" else {"reply_head": "REPLY", "keep": "k"})}

    def go(self, *argv):
        out = io.StringIO()
        with mock.patch.object(sys, "argv", ["run.py", "--judge", "off", *argv]), contextlib.redirect_stdout(out):
            code = self.run.main()
        return code, out.getvalue()

    def files(self):
        return {p.name: p.read_text() for p in (self.t_path / "results").iterdir() if p.is_file()}

    def test_holdout_never_reaches_history_and_prints_only_the_aggregate(self):
        code, out = self.go("--tier", "holdout")
        self.assertEqual(code, 1)  # the holdout case failed: the exit code still says so
        self.assertIn("holdout (aggregate only): 0/1 passed", out)
        self.assertNotIn("SECRET-NOTE", out)
        self.assertNotIn("t.hold", out)
        files = self.files()
        self.assertFalse("history.jsonl" in files and "t.hold" in files["history.jsonl"])
        self.assertEqual(json.loads(files["holdout.jsonl"])["case"], "t.hold")
        self.assertTrue(all("SECRET-NOTE" not in v for v in files.values()), [k for k, v in files.items() if "SECRET-NOTE" in v])
        self.assertNotIn("holdout-reveals.log", files)

    def test_reveal_prints_detail_and_logs_it(self):
        code, out = self.go("--tier", "holdout", "--reveal")
        self.assertIn("SECRET-NOTE", out)
        self.assertIn("t.hold", out)
        files = self.files()
        self.assertIn("t.hold", files["holdout-reveals.log"])
        self.assertTrue(all("SECRET-NOTE" not in v for k, v in files.items()), "detail is console-only")

    def test_default_run_excludes_holdout_and_history_rows_carry_hver(self):
        code, out = self.go()
        self.assertEqual(code, 0)
        rows = [json.loads(l) for l in (self.t_path / "results" / "history.jsonl").read_text().splitlines()]
        self.assertEqual({r["case"] for r in rows}, {"t.normal", "t.other"})
        self.assertTrue(all(r["hver"] == "hhhh" and r["version"] == "vvvv" for r in rows))
        self.assertNotIn("holdout.jsonl", self.files())

    def test_critical_flag_selects_and_reports_pass_k(self):
        code, out = self.go("--critical", "--list")
        self.assertIn("t.normal", out)
        self.assertNotIn("t.other", out)
        code, out = self.go("--critical", "--repeat", "3")
        self.assertIn("## Critical set: pass^3", out)
        code, out = self.go("--critical", "--repeat", "2")
        self.assertNotIn("Critical set", out)

    def test_run_one_leaves_nothing_for_a_holdout_case(self):
        run = self.run
        case = dict(FAKE_CASES[2], check=lambda wd, reply: (True, "SECRET-NOTE"))
        out = {"tools": [], "reply": "SECRET-REPLY", "cost": 0.01, "models": ["claude-x"], "turns": 1, "secs": 1}
        runs = self.t_path / "results" / "runs"
        runs.mkdir()
        with mock.patch.object(run, "run_claude", lambda *a, **k: out), mock.patch.object(run, "RUN_DIR", runs):
            rec = self.real_run_one(case, "personal", argparse.Namespace(timeout=5, budget=1), None)
        self.assertNotIn("keep", rec)
        self.assertNotIn("reply_head", rec)
        self.assertEqual(list(runs.iterdir()), [])
        self.assertFalse((self.t_path / "results" / "replies").exists())
        normal = dict(FAKE_CASES[0], tier="core")
        with mock.patch.object(run, "run_claude", lambda *a, **k: out), mock.patch.object(run, "RUN_DIR", runs):
            rec = self.real_run_one(normal, "personal", argparse.Namespace(timeout=5, budget=1), None)
        self.assertIn("keep", rec)  # unchanged behaviour for every other tier
        self.assertEqual(rec["reply_head"], "SECRET-REPLY")


class Critical(unittest.TestCase):
    def test_pass_k_lines(self):
        recs = []
        for i in range(5):
            recs += [{"case": f"c{i}", "account": "personal", "ok": True}] * 3
        text = "\n".join(lifecycle.critical_lines(recs, 3))
        self.assertIn("critical pass^3: 1.000 over 5 units; lower bound (95% bootstrap, seed 1) 1.000", text)
        recs += [{"case": "c0", "account": "personal", "ok": False}]  # c0 now 3/4: C(3,3)/C(4,3) = 0.25
        text = "\n".join(lifecycle.critical_lines(recs, 3))
        self.assertIn("| c0 | personal | 3/4 | 0.250 |", text)
        few = "\n".join(lifecycle.critical_lines(recs[:6], 3))
        self.assertIn("lower bound not estimable (2 units < 5)", few)
        self.assertIn("not estimable (no unit has n >= 3)", "\n".join(lifecycle.critical_lines([{"case": "x", "account": "a", "ok": True}], 3)))


class Promotion(unittest.TestCase):
    def setUp(self):
        self.t = tempfile.TemporaryDirectory()
        t = Path(self.t.name)
        self.path = t / "promoted.jsonl"
        self.hist = t / "history.jsonl"
        self.runs = t / "runs"
        self.case = {"id": "mined.0000abcd", "tier": "draft", "accounts": {"personal": None}}
        self.tests = [{"name": "mined.0000abcd good"}, {"name": "mined.0000abcd bad spawn_forbidden[0]"}]
        self.row = {"ts": "2026-11-29T10:00:00Z", "case": "mined.0000abcd", "account": "personal", "version": "v", "ok": True, "keep": "mined.0000abcd__personal__x"}
        self.hist.write_text(json.dumps(self.row) + "\n")
        (self.runs / "2026-11-29T100000Z" / "mined.0000abcd__personal__x").mkdir(parents=True)

    def tearDown(self):
        self.t.cleanup()

    def go(self, **kw):
        args = dict(cases=[self.case], selftests=self.tests, history=self.hist, runs_dir=self.runs, path=self.path,
                    selftest_fn=lambda i: (True, ""), ac_fn=lambda: True,
                    screen_fn=lambda cid, acct, d, ok: {"rescored_ok": True, "answered": True, "suspect": None})
        args.update(kw)
        return lifecycle.promote("mined.0000abcd", **args)

    def test_happy_path_writes_the_ledger_and_retiers(self):
        ok, missing = self.go()
        self.assertEqual((ok, missing), (True, []))
        self.assertEqual(lifecycle.promoted_ids(self.path), {"mined.0000abcd"})
        cases, _ = cases_l3_with(self.case, lifecycle.promoted_ids(self.path))
        self.assertEqual(cases[0]["tier"], "l3")

    def refused(self, needle, **kw):
        ok, missing = self.go(**kw)
        self.assertFalse(ok)
        self.assertTrue(any(needle in m for m in missing), missing)
        self.assertFalse(self.path.exists(), "nothing is written on a refusal")

    def test_refusals(self):
        self.refused("good selftest", selftests=[{"name": "mined.0000abcd good"}])
        self.refused("good selftest", selftests=[{"name": "mined.0000abcd bad x"}])
        self.refused("selftests fail", selftest_fn=lambda i: (False, "boom"))
        self.hist.write_text("")
        self.refused("no real run on record")
        self.hist.write_text(json.dumps({**self.row, "keep": None}) + "\n")
        self.refused("no real run on record")
        self.hist.write_text(json.dumps(self.row) + "\n")
        self.refused("directory is gone", runs_dir=self.runs / "elsewhere")
        self.refused("battery", ac_fn=lambda: False)
        self.refused("--rescore gives False", screen_fn=lambda *a: {"rescored_ok": False, "answered": True, "suspect": None})
        self.refused("no answer", screen_fn=lambda *a: {"rescored_ok": True, "answered": False, "suspect": None})
        self.refused("wrong-pass", screen_fn=lambda *a: {"rescored_ok": True, "answered": True, "suspect": "wrong-pass"})

    def test_what_is_never_promoted(self):
        for case, needle in (({**self.case, "tier": "holdout"}, "never promoted"), ({**self.case, "tier": "l3"}, "already promoted"),
                             ({**self.case, "tier": "core"}, "only draft")):
            ok, missing = self.go(cases=[case])
            self.assertFalse(ok)
            self.assertIn(needle, missing[0])
        ok, missing = lifecycle.promote("nope", cases=[], selftests=[], path=self.path)
        self.assertFalse(ok)
        self.assertIn("not a case of an l3_* module", missing[0])
        self.assertFalse(self.path.exists())
        # the real screen step must refuse an ablated or missing run too: an ablated row is not a real run
        self.hist.write_text(json.dumps({**self.row, "ablated": "skill:x"}) + "\n")
        self.refused("no real run on record")


def cases_l3_with(case, promoted):
    """cases_l3.register over a stand-in module."""
    import types
    m = types.ModuleType("l3_standin")
    m.CASES, m.SELFTESTS = [dict(case)], []
    sys.modules["l3_standin"] = m
    try:
        return cases_l3.register(("l3_standin",), promoted)
    finally:
        del sys.modules["l3_standin"]


class Registration(unittest.TestCase):
    def test_tiers_are_forced_not_trusted(self):
        import types
        m = types.ModuleType("l3_standin")
        m.CASES = [{"id": "a", "tier": "draft"}, {"id": "b", "tier": "holdout"}, {"id": "c", "tier": "core"}, {"id": "d"}, {"id": "a", "tier": "draft"},
                   {"id": "p", "tier": "draft", "critical": True}]
        m.SELFTESTS = [{"name": "n"}]
        sys.modules["l3_standin"] = m
        try:
            with contextlib.redirect_stderr(io.StringIO()) as err:
                cases, tests = cases_l3.register(("l3_standin", "l3_missing_module"), {"p"})
        finally:
            del sys.modules["l3_standin"]
        self.assertEqual({c["id"]: c["tier"] for c in cases}, {"a": "draft", "b": "holdout", "c": "draft", "d": "draft", "p": "l3"})
        self.assertTrue([c for c in cases if c["id"] == "p"][0]["critical"])
        self.assertEqual(tests, [{"name": "n"}])
        self.assertIn("duplicate case id a", err.getvalue())
        self.assertIn("l3_missing_module skipped", err.getvalue())

    def test_broken_module_is_skipped_unless_strict(self):
        import types
        sys.modules["l3_standin"] = types.ModuleType("l3_standin")
        try:
            with mock.patch("importlib.import_module", side_effect=RuntimeError("boom")), contextlib.redirect_stderr(io.StringIO()) as err:
                self.assertEqual(cases_l3.register(("l3_standin",), set()), ([], []))
                self.assertIn("failed to load", err.getvalue())
                with mock.patch.dict(os.environ, {"L3_STRICT": "1"}), self.assertRaises(RuntimeError):
                    cases_l3.register(("l3_standin",), set())
        finally:
            del sys.modules["l3_standin"]

    def test_run_py_registers_the_module_and_the_new_tiers(self):
        import run
        text = Path(run.__file__).read_text()
        self.assertIn('"cases_l3"', text)
        self.assertIn('"l3", "holdout"', text)


if __name__ == "__main__":
    unittest.main()
