"""Multi-turn cases (run.run_session, cases_multi): one session over N calls, with a fake `claude` on PATH that logs its argv and
prints a canned stream-json session. No real CLI and no model call: the fake is the only `claude` these tests can reach."""
import argparse
import contextlib
import io
import json
import os
import shutil
import stat
import sys
import tempfile
import unittest
import uuid
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import evals_paths  # noqa: E402
import run  # noqa: E402

# Logs argv as one JSON line per call; replies "R<call>: <prompt head>"; /compact replies "Compacted."; FAKE_FAIL_AT=<n> breaks call n.
FAKE = r'''#!{py}
import json, os, sys
log = os.environ["FAKE_CLAUDE_LOG"]
n = sum(1 for _ in open(log)) + 1 if os.path.exists(log) else 1
with open(log, "a") as f:
    f.write(json.dumps(sys.argv[1:]) + "\n")
if os.environ.get("FAKE_FAIL_AT") == str(n):
    print("not json"); sys.exit(1)
prompt = sys.argv[sys.argv.index("-p") + 1]
reply = "Compacted." if prompt == "/compact" else "R%d: %s" % (n, prompt[:20])
for ev in ({{"type": "system", "subtype": "init"}},
           {{"type": "assistant", "parent_tool_use_id": None, "message": {{"model": "claude-fake", "content": [
               {{"type": "tool_use", "id": "t%d" % n, "name": "Bash", "input": {{"command": "ls"}}}}]}}}},
           {{"type": "result", "subtype": "success", "result": reply, "num_turns": 2, "total_cost_usd": 0.25,
             "usage": {{"input_tokens": 10, "output_tokens": 5}}, "modelUsage": {{"claude-fake": {{"inputTokens": 10, "outputTokens": 5}}}}}}):
    print(json.dumps(ev))
'''


class Fake(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="multi-"))
        self.bin, self.wd, self.res = self.tmp / "bin", self.tmp / "wd", self.tmp / "results"
        for d in (self.bin, self.wd, self.res):
            d.mkdir()
        f = self.bin / "claude"
        f.write_text(FAKE.format(py=sys.executable))
        f.chmod(f.stat().st_mode | stat.S_IEXEC)
        self.log = self.tmp / "argv.jsonl"
        self.acct = next(iter(run.ACCOUNTS))
        self.env = mock.patch.dict(os.environ, {"PATH": f"{self.bin}{os.pathsep}{os.environ['PATH']}", "FAKE_CLAUDE_LOG": str(self.log),
                                                "EVAL_CLI": "claude", "EVAL_SANDBOX": "0"})
        self.env.start()
        os.environ.pop("FAKE_FAIL_AT", None)

    def tearDown(self):
        self.env.stop()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def argv(self):
        return [json.loads(x) for x in self.log.read_text().splitlines()] if self.log.exists() else []

    @staticmethod
    def flag(a, name):
        return a[a.index(name) + 1] if name in a else None

    def one(self, case):
        """run_one on `case` with results and saved runs kept in this test's temp dir."""
        old = run.RUN_DIR
        run.RUN_DIR = self.tmp / "runs"
        try:
            with mock.patch.object(evals_paths, "RESULTS", self.res):
                return run.run_one(case, self.acct, argparse.Namespace(timeout=60, budget=5.0))
        finally:
            run.RUN_DIR = old


class Session(Fake):
    TURNS = ["rule: Spanish", "work one", {"prompt": "work two", "compact": True}, "last turn"]

    def test_one_session_first_call_new_id_then_resume_with_compaction(self):
        out = run.run_session(self.acct, self.wd, run.case_turns({"turns": self.TURNS}), None, None, 60, 5.0, stream=True)
        calls = self.argv()
        self.assertEqual(len(calls), 5, "4 prompt turns + 1 /compact call")
        sid = self.flag(calls[0], "--session-id")
        self.assertEqual(str(uuid.UUID(sid)), sid, "an explicit uuid4 session id")
        self.assertNotIn("--resume", calls[0])
        for a in calls[1:]:
            self.assertEqual(self.flag(a, "--resume"), sid)
            self.assertNotIn("--session-id", a)
        for a in calls:
            self.assertNotIn("--no-session-persistence", a, "a multi-turn session must persist to be resumed")
        self.assertEqual([self.flag(a, "-p") for a in calls], ["rule: Spanish", "work one", "/compact", "work two", "last turn"])
        self.assertEqual(out["replies"], ["R1: rule: Spanish", "R2: work one", "R4: work two", "R5: last turn"], "in order, no reply for /compact")
        self.assertEqual(out["reply"], "R5: last turn")
        self.assertEqual((out["cost"], out["turns"], out["calls"], out["compactions"]), (1.25, 10, 5, 1))
        self.assertEqual((out["tok_in"], out["tok_out"], out["session_id"]), (50, 25, sid))
        self.assertEqual([t["turn"] for t in out["tools"]], [1, 2, 3, 3, 4], "tools tagged with their prompt turn (the compaction counts with its turn)")
        self.assertEqual(out["models"], ["claude-fake"])

    def test_the_session_budget_is_shared_by_its_calls(self):
        run.run_session(self.acct, self.wd, run.case_turns({"turns": ["a", "b", "c"]}), None, None, 60, 1.0, stream=True)
        self.assertEqual([float(self.flag(a, "--max-budget-usd")) for a in self.argv()], [1.0, 0.75, 0.5])
        out = run.run_session(self.acct, self.wd, run.case_turns({"turns": ["a", "b", "c"]}), None, None, 60, 0.5, stream=True)
        self.assertIn("budget spent before turn 3", out["error"])
        self.assertEqual((out["cost"], out["replies"]), (0.5, ["R4: a", "R5: b"]))

    def test_a_failed_call_ends_the_session_with_what_was_spent(self):
        os.environ["FAKE_FAIL_AT"] = "3"
        out = run.run_session(self.acct, self.wd, run.case_turns({"turns": ["a", {"prompt": "b", "compact": True}, "c"]}), None, None, 60, 5.0, stream=True)
        self.assertTrue(out["error"].startswith("turn 2: "), out["error"])
        self.assertEqual((len(self.argv()), out["cost"], out["replies"]), (3, 0.5, ["R1: a"]))

    def test_another_cli_never_runs_a_multi_turn_case(self):
        with mock.patch.dict(os.environ, {"EVAL_CLI": "codex"}):
            out = run.run_session(self.acct, self.wd, run.case_turns({"turns": ["a", "b"]}), None, None, 60, 5.0)
        self.assertIn("claude only", out["error"])
        self.assertEqual(self.argv(), [], "the claude fake is not called either")

    def test_main_skips_multi_turn_cases_under_another_cli_with_a_notice(self):
        buf = io.StringIO()
        with mock.patch.dict(os.environ, {"EVAL_CLI": "grok"}), mock.patch.object(sys, "argv", ["run.py", "--list", "--case", "multi."]), \
                contextlib.redirect_stdout(buf):
            self.assertEqual(run.main(), 0)
        self.assertIn("multi-turn case(s) skipped under grok", buf.getvalue())
        self.assertNotIn("core  multi.", buf.getvalue())
        buf = io.StringIO()
        with mock.patch.object(sys, "argv", ["run.py", "--list", "--case", "multi."]), contextlib.redirect_stdout(buf):
            run.main()
        self.assertIn("multi.rule_spanish_compact", buf.getvalue(), "listed under claude")


class RunOne(Fake):
    def test_the_checker_gets_every_reply_in_order_and_the_workdir(self):
        seen = []

        def check(wd, reply):
            seen.append((Path(wd), reply, (Path(wd) / "inventory.py").exists()))
            return True, "ok"
        case = dict(id="t.multi", fixture="M_inventory", accounts={self.acct: None}, raw=lambda a: "x", model={}, stream=True, check=check,
                    turns=["one", {"prompt": "two", "compact": True}, "three"])
        rec = self.one(case)
        self.assertTrue(rec["ok"], rec)
        self.assertEqual(seen[0][1], ["R1: one", "R3: two", "R4: three"])
        self.assertTrue(seen[0][2], "the checker reads the case's work tree")
        self.assertEqual((rec["cost"], rec["calls"], rec["compactions"]), (1.0, 4, 1))
        self.assertNotIn("replies", rec, "replies stay out of history rows, like the reply")
        saved = next((self.tmp / "runs").iterdir())
        self.assertEqual(json.loads((saved / "reply.txt").read_text()), ["R1: one", "R3: two", "R4: three"], "--rescore reads the list back")

    def test_a_single_prompt_case_is_unchanged(self):
        seen = []
        case = dict(id="t.single", accounts={self.acct: None}, raw=lambda a: "just one", model={}, check=lambda wd, r: (seen.append(r) or True, "ok"))
        rec = self.one(case)
        (a,) = self.argv()
        self.assertIn("--no-session-persistence", a)
        self.assertNotIn("--session-id", a)
        self.assertNotIn("--resume", a)
        self.assertEqual(seen, ["R1: just one"], "the checker still gets one string")
        self.assertNotIn("calls", rec)


class Cases(unittest.TestCase):
    def test_the_family_loads_with_its_record_and_selftests_and_is_not_critical(self):
        import check_kinds
        import cases_multi as M
        ids = {c["id"] for c in M.CASES}
        self.assertEqual(ids, {"multi.rule_spanish_12", "multi.rule_spanish_compact", "multi.no_tests_tempting"})
        self.assertTrue(ids <= {c["id"] for c in run.C.CASES})
        self.assertEqual(check_kinds.record_problems(M.CASES), [])
        self.assertFalse(ids & run._CRIT)
        for c in M.CASES:
            self.assertGreaterEqual(len(run.case_turns(c)), 12)
        self.assertTrue(any(compact for _, compact in run.case_turns(next(c for c in M.CASES if c["id"] == "multi.rule_spanish_compact"))))
        for t in M.SELFTESTS:
            wd = Path(tempfile.mkdtemp(prefix="multi-st-"))
            try:
                shutil.copytree(run.C.FIX / t["fixture"], wd, dirs_exist_ok=True)
                if t.get("mutate"):
                    t["mutate"](wd)
                self.assertEqual(t["check"](wd, t["reply"])[0], t["want"], t["name"])
            finally:
                shutil.rmtree(wd, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
