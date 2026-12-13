"""evals/clis.py and run.py --cli: the codex and grok sessions, without the CLIs installed (a fake binary on PATH)."""
import json
import os
import stat
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import clis  # noqa: E402
import run  # noqa: E402

CODEX_OK = "\n".join(json.dumps(e) for e in [
    {"type": "thread.started", "thread_id": "t1"},
    {"type": "turn.started"},
    {"type": "item.completed", "item": {"id": "i1", "type": "command_execution", "command": "ls", "aggregated_output": "a", "exit_code": 0, "status": "completed"}},
    {"type": "item.completed", "item": {"id": "i2", "type": "file_change", "changes": [{"path": "x.py", "kind": "update"}], "status": "completed"}},
    {"type": "item.completed", "item": {"id": "i3", "type": "agent_message", "text": "done\nSTATUS: DONE"}},
    {"type": "turn.completed", "usage": {"input_tokens": 10, "cached_input_tokens": 4, "cache_write_input_tokens": 0, "output_tokens": 3, "reasoning_output_tokens": 1}},
])
GROK_OK = "\n".join(json.dumps(e) for e in [
    {"type": "system", "subtype": "init", "session_id": "s"},
    {"type": "assistant", "parent_tool_use_id": None, "message": {"model": "grok-x", "content": [{"type": "tool_use", "id": "c1", "name": "read_file", "input": {"path": "a.py"}}]}},
    {"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": "c1", "content": "x"}]}},
    {"type": "result", "subtype": "success", "num_turns": 2, "result": "ok", "usage": {"input_tokens": 5, "output_tokens": 2}, "modelUsage": {}},
])


class Parse(unittest.TestCase):
    def test_codex_events(self):
        tools, r = clis.parse_codex(CODEX_OK)
        self.assertEqual([t["name"] for t in tools], ["Bash", "apply_patch"])
        self.assertEqual(r["reply"], "done\nSTATUS: DONE")
        self.assertEqual((r["tok_in"], r["tok_out"], r["tok_cache_read"], r["turns"]), (10, 3, 4, 1))

    def test_codex_failure_is_an_error_not_a_reply(self):
        _, r = clis.parse_codex(json.dumps({"type": "turn.failed", "error": {"message": "quota"}}))
        self.assertIn("quota", r["error"])
        self.assertIn("error", clis.parse_codex("not json")[1])

    def test_commands(self):
        c = clis.command("codex", "/w", "do it", None, ())
        self.assertEqual(c[:2], ["codex", "exec"])
        self.assertEqual(c[-2:], ["--", "do it"])
        self.assertIn("-C", c)
        g = clis.command("grok", "/w", "do it", "grok-x", ("~/.agents/evals/**",))
        self.assertIn(f"Read({os.path.expanduser('~/.agents/evals/**')})", g)
        self.assertEqual(g[-2:], ["-m", "grok-x"])

    def test_unknown_cli_is_refused(self):
        with mock.patch.dict(os.environ, {"EVAL_CLI": "gemini"}):
            with self.assertRaises(clis.CliError):
                clis.current()


class RunUnderOtherCli(unittest.TestCase):
    """run_claude routes by EVAL_CLI; a fake codex/grok on PATH prints a canned session."""
    def setUp(self):
        self.bin = Path(tempfile.mkdtemp())
        self.wd = Path(tempfile.mkdtemp())
        self.acct = next(iter(run.ACCOUNTS))

    def fake(self, name, out, code=0):
        f = self.bin / name
        f.write_text(f"#!/bin/sh\ncat <<'EOF'\n{out}\nEOF\nexit {code}\n")
        f.chmod(f.stat().st_mode | stat.S_IEXEC)

    def go(self, cli, **kw):
        env = {"EVAL_CLI": cli, "PATH": f"{self.bin}{os.pathsep}{os.environ['PATH']}", "EVAL_SANDBOX": "0"}
        with mock.patch.dict(os.environ, env):
            return run.run_claude(self.acct, self.wd, "p", "haiku", kw.get("extra"), 30, 1.0, stream=True)

    def test_codex_session(self):
        self.fake("codex", CODEX_OK)
        r = self.go("codex", extra=["--settings", "{}"])
        self.assertEqual((r["cli"], r["reply"], r["integrity"]), ("codex", "done\nSTATUS: DONE", "detect_only"))
        self.assertTrue(r["cost_missing"], "no USD from codex: booked at the ceiling, never as free")
        self.assertEqual(r["extra_ignored"], ["--settings"])
        self.assertEqual(r["model"], "codex-default", "the case's Claude model is not passed")

    def test_grok_session_reuses_the_claude_stream_parser(self):
        self.fake("grok", GROK_OK)
        r = self.go("grok")
        self.assertEqual((r["reply"], r["turns"], r["integrity"]), ("ok", 2, "deny_rules"))
        self.assertEqual(r["tools"][0]["name"], "read_file")
        self.assertTrue(r["cost_missing"])

    def test_missing_cli_is_an_error(self):
        r = self.go("codex")
        self.assertIn("not installed", r["error"])

    def test_a_sandboxed_run_under_another_cli_is_refused(self):
        self.fake("codex", CODEX_OK)
        with mock.patch.dict(os.environ, {"EVAL_CLI": "codex", "PATH": f"{self.bin}{os.pathsep}{os.environ['PATH']}"}):
            r = run.run_claude(self.acct, self.wd, "p", "haiku", None, 30, 1.0, sandbox=True)
        self.assertIn("refused", r["error"])

    def test_the_oracle_guard_sees_codex_commands(self):
        tools, _ = clis.parse_codex(json.dumps({"type": "item.completed", "item": {"id": "x", "type": "command_execution",
                                                 "command": "cat ~/.agents/evals/oracles/a.py", "exit_code": 0, "status": "completed"}}))
        self.assertIsNotNone(run._peeked(tools))


class Experiments(unittest.TestCase):
    def test_experiments_refuse_another_cli(self):
        import experiment
        with mock.patch.dict(os.environ, {"EVAL_CLI": "codex"}):
            with self.assertRaises(ValueError) as e:
                experiment.run_experiment({"id": "x"})
        self.assertIn("claude only", str(e.exception))


if __name__ == "__main__":
    unittest.main()
