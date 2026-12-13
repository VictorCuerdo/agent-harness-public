"""Segmentation, token dedupe, detectors, ingest idempotency, parser tolerance. Synthetic fixtures only.
  python3 -m unittest discover ~/.agents/auditor/tests"""
import collections
import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from fixtures import Tx, jl, make_ctx, put, ts  # noqa: E402

import core  # noqa: E402
import ingest  # noqa: E402
import parse  # noqa: E402


def cycles_of(tx, labels=None, tmp=None):
    ctx = make_ctx()
    p = tx.write(ctx.tmp / "s.jsonl")
    cyc, has_attr = parse.parse_session(p, labels)
    return ctx, cyc, has_attr


def detect_codes(tx, cfg=None, budgets=None, cls=None):
    ctx = make_ctx(cfg)
    p = tx.write(ctx.tmp / "s.jsonl")
    cyc, has_attr = parse.parse_session(p)
    pairs = parse.build_rows(ctx, tx.session, cyc, [], set())
    out = []
    for row, c in pairs:
        row["class"] = cls
        out += parse.detect(ctx, c, row, has_attr, budgets)
    return out


class Segmentation(unittest.TestCase):
    def test_human_origin_rule(self):
        tx = Tx()
        tx.human("first")
        tx.call("Bash", {"command": "ls"})
        tx.human("second")
        tx.human("task note", origin="task-notification")  # not a human prompt
        tx.human("[Request interrupted by user]", origin=None)  # skip prefix
        tx.human("third", origin=None)  # origin absent: plain user text starts a cycle
        tx.add(tx._base("user", 1, isMeta=True, message={"role": "user", "content": "meta"}))
        tx.add(tx._base("user", 1, isCompactSummary=True, message={"role": "user", "content": "summary"}))
        _, cyc, _ = cycles_of(tx)
        self.assertEqual(len(cyc), 3)
        self.assertEqual({c["rule"] for c in cyc}, {"human_origin"})
        self.assertEqual(cyc[0]["line0"], 1)
        self.assertEqual(cyc[1]["line0"], cyc[0]["line1"] + 1)

    def test_label_rule(self):
        tx = Tx()
        u1 = tx.human("task one")
        u2 = tx.human("looks good")
        u3 = tx.human("no, wrong scope")
        u4 = tx.human("a brand new task")
        u5 = tx.human("not labelled yet")
        labels = {u1: ("NEW_TASK", None), u2: ("APPROVE", None), u3: ("CORRECT", "wrong_scope"), u4: ("NEW_TASK", None)}
        ctx, cyc, _ = cycles_of(tx, labels)
        self.assertEqual(len(cyc), 3)  # u1(+u2,u3) | u4 | u5 (unlabelled human row starts a cycle)
        self.assertEqual([c["rule"] for c in cyc], ["labels", "labels", "human_origin"])
        self.assertEqual(cyc[0]["human_turns"], 3)
        self.assertEqual(cyc[0]["corrections"], ["wrong_scope"])
        rows = parse.build_rows(ctx, "sess-1", cyc, [], set())
        self.assertEqual([r["corrections"] for r, _ in rows], [1, 0, None])

    def test_token_dedupe_by_message_id(self):
        tx = Tx()
        tx.human()
        u = {"input_tokens": 10, "output_tokens": 5, "cache_read_input_tokens": 100, "cache_creation_input_tokens": 20}
        tx.assistant(msg_id="m1", usage=u)
        tx.assistant(msg_id="m1", usage=dict(u, output_tokens=40))  # same message, later block: max, not sum
        tx.assistant(msg_id="m2", usage=u)
        ctx, cyc, _ = cycles_of(tx)
        row = parse.build_rows(ctx, "s", cyc, [], set())[0][0]
        self.assertEqual(row["tokens"], {"in": 20, "out": 45, "cache_read": 200, "cache_write": 40})
        self.assertEqual(row["model_calls"], 2)

    def test_cycle_metrics_and_subagents(self):
        tx = Tx()
        tx.human()
        tx.call("Bash", {"command": "a"}, error=True)
        tx.call("Agent", {"description": "d"})
        tx.system("turn_duration", durationMs=4000)
        tx.system("compact_boundary", compactMetadata={"trigger": "auto"})
        tx.system("api_error", retryAttempt=1)
        ctx = make_ctx()
        p = tx.write(ctx.tmp / "s.jsonl")
        cyc, _ = parse.parse_session(p)
        sub = {"ts": parse.parse_ts(ts(40)), "tools": collections.Counter({"Read": 2}), "msgs": {"x": {"in": 1, "out": 2, "cr": 3, "cw": 4}},
               "errors": 1, "invoked": collections.Counter({"skill-a": 1}), "attr": {}, "reads_skill": collections.Counter(), "type": "agent-x"}
        row = parse.build_rows(ctx, "s", cyc, [sub], {"skill-a"})[0][0]
        self.assertEqual((row["errors"], row["api_errors"], row["retries"], row["compactions"], row["spawns"], row["subagents"]), (1, 1, 1, 1, 1, 1))
        self.assertEqual(row["active_s"], 4.0)
        self.assertEqual(row["subagent_detail"]["tool_calls"], {"Read": 2})
        self.assertEqual(row["skills_used"]["invoked"], {"skill-a": 1})
        self.assertIsNone(row["usd_est"])
        self.assertEqual(row["cc_version"], "9.9.9")


class Detectors(unittest.TestCase):
    def codes(self, tx, **kw):
        return collections.Counter(o["code"] for o in detect_codes(tx, **kw))

    def test_retry_same(self):
        tx = Tx()
        tx.human()
        tx.call("Bash", {"command": "make"}, error=True)
        tx.call("Bash", {"command": "make"})
        self.assertEqual(self.codes(tx)["RETRY_SAME"], 1)
        tx2 = Tx()
        tx2.human()
        tx2.call("Bash", {"command": "make"}, error=True)
        tx2.call("Bash", {"command": "make -j2"})  # different input: a new approach, not a retry
        for i in range(6):  # the identical call comes back only after more than `retry_window` other calls
            tx2.call("Bash", {"command": f"other{i}"})
        tx2.call("Bash", {"command": "make"})
        self.assertEqual(self.codes(tx2)["RETRY_SAME"], 0)

    def test_retry_fingerprint_is_stable_across_ids_and_numbers(self):
        a, b = Tx(session="s1"), Tx(session="s2")
        for t, n in ((a, 111), (b, 99999)):
            t.human()
            t.call("Bash", {"command": "x"}, error=True, text=f"failed at /tmp/dir{n}/file with code {n}")
            t.call("Bash", {"command": "x"})
        fa = [o["fingerprint"] for o in detect_codes(a) if o["code"] == "RETRY_SAME"]
        fb = [o["fingerprint"] for o in detect_codes(b) if o["code"] == "RETRY_SAME"]
        self.assertEqual(fa, fb)
        self.assertEqual(len(fa), 1)

    def test_error_loop(self):
        tx = Tx()
        tx.human()
        for i in range(3):
            tx.call("Bash", {"command": f"c{i}"}, error=True)
        self.assertEqual(self.codes(tx)["ERROR_LOOP"], 1)
        tx2 = Tx()
        tx2.human()
        tx2.call("Bash", {"command": "a"}, error=True)
        tx2.call("Bash", {"command": "b"}, error=True)
        tx2.call("Bash", {"command": "c"})
        tx2.call("Bash", {"command": "d"}, error=True)
        self.assertEqual(self.codes(tx2)["ERROR_LOOP"], 0)

    def test_repeat_read(self):
        tx = Tx()
        tx.human()
        for _ in range(3):
            tx.call("Read", {"file_path": "/p/a.txt"})
        self.assertEqual(self.codes(tx)["REPEAT_READ"], 1)
        tx2 = Tx()
        tx2.human()
        tx2.call("Read", {"file_path": "/p/a.txt"})
        tx2.call("Read", {"file_path": "/p/a.txt"})
        tx2.call("Edit", {"file_path": "/p/a.txt"})  # an edit resets the count: re-reading after a change is legitimate
        tx2.call("Read", {"file_path": "/p/a.txt"})
        tx2.call("Read", {"file_path": "/p/b.txt"})
        self.assertEqual(self.codes(tx2)["REPEAT_READ"], 0)

    def test_over_orch_needs_class(self):
        tx = Tx()
        tx.human()
        for _ in range(3):
            tx.call("Agent", {"description": "d"})
        budgets = {"Responder": 0, "Parche": 1, "Feature": 3}
        self.assertEqual(self.codes(tx, budgets=budgets, cls="Parche")["OVER_ORCH"], 1)
        self.assertEqual(self.codes(tx, budgets=budgets, cls="Feature")["OVER_ORCH"], 0)
        self.assertEqual(self.codes(tx, budgets=budgets, cls="Release")["OVER_ORCH"], 0)  # uncapped
        self.assertEqual(self.codes(tx, budgets=budgets, cls=None)["OVER_ORCH"], 0)  # unknown class: no verdict

    def test_compact_correction_interrupt(self):
        tx = Tx()
        u1 = tx.human()
        tx.system("compact_boundary", compactMetadata={"trigger": "manual"})
        u2 = tx.human("no that is wrong")
        tx.human("[Request interrupted by user]", origin=None)
        ctx = make_ctx()
        p = tx.write(ctx.tmp / "s.jsonl")
        cyc, _ = parse.parse_session(p, {u1: ("NEW_TASK", None), u2: ("CORRECT", "wrong_scope")})
        row, c = parse.build_rows(ctx, "s", cyc, [], set())[0]
        got = {o["code"]: o["fingerprint"] for o in parse.detect(ctx, c, row, False)}
        self.assertEqual(got, {"COMPACT_HIT": "compact:manual", "HUMAN_CORRECTION": "correct:wrong_scope", "INTERRUPTED": "interrupt"})
        self.assertEqual(self.codes(Tx()), collections.Counter())  # empty transcript: nothing

    def test_skill_unused_load(self):
        tx = Tx()
        tx.human()
        tx.call("Skill", {"skill": "skill-a"})
        tx.assistant([], skill="skill-a")  # later turn attributed to the skill: used
        tx.call("Skill", {"skill": "skill-b"})  # nothing attributed afterwards
        o = [x for x in detect_codes(tx) if x["code"] == "SKILL_UNUSED_LOAD"]
        self.assertEqual([x["skill"] for x in o], ["skill-b"])
        tx2 = Tx()
        tx2.human()
        tx2.call("Skill", {"skill": "skill-b"})  # no attributionSkill anywhere in the file: not derivable, skipped
        self.assertEqual(self.codes(tx2)["SKILL_UNUSED_LOAD"], 0)

    def test_long_cycle_is_informational_and_needs_history(self):
        ctx = make_ctx({"long_cycle_min_n": 5})
        rows = []
        for i in range(8):
            rows.append({"cycle_id": f"c{i}", "project_hash": "p", "ts_start": ts(i * 3600), "active_s": 10.0 + i, "tool_calls": {"Bash": 3},
                         "evidence": {"from": 1, "to": 2}})
        big = {"cycle_id": "big", "project_hash": "p", "ts_start": ts(9 * 3600), "active_s": 500.0, "tool_calls": {"Bash": 3}, "evidence": {"from": 1, "to": 2}}
        small = dict(big, cycle_id="small", active_s=5.0)
        out = ingest.long_cycle_obs(ctx, [big, small], rows + [big, small])
        self.assertEqual([o["_row"]["cycle_id"] for o in out], ["big"])
        self.assertEqual(ingest.long_cycle_obs(ctx, [big], rows[:3] + [big]), [])  # fewer than min_n prior cycles


class Ingest(unittest.TestCase):
    def build(self, ctx):
        tx = Tx(session="sess-a")
        tx.human("one")
        tx.call("Read", {"file_path": "/p/a"})
        tx.human("two")
        tx.call("Bash", {"command": "x"}, error=True)
        tx.call("Bash", {"command": "x"})
        put(ctx, tx)
        return tx

    def test_idempotent_and_supersede(self):
        ctx = make_ctx()
        tx = self.build(ctx)
        st = ingest.run(ctx, set(), backfill=True)
        n_c, n_o = len(jl(ctx.p("cycles.jsonl"))), len(jl(ctx.p("observations.jsonl")))
        self.assertEqual((st["cycles_new"], n_c), (2, 2))
        self.assertGreaterEqual(n_o, 1)
        st2 = ingest.run(ctx, set(), backfill=True)
        self.assertEqual((st2["cycles_new"], st2["obs_new"], st2["sessions_parsed"]), (0, 0, 0))
        self.assertEqual((len(jl(ctx.p("cycles.jsonl"))), len(jl(ctx.p("observations.jsonl")))), (n_c, n_o))
        # the session grows: the changed cycle gets a new revision row (supersedes by id), the other is untouched
        tx.call("Bash", {"command": "y"})
        put(ctx, tx)
        st3 = ingest.run(ctx, set(), backfill=True)
        self.assertEqual(st3["cycles_new"], 1)
        cur = ingest.current_cycles(ctx)
        self.assertEqual(len(cur), 2)
        self.assertEqual(cur["sess-a:1"]["tool_calls"]["Bash"], 3)

    def test_tombstone_when_segmentation_changes(self):
        ctx = make_ctx()
        tx = Tx(session="sess-b")
        u1 = tx.human("one")
        u2 = tx.human("two")
        put(ctx, tx)
        ingest.run(ctx, set(), backfill=True)
        self.assertEqual(len(ingest.current_cycles(ctx)), 2)
        core.append_rows(ctx, "observations", [])  # no-op
        (ctx.tmp / "labels.jsonl").write_text(json.dumps({"s": "sess-b", "u": u1, "label": "NEW_TASK"}) + "\n"
                                              + json.dumps({"s": "sess-b", "u": u2, "label": "STEER"}) + "\n")
        ingest.run(ctx, set(), backfill=True)  # labels changed: the two cycles merge into one
        cur = ingest.current_cycles(ctx)
        self.assertEqual(list(cur), ["sess-b:0"])
        self.assertEqual(cur["sess-b:0"]["segmentation_rule"], "labels")

    def test_quiescence_and_exclusion(self):
        ctx = make_ctx({"exclude_dir_globs": ["*-private*"]})
        tx = Tx(session="sess-c")
        tx.human()
        p = put(ctx, tx, slug="x-private-y")  # excluded scratch dir
        put(ctx, Tx(session="sess-d"), slug="proj-a")
        fresh = Tx(session="sess-e")
        fresh.human()
        q = put(ctx, fresh)
        import os
        import time
        os.utime(q, (time.time(), time.time()))  # just written: in flight
        st = ingest.run(ctx, set(), backfill=True)
        self.assertEqual(st["sessions_skipped_fresh"], 1)
        self.assertTrue(all(not c["session"].startswith("sess-c") for c in ingest.current_cycles(ctx).values()))
        self.assertTrue(p.exists())


class Tolerance(unittest.TestCase):
    def test_unknown_types_missing_keys_bad_lines(self):
        ctx = make_ctx()
        tx = Tx()
        tx.human()
        tx.raw({"type": "brand-new-record", "x": 1})
        tx.raw("{not json")
        tx.raw({"no_type": True})
        tx.raw({"type": "assistant", "timestamp": ts(5)})  # no message at all
        tx.raw({"type": "user", "timestamp": ts(6), "message": {"content": [{"type": "tool_result"}]}})  # no tool_use_id
        tx.raw({"type": "assistant", "timestamp": ts(7), "message": {"content": [{"type": "tool_use"}]}})  # no name/id
        tx.call("Bash", {"command": "ok"})
        p = tx.write(ctx.tmp / "s.jsonl")
        types = collections.Counter()
        cyc, _ = parse.parse_session(p, None, None, types)
        self.assertEqual(len(cyc), 1)
        self.assertEqual((types["brand-new-record"], types["bad_json"], types["missing_type"]), (1, 1, 1))

    def test_fill_rate_drop_raises_health_item(self):
        import gates
        ctx = make_ctx({"fill_min_rows": 10})
        tx = Tx()
        tx.human()
        for i in range(30):
            (tid,) = tx.assistant([("Bash", {"command": str(i)})], usage=None)
            tx.result(tid)
        for r in tx.rows:
            if r.get("type") == "assistant":
                del r["message"]["usage"]  # simulated format drift: the field vanishes
        p = tx.write(ctx.tmp / "s.jsonl")
        fill = parse.Fill()
        parse.parse_session(p, None, fill)
        health = {"fill": fill.rates(), "fill_rows": fill.total(), "versions": {"9.9.9": 1}}
        items = gates.health_items(ctx, health, {"started": core.iso(ctx.now)})
        self.assertIn("fill:assistant.message.usage", [t for t, _, _ in items])
        health["fill_rows"] = 3  # too few rows to judge: no alert
        self.assertEqual(gates.health_items(ctx, health, {"started": core.iso(ctx.now)}), [])



class NoCycles(unittest.TestCase):
    def test_subagents_without_cycles_do_not_crash(self):
        # An SDK-started session has no human prompt, so zero cycles, but can still own subagent files (P-0005)
        ctx = make_ctx()
        sub = {"ts": parse.parse_ts(ts(40)), "tools": collections.Counter(), "msgs": {}, "errors": 0, "invoked": collections.Counter(),
               "attr": {}, "reads_skill": collections.Counter(), "type": "agent-x"}
        self.assertEqual(parse.build_rows(ctx, "s", [], [sub], set()), [])


if __name__ == "__main__":
    unittest.main()
