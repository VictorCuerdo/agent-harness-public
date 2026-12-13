"""W2 tests: clock-independent fixtures (the 4-failure baseline), papercuts (CLI, ingest, gate, show, status), skill lint, cost per
invocation. Synthetic data only; no model calls."""
import datetime as dt
import io
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from fixtures import Tx, jl, make_ctx, put  # noqa: E402
from test_registry import write_skill  # noqa: E402

import auditor  # noqa: E402
import card  # noqa: E402
import core  # noqa: E402
import gates  # noqa: E402
import guard  # noqa: E402
import ingest  # noqa: E402
import papercut  # noqa: E402
import registry  # noqa: E402
import skilllint  # noqa: E402

CLI = str(Path(__file__).resolve().parents[1] / "papercut.py")
NOW = dt.datetime(2026, 11, 25, 12, 0, 0, tzinfo=dt.timezone.utc)
FAKE_KEY = "sk-" + "ant-api03-" + "abcdefghijklmnopqrstuvwxyz0123456789"
SECRET_TEXT = "unique-friction-text-zq81"


def cli(args, env=None, cwd=None):
    e = {"PATH": os.environ.get("PATH", ""), "HOME": os.environ["HOME"]}
    e.update(env or {})
    t0 = time.time()
    r = subprocess.run([sys.executable, CLI, *args], capture_output=True, text=True, env=e, cwd=cwd, timeout=10)
    return r, time.time() - t0


def base_args(**kw):
    a = {"kind": "tool", "target": "fixture-tool", "tried": "fixture-tool run --verbose", "expected": "exit 1 on error",
         "got": "exit 0 and the error text on stderr"}
    a.update(kw)
    out = []
    for k, v in a.items():
        if v is not None:
            out += [f"--{k}", v]
    return out


def write_reports(ctx, specs):
    """specs: [(session|None, days_ago, kind, target, got)] -> rows appended to the context's papercuts.jsonl."""
    f = ctx.p("papercuts.jsonl")
    with open(f, "a") as fh:
        for s, days, kind, target, got in specs:
            ts = core.iso(ctx.now - dt.timedelta(days=days))
            row = {"schema_version": 1, "ts": ts, "account": "personal", "session": s, "seat": "a2-builder", "kind": kind, "target": target,
                   "tried": f"tried {SECRET_TEXT}", "expected": f"expected {SECRET_TEXT}", "got": got, "fix": None,
                   "fp": papercut.fingerprint(kind, target, got)}
            fh.write(json.dumps(row) + "\n")


# ---- R1: fixtures must not depend on the wall clock or on the installed CLI version -----------------------------------
class ClockIndependence(unittest.TestCase):
    """Root cause of the 4 baseline failures: Tx.write aged the transcript from the REAL clock (now - 3 days) while the tests fix
    ctx.now at 2026-11-25. Once the real date passed 2026-11-28 the file was newer than ctx.now, so quiescence skipped every session."""

    def _ingest_with_now(self, now, version="9.9.9"):
        ctx = make_ctx(now=now)
        ctx.cfg["new_file_max_age_days"] = 100000
        tx = Tx(session="clock-1", version=version)
        tx.human("go")
        tx.call("Read", {"file_path": "/p/a"})
        p = put(ctx, tx)
        self.assertEqual(int(now.timestamp() - p.stat().st_mtime), 3 * 86400)  # aged against the context clock
        return ingest.run(ctx, set(), backfill=True)

    def test_a_fixed_now_in_the_past_still_parses_the_session(self):
        st = self._ingest_with_now(dt.datetime(2020, 1, 1, tzinfo=dt.timezone.utc))
        self.assertEqual((st["sessions_parsed"], st["sessions_skipped_fresh"], st["cycles_new"]), (1, 0, 1))

    def test_a_fixed_now_in_the_future_still_parses_the_session(self):
        st = self._ingest_with_now(dt.datetime(2099, 1, 1, tzinfo=dt.timezone.utc))
        self.assertEqual((st["sessions_parsed"], st["sessions_skipped_fresh"], st["cycles_new"]), (1, 0, 1))

    def test_ingest_has_no_claude_code_version_gate(self):
        for v in ("0.0.1", "2.1.331", "2.1.332", "99.99.99"):
            st = self._ingest_with_now(NOW, version=v)
            self.assertEqual((st["sessions_parsed"], st["cycles_new"]), (1, 1), v)

    def test_the_old_fixture_behaviour_is_what_failed(self):
        """tx.write without the context clock (the old behaviour) leaves a file newer than a past `now`: skipped as in flight."""
        ctx = make_ctx(now=dt.datetime(2020, 1, 1, tzinfo=dt.timezone.utc))
        tx = Tx(session="old-1")
        tx.human("go")
        tx.write(Path(ctx.cfg["transcript_root"]) / "proj-a" / "old-1.jsonl")  # no now=: real clock
        st = ingest.run(ctx, set(), backfill=True)
        self.assertEqual((st["sessions_parsed"], st["sessions_skipped_fresh"]), (0, 1))


# ---- R2: the papercut CLI ----------------------------------------------------------------------------------------------
class PapercutCli(unittest.TestCase):
    def setUp(self):
        self.d = Path(tempfile.mkdtemp(prefix="pc-test-"))
        self.f = self.d / "sub" / "papercuts.jsonl"
        self.env = {"PAPERCUT_FILE": str(self.f)}

    def rows(self):
        return [json.loads(x) for x in self.f.read_text().splitlines()]

    def test_files_one_row_from_any_cwd_in_under_a_second(self):
        r, secs = cli(base_args(fix="return a nonzero code", seat="a2-builder"), self.env, cwd=self.d)
        self.assertEqual((r.returncode, r.stdout.strip(), r.stderr), (0, "papercut filed: tool:fixture-tool", ""))
        self.assertLess(secs, 1.0)
        (row,) = self.rows()
        self.assertEqual(set(row), set(papercut.FIELDS))
        self.assertEqual((row["schema_version"], row["kind"], row["target"], row["seat"], row["fix"]),
                         (1, "tool", "fixture-tool", "a2-builder", "return a nonzero code"))
        self.assertRegex(row["fp"], r"^[0-9a-f]{10}$")
        self.assertRegex(row["ts"], r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$")
        self.assertEqual(row["account"], "personal")
        self.assertIsNone(row["session"])

    def test_account_and_session_come_from_the_environment(self):
        r, _ = cli(base_args(), dict(self.env, CLAUDE_CONFIG_DIR="/x/y/.claude-corp/", CLAUDE_SESSION_ID="sess-42"))
        self.assertEqual(r.returncode, 0)
        row = self.rows()[0]
        self.assertEqual((row["account"], row["session"]), (".claude-corp", "sess-42"))
        r, _ = cli(base_args(), dict(self.env, CLAUDE_CODE_SESSION_ID="fallback-7"))
        self.assertEqual(self.rows()[1]["session"], "fallback-7")

    def test_text_fields_are_capped_at_200_and_one_line(self):
        r, _ = cli(base_args(got="x" * 500 + "\nmore", tried="a\nb\tc"), self.env)
        self.assertEqual(r.returncode, 0)
        row = self.rows()[0]
        self.assertEqual(len(row["got"]), 200)
        self.assertEqual(row["tried"], "a b c")

    def test_invalid_input_exits_2_with_one_line_and_files_nothing(self):
        bad = [base_args(kind="bogus"), base_args(target="has space"), base_args(target="x" * 81), base_args(seat="bad seat"),
               base_args(got=None), base_args(tried="   "), ["--kind", "tool"], ["--nope"], []]
        for args in bad:
            r, _ = cli(args, self.env)
            self.assertEqual(r.returncode, 2, args)
            self.assertEqual(len(r.stderr.strip().splitlines()), 1, (args, r.stderr))
            self.assertEqual(r.stdout, "")
        self.assertFalse(self.f.exists())

    def test_a_credential_in_any_field_is_refused_and_never_echoed(self):
        for field in ("tried", "expected", "got", "fix"):
            r, _ = cli(base_args(**{field: "use " + FAKE_KEY}), self.env)
            self.assertEqual(r.returncode, 2, field)
            self.assertNotIn(FAKE_KEY, r.stderr + r.stdout)
            self.assertIn(field, r.stderr)
        self.assertFalse(self.f.exists())

    def test_fingerprint_ignores_numbers_and_paths_but_not_kind_target_or_cause(self):
        fp = lambda **kw: papercut.fingerprint(kw.get("kind", "tool"), kw.get("target", "t"), kw.get("got", "exit 3 at /a/b/c line 10"))
        self.assertEqual(fp(), fp(got="exit 7 at /x/y/z line 99"))
        self.assertNotEqual(fp(), fp(kind="doc"))
        self.assertNotEqual(fp(), fp(target="u"))
        self.assertNotEqual(fp(), fp(got="a different failure"))

    def test_a_torn_last_row_does_not_swallow_the_next_one(self):
        self.f.parent.mkdir(parents=True)
        self.f.write_text('{"schema_version":1,"ts":"2026')  # a crash tore the last row: no newline
        cli(base_args(), self.env)
        lines = self.f.read_text().splitlines()
        self.assertEqual(len(lines), 2)
        self.assertEqual(json.loads(lines[1])["target"], "fixture-tool")

    def test_an_unwritable_path_exits_1_and_never_raises(self):
        r, _ = cli(base_args(), {"PAPERCUT_FILE": "/proc/none/x.jsonl"})
        self.assertEqual(r.returncode, 1)
        self.assertNotIn("Traceback", r.stderr)
        self.assertEqual(len(r.stderr.strip().splitlines()), 1)

    def test_main_never_raises_even_on_an_internal_error(self):
        saved = papercut.append_row
        papercut.append_row = lambda *a, **k: 1 / 0
        try:
            with redirect_stderr(io.StringIO()) as err:
                rc = papercut.main(base_args())
        finally:
            papercut.append_row = saved
        self.assertEqual(rc, 1)
        self.assertIn("ZeroDivisionError", err.getvalue())

    def test_default_path_is_the_auditor_data_dir(self):
        self.assertEqual(papercut.data_file().name, "papercuts.jsonl")
        saved = dict(os.environ)
        os.environ.pop("PAPERCUT_FILE", None)
        os.environ["AUDITOR_DATA"] = str(self.d)
        try:
            self.assertEqual(papercut.data_file(), self.d / "papercuts.jsonl")
        finally:
            os.environ.clear()
            os.environ.update(saved)


# ---- R3: ingest ------------------------------------------------------------------------------------------------------
class PapercutIngest(unittest.TestCase):
    def setUp(self):
        self.ctx = make_ctx(now=NOW)

    def run_once(self):
        return auditor.run_once(self.ctx, no_llm=True, backfill=True)

    def obs(self):
        return [o for o in jl(self.ctx.p("observations.jsonl")) if o["code"] == "PAPERCUT"]

    def test_new_rows_become_observations_without_any_text(self):
        write_reports(self.ctx, [("s1", 1, "tool", "fixture-tool", "exit 0 on error"), (None, 2, "doc", "readme", "wrong flag")])
        self.run_once()
        o = self.obs()
        self.assertEqual(len(o), 2)
        self.assertEqual({(x["kind"], x["target"], x["session"]) for x in o}, {("tool", "fixture-tool", "s1"), ("doc", "readme", None)})
        for x in o:
            self.assertEqual((x["code"], x["source"], x["cycle_id"], x["fingerprint"]), ("PAPERCUT", "detector", None, f"{x['kind']}:{x['target']}"))
            self.assertRegex(x["fp"], r"^[0-9a-f]{10}$")
        blob = "".join(p.read_text() for p in self.ctx.data.glob("*.json*") if p.name != "papercuts.jsonl")
        self.assertNotIn(SECRET_TEXT, blob)  # the free text lives only in papercuts.jsonl
        self.assertNotIn("exit 0 on error", blob)

    def test_rerun_adds_nothing_and_only_new_rows_are_read(self):
        write_reports(self.ctx, [("s1", 1, "tool", "t", "g1")])
        self.run_once()
        self.run_once()
        self.assertEqual(len(self.obs()), 1)
        off = json.loads(self.ctx.p("papercut_wm.json").read_text())["offset"]
        self.assertEqual(off, self.ctx.p("papercuts.jsonl").stat().st_size)
        write_reports(self.ctx, [("s2", 1, "tool", "t", "g2")])
        self.run_once()
        self.assertEqual(len(self.obs()), 2)

    def test_lost_watermark_does_not_duplicate_observations(self):
        write_reports(self.ctx, [("s1", 1, "tool", "t", "g1"), ("s2", 1, "tool", "t", "g1")])
        self.run_once()
        self.ctx.p("papercut_wm.json").unlink()
        self.run_once()
        self.assertEqual(len(self.obs()), 2)

    def test_bad_lines_are_counted_in_health_and_do_not_stop_the_run(self):
        write_reports(self.ctx, [("s1", 1, "tool", "t", "g1")])
        with open(self.ctx.p("papercuts.jsonl"), "a") as f:
            f.write("{not json\n")
            f.write(json.dumps({"schema_version": 1, "ts": "2026-11-24T00:00:00Z", "kind": "nope", "target": "t", "fp": "0123456789"}) + "\n")
            f.write(json.dumps({"schema_version": 1, "ts": "2026-11-24T00:00:00Z", "kind": "tool", "target": "bad target!", "fp": "0123456789"}) + "\n")
        write_reports(self.ctx, [("s2", 1, "tool", "t", "g2")])
        self.run_once()
        self.assertEqual(len(self.obs()), 2)
        h = json.loads(self.ctx.p("health.json").read_text())
        self.assertEqual(h["journal_bad_lines"], {"papercuts.jsonl": 3})
        self.run_once()  # persists while the lines stay in the file
        self.assertEqual(json.loads(self.ctx.p("health.json").read_text())["journal_bad_lines"], {"papercuts.jsonl": 3})

    def test_a_torn_last_line_waits_for_its_newline(self):
        write_reports(self.ctx, [("s1", 1, "tool", "t", "g1")])
        with open(self.ctx.p("papercuts.jsonl"), "a") as f:
            f.write('{"schema_version":1,"ts":"2026-11')
        self.run_once()
        self.assertEqual(len(self.obs()), 1)
        self.assertNotIn("papercuts.jsonl", json.loads(self.ctx.p("health.json").read_text())["journal_bad_lines"])

    def test_missing_file_is_fine(self):
        self.run_once()
        self.assertEqual(self.obs(), [])

    def test_the_guard_still_refuses_free_text_in_observations(self):
        o = {"schema_version": 1, "obs_id": "x", "cycle_id": None, "session": None, "rev": None, "ts": "2026-11-24T00:00:00Z", "project_hash": None,
             "code": "PAPERCUT", "fingerprint": "tool:t", "avoidable": "unknown", "source": "detector", "judge": 0, "labeller": None, "shadow": False,
             "n": 1, "span_s": None, "tokens_est": None, "evidence": None, "skill": None, "novel_hash": None, "kind": "tool", "target": "t",
             "fp": "0123456789"}
        guard.check("observations", o)
        with self.assertRaises(guard.Refused):
            guard.check("observations", dict(o, tried="free text is not a field"))
        with self.assertRaises(guard.Refused):
            guard.check("observations", dict(o, target="this is a long free text sentence with spaces"))


# ---- R4: gate, show, status, card ------------------------------------------------------------------------------------
class PapercutGate(unittest.TestCase):
    def setUp(self):
        self.ctx = make_ctx(now=NOW)

    def sync(self):
        auditor.run_once(self.ctx, no_llm=True, backfill=True)
        return [p for p in gates.load_proposals(self.ctx).values() if p["kind"] == "PAPERCUT"]

    def test_opens_at_three_reports_from_two_sessions(self):
        write_reports(self.ctx, [("s1", 1, "tool", "t", "g1"), ("s2", 2, "tool", "t", "g2")])
        self.assertEqual(self.sync(), [])  # two reports
        write_reports(self.ctx, [("s1", 3, "tool", "t", "g3")])
        (p,) = self.sync()
        self.assertEqual((p["target"], p["state"], p["numbers"]["reports"], p["numbers"]["sessions"]), ("tool:t", "pending", 3, 2))
        self.assertEqual([x["id"] for x in self.sync()], [p["id"]])  # idempotent: still exactly one

    def test_three_reports_from_one_session_do_not_open(self):
        write_reports(self.ctx, [("s1", 1, "tool", "t", "g1"), ("s1", 2, "tool", "t", "g2"), ("s1", 3, "tool", "t", "g3")])
        self.assertEqual(self.sync(), [])

    def test_reports_older_than_the_window_do_not_count(self):
        write_reports(self.ctx, [("s1", 31, "tool", "t", "g1"), ("s2", 2, "tool", "t", "g2"), ("s3", 3, "tool", "t", "g3")])
        self.assertEqual(self.sync(), [])
        write_reports(self.ctx, [("s4", 4, "tool", "t", "g4")])
        self.assertEqual(len(self.sync()), 1)

    def test_different_targets_do_not_pool(self):
        write_reports(self.ctx, [("s1", 1, "tool", "a", "g"), ("s2", 1, "tool", "b", "g"), ("s3", 1, "doc", "a", "g")])
        self.assertEqual(self.sync(), [])

    def test_thresholds_come_from_config(self):
        self.ctx.cfg.update(papercut_reports=2, papercut_sessions=2, papercut_days=5)
        write_reports(self.ctx, [("s1", 1, "tool", "t", "g1"), ("s2", 2, "tool", "t", "g2")])
        self.assertEqual(len(self.sync()), 1)

    def test_obeys_the_open_limit_and_queues_the_rest(self):
        for t in "abcd":
            write_reports(self.ctx, [("s1", 1, "tool", t, "g"), ("s2", 1, "tool", t, "g"), ("s3", 1, "tool", t, "g")])
        self.assertEqual(len(self.sync()), 3)  # max_open
        q = json.loads(self.ctx.p("queue.json").read_text())
        self.assertEqual([(x["kind"], x["target"]) for x in q], [("PAPERCUT", "tool:d")])

    def test_rejected_target_is_blocked_for_90_days_unless_reports_double(self):
        write_reports(self.ctx, [("s1", 1, "tool", "t", "g"), ("s2", 1, "tool", "t", "g"), ("s3", 1, "tool", "t", "g")])
        (p,) = self.sync()
        gates.decide(self.ctx, p, "no", "owner", "not a bug")
        self.assertEqual(len(self.sync()), 1)  # still the one rejected proposal, no new one
        write_reports(self.ctx, [("s4", 1, "tool", "t", "g"), ("s5", 1, "tool", "t", "g")])
        self.assertEqual(len(self.sync()), 1)  # 5 reports < 2 x 3
        write_reports(self.ctx, [("s6", 1, "tool", "t", "g")])
        self.assertEqual(len(self.sync()), 2)  # 6 reports >= 2 x 3: allowed again

    def test_card_line_and_show_print_the_report_texts_only_in_show(self):
        write_reports(self.ctx, [("s1", 1, "tool", "t", "g1"), ("s2", 2, "tool", "t", "g2"), ("s3", 3, "tool", "t", "g3")])
        (p,) = self.sync()
        txt = (self.ctx.data / "inbox.md").read_text()
        self.assertIn(f"{p['id']} PAPERCUT tool:t: 3 reports / 3 sessions / 3 days", txt)
        self.assertLessEqual(len(txt), 900)
        self.assertNotIn(SECRET_TEXT, txt)
        shown = auditor.show(self.ctx, p)
        self.assertIn(SECRET_TEXT, shown)
        self.assertEqual(shown.count("report 2026-"), 3)
        self.assertIn("got: g1", shown)
        self.assertIn(f"decide {p['id']} yes|no|later|reject", shown)
        others = [f for f in self.ctx.data.rglob("*") if f.is_file() and f.name != "papercuts.jsonl"]
        self.assertGreater(len(others), 5)
        for f in others:
            self.assertNotIn(SECRET_TEXT, f.read_text(errors="replace"), f.name)  # every other file of the data dir is free of the text

    def test_show_survives_a_missing_report_file(self):
        write_reports(self.ctx, [("s1", 1, "tool", "t", "g1"), ("s2", 2, "tool", "t", "g2"), ("s3", 3, "tool", "t", "g3")])
        (p,) = self.sync()
        self.ctx.p("papercuts.jsonl").unlink()
        self.assertIn("not found in papercuts.jsonl", auditor.show(self.ctx, p))

    def test_status_has_one_papercut_line(self):
        write_reports(self.ctx, [("s1", 1, "tool", "t", "g1"), ("s2", 2, "tool", "t", "g2"), ("s3", 3, "tool", "t", "g3"), ("s1", 90, "doc", "d", "g")])
        (p,) = self.sync()
        lines = [x for x in auditor.status(self.ctx).splitlines() if x.startswith("papercuts:")]
        self.assertEqual(lines, [f"papercuts: 4 filed, 3 in 30 d across 1 targets; open {p['id']}"])
        self.assertLessEqual(len(auditor.status(self.ctx).splitlines()), 25)

    def test_accepting_and_applying_then_new_reports_can_open_it_again(self):
        write_reports(self.ctx, [("s1", 1, "tool", "t", "g"), ("s2", 1, "tool", "t", "g"), ("s3", 1, "tool", "t", "g")])
        (p,) = self.sync()
        gates.decide(self.ctx, p, "yes", "owner")
        gates.mark_applied(self.ctx, gates.load_proposals(self.ctx)[p["id"]], [], [])
        self.assertEqual(len(self.sync()), 1)  # the old reports no longer count after the change
        self.ctx.now = NOW + dt.timedelta(days=1)
        write_reports(self.ctx, [("s7", 0, "tool", "t", "g"), ("s8", 0, "tool", "t", "g"), ("s9", 0, "tool", "t", "g")])
        self.assertEqual(len(self.sync()), 2)


# ---- R5: skill linter ------------------------------------------------------------------------------------------------
GOOD_DESC = "Do the thing. Use when asked to do the thing."


def skill(root, name, desc=GOOD_DESC, body="# T\nline\n", dirname=None, fm_name=True):
    d = Path(root) / (dirname or name)
    d.mkdir(parents=True, exist_ok=True)
    head = (f"name: {name}\n" if fm_name else "") + (f"description: {desc}\n" if desc is not None else "")
    (d / "SKILL.md").write_text(f"---\n{head}---\n\n{body}")
    return d


class SkillLint(unittest.TestCase):
    def setUp(self):
        self.ctx = make_ctx(now=NOW)
        self.root = self.ctx.tmp / "skills"
        self.root.mkdir()
        self.ctx.cfg["skill_roots"] = [{"path": str(self.root), "state": "active", "kind": "first_party"},
                                       {"path": str(self.ctx.tmp / "parked"), "state": "parked", "kind": "first_party"}]

    def lint(self, name):
        return skilllint.lint_skill(self.root / name / "SKILL.md")

    def test_a_clean_skill_has_no_findings(self):
        skill(self.root, "clean")
        self.assertEqual(self.lint("clean"), {"fail": [], "warn": []})

    def test_fail_checks(self):
        skill(self.root, "no-name", fm_name=False)
        skill(self.root, "no-desc", desc=None)
        skill(self.root, "frontmatter-name", dirname="other-dir")
        skill(self.root, "long", body="x\n" * 500)  # frontmatter + blank + 500 lines > 500
        skill(self.root, "ref", body="see [guide](references/guide.md) and `references/other.md`\n")
        skill(self.root, "path", body="open /Users/x/project/file\n")
        self.assertEqual(self.lint("no-name")["fail"], ["no_name"])
        self.assertEqual(self.lint("no-desc")["fail"], ["no_description"])
        self.assertEqual(skilllint.lint_skill(self.root / "other-dir" / "SKILL.md")["fail"], ["name_mismatch"])
        self.assertEqual(self.lint("long")["fail"], ["too_long"])
        self.assertEqual(self.lint("ref")["fail"], ["missing_ref"])
        self.assertEqual(self.lint("path")["fail"], ["abs_user_path"])

    def test_exactly_500_lines_pass_and_existing_references_pass(self):
        d = skill(self.root, "edge", body="x\n" * 493 + "[ok](references/a.md)\n`./b.md`\n")
        (d / "references").mkdir()
        (d / "references" / "a.md").write_text("a")
        (d / "b.md").write_text("b")
        n = len((d / "SKILL.md").read_text().splitlines())
        self.assertEqual(n, 500)
        self.assertEqual(self.lint("edge")["fail"], [])

    def test_references_in_code_fences_and_urls_and_examples_are_not_files(self):
        skill(self.root, "noref", body="```\n[x](nope.md)\n`references/zzz.md`\n```\n[web](https://example.com/a.md) [top](#top) `src/app.ts` `<name>.md`\n")
        self.assertEqual(self.lint("noref")["fail"], [])

    def test_a_placeholder_user_path_is_not_a_literal_path(self):
        skill(self.root, "ph", body="use /Users/<name>/x or ~/x\n")
        self.assertEqual(self.lint("ph")["fail"], [])

    def test_warn_checks(self):
        skill(self.root, "vague", desc="A helper for things.")
        skill(self.root, "shell", body="# T\n```bash\nls\n```\n")
        skill(self.root, "shell-ok", body="# T\n```bash\nls\n```\n## If it fails\nretry\n")
        skill(self.root, "dollar", body="# T\n```\n$ ls\n```\n")
        self.assertEqual(self.lint("vague"), {"fail": [], "warn": ["no_when"]})
        self.assertEqual(self.lint("shell")["warn"], ["no_recovery"])
        self.assertEqual(self.lint("shell-ok")["warn"], [])
        self.assertEqual(self.lint("dollar")["warn"], ["no_recovery"])

    def test_unreadable_skill_never_raises(self):
        self.assertEqual(skilllint.lint_skill(self.root / "missing" / "SKILL.md")["fail"], ["no_name", "no_description"])

    def test_cli_table_json_and_exit_codes(self):
        skill(self.root, "clean")
        skill(self.root, "vague", desc="A helper.")
        skill(self.ctx.tmp / "parked", "parked-bad", fm_name=False)  # parked: not linted
        saved = dict(os.environ)
        os.environ["AUDITOR_DATA"] = str(self.ctx.data)
        self.ctx.save_cfg()
        try:
            out = io.StringIO()
            with redirect_stdout(out):
                rc = auditor.main(["lint"])
            self.assertEqual(rc, 0)
            self.assertIn("vague", out.getvalue())
            self.assertNotIn("parked-bad", out.getvalue())
            self.assertIn("first-party active 2: FAIL 0 skills, WARN 1 skills, clean 1", out.getvalue())
            skill(self.root, "broken", fm_name=False)
            out = io.StringIO()
            with redirect_stdout(out):
                rc = auditor.main(["lint", "--json"])
            self.assertEqual(rc, 1)
            data = json.loads(out.getvalue())
            self.assertEqual(data["summary"], {"skills": 3, "fail": 1, "warn": 1})
            self.assertEqual([s for s in data["skills"] if s["name"] == "broken"], [{"name": "broken", "fail": ["no_name"], "warn": []}])
        finally:
            os.environ.clear()
            os.environ.update(saved)

    def test_run_stores_counts_in_the_registry_and_raises_health_only_for_a_fail(self):
        skill(self.root, "vague", desc="A helper.")
        auditor.run_once(self.ctx, no_llm=True, backfill=True)
        e = json.loads(self.ctx.p("registry.json").read_text())["skills"]["vague"]
        self.assertEqual((e["lint_fail"], e["lint_warn"]), (0, 1))
        self.assertEqual([p for p in gates.load_proposals(self.ctx).values() if p["kind"] == "HEALTH"], [])  # a WARN raises nothing
        skill(self.root, "broken", fm_name=False)
        auditor.run_once(self.ctx, no_llm=True, backfill=True)
        e = json.loads(self.ctx.p("registry.json").read_text())["skills"]["broken"]
        self.assertEqual((e["lint_fail"], e["lint_warn"]), (1, 0))
        (h,) = [p for p in gates.load_proposals(self.ctx).values() if p["kind"] == "HEALTH" and p["target"] == "lint_fail"]
        self.assertEqual(h["numbers"]["skills"], 1)
        self.assertIn("fail lint", (self.ctx.data / "inbox.md").read_text())
        auditor.run_once(self.ctx, no_llm=True, backfill=True)  # same condition: no second item
        self.assertEqual(len([p for p in gates.load_proposals(self.ctx).values() if p["target"] == "lint_fail"]), 1)
        skill(self.root, "broken")  # fixed: the item resolves
        auditor.run_once(self.ctx, no_llm=True, backfill=True)
        self.assertEqual(gates.load_proposals(self.ctx)[h["id"]]["state"], "resolved")


# ---- R6: cost per invocation -----------------------------------------------------------------------------------------
class CostPerInvocation(unittest.TestCase):
    def build(self, ctx):
        """Cycle with 5 assistant messages of known totals; the Skill call is in message 3 (index 2)."""
        tx = Tx(session="cost-1")
        tx.human("go")
        use = lambda n: {"input_tokens": n, "output_tokens": 0, "cache_read_input_tokens": 0, "cache_creation_input_tokens": 0}
        tx.call("Read", {"file_path": "/p/a"}, usage=use(1000))                    # message 1: before the skill, not counted
        tx.call("Read", {"file_path": "/p/b"}, usage=use(2000))                    # message 2
        tx.call("Skill", {"skill": "alpha"}, usage={"input_tokens": 10, "output_tokens": 5, "cache_read_input_tokens": 100,
                                                    "cache_creation_input_tokens": 85})  # message 3: 200 total
        tx.call("Read", {"file_path": "/p/c"}, usage=use(3000))                    # message 4
        tx.call("Bash", {"command": "x"}, msg_id="dup", usage=use(500))            # message 5 (id reused below: counts once, largest usage)
        tx.assistant([], msg_id="dup", usage=use(700), text="done")
        put(ctx, tx)

    def test_row_carries_tokens_from_the_invoking_message_to_the_cycle_end(self):
        ctx = make_ctx(now=NOW)
        self.build(ctx)
        ingest.run(ctx, {"alpha"}, backfill=True)
        row = jl(ctx.p("cycles.jsonl"))[0]
        self.assertEqual(row["skill_tokens"], {"alpha": [200 + 3000 + 700]})

    def test_cycles_without_a_skill_call_keep_their_shape(self):
        ctx = make_ctx(now=NOW)
        tx = Tx(session="plain-1")
        tx.human("go")
        tx.call("Read", {"file_path": "/p/a"})
        put(ctx, tx)
        ingest.run(ctx, set(), backfill=True)
        self.assertNotIn("skill_tokens", jl(ctx.p("cycles.jsonl"))[0])

    def test_usage_shows_the_median_in_ktok(self):
        ctx = make_ctx(now=NOW)
        root = ctx.tmp / "skills"
        root.mkdir()
        ctx.cfg["skill_roots"] = [{"path": str(root), "state": "active", "kind": "first_party"}]
        write_skill(root, "alpha")
        write_skill(root, "beta")
        rows = [{"cycle_id": f"c{i}", "session": f"s{i}", "project_hash": "p", "ts_start": core.iso(NOW - dt.timedelta(days=i)), "rev": "r",
                 "skills_used": {"invoked": {"alpha": len(v)}, "attributed_turns": {}, "read": {}}, "tool_calls": {}, "skill_tokens": {"alpha": v}}
                for i, v in enumerate([[1000, 5000], [9000]], 1)]
        core.append_rows(ctx, "cycles", rows)
        registry.refresh(ctx)
        saved = dict(os.environ)
        os.environ["AUDITOR_DATA"] = str(ctx.data)
        try:
            out = io.StringIO()
            with redirect_stdout(out):
                auditor.main(["usage"])
        finally:
            os.environ.clear()
            os.environ.update(saved)
        lines = out.getvalue().splitlines()
        self.assertIn("ktok/inv", lines[0])
        col = lines[0].index("ktok/inv")
        alpha = [l for l in lines if l.startswith("alpha")][0]
        beta = [l for l in lines if l.startswith("beta")][0]
        self.assertEqual(alpha[col:col + 8].strip(), "5.0")  # median of [1000, 5000, 9000] tokens
        self.assertEqual(beta[col:col + 8].strip(), "-")  # never invoked: not measured


# ---- round 2: refusals never echo input, non-UTF-8 is invalid input, silent failures are visible, pinned decisions ------------
CRED_SHAPES = {
    "anthropic": "sk-" + "ant-api03-" + "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghij0123456789",
    "github": "gh" + "p_" + "abcdefghijklmnopqrstuvwxyz0123456789ABCD",
    "aws": "AK" + "IA" + "ABCDEFGHIJKLMNOP",
    "jwt": "ey" + "JhbGciOiJIUzI1NiJ9" + "." + "eyJzdWIiOiIxMjM0NTY3ODkwIn0" + "." + "abcdefghijklmnop",
}


class RefusalsNeverEchoInput(unittest.TestCase):
    def setUp(self):
        self.f = Path(tempfile.mkdtemp(prefix="pc-test-")) / "x.jsonl"
        self.env = {"PAPERCUT_FILE": str(self.f)}

    def assertRefusedWithout(self, r, secret, what):
        self.assertEqual(r.returncode, 2, what)
        self.assertNotIn(secret, r.stdout + r.stderr, what)
        self.assertNotIn(secret[:12], r.stdout + r.stderr, what)
        self.assertEqual(len(r.stderr.strip().splitlines()), 1, what)
        self.assertEqual(r.stdout, "")

    def test_a_credential_in_kind_unknown_flag_or_stray_positional_is_never_printed(self):
        for name, k in CRED_SHAPES.items():
            r, _ = cli(base_args(kind=k), self.env)
            self.assertRefusedWithout(r, k, f"{name} as --kind")
            self.assertIn("argument --kind: invalid choice", r.stderr)
            r, _ = cli(base_args() + ["--bogus", k], self.env)
            self.assertRefusedWithout(r, k, f"{name} behind an unknown flag")
            self.assertIn("unrecognized arguments", r.stderr)
            r, _ = cli(base_args() + [k], self.env)
            self.assertRefusedWithout(r, k, f"{name} as a stray positional")
            r, _ = cli(["--kind=" + k] + base_args()[2:], self.env)
            self.assertRefusedWithout(r, k, f"{name} as --kind=VALUE")
        self.assertFalse(self.f.exists())

    def test_a_value_after_a_flag_that_takes_none_or_a_missing_value_names_the_argument_only(self):
        r, _ = cli(base_args(tried=None) + ["--tried", "--got"], self.env)
        self.assertEqual(r.returncode, 2)
        self.assertEqual(r.stderr.strip(), "papercut refused: argument --tried: expected one argument")

    def test_the_parser_error_text_is_rebuilt_not_forwarded(self):
        p = papercut._Parser(prog="x")
        for msg in ("argument --kind: invalid choice: 'SECRET' (choose from 'a')", "unrecognized arguments: --x SECRET", "ambiguous option: SECRET",
                    "something new SECRET"):
            with self.assertRaises(papercut.Invalid) as cm:
                p.error(msg)
            self.assertNotIn("SECRET", str(cm.exception))


class NonUtf8IsInvalidInput(unittest.TestCase):
    def setUp(self):
        self.f = Path(tempfile.mkdtemp(prefix="pc-test-")) / "x.jsonl"
        self.env = {"PAPERCUT_FILE": str(self.f)}

    def test_bytes_that_are_not_utf8_exit_2_with_one_line_in_any_field(self):
        bad = b"a\xff\xfe"
        for field in ("tried", "expected", "got", "fix", "seat", "target", "kind"):
            args = [a.encode() for a in base_args(seat="s", fix="f")]
            args[args.index(f"--{field}".encode()) + 1] = bad
            r, _ = cli(args, self.env)
            self.assertEqual(r.returncode, 2, field)
            self.assertEqual(len(r.stderr.strip().splitlines()), 1, (field, r.stderr))
            self.assertNotIn("Error", r.stderr.replace("papercut refused", ""), field)
        self.assertFalse(self.f.exists())

    def test_valid_non_ascii_text_is_filed(self):
        r, _ = cli(base_args(got="fall\u00f3 con \u00e9xito parcial \u2713"), self.env)
        self.assertEqual(r.returncode, 0)
        self.assertIn("fall\u00f3", json.loads(self.f.read_text())["got"])

    def test_a_non_utf8_config_dir_never_breaks_the_write(self):
        row = papercut.build_row("tool", "t", "a", "b", "c", env={"CLAUDE_CONFIG_DIR": "/x/\udcff"})
        self.assertEqual(row["account"], "personal")
        json.dumps(row, ensure_ascii=False).encode()


class FailuresAreVisible(unittest.TestCase):
    def setUp(self):
        self.ctx = make_ctx(now=NOW)

    def health(self):
        return json.loads(self.ctx.p("health.json").read_text())

    def test_a_papercut_ingest_exception_is_recorded_and_shown_and_the_run_completes(self):
        saved = papercut.ingest
        papercut.ingest = lambda ctx: 1 / 0
        try:
            s = auditor.run_once(self.ctx, no_llm=True, backfill=True)
        finally:
            papercut.ingest = saved
        self.assertIn("stats", s)  # the pass completed
        self.assertEqual(self.health()["papercut_ingest_error"], "ZeroDivisionError")
        self.assertEqual(self.health()["last_status"], "ok")
        line = [x for x in auditor.status(self.ctx).splitlines() if x.startswith("degraded:")]
        self.assertEqual(line, ["degraded: papercut ingest failed: ZeroDivisionError"])
        auditor.run_once(self.ctx, no_llm=True, backfill=True)  # healthy again: key cleared, line gone
        self.assertIsNone(self.health()["papercut_ingest_error"])
        self.assertEqual([x for x in auditor.status(self.ctx).splitlines() if x.startswith("degraded:")], [])

    def test_a_lint_exception_is_recorded_and_shown_and_the_refresh_completes(self):
        root = self.ctx.tmp / "skills"
        root.mkdir()
        self.ctx.cfg["skill_roots"] = [{"path": str(root), "state": "active", "kind": "first_party"}]
        write_skill(root, "alpha")
        saved = skilllint.annotate
        skilllint.annotate = lambda skills: 1 / 0
        try:
            s = auditor.run_once(self.ctx, no_llm=True, backfill=True)
        finally:
            skilllint.annotate = saved
        self.assertIn("stats", s)
        self.assertIn("alpha", json.loads(self.ctx.p("registry.json").read_text())["skills"])  # registry still written
        self.assertEqual(self.health()["lint_error"], "ZeroDivisionError")
        self.assertEqual([x for x in auditor.status(self.ctx).splitlines() if x.startswith("degraded:")],
                         ["degraded: skill lint failed: ZeroDivisionError"])
        auditor.run_once(self.ctx, no_llm=True, backfill=True)
        self.assertIsNone(self.health()["lint_error"])

    def test_both_failures_share_one_status_line(self):
        self.ctx.p("health.json").write_text(json.dumps({"papercut_ingest_error": "A", "lint_error": "B"}))
        self.assertEqual([x for x in auditor.status(self.ctx).splitlines() if x.startswith("degraded:")],
                         ["degraded: papercut ingest failed: A; skill lint failed: B"])


class PinnedDecisions(unittest.TestCase):
    def test_a_bare_long_hex_run_is_allowed_but_assignment_shaped_secrets_are_refused(self):
        f = Path(tempfile.mkdtemp(prefix="pc-test-")) / "x.jsonl"
        env = {"PAPERCUT_FILE": str(f)}
        r, _ = cli(base_args(got="checksum " + "ab12" * 20 + " does not match"), env)
        self.assertEqual(r.returncode, 0)
        # fakes built at runtime so the export scan does not read this file as holding credentials
        for secret in ("pass" + "word=" + "hunter2" * 3, "api" + "_key: " + "abcd1234" * 2 + "abcd"):
            r, _ = cli(base_args(got=secret), env)
            self.assertEqual(r.returncode, 2, secret)
            self.assertNotIn("hunter2", r.stderr)
        self.assertEqual(len(f.read_text().splitlines()), 1)

    def test_help_and_readme_state_the_decisions(self):
        r, _ = cli(["--help"])
        text = " ".join(r.stdout.split())
        self.assertIn("bare long hex run", text)
        self.assertIn("empty PAPERCUT_FILE counts as unset", text)
        readme = (Path(CLI).parent / "README.md").read_text()
        for needle in ("bare long hex run", "empty `papercut_file` counts as unset", "byte-identical rows", "are one report"):
            self.assertIn(needle, readme.lower())

    def test_byte_identical_rows_from_one_session_in_the_same_second_are_one_report(self):
        ctx = make_ctx(now=NOW)
        write_reports(ctx, [("s1", 1, "tool", "t", "same failure")])
        line = ctx.p("papercuts.jsonl").read_text()
        ctx.p("papercuts.jsonl").write_text(line + line)  # two byte-identical lines
        auditor.run_once(ctx, no_llm=True, backfill=True)
        self.assertEqual(len([o for o in jl(ctx.p("observations.jsonl")) if o["code"] == "PAPERCUT"]), 1)
        write_reports(ctx, [("s1", 1, "tool", "t", "same failure")])  # same content again: still the same report
        auditor.run_once(ctx, no_llm=True, backfill=True)
        self.assertEqual(len([o for o in jl(ctx.p("observations.jsonl")) if o["code"] == "PAPERCUT"]), 1)
        row = json.loads(line)
        ctx.p("papercuts.jsonl").write_text(ctx.p("papercuts.jsonl").read_text() + json.dumps(dict(row, ts="2026-11-24T12:00:01Z")) + "\n")
        auditor.run_once(ctx, no_llm=True, backfill=True)  # a different second is a different report
        self.assertEqual(len([o for o in jl(ctx.p("observations.jsonl")) if o["code"] == "PAPERCUT"]), 2)

    def test_an_empty_papercut_file_variable_counts_as_unset(self):
        d = Path(tempfile.mkdtemp(prefix="pc-test-"))
        r, _ = cli(base_args(), {"PAPERCUT_FILE": "", "AUDITOR_DATA": str(d)})
        self.assertEqual(r.returncode, 0)
        self.assertEqual(len((d / "papercuts.jsonl").read_text().splitlines()), 1)


if __name__ == "__main__":
    unittest.main()
