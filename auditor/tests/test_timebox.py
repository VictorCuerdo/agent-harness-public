"""The model layer (labeller, drafter) is time-boxed below the run deadline: with a backlog and a slow model the run still finishes ok,
the deterministic tail (health, gates, card) runs, and the unlabelled cycles stay pending for the next run. No real model: the seam is
umlib.claude_json (what llm.call_model calls) and a fake budget."""
import datetime as dt
import json
import os
import sys
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from fixtures import Tx, jl, make_ctx, put  # noqa: E402

import auditor  # noqa: E402
import gates  # noqa: E402
import llm  # noqa: E402

import umlib  # noqa: E402  (llm puts ~/.agents/user-model/bin on sys.path)

NOW = dt.datetime(2026, 11, 10, 12, 0, 0, tzinfo=dt.timezone.utc)
LABEL_REPLY = json.dumps({"labels": [{"code": "CTX_REPEAT", "avoidable": "yes", "from": 1, "to": 2}]})


class FakeBudget:
    allowed = True

    def allow(self, purpose, cap):
        return (True, 1.0, "") if self.allowed else (False, 0.0, "daily budget")

    def record(self, *a, **k):
        pass

    def calls(self, purpose):
        return 0

    def spent(self, purpose):
        return 0.0


class FakeClaude:
    """Stands in for umlib.claude_json: sleeps `delay`, honours the timeout it is given like subprocess.run would."""

    def __init__(self, delay, reply=LABEL_REPLY, boom_on=None):
        self.delay, self.reply, self.boom_on, self.timeouts = delay, reply, boom_on, []

    def __call__(self, prompt, model, acct, budget=0.5, system=None, timeout=300):
        self.timeouts.append(timeout)
        if self.boom_on and len(self.timeouts) == self.boom_on:
            raise auditor.RunTimeout("fired inside a model call")
        if self.delay > timeout:
            time.sleep(timeout)
            return "", 0.0, "timeout"
        time.sleep(self.delay)
        return self.reply, 0.0, None


class Base(unittest.TestCase):
    def setUp(self):
        self.saved = (umlib.claude_json, auditor.on_ac)
        auditor.on_ac = lambda: True
        self.ctx = make_ctx(now=NOW, cfg={"new_file_max_age_days": 100000, "label_sample_pct": 100, "second_pass_neg_pct": 0})
        self.ctx.budget = FakeBudget()

    def tearDown(self):
        umlib.claude_json, auditor.on_ac = self.saved
        auditor._disarm()

    def backlog(self, n):
        for i in range(n):
            tx = Tx(session=f"bl-{i:02d}")
            tx.human("go")
            tx.call("Read", {"file_path": "/p/a"})
            put(self.ctx, tx)

    def health(self):
        return json.loads(self.ctx.p("health.json").read_text())

    def ok_runs(self):
        return [r for r in jl(self.ctx.p("llm_runs.jsonl")) if r["status"] == "ok"]


class TimeBoxedRun(Base):
    def setUp(self):
        super().setUp()
        self.ctx.cfg.update(max_run_s=6, llm_reserve_s=1, llm_share_pct=60, llm_min_call_s=0.5)

    def run_armed(self):
        auditor._arm(self.ctx.cfg["max_run_s"])
        t0 = time.time()
        try:
            s = auditor.run_once(self.ctx, no_llm=False, backfill=True)
        except auditor.RunTimeout as e:  # the failure this test exists for
            self.fail(f"the run deadline fired inside the model layer: {e}")
        finally:
            auditor._disarm()
        return s, time.time() - t0

    def test_a_backlog_larger_than_the_budget_ends_ok_inside_the_deadline_and_the_next_run_continues(self):
        self.backlog(20)
        fake = umlib.claude_json = FakeClaude(0.8, reply=json.dumps({"labels": []}))  # no codes: no second-judge work
        s, secs = self.run_armed()
        self.assertLess(secs, 6)
        lab = s["labeller"]
        self.assertEqual(lab["stopped"], "time")
        done1 = len(self.ok_runs())
        self.assertTrue(0 < done1 < 20, done1)
        self.assertEqual(lab["pending"], 20 - done1)  # nothing marked labelled without a label
        self.assertEqual(lab["labelled"], done1)
        self.assertLessEqual(max(fake.timeouts), 6 * 0.6 + 0.1)  # a call in flight is bounded by the time box, not by 240 s
        h = self.health()
        self.assertEqual((h["last_status"], h["label_stopped"], h["label_pending"]), ("ok", "time", 20 - done1))
        inbox = (self.ctx.data / "inbox.md").read_text()
        self.assertTrue(inbox.startswith("# Auditor inbox"))  # the tail ran: card written
        line = [x for x in auditor.status(self.ctx).splitlines() if x.startswith("model layer:")]
        self.assertEqual(line, [f"model layer: last run stopped time; {20 - done1} cycles unlabelled (judge 2: 0), backlog not shrinking for 0 runs"])
        # second run continues with what is left
        s2, secs2 = self.run_armed()
        done2 = len(self.ok_runs())
        self.assertLess(secs2, 6)
        self.assertGreater(done2, done1)
        self.assertEqual(s2["labeller"]["pending"], 20 - done2)
        ids = [r["cycle_id"] for r in self.ok_runs()]
        self.assertEqual(len(ids), len(set(ids)))  # no cycle labelled twice
        self.assertEqual(len(jl(self.ctx.p("llm_runs.jsonl"))), len(ids))  # one persisted row per labelled cycle, written as each completed

    def test_a_short_budget_that_cannot_hold_one_call_stops_before_calling(self):
        self.backlog(3)
        fake = umlib.claude_json = FakeClaude(0.1)
        self.ctx.cfg.update(max_run_s=6, llm_share_pct=0)
        s, _ = self.run_armed()
        self.assertEqual((s["labeller"]["stopped"], fake.timeouts, s["labeller"]["pending"]), ("time", [], 3))

    def test_a_deadline_inside_a_model_call_keeps_finished_labels_and_the_checkpoint(self):
        self.backlog(6)
        umlib.claude_json = FakeClaude(0.0, boom_on=3)
        self.ctx.cfg.update(max_run_s=600)
        with self.assertRaises(auditor.RunTimeout):  # the last resort is not absorbed by the model layer's `except Exception`
            auditor.run_once(self.ctx, no_llm=False, backfill=True)
        runs = self.ok_runs()
        self.assertEqual(len(runs), 2)
        self.assertEqual({o["cycle_id"] for o in jl(self.ctx.p("observations.jsonl")) if o["source"] == "llm"}, {r["cycle_id"] for r in runs})
        h = self.health()
        self.assertEqual(h["sessions_parsed"], 6)  # checkpoint written before the model layer
        self.assertNotEqual(h.get("last_status"), "ok")  # the pass did not complete: nothing claims it did

    def test_the_drafter_stops_on_time_and_leaves_the_proposal_pending_a_draft(self):
        p = gates.new_proposal(self.ctx, "PATTERN", "a", {"k": 4}, metric={"m": 1}, code="RETRY_SAME", fingerprint="a")
        fake = umlib.claude_json = FakeClaude(0.0)
        self.ctx.run_start = time.monotonic() - 10_000  # far past any budget
        self.assertEqual(llm.run_drafter(self.ctx), 0)
        self.assertEqual((self.ctx.draft_stopped, fake.timeouts), ("time", []))
        q = gates.load_proposals(self.ctx)[p["id"]]
        self.assertTrue(q["needs_draft"])
        self.assertIsNone(q["note"])


class Windows(Base):
    def test_reserve_and_share_hold_for_any_max_run_s(self):
        for total in (60, 120, 300, 900, 3600, None, 0, -5, "x", True):
            self.ctx.cfg["max_run_s"] = total
            self.ctx.run_start = time.monotonic()
            eff = total if isinstance(total, int) and not isinstance(total, bool) and total > 0 else 900
            lab, draft = llm.time_left(self.ctx, "label"), llm.time_left(self.ctx, "draft")
            self.assertTrue(0 < lab <= eff * 0.6 + 0.01, (total, lab))
            self.assertLessEqual(lab, draft + 0.01)
            reserve = min(120, 0.4 * eff)
            self.assertGreaterEqual(eff - draft, reserve - 0.5, total)  # the tail keeps its reserve
            ok, timeout = llm.call_window(self.ctx, "label")
            self.assertTrue(ok, total)
            self.assertLessEqual(timeout, min(240, lab + 0.01))

    def test_no_clock_means_no_limit_and_the_old_240_second_timeout(self):
        self.assertIsNone(getattr(self.ctx, "run_start", None))
        self.assertEqual(llm.call_window(self.ctx, "label"), (True, 240))

    def test_call_model_refuses_with_time_without_calling_or_spending(self):
        fake = umlib.claude_json = FakeClaude(0.0)
        self.ctx.run_start = time.monotonic() - 10_000
        self.assertEqual(llm.call_model(self.ctx, "p", "haiku", "auditor-label", 0.5), ("", 0.0, "time"))
        self.assertEqual(fake.timeouts, [])

    def test_the_per_call_timeout_is_the_time_left_when_that_is_smaller(self):
        fake = umlib.claude_json = FakeClaude(0.0, reply="{}")
        self.ctx.cfg.update(max_run_s=60)
        self.ctx.run_start = time.monotonic()
        llm.call_model(self.ctx, "p", "haiku", "auditor-label", 0.5)
        self.assertLess(fake.timeouts[0], 37)
        self.ctx.run_start = None
        llm.call_model(self.ctx, "p", "haiku", "auditor-label", 0.5)
        self.assertEqual(fake.timeouts[1], 240)


class BacklogVisibility(Base):
    def test_a_backlog_that_does_not_shrink_for_n_runs_becomes_a_health_item_and_resolves(self):
        self.backlog(3)
        umlib.claude_json = FakeClaude(0.0)
        self.ctx.budget.allowed = False  # the model layer never labels anything
        n = self.ctx.cfg["label_stall_runs"]
        self.assertEqual(n, 5)
        for i in range(n + 1):
            auditor.run_once(self.ctx, no_llm=False, backfill=True)
            self.assertEqual(self.health()["label_backlog_stalled_runs"], max(0, i))
            items = [p for p in gates.load_proposals(self.ctx).values() if p["kind"] == "HEALTH" and p["target"] == "label_backlog"]
            self.assertEqual(len(items), 1 if i >= n else 0, i)
        auditor.run_once(self.ctx, no_llm=True, backfill=True)  # runs that may not call the model say nothing about the backlog
        self.assertEqual(self.health()["label_backlog_stalled_runs"], n)
        self.ctx.budget.allowed = True
        auditor.run_once(self.ctx, no_llm=False, backfill=True)  # it shrinks: counter resets, the item resolves
        h = self.health()
        self.assertEqual((h["label_backlog_stalled_runs"], h["label_pending"]), (0, 0))
        (item,) = [p for p in gates.load_proposals(self.ctx).values() if p["target"] == "label_backlog"]
        self.assertEqual(item["state"], "resolved")

    def test_health_item_threshold(self):
        ctx = make_ctx(now=NOW)
        self.assertEqual([t for t, _, _ in gates.health_items(ctx, {"label_backlog_stalled_runs": 4}, {})], [])
        self.assertEqual([t for t, _, _ in gates.health_items(ctx, {"label_backlog_stalled_runs": 5, "label_pending": 9}, {})], ["label_backlog"])


if __name__ == "__main__":
    unittest.main()
