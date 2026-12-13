"""Privacy guard, labeller (shadow, evidence rules, kappa auto-unlock, selection), drafter validation. No real model call: call_model is replaced."""
import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from fixtures import Tx, jl, make_ctx, put  # noqa: E402
from test_gates import NOW, at, cyc, ob  # noqa: E402

import core  # noqa: E402
import gates  # noqa: E402
import guard  # noqa: E402
import ingest  # noqa: E402
import llm  # noqa: E402

FAKE_TOKEN = "gh" + "p_" + "A1b2C3d4E5f6G7h8I9j0K1l2M3n4O5p6Q7r8"  # fake, assembled at runtime so no secret pattern sits in this file


def good_cycle(**kw):
    r = {"schema_version": 1, "cycle_id": "s:0", "session": "s", "rev": "r", "project_hash": "abc", "ts_start": "2026-11-01T10:00:00Z",
         "tool_calls": {"Bash": 2, "mcp__srv__tool": 1}, "skills_used": {"invoked": {"name-a": 1}}, "evidence": {"session": "s", "from": 1, "to": 9}}
    r.update(kw)
    return r


class Guard(unittest.TestCase):
    def test_accepts_a_clean_row(self):
        guard.check("cycles", good_cycle())

    def test_refuses_field_outside_schema(self):
        with self.assertRaisesRegex(guard.Refused, "outside the schema"):
            guard.check("cycles", good_cycle(prompt_text="hello"))
        with self.assertRaises(guard.Refused):
            guard.check("nope", {})

    def test_refuses_secret_like_values(self):
        for v in (FAKE_TOKEN, "Bearer " + "x" * 30, "-----BEGIN " + "RSA PRIVATE KEY-----", "https://u:" + "pw123456" + "@host.example"):
            with self.assertRaisesRegex(guard.Refused, "credential"):
                guard.check("cycles", good_cycle(project_label=v))
        with self.assertRaises(guard.Refused):  # also inside nested counters and free-text fields
            guard.check("cycles", good_cycle(tool_calls={FAKE_TOKEN: 1}))
        with self.assertRaises(guard.Refused):
            guard.check("decisions", {"schema_version": 1, "note": "see " + FAKE_TOKEN})

    def test_refuses_text_shaped_values(self):
        with self.assertRaises(guard.Refused):
            guard.check("cycles", good_cycle(project_label="a sentence that looks like prompt text from the owner"))
        with self.assertRaises(guard.Refused):
            guard.check("cycles", good_cycle(project_label="x" * 200))
        with self.assertRaises(guard.Refused):
            guard.check("cycles", good_cycle(tool_calls={"two words": 1}))
        with self.assertRaises(guard.Refused):
            guard.check("cycles", good_cycle(project_label="line\nbreak"))
        guard.check("decisions", {"schema_version": 1, "note": "a free-text note by the owner is allowed here"})

    def test_append_is_all_or_nothing(self):
        ctx = make_ctx()
        with self.assertRaises(guard.Refused):
            core.append_rows(ctx, "cycles", [good_cycle(), good_cycle(extra_field=1)])
        self.assertFalse(ctx.p("cycles.jsonl").exists())
        core.append_rows(ctx, "cycles", [good_cycle()])
        self.assertEqual(len(jl(ctx.p("cycles.jsonl"))), 1)

    def test_journal_key_sets_hold_no_prompt_text_after_a_real_ingest(self):
        ctx = make_ctx()
        tx = Tx()
        tx.human("SECRET-OWNER-PROMPT-TEXT please do the thing")
        tx.call("Bash", {"command": "echo CANARY-COMMAND-TEXT"}, error=True, text="ERR CANARY-OUTPUT-TEXT")
        tx.call("Bash", {"command": "echo CANARY-COMMAND-TEXT"})
        put(ctx, tx)
        ingest.run(ctx, set(), backfill=True)
        for f in ("cycles.jsonl", "observations.jsonl"):
            raw = ctx.p(f).read_text()
            for needle in ("SECRET-OWNER", "CANARY-COMMAND", "CANARY-OUTPUT", "/synthetic/proj"):
                self.assertNotIn(needle, raw)


def fake_model(replies):
    """call_model replacement returning queued JSON replies, recording prompts."""
    calls = []

    def f(ctx, prompt, model, purpose, cap):
        calls.append((model, purpose, prompt))
        r = replies.pop(0) if replies else {"labels": []}
        return (json.dumps(r) if not isinstance(r, str) else r), 0.001, None

    f.calls = calls
    return f


class Labeller(unittest.TestCase):
    def setUp(self):
        self.ctx = make_ctx(now=NOW)
        self.saved = (llm.call_model, llm.cycle_digest)
        llm.cycle_digest = lambda ctx, row: ("Owner prompt with token " + FAKE_TOKEN, [{"ln": 5, "name": "Bash", "err": False, "size": 3, "dt": 1}])
        self.reg = {"skills": {"known": {"name": "known", "kind": "first_party", "state": "active"}}}
        self.row = dict(cyc(1, days=1), evidence={"session": "s", "from": 1, "to": 20}, ts_start=at(1))

    def tearDown(self):
        llm.call_model, llm.cycle_digest = self.saved

    def test_evidence_rules_and_novel_bucket(self):
        llm.call_model = fake_model([{"labels": [
            {"code": "CTX_REPEAT", "avoidable": "yes", "from": 3, "to": 5},
            {"code": "CTX_REPEAT", "avoidable": "yes"},  # no evidence: dropped
            {"code": "EXCESS_VERIFY", "avoidable": "yes", "from": 3, "to": 99},  # outside the cycle's lines: dropped
            {"code": "SKILL_MISS", "skill": "known", "avoidable": "yes", "from": 2, "to": 4},
            {"code": "SKILL_MISS", "skill": "ghost", "avoidable": "yes", "from": 2, "to": 4},  # unregistered skill: dropped
            {"code": "SOMETHING_NEW", "avoidable": "maybe", "from": 2, "to": 4}]}])
        codes, rows, usd, err = llm.label_cycle(self.ctx, self.row, self.reg, "haiku", 1, {"known": "d"})
        self.assertIsNone(err)
        self.assertEqual(codes, ["CTX_REPEAT", "SKILL_MISS"])
        by = {r["code"]: r for r in rows}
        self.assertEqual(set(by), {"CTX_REPEAT", "SKILL_MISS", "novel"})
        self.assertTrue(by["novel"]["shadow"])
        self.assertIsNotNone(by["novel"]["novel_hash"])
        self.assertNotIn("SOMETHING_NEW", json.dumps(rows))  # model-invented text is stored as a hash only
        self.assertEqual(by["SKILL_MISS"]["fingerprint"], "skill:known")
        self.assertTrue(all(r["shadow"] for r in rows))  # locked until kappa unlocks them
        for r in rows:
            guard.check("observations", r)
        prompt = llm.call_model.calls[0][2]
        self.assertNotIn(FAKE_TOKEN, prompt)  # redacted before it leaves
        self.assertIn("REDACTED", prompt)

    def test_unparseable_reply_is_an_error_not_a_label(self):
        llm.call_model = fake_model(["not json at all"])
        self.assertEqual(llm.label_cycle(self.ctx, self.row, self.reg, "haiku", 1, {})[3], "unparseable reply")

    def test_kappa_auto_unlock_needs_30_double_labelled_and_0_6(self):
        def runs(n, agree_ratio):
            self.ctx = make_ctx(now=NOW)
            cs = [dict(cyc(i, days=1), rev="r") for i in range(n)]
            rows = []
            for i, c in enumerate(cs):
                pos = i % 2 == 0
                j2 = pos if (i / n) < agree_ratio else not pos
                rows.append({"schema_version": 1, "ts": core.iso(NOW), "cycle_id": c["cycle_id"], "rev": "r", "judge": 1, "model": "m", "prompt_version": "l1",
                             "codes": ["CTX_REPEAT"] if pos else [], "usd": 0.0, "status": "ok"})
                rows.append(dict(rows[-1], judge=2, codes=["CTX_REPEAT"] if j2 else []))
            core.append_rows(self.ctx, "llm_runs", rows)
            return llm.update_kappa(self.ctx, cs)
        stats, unlocked, n = runs(40, 1.0)
        self.assertEqual((n, stats["CTX_REPEAT"]["kappa"], unlocked), (40, 1.0, ["CTX_REPEAT"]))
        stats, unlocked, n = runs(29, 1.0)  # too few double-labelled cycles
        self.assertEqual((n, unlocked), (29, []))
        stats, unlocked, n = runs(40, 0.6)  # judges disagree on 40% of the cycles: kappa below 0.6
        self.assertLess(stats["CTX_REPEAT"]["kappa"], 0.6)
        self.assertEqual(unlocked, [])

    def test_selection_is_seeded_flagged_first_and_capped_by_age(self):
        ctx = make_ctx(now=NOW)
        cs = [dict(cyc(i, days=1 + i % 10), rev="r") for i in range(200)]
        old = dict(cyc(999, days=40), rev="r")
        flagged = [ob(cs[5]), ob(cs[7]), ob(old)]
        a = llm.select(ctx, cs + [old], flagged, [], 1)
        b = llm.select(ctx, cs + [old], flagged, [], 1)
        self.assertEqual([r["cycle_id"] for r in a], [r["cycle_id"] for r in b])  # reproducible
        self.assertEqual({r["cycle_id"] for r in a[:2]}, {"c5", "c7"})  # flagged first
        self.assertNotIn("c999", [r["cycle_id"] for r in a])  # older than label_max_age_days
        share = (len(a) - 2) / 198
        self.assertTrue(0.05 < share < 0.30, share)  # about 15% of the rest
        done = [{"cycle_id": "c5", "rev": "r", "judge": 1, "status": "ok", "codes": ["CTX_REPEAT"]}]
        self.assertNotIn("c5", [r["cycle_id"] for r in llm.select(ctx, cs, flagged, done, 1)])  # not labelled twice
        self.assertEqual([r["cycle_id"] for r in llm.select(ctx, cs, flagged, done, 2)], ["c5"])  # judge-1 positive goes to judge 2

    def test_run_labeller_budget_stop_and_two_judges(self):
        cs = [dict(cyc(i, days=1), rev="r", evidence={"session": "s", "from": 1, "to": 20}) for i in range(3)]
        obs = [ob(c) for c in cs]
        llm.call_model = fake_model([{"labels": [{"code": "CTX_REPEAT", "avoidable": "yes", "from": 1, "to": 2}]}] * 6)
        st = llm.run_labeller(self.ctx, cs, obs, self.reg)
        models = [m for m, _, _ in llm.call_model.calls]
        self.assertEqual((models.count("haiku"), models.count("sonnet")), (3, 3))  # second pass uses a different model
        self.assertEqual(st["labelled"], 6)
        self.assertEqual({r["judge"] for r in jl(self.ctx.p("observations.jsonl"))}, {1, 2})
        # budget exhausted: no call is made and nothing is written
        ctx2 = make_ctx(now=NOW)
        calls = []
        llm.call_model = lambda *a, **k: (calls.append(1), "", 0.0, "budget: purpose budget")[1:] and ("", 0.0, "budget: purpose budget")
        st2 = llm.run_labeller(ctx2, cs, obs, self.reg)
        self.assertEqual((st2["labelled"], st2["stopped"]), (0, "budget: purpose budget"))
        self.assertFalse(ctx2.p("observations.jsonl").exists())


class Budget(unittest.TestCase):
    def test_refuses_over_budget_before_calling(self):
        class D:
            DIR = Path("/nonexistent-dir-for-test")
            DAILY_USD = 2.0

            @staticmethod
            def _day_spent():
                return 0.1

            @staticmethod
            def _ledger_file():
                return Path("/nonexistent-dir-for-test/ledger.jsonl")
        b = llm.Budget()
        b.d = D
        self.assertEqual(b.allow("auditor-label", 0.5)[0], True)
        D._day_spent = staticmethod(lambda: 2.5)
        self.assertEqual(b.allow("auditor-label", 0.5)[2], "daily budget")
        b.d = None
        self.assertFalse(b.allow("auditor-label", 0.5)[0])


GOOD = {"rung": "rule_line", "why_lower_rungs": "nothing to delete; a rule line is enough", "target_file": "rules.md",
        "change": "Always do X before Y.", "expected_effect": "fewer retries", "rollback": "remove the line"}


class Drafter(unittest.TestCase):
    def test_validate_draft(self):
        self.assertIsNotNone(llm.validate_draft(dict(GOOD)))
        self.assertIsNone(llm.validate_draft(dict(GOOD, rung="invented_rung")))
        self.assertIsNone(llm.validate_draft(dict(GOOD, change="\n".join(["x"] * 26))))  # more than 25 lines
        self.assertIsNone(llm.validate_draft(dict(GOOD, why_lower_rungs="")))  # must justify skipping lower rungs
        self.assertIsNotNone(llm.validate_draft(dict(GOOD, rung="delete_or_simplify", why_lower_rungs="")))
        skill = {"name": "n", "description": "d" * 200, "body": "line\n" * 100}
        self.assertIsNotNone(llm.validate_draft(dict(GOOD, rung="new_skill", change=skill)))
        self.assertIsNone(llm.validate_draft(dict(GOOD, rung="new_skill", change=dict(skill, description="d" * 201))))
        self.assertIsNone(llm.validate_draft(dict(GOOD, rung="new_skill", change=dict(skill, body="line\n" * 130))))
        self.assertIsNone(llm.validate_draft(dict(GOOD, rung="new_skill", change="not an object")))

    def test_one_draft_per_night_and_failure_keeps_needs_draft(self):
        ctx = make_ctx(now=NOW)
        saved = llm.call_model
        try:
            p1 = gates.new_proposal(ctx, "PATTERN", "a", {"k": 4}, metric={"m": 1}, code="RETRY_SAME", fingerprint="a")
            p2 = gates.new_proposal(ctx, "PATTERN", "b", {"k": 4}, metric={"m": 1}, code="RETRY_SAME", fingerprint="b")

            class B:
                n = 0

                def calls(self, purpose):
                    return 0

            ctx.budget = B()
            llm.call_model = fake_model(["garbage"])
            self.assertEqual(llm.run_drafter(ctx), 1)  # at most one call per night, even when it fails
            q = gates.load_proposals(ctx)
            self.assertTrue(q[p1["id"]]["needs_draft"] and q[p2["id"]]["needs_draft"])
            self.assertIn("draft failed", q[p1["id"]]["note"])
            llm.call_model = fake_model([GOOD])
            self.assertEqual(llm.run_drafter(ctx), 1)
            q = gates.load_proposals(ctx)
            self.assertEqual((q[p1["id"]]["needs_draft"], q[p1["id"]]["rec"], q[p1["id"]]["draft"]["rung"]), (False, "rule_line", "rule_line"))
        finally:
            llm.call_model = saved


if __name__ == "__main__":
    unittest.main()
