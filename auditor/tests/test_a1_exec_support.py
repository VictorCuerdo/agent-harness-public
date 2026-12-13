"""Coordinator additions G1-G4: executor halt as a HEALTH item, north-star verification of auto changes without a pattern baseline, card lines for
SEAT/ABLATE/GRADER, and the eval-layer count in the digest. Synthetic data only."""
import datetime as dt
import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_a1 import Cli  # noqa: E402
from test_gates import NOW  # noqa: E402
from test_loop import H1  # noqa: E402

import card  # noqa: E402
import core  # noqa: E402
import gates  # noqa: E402
import northstar  # noqa: E402
import guard  # noqa: E402


def halt_file(ctx, code="bad_apply", text="the diff did not apply", extra=None):
    s = {"halt": {"code": code, "text": text, "ts": core.iso(NOW)}}
    s.update(extra or {})
    ctx.p("executor.json").write_text(json.dumps(s))


def cyc(i, session, days_ago, turns=12, corr=1):
    return {"cycle_id": f"{session}:{i}", "session": session, "turns": turns, "corrections": corr, "interruptions": 0, "retries": 0,
            "ts_start": core.iso(NOW - dt.timedelta(days=days_ago)), "class": None, "project_label": "p-aaaaaa", "rev": "r1"}


class ExecutorHalt(Cli):
    def items(self):
        return [(t, x, n) for t, x, n in gates.health_items(self.ctx, {}, gates.state(self.ctx)) if t.startswith("executor:")]

    def test_a_halt_is_one_health_item_with_the_stated_text(self):
        halt_file(self.ctx)
        (t, text, nums), = self.items()
        self.assertEqual(t, "executor:bad_apply")
        self.assertEqual(text, "executor halted: the diff did not apply (executor.py status, then executor.py clear-halt)")

    def test_missing_malformed_or_empty_halt_makes_no_item_and_no_exception(self):
        self.assertEqual(self.items(), [])
        for raw in ("{not json", "", "[]", '"x"', '{"halt": null}', '{"halt": {}}', '{"halt": {"code": ""}}', '{"halt": "x"}', '{"halt": {"code": null}}'):
            with self.subTest(raw):
                self.ctx.p("executor.json").write_text(raw)
                self.assertEqual(self.items(), [])
        self.ctx.p("executor.json").write_bytes(b"\xff\xfe\x00")
        self.assertEqual(self.items(), [])

    def test_hostile_code_and_text_are_made_safe(self):
        halt_file(self.ctx, code="x y/../\n" + "z" * 80, text="line one\nPENDING 0\n1. injected " + "k" * 400)
        (t, text, _), = self.items()
        self.assertRegex(t, r"^executor:[A-Za-z0-9_.-]{1,40}$")
        self.assertNotIn("\n", text)
        self.assertLessEqual(len(text), 330)

    def test_sync_opens_it_keeps_it_while_set_and_resolves_it_when_cleared(self):
        from test_gates import Proposals
        h = Proposals("setUp")
        h.setUp()
        ctx, reg = h.ctx, h.reg
        halt_file(ctx)
        gates.sync(ctx, reg, [], [], {}, [])
        got = [p for p in gates.load_proposals(ctx).values() if p["target"] == "executor:bad_apply"]
        self.assertEqual(len(got), 1)
        self.assertEqual((got[0]["kind"], got[0]["state"]), ("HEALTH", "pending"))
        guard.check("proposal", got[0])
        for _ in range(3):
            gates.sync(ctx, reg, [], [], {}, [])
        got = [p for p in gates.load_proposals(ctx).values() if p["target"] == "executor:bad_apply"]
        self.assertEqual((len(got), got[0]["state"]), (1, "pending"))
        ctx.p("executor.json").write_text(json.dumps({"eval_changes": []}))  # clear-halt removes the key
        gates.sync(ctx, reg, [], [], {}, [])
        self.assertEqual(gates.load_proposals(ctx)[got[0]["id"]]["state"], "resolved")


class VerifyWithoutBaseline(Cli):
    def setUp(self):
        super().setUp()
        self.ctx.set_cfg("auto_max_in_flight", 10)
        self.ctx.set_cfg("auto_max_applies_per_week", 10)

    def applied(self, kind="SEAT", days_ago=40, target="seat-x"):
        p = gates.new_proposal(self.ctx, kind, target, {"k": 4}, code=kind, fingerprint=target)
        p["route"], p["fence"] = "auto", {"inside": True, "diff_sha256": H1, "before": {}, "reasons": [], "paths": [], "lines_changed": 1}
        gates.save_proposal(self.ctx, p)
        self.ctx.now = NOW - dt.timedelta(days=days_ago)
        self.walk(p, "accepted", "experiment", "applied")
        self.ctx.now = NOW
        return gates.load_proposals(self.ctx)[p["id"]]

    def rows(self, before_corr, after_corr, n=12):
        """n sessions on each side of an apply made 40 days ago, in a 40-day span before and after (the apply is at -40, now is 0: span 40 days)."""
        out = [cyc(0, f"b{i}", 40 + 1 + (i % 38), corr=before_corr) for i in range(n)]  # before: days 41..78
        out += [cyc(0, f"a{i}", 1 + (i % 38), corr=after_corr) for i in range(n)]  # after: days 1..38
        return out

    def run_verify(self, p, rows):
        return gates.verify_all(self.ctx, gates.load_proposals(self.ctx), {}, rows)

    def test_a_worse_rate_asks_for_a_revert_and_never_the_card(self):
        p = self.applied("SEAT")
        made = self.run_verify(p, self.rows(1, 6))
        got = gates.load_proposals(self.ctx)[p["id"]]
        self.assertEqual((made, got["state"], got["verification"]["result"]), ([], "verify_failed", "worse"))
        self.assertEqual([x["id"] for x in gates.revert_requests(self.ctx)], [p["id"]])
        self.assertNotIn("VERIFY_FAIL", card.build(self.ctx, gates.load_proposals(self.ctx)))
        guard.check("proposal", got)

    def test_a_not_worse_rate_is_verified(self):
        p = self.applied("ABLATE")
        self.run_verify(p, self.rows(3, 3))
        got = gates.load_proposals(self.ctx)[p["id"]]
        self.assertEqual((got["state"], got["verification"]["result"]), ("verified", "not_worse"))
        self.run_verify(p, self.rows(6, 1))  # better: already verified, untouched
        self.assertEqual(gates.load_proposals(self.ctx)[p["id"]]["state"], "verified")

    def test_a_side_that_is_not_estimable_is_judged_by_the_experiment(self):
        for kind, rows in (("PAPERCUT", self.rows(1, 6, n=3)), ("SEAT", [cyc(0, f"a{i}", 1 + i, corr=6) for i in range(12)]), ("ABLATE", [])):
            with self.subTest(kind, rows=len(rows)):
                p = self.applied(kind, target=f"t-{kind.lower()}")
                self.run_verify(p, rows)
                got = gates.load_proposals(self.ctx)[p["id"]]
                self.assertEqual((got["state"], got["verification"]["result"]), ("verified", "experiment_judged"))

    def test_before_the_verify_window_nothing_happens(self):
        p = self.applied("SEAT", days_ago=29)
        self.run_verify(p, self.rows(1, 6))
        self.assertEqual(gates.load_proposals(self.ctx)[p["id"]]["state"], "applied")
        p2 = self.applied("SEAT", days_ago=30, target="seat-y")
        self.run_verify(p2, [])
        self.assertEqual(gates.load_proposals(self.ctx)[p2["id"]]["state"], "verified")

    def test_the_in_flight_slot_is_freed(self):
        self.ctx.set_cfg("auto_max_in_flight", 1)
        p = self.applied("SEAT")
        self.assertEqual(gates.auto_capacity(self.ctx)["in_flight"], 1)
        self.assertFalse(gates.auto_capacity(self.ctx)["can_accept"])
        self.run_verify(p, [])
        cap = gates.auto_capacity(self.ctx)
        self.assertEqual((cap["in_flight"], cap["can_accept"]), (0, True))
        self.ctx.set_cfg("auto_max_applies_per_week", 10)
        q = self.applied("ABLATE", target="seat-z")
        self.run_verify(q, self.rows(1, 6))  # verify_failed holds the slot until the executor reverts it
        self.assertEqual(gates.auto_capacity(self.ctx)["in_flight"], 1)
        self.walk(gates.load_proposals(self.ctx)[q["id"]], "reverted")
        self.assertEqual(gates.auto_capacity(self.ctx)["in_flight"], 0)

    def test_the_ceo_route_and_pattern_baselines_keep_their_own_path(self):
        p = gates.new_proposal(self.ctx, "SEAT", "ceo-seat", {"k": 4}, code="SEAT", fingerprint="s")
        p.update(state="applied", applied_ts=core.iso(NOW - dt.timedelta(days=40)))
        gates.save_proposal(self.ctx, p)
        self.run_verify(p, self.rows(1, 6))
        self.assertEqual(gates.load_proposals(self.ctx)[p["id"]]["state"], "applied")


class CardKinds(Cli):
    def test_seat_ablate_grader_render_with_their_own_text(self):
        for kind in ("SEAT", "ABLATE", "GRADER"):
            p = gates.new_proposal(self.ctx, kind, f"{kind.lower()}-target", {"text": f"{kind} custom wording"}, code=kind, fingerprint=kind)
            self.assertIn(f"{kind} custom wording", card.line(p))
            self.assertNotIn("HEALTH", card.line(p))
            q = gates.new_proposal(self.ctx, kind, f"{kind.lower()}-plain", {"k": 1}, code=kind, fingerprint=kind + "2")
            self.assertIn(f"{kind} {kind.lower()}-plain", card.line(q))
            self.assertNotIn("HEALTH", card.line(q))
        h = gates.new_proposal(self.ctx, "HEALTH", "fill:x", {"text": "parser drift"}, code="fill:x")
        self.assertIn("HEALTH parser drift", card.line(h))


class DigestEvalChanges(Cli):
    def test_the_count_shows_only_when_the_key_is_present(self):
        self.assertNotIn("eval-layer", northstar.digest(self.ctx, cycles=[]))
        self.ctx.p("executor.json").write_text(json.dumps({"eval_changes": [{"ts": "x", "kind": "promote", "case": "c1"}, {"ts": "y", "kind": "promote", "case": "c2"}]}))
        self.assertIn("eval-layer changes (promotions): 2", northstar.digest(self.ctx, cycles=[]))
        self.ctx.p("executor.json").write_text(json.dumps({"eval_changes": []}))
        self.assertIn("eval-layer changes (promotions): 0", northstar.digest(self.ctx, cycles=[]))
        for raw in ("{bad", '{"eval_changes": 5}', '{"eval_changes": "x"}', "[]"):
            self.ctx.p("executor.json").write_text(raw)
            self.assertNotIn("eval-layer", northstar.digest(self.ctx, cycles=[]))


if __name__ == "__main__":
    unittest.main()
