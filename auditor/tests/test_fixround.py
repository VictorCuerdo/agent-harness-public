"""Regression tests of the verification fix round: one test per defect. Synthetic data only; written to fail on the code before the fix."""
import datetime as dt
import io
import json
import os
import re
import sys
import time
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from fixtures import Tx, jl, make_ctx, put  # noqa: E402
from test_gates import NOW as GNOW, cyc, ob  # noqa: E402
from test_registry import write_skill  # noqa: E402

import auditor  # noqa: E402
import card  # noqa: E402
import core  # noqa: E402
import gates  # noqa: E402
import guard  # noqa: E402
import ingest  # noqa: E402
import llm  # noqa: E402
import registry  # noqa: E402

KEY = re.compile(r"^[A-Za-z0-9_.:@/\-]{1,80}$")


def with_skills(ctx, *names, **kw):
    root = ctx.tmp / "skills"
    root.mkdir(exist_ok=True)
    ctx.cfg["skill_roots"] = [{"path": str(root), "state": "active", "kind": "first_party"}]
    return [write_skill(root, n, **kw) for n in names]


FAKE_KEY = "sk-" + "ant-api03-" + "abcdefghijklmnopqrstuvwxyz0123456789"
FAKE_PAT = "gh" + "p_" + "abcdefghijklmnopqrstuvwxyz0123456789ABCD"

class OddNames(unittest.TestCase):  # defect 1
    def test_skill_input_with_spaces_ingests_under_a_safe_token(self):
        ctx = make_ctx()
        tx = Tx(session="odd-1")
        tx.human("go")
        tx.call("Skill", {"skill": "my weird skill name"})
        tx.call("Skill", {"skill": "line\nbreak and a@b.example"})
        put(ctx, tx)
        st = ingest.run(ctx, set(), backfill=True)
        self.assertEqual((st["sessions_failed"], st["cycles_new"]), (0, 1))
        inv = jl(ctx.p("cycles.jsonl"))[0]["skills_used"]["invoked"]
        self.assertEqual(len(inv), 2)
        self.assertTrue(all(KEY.match(k) and "@" not in k and " " not in k for k in inv))
        self.assertIn(core.safe_name("my weird skill name"), inv)

    def test_registry_name_with_spaces_normalizes_and_events_never_repeat(self):
        ctx = make_ctx()
        (d,) = with_skills(ctx, "Weird Skill")
        registry.refresh(ctx)
        first = jl(ctx.p("registry_events.jsonl"))
        self.assertEqual([e["event"] for e in first], ["added"])
        self.assertEqual(first[0]["name"], core.safe_name("Weird Skill"))
        registry.refresh(ctx)
        self.assertEqual(len(jl(ctx.p("registry_events.jsonl"))), 1)  # a re-run emits nothing

    def test_failure_after_the_snapshot_cannot_repeat_events(self):
        ctx = make_ctx()
        with_skills(ctx, "alpha")
        saved = registry.append_rows
        registry.append_rows = lambda *a, **k: (_ for _ in ()).throw(OSError("disk full"))
        try:
            with self.assertRaises(OSError):
                registry.refresh(ctx)
        finally:
            registry.append_rows = saved
        registry.refresh(ctx)  # the snapshot was already persisted: the same "added" event is not emitted again
        self.assertEqual([e["event"] for e in jl(ctx.p("registry_events.jsonl"))], [])

    def test_label_with_a_non_string_skill_or_code_does_not_abort(self):
        ctx = make_ctx()
        reg = {"skills": {"alpha": {"name": "alpha", "kind": "first_party"}}}
        row = {"cycle_id": "c:0", "session": "s", "rev": "r", "ts_start": "2026-11-01T00:00:00Z", "project_hash": "p",
               "evidence": {"from": 1, "to": 9}, "skills_used": {}}
        reply = json.dumps({"labels": [{"code": ["x"], "skill": ["alpha"], "from": 2, "to": 3},
                                       {"code": "SKILL_MISS", "skill": {"a": 1}, "from": 2, "to": 3}]})
        saved = (llm.call_model, llm.cycle_digest)
        llm.call_model = lambda *a, **k: (reply, 0.0, None)
        llm.cycle_digest = lambda *a, **k: ("p", [{"ln": 2, "name": "Read", "err": False, "size": 1, "dt": 1}])
        try:
            codes, rows, usd, err = llm.label_cycle(ctx, row, reg, "haiku", 1, {})
        finally:
            llm.call_model, llm.cycle_digest = saved
        self.assertIsNone(err)
        self.assertEqual([r["code"] for r in rows], ["novel"])


class UnreadableTranscript(unittest.TestCase):  # defect 2
    def setUp(self):
        self.ctx = make_ctx(now=dt.datetime(2026, 11, 25, 3, 30, tzinfo=dt.timezone.utc))
        self.ctx.cfg["new_file_max_age_days"] = 400
        good, bad = Tx(session="good-1"), Tx(session="bad-1")
        for t in (good, bad):
            t.human("hello")
            t.call("Read", {"file_path": "/p/a"})
        put(self.ctx, good)
        self.bad = put(self.ctx, bad)
        os.chmod(self.bad, 0)

    def tearDown(self):
        os.chmod(self.bad, 0o644)

    def test_one_unreadable_session_is_isolated_and_counted(self):
        st = ingest.run(self.ctx, set(), backfill=True)
        self.assertEqual((st["sessions_failed"], st["sessions_parsed"], st["cycles_new"]), (1, 1, 1))
        self.assertEqual({c["session"] for c in jl(self.ctx.p("cycles.jsonl"))}, {"good-1"})
        self.assertNotIn("bad-1", json.loads(self.ctx.p("watermark.json").read_text()))  # retried next run

    def test_health_item_only_when_it_persists_and_carries_counts_not_paths(self):
        auditor.run_once(self.ctx, no_llm=True, backfill=True)
        h = json.loads(self.ctx.p("health.json").read_text())
        self.assertEqual((h["ingest_failed_sessions"], h["ingest_failed_runs"]), (1, 1))
        self.assertEqual([p for p in gates.load_proposals(self.ctx).values() if p["kind"] == "HEALTH"], [])  # one run: no alert yet
        auditor.run_once(self.ctx, no_llm=True, backfill=True)
        hp = [p for p in gates.load_proposals(self.ctx).values() if p["kind"] == "HEALTH" and p["target"] == "ingest_failed"]
        self.assertEqual(len(hp), 1)
        self.assertEqual((hp[0]["numbers"]["sessions"], hp[0]["numbers"]["runs"]), (1, 2))
        txt = (self.ctx.data / "inbox.md").read_text()
        self.assertIn("unreadable", txt)
        self.assertNotIn(str(self.ctx.tmp), txt)
        self.assertNotIn("bad-1", txt)
        os.chmod(self.bad, 0o644)  # recovers: counter resets, the item resolves
        auditor.run_once(self.ctx, no_llm=True, backfill=True)
        self.assertEqual(json.loads(self.ctx.p("health.json").read_text())["ingest_failed_runs"], 0)
        self.assertEqual(gates.load_proposals(self.ctx)[hp[0]["id"]]["state"], "resolved")


class TornJournal(unittest.TestCase):  # defect 3
    def test_append_after_a_torn_row_starts_on_a_new_line(self):
        ctx = make_ctx()
        p = ctx.p("llm_runs.jsonl")
        good = {"schema_version": 1, "ts": "2026-11-01T00:00:00Z", "cycle_id": "c:0", "rev": "r", "judge": 1, "model": "m",
                "prompt_version": "v", "codes": [], "usd": 0.0, "status": "ok"}
        p.write_text(json.dumps(good) + "\n" + json.dumps(good)[:40])  # a crash tore the last row: no newline
        core.append_rows(ctx, "llm_runs", [dict(good, cycle_id="c:1")])
        rows = jl(p)
        self.assertEqual([r["cycle_id"] for r in rows], ["c:0", "c:1"])  # the new row is not swallowed
        self.assertEqual(core.BAD_LINES["llm_runs.jsonl"], 1)  # the torn fragment is counted, not hidden
        self.assertTrue(p.read_bytes().endswith(b"\n"))

    def test_bad_lines_are_counted_in_health(self):
        ctx = make_ctx(now=dt.datetime(2026, 11, 25, 3, 30, tzinfo=dt.timezone.utc))
        tx = Tx(session="torn-1")
        tx.human("hi")
        put(ctx, tx)
        ctx.p("cycles.jsonl").write_text('{"schema_version":1,"cycle_id":"x')
        auditor.run_once(ctx, no_llm=True, backfill=True)
        h = json.loads(ctx.p("health.json").read_text())
        self.assertEqual(h["journal_bad_lines"], {"cycles.jsonl": 1})
        self.assertEqual(len(ingest.current_cycles(ctx)), 1)


class CrashBetweenAppends(unittest.TestCase):  # defect 4
    def build(self):
        ctx = make_ctx()
        tx = Tx(session="crash-1")
        tx.human("one")
        tx.call("Bash", {"command": "x"}, error=True)
        tx.call("Bash", {"command": "x"})
        put(ctx, tx)
        return ctx

    def test_crash_after_the_first_append_loses_no_observation(self):
        ref = self.build()
        ingest.run(ref, set(), backfill=True)
        expect = len(jl(ref.p("observations.jsonl")))
        self.assertGreaterEqual(expect, 1)
        ctx = self.build()
        real = ingest.append_rows
        calls = []

        def crashing(c, journal, rows):
            calls.append(journal)
            if len(calls) == 2:
                raise OSError("crash between the two appends")
            return real(c, journal, rows)

        ingest.append_rows = crashing
        try:
            with self.assertRaises(OSError):
                ingest.run(ctx, set(), backfill=True)
        finally:
            ingest.append_rows = real
        ingest.run(ctx, set(), backfill=True)  # the watermark was not written: the re-run completes the write
        self.assertEqual(len(ingest.current_obs(ctx)), expect)
        self.assertEqual(len(jl(ctx.p("observations.jsonl"))), expect)  # and nothing is duplicated
        self.assertEqual(len(ingest.current_cycles(ctx)), 1)

    def test_cycle_row_without_observations_is_repaired_on_the_next_parse(self):
        ctx = self.build()
        ingest.run(ctx, set(), backfill=True)
        expect = len(jl(ctx.p("observations.jsonl")))
        ctx.p("observations.jsonl").write_text("")  # the damage the old ordering could leave
        ctx.p("watermark.json").unlink()
        st = ingest.run(ctx, set(), backfill=True)
        self.assertEqual((st["cycles_new"], st["obs_new"]), (0, expect))
        self.assertEqual(len(ingest.current_obs(ctx)), expect)
        st = ingest.run(ctx, set(), backfill=True)
        self.assertEqual(len(jl(ctx.p("observations.jsonl"))), expect)


class VerifyMinimumSample(unittest.TestCase):  # defects 5 and 6
    def applied(self, ctx):
        before = [cyc(i, proj="p1", days=2 + i, session=f"b{i}") for i in range(40)]
        elig = [ob(c) for c in before[:10]]
        p = gates.new_proposal(ctx, "PATTERN", "retry:Bash|e1", {"project_hashes": ["p1"], "k": 10}, code="RETRY_SAME", fingerprint="retry:Bash|e1")
        gates.decide(ctx, p, "yes", "owner")
        gates.mark_applied(ctx, p, elig, before)
        return p, before, elig

    def after(self, n, k):
        cs = [dict(cyc(100 + i, proj="p1", session=f"a{i}"), ts_start=core.iso(GNOW + dt.timedelta(days=1 + i * 0.7))) for i in range(n)]
        return cs, [dict(ob(c), ts=c["ts_start"]) for c in cs[:k]]

    def test_no_verdict_without_the_minimum_post_apply_sample(self):
        ctx = make_ctx(now=GNOW)
        p, before, elig = self.applied(ctx)
        ctx.now = GNOW + dt.timedelta(days=31)  # the window ended, but only 5 cycles (and 0 hits) exist after the change
        cs, hits = self.after(5, 0)
        made = gates.verify_all(ctx, gates.load_proposals(ctx), elig + hits, before + cs)
        self.assertEqual(made, [])
        self.assertEqual(gates.load_proposals(ctx)[p["id"]]["state"], "applied")  # window extended
        ctx.now = GNOW + dt.timedelta(days=31)
        cs, hits = self.after(40, 1)
        made = gates.verify_all(ctx, gates.load_proposals(ctx), elig + hits, before + cs)
        self.assertEqual(gates.load_proposals(ctx)[p["id"]]["state"], "verified")
        self.assertEqual(made, [])

    def test_zero_post_apply_data_is_never_a_failure(self):
        ctx = make_ctx(now=GNOW)
        p, before, elig = self.applied(ctx)
        ctx.now = GNOW + dt.timedelta(days=90)
        self.assertEqual(gates.verify_all(ctx, gates.load_proposals(ctx), elig, before), [])
        self.assertEqual(gates.load_proposals(ctx)[p["id"]]["state"], "applied")

    def test_verify_fail_waits_in_the_queue_when_three_are_open(self):
        ctx = make_ctx(now=GNOW)
        p, before, elig = self.applied(ctx)
        for k in ("UPDATE", "RETIRE", "OVER_CAP"):
            gates.new_proposal(ctx, k, f"t-{k}", {}, rec="x")
        gates.new_proposal(ctx, "HEALTH", "fill:x", {"text": "x"})  # HEALTH is exempt from the cap and not counted
        self.assertEqual(gates._open_count(gates.load_proposals(ctx)), 3)
        ctx.now = GNOW + dt.timedelta(days=31)
        cs, hits = self.after(40, 9)  # overlapping intervals: a failure
        queue = []
        made = gates.verify_all(ctx, gates.load_proposals(ctx), elig + hits, before + cs, queue)
        self.assertEqual(made, [])
        self.assertEqual([(q["kind"], q["target"]) for q in queue], [("VERIFY_FAIL", p["id"])])
        self.assertEqual(gates.load_proposals(ctx)[p["id"]]["state"], "applied")  # not lost: retried on the next run
        gates.transition(ctx, gates.load_proposals(ctx)["P-0002"], "rejected", "make room")
        made = gates.verify_all(ctx, gates.load_proposals(ctx), elig + hits, before + cs, [])
        self.assertEqual([m["kind"] for m in made], ["VERIFY_FAIL"])


class ReadByPath(unittest.TestCase):  # defect 7
    def test_read_matches_the_skill_directory_not_its_basename(self):
        ctx = make_ctx(now=dt.datetime(2026, 11, 25, 3, 30, tzinfo=dt.timezone.utc))
        ctx.cfg["new_file_max_age_days"] = 400
        root = ctx.tmp / "skills"
        root.mkdir()
        write_skill(root, "frontmatter-name", dirname="dir-name")
        real = root / "dir-name" / "SKILL.md"
        link = ctx.tmp / "linked"
        link.symlink_to(root / "dir-name")
        stranger = ctx.tmp / "elsewhere" / "frontmatter-name"  # same basename as the NAME, different directory: not the skill
        stranger.mkdir(parents=True)
        (stranger / "SKILL.md").write_text("x")
        ctx.cfg["skill_roots"] = [{"path": str(root), "state": "active", "kind": "first_party"}]
        tx = Tx(session="rd-1")
        tx.human("go")
        tx.call("Read", {"file_path": str(real)})
        tx.call("Read", {"file_path": str(link / "SKILL.md")})  # through a symlink: same real directory
        tx.call("Read", {"file_path": str(stranger / "SKILL.md")})
        put(ctx, tx)
        auditor.run_once(ctx, no_llm=True, backfill=True)
        read = jl(ctx.p("cycles.jsonl"))[0]["skills_used"]["read"]
        self.assertEqual(read, {"frontmatter-name": 2})


class FreeText(unittest.TestCase):  # defect 8
    GOOD = {"rung": "rule_line", "why_lower_rungs": "nothing to delete", "target_file": "rules.md", "change": "Do X before Y.",
            "expected_effect": "fewer retries", "rollback": "remove the line"}

    def test_draft_is_capped_redacted_and_rejected_on_email_or_credential(self):
        v = llm.validate_draft
        self.assertIsNotNone(v(dict(self.GOOD)))
        self.assertIsNone(v(dict(self.GOOD, change="a" * 2001)))  # over 2000 chars
        self.assertIsNotNone(v(dict(self.GOOD, change="a" * 2000)))
        self.assertIsNone(v(dict(self.GOOD, expected_effect="mail jane.doe@example.com when it fails")))
        self.assertIsNone(v(dict(self.GOOD, rollback="use " + FAKE_KEY)))
        self.assertIsNone(v(dict(self.GOOD, change="token " + FAKE_PAT)))
        out = v(dict(self.GOOD, why_lower_rungs="w" * 900, expected_effect="x" * 900))
        self.assertEqual((len(out["why_lower_rungs"]), len(out["expected_effect"])), (300, 300))

    def test_owner_note_is_redacted_and_capped_everywhere_it_is_stored(self):
        ctx = make_ctx(now=GNOW)
        dirty = "see jane.doe@example.com and " + FAKE_KEY + " " + "n" * 600
        p = gates.new_proposal(ctx, "PATTERN", "fp", {"project_hashes": ["p1"]}, code="RETRY_SAME", fingerprint="fp")
        gates.decide(ctx, p, "yes", "owner", dirty)
        gates.mark_applied(ctx, p, [], [], dirty)
        blob = ctx.p("proposals/" + p["id"] + ".json").read_text() + ctx.p("decisions.jsonl").read_text()
        self.assertNotIn("jane.doe", blob)
        self.assertNotIn("sk-ant", blob)
        self.assertTrue(all(len(h["note"]) <= 300 for h in gates.load_proposals(ctx)[p["id"]]["history"]))
        self.assertLessEqual(len(gates.load_proposals(ctx)[p["id"]]["note"]), 300)
        self.assertTrue(all(len(r["note"]) <= 300 for r in jl(ctx.p("decisions.jsonl"))))


class OneHealthItem(unittest.TestCase):  # defect 9
    def health(self, **kw):
        h = {"fill": {"assistant.timestamp": 0.5}, "fill_rows": 500, "rows_total": 500, "selftest_failed": "fill below floor: {'assistant.timestamp': 0.5}",
             "versions_seen": ["9.9.9"]}
        h.update(kw)
        return h

    def lines(self, ctx, h):
        gates.sync(ctx, {"skills": {}, "agents": {}}, [], [], h, [])
        props = gates.load_proposals(ctx)
        txt = card.build(ctx, props, [], None, h)
        return [p for p in props.values() if p["kind"] == "HEALTH"], [l for l in txt.splitlines() if "HEALTH" in l]

    def test_same_drift_gives_one_proposal_and_one_card_line(self):
        ctx = make_ctx(now=GNOW)
        items, lines = self.lines(ctx, self.health())
        self.assertEqual((len(items), len(lines)), (1, 1))

    def test_selftest_only_drift_is_still_a_single_item(self):
        ctx = make_ctx(now=GNOW)
        items, lines = self.lines(ctx, self.health(fill={}, fill_rows=0))
        self.assertEqual((len(items), len(lines)), (1, 1))
        self.assertEqual(items[0]["target"], "fill:selftest")


class RunDeadline(unittest.TestCase):  # defect 10
    def setUp(self):
        self.ctx = make_ctx(now=GNOW)
        self.env = dict(os.environ)
        os.environ["AUDITOR_DATA"] = str(self.ctx.data)
        os.environ["HARNESS_OSASCRIPT"] = "/usr/bin/true"
        self.ctx.cfg["max_run_s"] = 1
        self.ctx.save_cfg()
        self.saved = auditor.run_once

    def tearDown(self):
        auditor.run_once = self.saved
        os.environ.clear()
        os.environ.update(self.env)

    def test_a_hung_run_stops_at_max_run_s_records_health_and_frees_the_lock(self):
        auditor.run_once = lambda *a, **k: time.sleep(30)
        t0 = time.time()
        with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            with self.assertRaises(auditor.RunTimeout):
                auditor.main(["run", "--no-llm"])
        self.assertLess(time.time() - t0, 10)
        h = json.loads(self.ctx.p("health.json").read_text())
        self.assertEqual(h["last_status"], "failed")
        self.assertIn("RunTimeout", h["last_error"])
        lock = core.RunLock(self.ctx)
        self.assertTrue(lock.__enter__())  # the lock was released
        lock.__exit__()
        self.assertEqual(signal_pending(), 0)  # no alarm left armed


def signal_pending():
    import signal
    return signal.alarm(0)


class RealpathStaysInTheRegistry(unittest.TestCase):  # defect 11
    def test_realpath_is_in_registry_json_and_nowhere_else(self):
        ctx = make_ctx(now=dt.datetime(2026, 11, 25, 3, 30, tzinfo=dt.timezone.utc))
        ctx.cfg["new_file_max_age_days"] = 400
        (d,) = with_skills(ctx, "alpha-skill")
        tx = Tx(session="rp-1")
        tx.human("go")
        tx.call("Read", {"file_path": str(d / "SKILL.md")})
        tx.call("Skill", {"skill": "alpha-skill"})
        put(ctx, tx)
        auditor.run_once(ctx, no_llm=True, backfill=True)
        needle = str(d.resolve())
        self.assertIn(needle, (ctx.data / "registry.json").read_text())  # needed to resolve reads
        leaks = []
        for f in ctx.data.rglob("*"):
            if f.is_file() and f.name != "registry.json" and needle in f.read_text(errors="replace"):
                leaks.append(f.name)
        self.assertEqual(leaks, [])
        gates.new_proposal(ctx, "RETIRE", "retire-batch", {"count": 1, "skills": [{"name": "alpha-skill"}]}, skills=["alpha-skill"])
        self.assertNotIn(needle, card.build(ctx, gates.load_proposals(ctx), [], None, {}))


class ShowDocumentsG2(unittest.TestCase):
    def test_show_names_gate_g2_and_the_floor(self):
        ctx = make_ctx(now=GNOW)
        p = gates.new_proposal(ctx, "PATTERN", "retry:x|e", {"k": 90, "n": 1321, "sessions": 48, "days": 31, "projects": 13, "p": 0.068, "lo": 0.056,
                                                          "hi": 0.083}, code="RETRY_SAME", fingerprint="retry:x|e", rec="patch")
        out = auditor.show(ctx, p)
        self.assertIn("G2", out)
        self.assertIn("rate_floor", out)


if __name__ == "__main__":
    unittest.main()
