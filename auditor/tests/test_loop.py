"""N1 R4 (policy keys), R5 (auto-route lifecycle), R6 (card line, digest), R7 (hypothesis ledger). Synthetic data only."""
import contextlib
import datetime as dt
import io
import json
import os
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from fixtures import make_ctx  # noqa: E402
from test_fence import SKILL, Fx, edit  # noqa: E402
from test_gates import NOW, at, cyc, ob  # noqa: E402

import auditor  # noqa: E402
import card  # noqa: E402
import core  # noqa: E402
import gates  # noqa: E402
import northstar  # noqa: E402

H1 = "ab" * 32  # the sha256 of the diff the stored verdict was made for
VERDICT = {"inside": True, "reasons": [], "paths": ["~/.agents/skills/foo/SKILL.md"], "lines_changed": 1, "checked": "2026-11-20T12:00:00Z", "diff_sha256": H1, "before": {}}
POLICY = {"autonomy": "fence", "auto_max_in_flight": 1, "auto_max_applies_per_week": 2, "loop_usd_per_week": 25, "experiment_usd_max": 8}


class Env(unittest.TestCase):
    def setUp(self):
        self.ctx = make_ctx(now=NOW)
        self.old = os.environ.pop("AUDITOR_EXECUTOR", None)

    def tearDown(self):
        os.environ.pop("AUDITOR_EXECUTOR", None)
        if self.old is not None:
            os.environ["AUDITOR_EXECUTOR"] = self.old

    def auto(self, kind="PATTERN", target="retry:A|e1", k=4, draft=None):
        p = gates.new_proposal(self.ctx, kind, target, {"k": k, "project_hashes": ["p1"]}, code="RETRY_SAME", fingerprint=target)
        p["route"] = "auto"
        p["fence"] = dict(VERDICT)
        if draft:
            p["draft"] = draft
        gates.save_proposal(self.ctx, p)
        return p

    def walk(self, p, *states, by=None):
        """Each step as its actor would take it: `applied` through mark_applied, the bound edges with the digest of the diff in hand."""
        who = {"accepted": "policy", "experiment": "executor", "applied": "executor", "rejected_experiment": "executor", "verified": "auditor",
               "verify_failed": "auditor", "reverted": "executor"}
        for s in states:
            if s == "applied":
                gates.mark_applied(self.ctx, p, [], [], f"to {s}", diff_sha256=H1)
            else:
                gates.auto_transition(self.ctx, p, s, f"to {s}", by=(by or who[s]), diff_sha256=H1)


class PolicyKeys(Env):
    def test_defaults(self):
        self.assertEqual({k: self.ctx.cfg[k] for k in core.POLICY_KEYS}, POLICY)
        self.assertEqual(self.ctx.policy(), POLICY)
        self.assertEqual(set(core.POLICY_KEYS), set(POLICY))

    def test_invalid_values_read_as_the_safe_ones(self):
        cfg = json.loads(self.ctx.p("config.json").read_text())
        cfg.update(autonomy="banana", auto_max_in_flight=-1, loop_usd_per_week="lots", experiment_usd_max=True)
        self.ctx.p("config.json").write_text(json.dumps(cfg))
        p = self.ctx.policy()
        self.assertEqual((p["autonomy"], p["auto_max_in_flight"], p["loop_usd_per_week"], p["experiment_usd_max"]), ("propose", 1, 25, 8))

    def test_person_may_set_and_it_persists(self):
        self.ctx.set_cfg("autonomy", "propose")
        self.ctx.set_cfg("auto_max_applies_per_week", 5)
        again = core.Ctx(self.ctx.data, now=NOW)
        self.assertEqual((again.cfg["autonomy"], again.cfg["auto_max_applies_per_week"]), ("propose", 5))
        for k, v in (("autonomy", "banana"), ("loop_usd_per_week", -1), ("auto_max_in_flight", True), ("experiment_usd_max", "8")):
            with self.assertRaises(core.PolicyRefused, msg=k):
                self.ctx.set_cfg(k, v)

    def test_executor_run_refuses_every_policy_key(self):
        os.environ["AUDITOR_EXECUTOR"] = "1"
        for k, v in (("autonomy", "fence"), ("auto_max_in_flight", 9), ("auto_max_applies_per_week", 9), ("loop_usd_per_week", 999), ("experiment_usd_max", 99)):
            with self.assertRaises(core.PolicyRefused, msg=k):
                self.ctx.set_cfg(k, v)
        self.assertEqual(core.Ctx(self.ctx.data, now=NOW).policy(), POLICY)
        self.ctx.cfg["loop_usd_per_week"] = 999  # in-memory tampering must not reach the file through save_cfg either
        with self.assertRaises(core.PolicyRefused):
            self.ctx.save_cfg()
        self.assertEqual(core.Ctx(self.ctx.data, now=NOW).policy(), POLICY)

    def test_executor_may_only_narrow_autonomy_and_cannot_smuggle_other_keys(self):
        self.ctx.set_cfg("loop_usd_per_week", 30)  # what the person wrote
        os.environ["AUDITOR_EXECUTOR"] = "1"
        self.ctx.cfg["loop_usd_per_week"] = 999  # held in memory by the executor process
        self.ctx.set_cfg("autonomy", "propose")
        disk = core.Ctx(self.ctx.data, now=NOW).policy()
        self.assertEqual((disk["autonomy"], disk["loop_usd_per_week"]), ("propose", 30))
        os.environ.pop("AUDITOR_EXECUTOR")
        self.ctx.set_cfg("autonomy", "fence")  # the person can widen it again
        self.assertEqual(core.Ctx(self.ctx.data, now=NOW).policy()["autonomy"], "fence")

    def test_executor_run_refuses_every_key_but_narrowing_autonomy(self):
        os.environ["AUDITOR_EXECUTOR"] = "1"
        for k, v in (("draft_model", "haiku"), ("reject_days", 0), ("loop_purposes", []), ("verify_days", 0), ("verify_min_cycles", 0), ("labeller_usd_per_day", 1000),
                     ("call_budget_usd", 99), ("drafter_usd_per_call", 50), ("max_open", 999), ("card_max_chars", 0), ("autonomy", "fence")):
            with self.subTest(k), self.assertRaises(core.PolicyRefused):
                self.ctx.set_cfg(k, v)
        self.assertEqual(core.Ctx(self.ctx.data, now=NOW).cfg["reject_days"], 90)
        self.ctx.set_cfg("autonomy", "propose")  # the one allowed move
        self.assertEqual(core.Ctx(self.ctx.data, now=NOW).policy()["autonomy"], "propose")

    def test_cli(self):
        os.environ["AUDITOR_DATA"] = str(self.ctx.data)
        try:
            err = io.StringIO()
            with contextlib.redirect_stdout(io.StringIO()) as out, contextlib.redirect_stderr(err):
                self.assertEqual(auditor.main(["config", "autonomy", '"propose"']), 0)
                self.assertEqual(auditor.main(["config", "autonomy", '"banana"']), 2)
                os.environ["AUDITOR_EXECUTOR"] = "1"
                self.assertEqual(auditor.main(["config", "auto_max_in_flight", "5"]), 2)
                self.assertEqual(auditor.main(["config", "auto_max_in_flight"]), 0)  # reading is always allowed
            self.assertIn("refused under AUDITOR_EXECUTOR=1", err.getvalue())
            self.assertEqual(out.getvalue().split("\n")[-2], "1")
        finally:
            os.environ.pop("AUDITOR_DATA")


class Routing(Env):
    @classmethod
    def setUpClass(cls):
        cls.fx = Fx()

    def route(self, autonomy="fence", diff=None):
        self.ctx.set_cfg("autonomy", autonomy)
        p = gates.new_proposal(self.ctx, "UPDATE", "foo", {"k": 4}, code="SKILL_MISS", fingerprint="skill:foo")
        d = diff or self.fx.diff(".agents/skills/foo/SKILL.md", edit(SKILL, 10, 1, ["rule changed"]))
        return p, gates.route_proposal(self.ctx, p, d, self.fx.home, home=self.fx.home)

    def test_inside_with_fence_is_auto(self):
        p, r = self.route()
        self.assertEqual((p["route"], r["route"], r["inside"]), ("auto", "auto", True))
        self.assertEqual(gates.load_proposals(self.ctx)[p["id"]]["fence"]["paths"], ["~/.agents/skills/foo/SKILL.md"])

    def test_outside_or_propose_is_ceo(self):
        p, r = self.route(diff=self.fx.diff(".claude/settings.json", ["{}", "{}"]))
        self.assertEqual(p["route"], "ceo")
        self.assertTrue(p["fence"]["reasons"])
        p, r = self.route(autonomy="propose")
        self.assertEqual((p["route"], r["inside"]), ("ceo", True))

    def test_only_pending_proposals_are_routed(self):
        p, r = self.route()
        gates.auto_transition(self.ctx, p, "accepted", by="policy", diff_sha256=r["diff_sha256"])
        with self.assertRaises(gates.StateError):
            gates.route_proposal(self.ctx, p, "", self.fx.home, home=self.fx.home)

    def test_proposal_file_passes_the_guard_with_the_new_fields(self):
        p, _ = self.route()
        p["experiment"] = {"id": "e1", "verdict": "better", "reasons": ["a sentence with several words"]}
        gates.save_proposal(self.ctx, p)  # guard.check(kind="proposal") accepts route, fence and experiment


class Lifecycle(Env):
    def test_happy_path_keeps_the_audit_trail(self):
        p = self.auto()
        self.walk(p, "accepted", "experiment", "applied", "verified")
        got = gates.load_proposals(self.ctx)[p["id"]]
        self.assertEqual([(h["state"], h.get("by")) for h in got["history"]],
                         [("pending", None), ("accepted", "policy"), ("experiment", "executor"), ("applied", "executor"), ("verified", "auditor")])

    def test_failure_paths(self):
        p = self.auto()
        self.walk(p, "accepted", "experiment", "rejected_experiment")
        q = self.auto(target="retry:B|e1")
        self.walk(q, "accepted", "experiment")
        gates.auto_transition(self.ctx, q, "accepted", "a step failed", by="executor")  # back to accepted
        self.walk(q, "experiment", "applied", "verify_failed", "reverted")
        self.assertEqual((p["state"], q["state"]), ("rejected_experiment", "reverted"))

    def test_illegal_transitions_are_refused(self):
        bad = [("pending", "experiment"), ("pending", "applied"), ("pending", "verified"), ("accepted", "applied"), ("accepted", "verified"),
               ("accepted", "reverted"), ("experiment", "verified"), ("experiment", "reverted"), ("applied", "accepted"), ("applied", "experiment"),
               ("applied", "reverted"), ("applied", "rejected_experiment"), ("verified", "applied"), ("verified", "reverted"), ("verify_failed", "verified"),
               ("verify_failed", "applied"), ("reverted", "applied"), ("reverted", "accepted"), ("rejected_experiment", "accepted"),
               ("rejected_experiment", "experiment")]
        for old, new in bad:
            p = self.auto(target=f"{old}>{new}")
            p["state"] = old
            with self.subTest(f"{old}->{new}"):
                with self.assertRaises(gates.StateError):
                    gates.transition(self.ctx, p, new, by="executor")
                with self.assertRaises(gates.StateError):
                    gates.transition(self.ctx, p, new, by="policy")
                with self.assertRaises(gates.StateError):
                    gates.transition(self.ctx, p, new, by="auditor")

    def test_wrong_actor_is_refused(self):
        p = self.auto()
        for actor in ("owner", "main", "executor", "auditor"):
            with self.assertRaises(gates.StateError, msg=actor):
                gates.transition(self.ctx, p, "accepted", by=actor)  # only policy accepts
        self.walk(p, "accepted")
        with self.assertRaises(gates.StateError):
            gates.transition(self.ctx, p, "experiment", by="policy")
        self.walk(p, "experiment")
        with self.assertRaises(gates.StateError):
            gates.transition(self.ctx, p, "applied", by="auditor")
        self.walk(p, "applied")
        with self.assertRaises(gates.StateError):
            gates.transition(self.ctx, p, "verified", by="executor")
        self.walk(p, "verify_failed")
        with self.assertRaises(gates.StateError):
            gates.transition(self.ctx, p, "reverted", by="owner")
        self.assertEqual(p["state"], "verify_failed")

    def test_ceo_route_is_untouched(self):
        p = gates.new_proposal(self.ctx, "PATTERN", "t", {"k": 4}, code="RETRY_SAME", fingerprint="t")
        gates.decide(self.ctx, p, "yes", "owner")
        self.assertEqual(p["state"], "accepted")
        gates.mark_applied(self.ctx, p, [], [])
        self.assertEqual((p["state"], p["history"][-1]["by"]), ("applied", "main"))
        gates.transition(self.ctx, p, "reverted", by="anyone")  # no validation off the auto route

    def test_decide_yes_is_refused_on_the_auto_route_but_reject_works(self):
        p = self.auto()
        with self.assertRaises(gates.StateError):
            gates.decide(self.ctx, p, "yes", "owner")
        gates.decide(self.ctx, p, "no", "owner", "not wanted")
        self.assertEqual(p["state"], "rejected")

    def test_auto_transition_refuses_a_proposal_that_left_the_auto_route(self):
        p = self.auto()
        self.walk(p, "accepted", "experiment")
        stale = dict(p, history=list(p["history"]))
        gates.reroute_ceo(self.ctx, p, "autonomy changed")
        self.assertEqual((p["route"], p["state"]), ("ceo", "pending"))
        with self.assertRaises(gates.StateError):
            gates.auto_transition(self.ctx, stale, "applied", by="executor")  # the stale copy says auto/experiment; the file says ceo/pending
        self.assertEqual(gates.load_proposals(self.ctx)[p["id"]]["state"], "pending")

    def test_mark_applied_on_the_auto_route(self):
        p = self.auto()
        self.walk(p, "accepted")
        with self.assertRaises(gates.StateError):
            gates.mark_applied(self.ctx, p, [], [])  # an accepted auto proposal has not been through its experiment
        self.walk(p, "experiment")
        gates.mark_applied(self.ctx, p, [], [cyc(1)], "applied by the executor", diff_sha256=H1)
        self.assertEqual((p["state"], p["history"][-1]["by"], bool(p["baseline"])), ("applied", "executor", True))

    def test_verify_fail_on_the_auto_route_requests_a_revert_and_never_asks_the_ceo(self):
        before = [cyc(i, proj="p1", days=2 + i, session=f"b{i}") for i in range(40)]
        elig = [ob(c) for c in before[:10]]
        p = self.auto(target="retry:Bash|e1")
        self.walk(p, "accepted", "experiment")
        gates.mark_applied(self.ctx, p, elig, before, diff_sha256=H1)
        self.ctx.now = NOW + dt.timedelta(days=31)
        after = [dict(cyc(100 + i, proj="p1", session=f"a{i}"), ts_start=core.iso(NOW + dt.timedelta(days=1 + i * 0.7))) for i in range(40)]
        elig2 = elig + [dict(ob(c), ts=c["ts_start"]) for c in after[:8]]
        made = gates.verify_all(self.ctx, gates.load_proposals(self.ctx), elig2, before + after)
        self.assertEqual(made, [])
        got = gates.load_proposals(self.ctx)
        self.assertEqual(got[p["id"]]["state"], "verify_failed")
        self.assertEqual([x["id"] for x in gates.revert_requests(self.ctx)], [p["id"]])
        self.assertEqual(card.eligible(self.ctx, got), [])  # nothing for the card to ask
        self.walk(p, "reverted")
        self.assertEqual(gates.revert_requests(self.ctx), [])

    def test_verified_on_the_auto_route(self):
        before = [cyc(i, proj="p1", days=2 + i, session=f"b{i}") for i in range(40)]
        elig = [ob(c) for c in before[:10]]
        p = self.auto(target="retry:Bash|e1")
        self.walk(p, "accepted", "experiment")
        gates.mark_applied(self.ctx, p, elig, before, diff_sha256=H1)
        self.ctx.now = NOW + dt.timedelta(days=31)
        after = [dict(cyc(100 + i, proj="p1", session=f"a{i}"), ts_start=core.iso(NOW + dt.timedelta(days=1 + i * 0.7))) for i in range(40)]
        elig2 = elig + [dict(ob(c), ts=c["ts_start"]) for c in after[:1]]
        gates.verify_all(self.ctx, gates.load_proposals(self.ctx), elig2, before + after)
        self.assertEqual(gates.load_proposals(self.ctx)[p["id"]]["state"], "verified")


class Limits(Env):
    def test_one_in_flight(self):
        a, b = self.auto(target="t1"), self.auto(target="t2")
        self.walk(a, "accepted")
        with self.assertRaises(gates.StateError):
            self.walk(b, "accepted")
        self.assertFalse(gates.auto_capacity(self.ctx)["can_accept"])
        self.walk(a, "experiment", "applied", "verified")  # verified is no longer in flight
        self.walk(b, "accepted")
        self.assertEqual(b["state"], "accepted")

    def test_verify_failed_stays_in_flight_until_reverted(self):
        a, b = self.auto(target="t1"), self.auto(target="t2")
        self.walk(a, "accepted", "experiment", "applied", "verify_failed")
        self.assertEqual(gates.auto_capacity(self.ctx)["in_flight"], 1)
        with self.assertRaises(gates.StateError):
            self.walk(b, "accepted")
        self.walk(a, "reverted")
        self.walk(b, "accepted")

    def test_weekly_apply_cap(self):
        self.ctx.set_cfg("auto_max_applies_per_week", 2)
        ps = [self.auto(target=f"t{i}") for i in range(3)]
        for p in ps[:2]:
            self.walk(p, "accepted", "experiment", "applied", "verified")
        self.walk(ps[2], "accepted", "experiment")
        with self.assertRaises(gates.StateError) as e:
            self.walk(ps[2], "applied")
        self.assertIn("applies in 7 days", str(e.exception))
        self.ctx.now = NOW + dt.timedelta(days=8)
        self.walk(ps[2], "applied")
        self.assertEqual(ps[2]["state"], "applied")

    def test_auto_accept_reports_instead_of_raising(self):
        a, b = self.auto(target="t1", draft=DRAFT), self.auto(target="t2", draft=dict(DRAFT, change="other"))
        self.assertEqual(gates.auto_accept(self.ctx, a, H1), (True, None))
        self.assertEqual(a["state"], "accepted")
        ok, why = gates.auto_accept(self.ctx, b, H1)
        self.assertFalse(ok)
        self.assertIn("in flight", why)
        self.assertFalse(gates.auto_accept(self.ctx, a, H1)[0])  # no longer pending
        self.walk(a, "experiment", "rejected_experiment")
        c = self.auto(target="t1", draft=DRAFT)  # same change as the rejected one
        self.assertEqual(gates.auto_accept(self.ctx, c, H1), (False, "in the hypothesis ledger"))
        ceo = gates.new_proposal(self.ctx, "PATTERN", "x", {})
        self.assertEqual(gates.auto_accept(self.ctx, ceo, H1), (False, "not a pending auto proposal"))

    def test_pause_and_propose_stop_everything(self):
        p = self.auto()
        self.ctx.p("PAUSED").write_text("x\n")
        with self.assertRaises(gates.StateError):
            self.walk(p, "accepted")
        self.ctx.p("PAUSED").unlink()
        self.ctx.set_cfg("autonomy", "propose")
        with self.assertRaises(gates.StateError):
            self.walk(p, "accepted")
        self.assertEqual(gates.auto_capacity(self.ctx)["reason"], "autonomy is propose")

    def test_auto_items_do_not_count_toward_max_open(self):
        for i in range(5):
            self.auto(target=f"t{i}")
        self.assertEqual(gates._open_count(gates.load_proposals(self.ctx)), 0)

    def test_autonomy_propose_reroutes_everything_not_yet_applied(self):
        a, b, c, d = (self.auto(target=f"t{i}") for i in range(4))
        self.walk(a, "accepted", "experiment")
        self.walk(a, "applied")  # live: stays auto
        self.ctx.set_cfg("auto_max_in_flight", 5)
        self.walk(b, "accepted")
        self.walk(c, "accepted", "experiment")
        self.ctx.set_cfg("autonomy", "propose")
        moved = gates.enforce_autonomy(self.ctx)
        self.assertEqual(sorted(moved), sorted([b["id"], c["id"], d["id"]]))
        got = gates.load_proposals(self.ctx)
        self.assertEqual([(got[x["id"]]["route"], got[x["id"]]["state"]) for x in (a, b, c, d)],
                         [("auto", "applied"), ("ceo", "pending"), ("ceo", "pending"), ("ceo", "pending")])
        with self.assertRaises(gates.StateError):
            gates.reroute_ceo(self.ctx, a)  # a live change cannot be rerouted


class Card(Env):
    def test_auto_items_never_ask_and_the_line_counts_the_week(self):
        ceo = gates.new_proposal(self.ctx, "PATTERN", "retry:C|e1", {"k": 4, "sessions": 4, "days": 3, "p": 0.1, "lo": 0.05, "hi": 0.2}, code="RETRY_SAME", fingerprint="retry:C|e1")
        a, b, c = self.auto(target="t1"), self.auto(target="t2"), self.auto(target="t3")
        self.walk(a, "accepted", "experiment", "applied", "verify_failed", "reverted")
        self.ctx.set_cfg("auto_max_in_flight", 3)
        self.walk(b, "accepted", "experiment", "rejected_experiment")
        self.walk(c, "accepted")
        props = gates.load_proposals(self.ctx)
        txt = card.build(self.ctx, props)
        self.assertIn("1. " + ceo["id"], txt)
        self.assertEqual([p["id"] for p in card.eligible(self.ctx, props)], [ceo["id"]])
        self.assertEqual(txt.count("AUTO "), 1)
        self.assertIn("AUTO 1 applied, 1 reverted, 1 rejected this week -> auditor.py digest", txt)
        self.assertLessEqual(len(txt), self.ctx.cfg["card_max_chars"])

    def test_no_line_without_activity_and_the_week_is_seven_days(self):
        a = self.auto()
        self.walk(a, "accepted", "experiment", "applied", "verified")
        self.assertIn("AUTO 1 applied", card.build(self.ctx, gates.load_proposals(self.ctx)))
        self.ctx.now = NOW + dt.timedelta(days=8)
        self.assertNotIn("AUTO", card.build(self.ctx, gates.load_proposals(self.ctx)))
        self.assertEqual(card.build(self.ctx, {}).strip().split("\n")[-1], "PENDING 0")

    def test_pending_zero_with_the_line_and_the_cap_with_many_items(self):
        a = self.auto()
        self.walk(a, "accepted", "experiment", "rejected_experiment")
        self.assertTrue(card.build(self.ctx, gates.load_proposals(self.ctx)).endswith("rejected this week -> auditor.py digest\n"))
        for i in range(6):
            gates.new_proposal(self.ctx, "HEALTH", f"fill:long-field-name-{i}", {"text": "parser field filled 12% below the floor, format drift suspected " * 3})
        txt = card.build(self.ctx, gates.load_proposals(self.ctx))
        self.assertLessEqual(len(txt), self.ctx.cfg["card_max_chars"])
        self.assertIn("AUTO 0 applied, 0 reverted, 1 rejected", txt)


class FakeBudget:
    def __init__(self, rows):
        self.rows = rows

    def ledger_rows(self):
        return self.rows


class Digest(Env):
    def test_one_screen_with_every_part(self):
        rows = [{"schema_version": 1, "cycle_id": f"s{i}:0", "session": f"s{i}", "turns": 10, "corrections": 1 if i < 3 else 0, "interruptions": 0,
                 "retries": 0, "ts_start": at(1 + i), "rev": "r"} for i in range(12)]
        self.ctx.p("cycles.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
        self.ctx.set_cfg("auto_max_in_flight", 3)
        a = self.auto(kind="UPDATE", target="skill-x")
        self.walk(a, "accepted", "experiment")
        gates.record_experiment(self.ctx, a, {"id": "exp1", "verdict": "better", "decision": "admit", "pass": {"diff": 0.12, "ci": [0.02, 0.2], "p": 0.01},
                                              "pairs": 9, "spend_usd": 3.5, "reasons": ["better on the target cases"]}, "results/exp1.json")
        self.walk(a, "applied")
        b = self.auto(kind="UPDATE", target="skill-y")
        self.walk(b, "accepted", "experiment", "rejected_experiment")
        ceo = gates.new_proposal(self.ctx, "RETIRE", "retire-batch", {})
        ceo["created"] = at(12)
        gates.save_proposal(self.ctx, ceo)
        led = FakeBudget([{"ts": at(1), "purpose": "experiment-run", "usd": 3.5}, {"ts": at(2), "purpose": "loop-mine", "usd": 0.5},
                          {"ts": at(3), "purpose": "auditor-label", "usd": 9.0}, {"ts": at(20), "purpose": "experiment-run", "usd": 7.0}])
        txt = northstar.digest(self.ctx, budget=led)
        self.assertLessEqual(len(txt.split("\n")), 25)
        for want in ("corrections per 100 turns (4 weeks): 2.5", "trend by week", "auto changes: 1 in flight, 0 applied", "1 rejected by experiment", f"{a['id']} UPDATE skill-x: applied", "better, diff 0.12",
                     "spend this week: $4.00 of $25", "per experiment max $8", "hit rate: verified 0 / applied 1 = 0%",
                     f"oldest ceo item waiting: {ceo['id']} RETIRE retire-batch, 12 days"):
            self.assertIn(want, txt)

    def test_empty_data(self):
        txt = northstar.digest(self.ctx, budget=FakeBudget([]))
        self.assertIn("not estimable (n=0 sessions, 0 turns)", txt)
        self.assertIn("auto changes: 0 in flight, 0 applied", txt)
        self.assertIn("oldest ceo item waiting: none", txt)
        self.assertIn("hit rate: verified 0 / applied 0;", txt)

    def test_cli(self):
        os.environ["AUDITOR_DATA"] = str(self.ctx.data)
        try:
            with contextlib.redirect_stdout(io.StringIO()) as out:
                self.assertEqual(auditor.main(["digest"]), 0)
            self.assertIn("auditor digest", out.getvalue())
        finally:
            os.environ.pop("AUDITOR_DATA")

    def test_hit_rate(self):
        ps = []
        for i, end in enumerate(("verified", "verified", "reverted", "applied")):
            p = self.auto(target=f"t{i}")
            self.ctx.set_cfg("auto_max_applies_per_week", 10)
            self.ctx.set_cfg("auto_max_in_flight", 10)
            self.walk(p, "accepted", "experiment", "applied")
            if end == "verified":
                self.walk(p, "verified")
            elif end == "reverted":
                self.walk(p, "verify_failed", "reverted")
            ps.append(p)
        h = gates.hit_rate(gates.load_proposals(self.ctx))
        self.assertEqual((h["applied"], h["verified"], h["reverted"], h["in_flight"]), (4, 2, 1, 1))
        self.assertAlmostEqual(h["rate"], 0.5)
        self.assertEqual(h["unmeasured"], 0)
        self.assertAlmostEqual(h["measured_rate"], 0.5)

    def test_hit_rate_does_not_count_an_unmeasured_verification_as_measured(self):
        # A change verified only because either side had too few sessions (experiment_judged) frees the slot but is no evidence it held up.
        self.ctx.set_cfg("auto_max_applies_per_week", 10)
        self.ctx.set_cfg("auto_max_in_flight", 10)
        for i, result in enumerate(("not_worse", "experiment_judged")):
            p = self.auto(target=f"m{i}")
            self.walk(p, "accepted", "experiment", "applied")
            p["verification"] = {"result": result}
            gates.save_proposal(self.ctx, p)
            self.walk(p, "verified")
        h = gates.hit_rate(gates.load_proposals(self.ctx))
        self.assertEqual((h["applied"], h["verified"], h["unmeasured"]), (2, 2, 1))
        self.assertAlmostEqual(h["rate"], 1.0)
        self.assertAlmostEqual(h["measured_rate"], 0.5)


DRAFT = {"rung": "rule_line", "target_file": "~/.agents/skills/foo/SKILL.md", "change": "Add a line:  Check the Ledger first.", "expected_effect": "x", "rollback": "y"}


class Ledger(Env):
    def test_fingerprint_normalises_the_change(self):
        a = self.auto(draft=DRAFT)
        b = self.auto(target="other", draft=dict(DRAFT, change="  add a line: check   the ledger FIRST. "))
        c = self.auto(target="third", draft=dict(DRAFT, change="Add a line: something else"))
        d = self.auto(target="fourth", draft=dict(DRAFT, rung="delete_or_simplify"))
        e = self.auto(target="fifth", draft=dict(DRAFT, target_file="~/.agents/skills/bar/SKILL.md"))
        self.assertEqual(gates.fingerprint_of(a), gates.fingerprint_of(b))
        self.assertEqual(len({gates.fingerprint_of(x) for x in (a, c, d, e)}), 4)
        self.assertEqual(len(gates.fingerprint_of(a)), 16)

    def test_rows_for_rejected_experiment_and_reverted_only_once(self):
        a, b = self.auto(draft=DRAFT), self.auto(target="t2", draft=dict(DRAFT, change="another change"))
        self.walk(a, "accepted", "experiment")
        gates.record_experiment(self.ctx, a, {"id": "e", "verdict": "worse", "decision": "reject", "pass": {"diff": -0.2}, "pairs": 7, "spend_usd": 2.0})
        self.walk(a, "rejected_experiment")
        self.ctx.set_cfg("auto_max_in_flight", 3)
        self.walk(b, "accepted", "experiment", "applied", "verify_failed", "reverted")
        rows = gates.hyp_rows(self.ctx)
        self.assertEqual([(r["proposal"], r["state"]) for r in rows], [(a["id"], "rejected_experiment"), (b["id"], "reverted")])
        r = rows[0]
        self.assertEqual((r["fingerprint"], r["candidate"], r["rung"], r["evidence_count"]), (gates.fingerprint_of(a), "PATTERN:retry:A|e1", "rule_line", 4))
        self.assertEqual((r["numbers"]["exp_diff"], r["numbers"]["exp_verdict"]), (-0.2, "worse"))
        self.assertFalse(gates.hyp_record(self.ctx, a, "rejected_experiment", "again"))  # idempotent
        self.assertEqual(len(gates.hyp_rows(self.ctx)), 2)

    def test_ceo_rejection_of_a_drafted_change_is_recorded_but_not_of_an_undrafted_one(self):
        p = gates.new_proposal(self.ctx, "UPDATE", "foo", {"k": 4}, code="SKILL_MISS", fingerprint="skill:foo")
        p["draft"] = DRAFT
        gates.decide(self.ctx, p, "no", "owner", "not now")
        q = gates.new_proposal(self.ctx, "UPDATE", "bar", {"k": 4}, code="SKILL_MISS", fingerprint="skill:bar")
        gates.decide(self.ctx, q, "no", "owner")
        self.assertEqual([(r["proposal"], r["state"], r["reason"]) for r in gates.hyp_rows(self.ctx)], [(p["id"], "rejected", "not now")])

    def test_blocked_for_90_days_unless_the_evidence_doubled(self):
        a = self.auto(k=4, draft=DRAFT)
        self.walk(a, "accepted", "experiment", "rejected_experiment")
        same = self.auto(target="retry:A|e1", k=4, draft=DRAFT)
        self.assertTrue(gates.hyp_blocked(self.ctx, same))
        self.assertTrue(gates.hyp_blocked(self.ctx, self.auto(target="retry:A|e1", k=7, draft=DRAFT)))  # 7 < 2 x 4
        self.assertFalse(gates.hyp_blocked(self.ctx, self.auto(target="retry:A|e1", k=8, draft=DRAFT)))  # doubled
        self.assertTrue(gates.hyp_blocked(self.ctx, self.auto(target="elsewhere", k=4, draft=dict(DRAFT))))  # same change fingerprint, other target
        self.assertTrue(gates.hyp_blocked(self.ctx, candidate="PATTERN:retry:A|e1", evidence=4))  # same candidate, other change text
        self.assertFalse(gates.hyp_blocked(self.ctx, self.auto(target="unrelated", k=4, draft=dict(DRAFT, change="a different change"))))
        self.ctx.now = NOW + dt.timedelta(days=89)
        self.assertTrue(gates.hyp_blocked(self.ctx, same))
        self.ctx.now = NOW + dt.timedelta(days=91)
        self.assertFalse(gates.hyp_blocked(self.ctx, same))

    def test_a_second_failure_raises_the_bar_again(self):
        a = self.auto(k=4, draft=DRAFT)
        self.walk(a, "accepted", "experiment", "rejected_experiment")
        b = self.auto(target="retry:A|e1", k=8, draft=DRAFT)
        self.assertFalse(gates.hyp_blocked(self.ctx, b))
        self.walk(b, "accepted", "experiment", "rejected_experiment")
        self.assertTrue(gates.hyp_blocked(self.ctx, self.auto(target="retry:A|e1", k=12, draft=DRAFT)))  # needs 16 now
        self.assertFalse(gates.hyp_blocked(self.ctx, self.auto(target="retry:A|e1", k=16, draft=DRAFT)))


class SyncUsesTheLedger(unittest.TestCase):
    """A1.8/R7: the ledger blocks by the fingerprint of the change, not by the candidate. After a rejected experiment sync() may open the
    candidate again (a different change is allowed); the same change is stopped when it is accepted."""

    def test_rejected_experiment_candidate_may_return_but_the_same_change_is_blocked(self):
        from test_gates import Proposals
        h = Proposals("setUp")
        h.setUp()
        ctx, reg = h.ctx, h.reg
        os.environ.pop("AUDITOR_EXECUTOR", None)
        cs, obs = h.feed(["retry:A|e1"])
        (p,), _, _ = gates.sync(ctx, reg, cs, obs, {}, [])
        p["route"], p["draft"], p["fence"] = "auto", dict(DRAFT), dict(VERDICT)
        gates.save_proposal(ctx, p)
        for s, by in (("accepted", "policy"), ("experiment", "executor"), ("rejected_experiment", "executor")):
            gates.auto_transition(ctx, p, s, by=by, diff_sha256=H1)
        ctx.now = NOW + dt.timedelta(days=20)  # past the 14-day gap
        again = [x for x in gates.sync(ctx, reg, cs, obs, {}, [])[0] if x["kind"] != "HEALTH"]
        self.assertEqual([x["kind"] for x in again], ["PATTERN"])  # not blocked by the candidate key
        q = again[0]
        q["route"], q["draft"], q["fence"] = "auto", dict(DRAFT), dict(VERDICT)
        gates.save_proposal(ctx, q)
        self.assertEqual(gates.auto_accept(ctx, q, H1), (False, "in the hypothesis ledger"))  # same change
        q["draft"] = dict(DRAFT, change="a different rule line")
        gates.save_proposal(ctx, q)
        self.assertEqual(gates.auto_accept(ctx, q, H1), (True, None))


if __name__ == "__main__":
    unittest.main()
