"""Amendment A1.7 (self-authority), A1.8 (binding, atomic limits, reconciliation, ledger) and the gate findings of the exhaustive verification.
Synthetic data only; every test builds its own data dir."""
import contextlib
import copy
import datetime as dt
import io
import json
import os
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_fence import Fx, edit, sha as sha256_of, SKILL  # noqa: E402
from test_gates import NOW  # noqa: E402
from test_loop import DRAFT, H1, VERDICT, Env  # noqa: E402

import auditor  # noqa: E402
import card  # noqa: E402
import core  # noqa: E402
import gates  # noqa: E402
import guard  # noqa: E402


class Cli(Env):
    def cli(self, *argv, executor=False):
        os.environ["AUDITOR_DATA"] = str(self.ctx.data)
        if executor:
            os.environ["AUDITOR_EXECUTOR"] = "1"
        err = io.StringIO()
        try:
            with contextlib.redirect_stdout(io.StringIO()) as out, contextlib.redirect_stderr(err):
                code = auditor.main(list(argv))
        finally:
            os.environ.pop("AUDITOR_DATA", None)
            os.environ.pop("AUDITOR_EXECUTOR", None)
        return code, out.getvalue(), err.getvalue()


class SelfAuthority(Cli):
    """A1.7: under AUDITOR_EXECUTOR=1 nothing that widens authority, budget or a decision rule is accepted."""

    def test_resume_is_refused_for_an_executor_run(self):
        self.ctx.p("PAUSED").write_text("x\n")
        code, _, err = self.cli("resume", executor=True)
        self.assertEqual(code, 2)
        self.assertIn("refused under AUDITOR_EXECUTOR=1", err)
        self.assertTrue(self.ctx.p("PAUSED").exists())
        self.assertEqual(self.cli("resume")[0], 0)
        self.assertFalse(self.ctx.p("PAUSED").exists())
        self.assertEqual(self.cli("pause", executor=True)[0], 0)  # narrowing is allowed
        self.assertTrue(self.ctx.p("PAUSED").exists())

    def test_decide_is_refused_for_an_executor_run(self):
        p = gates.new_proposal(self.ctx, "PATTERN", "t", {"k": 4}, code="RETRY_SAME", fingerprint="t")
        code, _, err = self.cli("decide", p["id"], "yes", executor=True)
        self.assertEqual(code, 2)
        self.assertIn("refused under AUDITOR_EXECUTOR=1", err)
        self.assertEqual(gates.load_proposals(self.ctx)[p["id"]]["state"], "pending")
        os.environ["AUDITOR_EXECUTOR"] = "1"
        for d in ("yes", "no", "reject", "later"):
            with self.assertRaises(core.PolicyRefused, msg=d):
                gates.decide(self.ctx, p, d, "owner")
        os.environ.pop("AUDITOR_EXECUTOR")
        self.assertEqual(self.cli("decide", p["id"], "yes")[0], 0)

    def test_config_keys_are_refused_for_an_executor_run_and_the_file_is_untouched(self):
        before = self.ctx.p("config.json").read_bytes()
        for k, v in (("reject_days", "0"), ("loop_purposes", "[]"), ("verify_days", "0"), ("verify_min_cycles", "0"), ("labeller_usd_per_day", "1000"),
                     ("call_budget_usd", "99"), ("drafter_usd_per_call", "50"), ("max_open", "999"), ("card_max_chars", "0"), ("autonomy", '"fence"'),
                     ("auto_max_in_flight", "9"), ("loop_usd_per_week", "999")):
            with self.subTest(k):
                self.assertEqual(self.cli("config", k, v, executor=True)[0], 2)
        self.assertEqual(self.ctx.p("config.json").read_bytes(), before)
        self.assertEqual(self.cli("config", "autonomy", '"propose"', executor=True)[0], 0)
        self.assertEqual(self.ctx.policy()["autonomy"], "propose")

    def test_an_executor_value_must_be_exactly_one(self):
        for val, refused in (("1", True), ("true", False), ("yes", False), (" 1", False), ("1 ", False), ("0", False), ("", False)):
            os.environ["AUDITOR_EXECUTOR"] = val
            try:
                try:
                    self.ctx.set_cfg("auto_max_in_flight", 9)
                    got = False
                except core.PolicyRefused:
                    got = True
            finally:
                os.environ.pop("AUDITOR_EXECUTOR")
            self.assertEqual(got, refused, repr(val))
            self.ctx.set_cfg("auto_max_in_flight", 1)

    def test_policy_is_read_from_disk_under_a_lock_not_from_memory(self):
        self.ctx.cfg["auto_max_in_flight"] = 50  # tampering with the in-memory copy
        self.ctx.cfg["autonomy"] = "fence"
        self.assertEqual(gates.auto_capacity(self.ctx)["max_in_flight"], 1)
        other = core.Ctx(self.ctx.data, now=NOW)  # a person at another terminal changes the file: the first ctx sees it at once
        other.set_cfg("autonomy", "propose")
        self.assertEqual(self.ctx.policy()["autonomy"], "propose")
        self.assertEqual(gates.auto_capacity(self.ctx)["reason"], "autonomy is propose")
        with self.ctx.cfg_lock(shared=True):
            self.assertEqual(self.ctx.policy()["autonomy"], "propose")  # a shared lock does not block a reader

    def test_an_unreadable_config_reads_as_propose_and_is_not_rewritten(self):
        for label, raw in (("corrupt", b"{not json"), ("empty", b""), ("truncated", b'{"autonomy": "fence"'), ("not an object", b"[1, 2]"),
                           ("binary", b"\xff\xfe\x00")):
            with self.subTest(label):
                self.ctx.p("config.json").write_bytes(raw)
                c = core.Ctx(self.ctx.data, now=NOW)
                self.assertEqual(self.ctx.p("config.json").read_bytes(), raw)
                self.assertEqual(c.policy()["autonomy"], "propose")
                self.assertEqual(c.cfg["autonomy"], "propose")
                self.assertEqual(gates.auto_capacity(c)["reason"], "autonomy is propose")
                self.assertFalse(c.save_cfg())
                self.assertEqual(self.ctx.p("config.json").read_bytes(), raw)
                self.assertEqual(core.Ctx(self.ctx.data, now=NOW).policy()["autonomy"], "propose")
        c.set_cfg("autonomy", "fence")  # a person repairing it
        self.assertEqual(core.Ctx(self.ctx.data, now=NOW).policy()["autonomy"], "fence")

    def test_a_missing_config_file_reads_as_propose_until_a_person_writes_one(self):
        self.ctx.p("config.json").unlink()
        self.assertEqual(self.ctx.policy()["autonomy"], "propose")

    def test_a_person_set_propose_survives_a_config_without_a_salt(self):
        self.ctx.p("config.json").write_text(json.dumps({"autonomy": "propose"}))
        c = core.Ctx(self.ctx.data, now=NOW)
        self.assertEqual(json.loads(self.ctx.p("config.json").read_text()).get("autonomy"), "propose")
        self.assertEqual(c.policy()["autonomy"], "propose")

    def test_pause_and_propose_block_the_spending_edges_of_the_executor(self):
        for cond in ("paused", "propose"):
            with self.subTest(cond):
                p = self.auto(target=f"t-{cond}")
                self.walk(p, "accepted")
                if cond == "paused":
                    self.ctx.p("PAUSED").write_text("x\n")
                else:
                    self.ctx.set_cfg("autonomy", "propose")
                with self.assertRaises(gates.StateError):
                    self.walk(p, "experiment")
                self.assertEqual(gates.load_proposals(self.ctx)[p["id"]]["state"], "accepted")
                if cond == "paused":
                    self.ctx.p("PAUSED").unlink()
                else:
                    self.ctx.set_cfg("autonomy", "fence")
                self.walk(p, "experiment")
                if cond == "paused":
                    self.ctx.p("PAUSED").write_text("x\n")
                else:
                    self.ctx.set_cfg("autonomy", "propose")
                with self.assertRaises(gates.StateError):
                    gates.mark_applied(self.ctx, p, [], [], diff_sha256=H1)
                self.assertEqual(gates.load_proposals(self.ctx)[p["id"]]["state"], "experiment")
                # narrowing edges stay open: backing out and recording a rejection
                gates.auto_transition(self.ctx, p, "accepted", "back out", by="executor")
                if cond == "paused":
                    self.ctx.p("PAUSED").unlink()
                else:
                    self.ctx.set_cfg("autonomy", "fence")
                self.walk(p, "experiment", "rejected_experiment")

    def test_a_revert_stays_possible_under_pause_and_propose(self):
        p = self.auto()
        self.walk(p, "accepted", "experiment", "applied", "verify_failed")
        self.ctx.p("PAUSED").write_text("x\n")
        self.ctx.set_cfg("autonomy", "propose")
        self.walk(p, "reverted")
        self.assertEqual(p["state"], "reverted")


class Binding(Env):
    """A1.8: accept, experiment and apply each need a stored verdict with inside = true whose diff_sha256 equals the diff in hand."""

    def test_accept_needs_the_verdict_and_the_digest(self):
        p = self.auto()
        self.assertFalse(gates.auto_accept(self.ctx, p)[0])  # no digest in hand
        self.assertIn("not the one", gates.auto_accept(self.ctx, p, "0" * 64)[1])
        self.assertEqual(p["state"], "pending")
        q = self.auto(target="t2")
        q["fence"]["inside"] = False  # a hand-edited verdict
        gates.save_proposal(self.ctx, q)
        self.assertIn("no stored fence verdict", gates.auto_accept(self.ctx, q, H1)[1])
        r = self.auto(target="t3")
        r.pop("fence")
        gates.save_proposal(self.ctx, r)
        self.assertIn("no stored fence verdict", gates.auto_accept(self.ctx, r, H1)[1])
        for i, bad in enumerate((None, 1, "inside", {"inside": 1, "diff_sha256": H1})):
            s = self.auto(target=f"t-bad{i}")
            s["fence"] = bad
            gates.save_proposal(self.ctx, s)
            self.assertFalse(gates.auto_accept(self.ctx, s, H1)[0])
        self.assertEqual(gates.auto_accept(self.ctx, p, H1), (True, None))

    def test_the_other_bound_edges_need_them_too(self):
        p = self.auto()
        with self.assertRaises(gates.StateError):
            gates.auto_transition(self.ctx, p, "accepted", by="policy")
        gates.auto_transition(self.ctx, p, "accepted", by="policy", diff_sha256=H1)
        with self.assertRaises(gates.StateError):
            gates.auto_transition(self.ctx, p, "experiment", by="executor")
        with self.assertRaises(gates.StateError):
            gates.auto_transition(self.ctx, p, "experiment", by="executor", diff_sha256="1" * 64)
        gates.auto_transition(self.ctx, p, "experiment", by="executor", diff_sha256=H1)
        with self.assertRaises(gates.StateError):
            gates.mark_applied(self.ctx, p, [], [])
        with self.assertRaises(gates.StateError):
            gates.mark_applied(self.ctx, p, [], [], diff_sha256="1" * 64)
        self.assertEqual(gates.load_proposals(self.ctx)[p["id"]]["state"], "experiment")
        self.assertIsNone(p["applied_ts"])
        gates.mark_applied(self.ctx, p, [], [], diff_sha256=H1)
        self.assertEqual(p["state"], "applied")

    def test_a_hand_made_experiment_without_a_verdict_cannot_be_applied(self):
        p = self.auto()
        p.pop("fence")
        p["state"] = "experiment"
        gates.save_proposal(self.ctx, p)
        with self.assertRaises(gates.StateError):
            gates.mark_applied(self.ctx, p, [], [], diff_sha256=H1)
        self.assertEqual(gates.load_proposals(self.ctx)[p["id"]]["state"], "experiment")

    def test_applied_is_reachable_only_through_mark_applied(self):
        p = self.auto()
        self.walk(p, "accepted", "experiment")
        for call in (lambda: gates.auto_transition(self.ctx, p, "applied", "x", by="executor", diff_sha256=H1),
                     lambda: gates.transition(self.ctx, p, "applied", "x", by="executor", diff_sha256=H1),
                     lambda: gates.transition(self.ctx, p, "applied", "x", by="executor")):
            with self.assertRaises(gates.StateError) as cm:
                call()
            self.assertIn("mark_applied", str(cm.exception))
        self.assertEqual(gates.load_proposals(self.ctx)[p["id"]]["state"], "experiment")
        self.assertIsNone(p["applied_ts"])
        self.assertIsNone(p["baseline"])
        gates.mark_applied(self.ctx, p, [], [], "ok", diff_sha256=H1)
        self.assertTrue(p["applied_ts"])
        self.assertTrue(p["baseline"] is None or p["baseline"]["frozen"])

    def test_a_refused_mark_applied_leaves_the_copy_as_it_was(self):
        p = self.auto()
        self.walk(p, "accepted", "experiment")
        self.ctx.p("PAUSED").write_text("x\n")
        with self.assertRaises(gates.StateError):
            gates.mark_applied(self.ctx, p, [], [], "note", diff_sha256=H1)
        self.assertEqual((p["state"], p["applied_ts"], p["baseline"], p["note"]), ("experiment", None, None, None))

    def test_a_stale_copy_cannot_move_a_proposal(self):
        p = self.auto()
        stale = copy.deepcopy(p)
        self.walk(p, "accepted")
        with self.assertRaises(gates.StateError) as cm:
            gates.transition(self.ctx, stale, "accepted", by="policy", diff_sha256=H1)
        self.assertIn("stale", str(cm.exception))
        with self.assertRaises(gates.StateError):
            gates.auto_transition(self.ctx, stale, "accepted", by="policy", diff_sha256=H1)  # re-read: accepted -> accepted is not an edge
        self.assertEqual(len([h for h in gates.load_proposals(self.ctx)[p["id"]]["history"] if h["state"] == "accepted"]), 1)

    def test_route_proposal_stores_the_digest_and_the_before_hashes(self):
        fx = Fx()
        d = fx.diff(".agents/skills/foo/SKILL.md", edit(SKILL, 10, 1, ["rule changed"]))
        p = gates.new_proposal(self.ctx, "UPDATE", "foo", {"k": 4}, code="SKILL_MISS", fingerprint="skill:foo")
        r = gates.route_proposal(self.ctx, p, d, fx.home, home=fx.home)
        v = gates.load_proposals(self.ctx)[p["id"]]["fence"]
        self.assertEqual((p["route"], v["inside"], v["diff_sha256"]), ("auto", True, sha256_of(d)))
        self.assertEqual(v["before"], r["before"])
        self.assertEqual(set(v["before"]), {"~/.agents/skills/foo/SKILL.md"})
        guard.check("proposal", p)
        self.assertFalse(gates.auto_accept(self.ctx, p, sha256_of(d + " "))[0])
        self.assertEqual(gates.auto_accept(self.ctx, p, sha256_of(d)), (True, None))

    def test_a_proposal_already_asked_on_the_card_is_never_rerouted_to_auto(self):
        fx = Fx()
        d = fx.diff(".agents/skills/foo/SKILL.md", edit(SKILL, 10, 1, ["rule changed"]))
        p = gates.new_proposal(self.ctx, "UPDATE", "foo", {"k": 4}, code="SKILL_MISS", fingerprint="skill:foo")
        gates.asked(self.ctx, p)
        r = gates.route_proposal(self.ctx, p, d, fx.home, home=fx.home)
        self.assertEqual((p["route"], r["route"], r["inside"]), ("ceo", "ceo", True))
        self.assertIn("already asked", " ".join(p["fence"]["reasons"]))
        q = gates.new_proposal(self.ctx, "UPDATE", "bar", {"k": 4}, code="SKILL_MISS", fingerprint="skill:bar")
        q["route"] = "ceo"
        gates.route_proposal(self.ctx, q, d, fx.home, home=fx.home)
        self.assertEqual(q["route"], "auto")  # never asked: it may still go to auto

    def test_a_ceo_route_proposal_cannot_be_accepted_by_policy(self):
        p = gates.new_proposal(self.ctx, "PATTERN", "x", {"k": 4})
        p["fence"] = dict(VERDICT)
        self.assertEqual(gates.auto_accept(self.ctx, p, H1), (False, "not a pending auto proposal"))


class Reconcile(Env):
    def test_a_crash_between_the_state_write_and_the_ledger_row_is_repaired(self):
        p = self.auto(draft=DRAFT)
        self.walk(p, "accepted", "experiment")
        with mock.patch.object(gates, "append_rows", side_effect=RuntimeError("crash")):
            with self.assertRaises(RuntimeError):
                gates.auto_transition(self.ctx, p, "rejected_experiment", "no effect", by="executor")
        self.assertEqual(gates.load_proposals(self.ctx)[p["id"]]["state"], "rejected_experiment")
        self.assertEqual(gates.hyp_rows(self.ctx), [])
        self.assertEqual(gates.hyp_reconcile(self.ctx), [p["id"]])
        rows = gates.hyp_rows(self.ctx)
        self.assertEqual([(r["proposal"], r["state"], r["fingerprint"]) for r in rows], [(p["id"], "rejected_experiment", gates.fingerprint_of(p))])
        self.assertEqual(gates.hyp_reconcile(self.ctx), [])  # idempotent
        self.assertTrue(gates.hyp_blocked(self.ctx, self.auto(target="again", draft=DRAFT)))

    def test_reverted_and_ceo_rejected_drafts_are_reconciled_too(self):
        a = self.auto(draft=DRAFT)
        self.walk(a, "accepted", "experiment", "applied", "verify_failed")
        with mock.patch.object(gates, "append_rows", side_effect=RuntimeError("crash")):
            with self.assertRaises(RuntimeError):
                gates.auto_transition(self.ctx, a, "reverted", "reverted", by="executor")
        b = gates.new_proposal(self.ctx, "UPDATE", "foo", {"k": 4}, code="SKILL_MISS", fingerprint="skill:foo")
        b["draft"] = dict(DRAFT, change="another")
        gates.save_proposal(self.ctx, b)
        with mock.patch.object(gates, "append_rows", side_effect=RuntimeError("crash")):
            with self.assertRaises(RuntimeError):
                gates.decide(self.ctx, b, "no", "owner", "nope")
        self.assertEqual(sorted(gates.hyp_reconcile(self.ctx)), sorted([a["id"], b["id"]]))
        self.assertEqual(sorted((r["proposal"], r["state"]) for r in gates.hyp_rows(self.ctx)), sorted([(a["id"], "reverted"), (b["id"], "rejected")]))

    def test_sync_runs_the_reconciliation_and_raises_a_health_item_for_a_bad_ledger(self):
        from test_gates import Proposals
        h = Proposals("setUp")
        h.setUp()
        ctx, reg = h.ctx, h.reg
        with mock.patch.object(gates, "hyp_reconcile", wraps=gates.hyp_reconcile) as spy:
            gates.sync(ctx, reg, [], [], {}, [])
        self.assertEqual(spy.call_count, 1)
        ctx.p("hypotheses.jsonl").write_text('{"ts": "2026-11-20T00:00:00Z", "fingerprint": "ab", "evidence_count": 4}\n{"ts": "2026-11')
        gates.sync(ctx, reg, [], [], {}, [])
        items = [x for x in gates.load_proposals(ctx).values() if x["kind"] == "HEALTH" and x["target"] == "hypotheses_ledger"]
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["numbers"]["bad"], 1)
        ctx.p("hypotheses.jsonl").write_text("")  # repaired: the condition clears
        gates.sync(ctx, reg, [], [], {}, [])
        self.assertEqual(gates.load_proposals(ctx)[items[0]["id"]]["state"], "resolved")


class Ledger(Env):
    def rejected(self, change=DRAFT["change"], k=4, **kw):
        p = self.auto(k=k, draft=dict(DRAFT, change=change))
        self.walk(p, "accepted", "experiment", "rejected_experiment")
        return p

    def test_the_fingerprint_ignores_case_space_punctuation_and_dash_variants(self):
        base = "Add: verify the diff before applying it."
        a = self.auto(draft=dict(DRAFT, change=base))
        for label, var in (("case and space", "add:  VERIFY the diff   before applying it."), ("no stop", "Add: verify the diff before applying it"),
                           ("newline", "Add: verify the diff before applying it.\n"), ("hyphen", "Add - verify the diff before applying it."),
                           ("en dash", "Add – verify the diff before applying it."), ("em dash", "Add — verify the diff before applying it."),
                           ("quotes", "“Add”: verify the diff before applying it!"), ("tabs", "Add:\tverify\tthe diff before applying it."),
                           ("full width", "Add： verify the diff before applying it。"), ("underscores", "add_verify_the_diff_before_applying_it")):
            with self.subTest(label):
                b = self.auto(target=f"x-{label}", draft=dict(DRAFT, change=var))
                self.assertEqual(gates.fingerprint_of(a), gates.fingerprint_of(b))
        for label, var in (("other word", "Add: verify the diff before applying that."), ("order", "Add: the diff verify before applying it."),
                           ("extra word", "Add: verify the diff before applying it now.")):
            with self.subTest(label):
                self.assertNotEqual(gates.fingerprint_of(a), gates.fingerprint_of(self.auto(target=f"y-{label}", draft=dict(DRAFT, change=var))))
        c = self.auto(target="z", draft=dict(DRAFT, change=base, target_file=str(core.HOME / ".agents/skills/foo/SKILL.md")))
        self.assertEqual(gates.fingerprint_of(a), gates.fingerprint_of(c))  # the same file under its absolute spelling

    def test_a_rewording_is_blocked_by_the_fingerprint_alone(self):
        self.rejected("Add: verify the diff before applying it.")
        other = gates.new_proposal(self.ctx, "UPDATE", "another:target", {"k": 4}, code="SKILL_MISS", fingerprint="skill:another")
        other["draft"] = dict(DRAFT, change="add -- VERIFY the diff before applying it")
        self.assertTrue(gates.hyp_blocked(self.ctx, other))

    def test_a_different_change_on_the_same_candidate_is_not_blocked(self):
        self.rejected("Add: verify the diff before applying it.")
        q = self.auto(target="retry:A|e1", draft=dict(DRAFT, change="totally different", target_file="~/.agents/skills/y/SKILL.md", rung="skill"))
        self.assertFalse(gates.hyp_blocked(self.ctx, q))

    def test_the_window_is_ninety_days(self):
        self.rejected()
        q = self.auto(target="again", draft=DRAFT)
        for days, want in ((89.5, True), (90, True), (90.5, False)):
            self.ctx.now = NOW + dt.timedelta(days=days)
            self.assertEqual(gates.hyp_blocked(self.ctx, q), want, days)
        self.ctx.now = NOW + dt.timedelta(days=89.5)
        self.assertTrue(gates.hyp_blocked(self.ctx, candidate="PATTERN:retry:A|e1", evidence=4))

    def test_a_row_with_no_evidence_still_needs_some_evidence_to_unblock(self):
        self.rejected(k=0)
        q = self.auto(target="again", k=1, draft=DRAFT)
        self.assertTrue(gates.hyp_blocked(self.ctx, q))
        self.assertFalse(gates.hyp_blocked(self.ctx, self.auto(target="again2", k=2, draft=DRAFT)))

    def test_a_tampered_row_fails_closed(self):
        self.rejected()
        with open(self.ctx.p("hypotheses.jsonl"), "a") as f:
            f.write('{"ts": "2026-11-20T00:00:00Z", "fingerprint": "zz", "candidate": "PATTERN:retry:A|e1", "evidence_count": "5"}\n')
        st = gates.hyp_status(self.ctx)
        self.assertEqual((st["ok"], st["bad"], len(st["rows"])), (False, 1, 1))
        self.assertTrue(gates.hyp_blocked(self.ctx, self.auto(target="unrelated", k=100, draft=dict(DRAFT, change="never seen before"))))

    def test_a_truncated_ledger_blocks_every_accept_and_raises_health(self):
        self.rejected()
        raw = self.ctx.p("hypotheses.jsonl").read_text()
        self.ctx.p("hypotheses.jsonl").write_text(raw[: len(raw) // 2])
        q = self.auto(target="fresh", draft=dict(DRAFT, change="brand new"))
        self.assertTrue(gates.hyp_blocked(self.ctx, q))
        self.assertEqual(gates.auto_accept(self.ctx, q, H1), (False, "in the hypothesis ledger"))
        items = gates.health_items(self.ctx, {}, gates.state(self.ctx))
        self.assertIn("hypotheses_ledger", [t for t, _, _ in items])
        self.ctx.p("hypotheses.jsonl").write_bytes(b"\xff\xfe not text")
        self.assertFalse(gates.hyp_status(self.ctx)["ok"])
        self.ctx.p("hypotheses.jsonl").write_text("")
        self.assertEqual(gates.auto_accept(self.ctx, q, H1), (True, None))
        self.assertNotIn("hypotheses_ledger", [t for t, _, _ in gates.health_items(self.ctx, {}, gates.state(self.ctx))])


class AutoRetire(Env):
    def test_a_failed_auto_retire_never_asks_the_ceo(self):
        p = gates.new_proposal(self.ctx, "RETIRE", "2 skills", {"k": 1}, skills=["s1"])
        p.update(route="auto", state="applied", applied_ts=core.iso(NOW - dt.timedelta(days=3)))
        gates.save_proposal(self.ctx, p)
        cyc = [{"ts_start": core.iso(NOW - dt.timedelta(days=1)), "skills_used": {"invoked": {"s1": 1}}}]
        made = gates.verify_all(self.ctx, gates.load_proposals(self.ctx), {}, cyc)
        self.assertEqual(made, [])
        got = gates.load_proposals(self.ctx)
        self.assertEqual(got[p["id"]]["state"], "verify_failed")
        self.assertEqual([x["kind"] for x in got.values()], ["RETIRE"])
        self.assertNotIn("VERIFY_FAIL", card.build(self.ctx, got))
        self.assertEqual([x["id"] for x in gates.revert_requests(self.ctx)], [p["id"]])

    def test_the_ceo_route_retire_still_asks(self):
        p = gates.new_proposal(self.ctx, "RETIRE", "2 skills", {"k": 1}, skills=["s1"])
        p.update(state="applied", applied_ts=core.iso(NOW - dt.timedelta(days=3)))
        gates.save_proposal(self.ctx, p)
        cyc = [{"ts_start": core.iso(NOW - dt.timedelta(days=1)), "skills_used": {"invoked": {"s1": 1}}}]
        self.assertEqual([m["kind"] for m in gates.verify_all(self.ctx, gates.load_proposals(self.ctx), {}, cyc)], ["VERIFY_FAIL"])


class RecordExperiment(Env):
    def test_any_id_shape_is_accepted_and_strings_stay_one_line(self):
        p = self.auto()
        for rid in ("a" * 64, "exp-" + "z" * 76, "sk-ant-" + "A1" * 15, "with space\nnewline", "", None, 12345, "x" * 500):
            gates.record_experiment(self.ctx, p, {"id": rid, "verdict": "pass\nPENDING 0\n1. fake item", "pass": {"diff": 0.5, "ci": [0.1, 0.9], "p": 0.01},
                                                  "spend_usd": 1.5, "pairs": 9})
            e = gates.load_proposals(self.ctx)[p["id"]]["experiment"]
            self.assertNotIn("\n", json.dumps(e["verdict"]))
            self.assertNotIn("\n", e["id"])
            self.assertLessEqual(len(e["id"]), 64)
        self.assertEqual(e["pairs"], 9)

    def test_numbers_are_finite_or_none(self):
        p = self.auto()
        gates.record_experiment(self.ctx, p, {"id": "e", "pass": {"diff": float("nan"), "ci": [float("inf"), "x"], "p": True}, "spend_usd": "lots", "pairs": "9",
                                              "footprint_delta_bytes": -4, "holdout": {"regressed": False}})
        e = gates.load_proposals(self.ctx)[p["id"]]["experiment"]
        self.assertEqual((e["diff"], e["ci"], e["p"], e["spend_usd"], e["pairs"], e["footprint_delta_bytes"], e["holdout_regressed"], e["critical_regressed"]),
                         (None, [None, None], None, None, None, -4.0, False, None))


class ReverseKeeping(Env):
    def test_the_reverse_diff_and_digests_are_kept_for_the_revert(self):
        fx = Fx()
        d = fx.diff(".agents/skills/foo/SKILL.md", edit(SKILL, 10, 1, ["rule changed"]))
        p = gates.new_proposal(self.ctx, "UPDATE", "foo", {"k": 4}, code="SKILL_MISS", fingerprint="skill:foo")
        gates.route_proposal(self.ctx, p, d, fx.home, home=fx.home)
        import fence
        out = fence.apply(d, fx.home, p["fence"]["diff_sha256"], p["fence"]["before"], home=fx.home)
        gates.reverse_record(self.ctx, p, out)
        guard.check("proposal", gates.load_proposals(self.ctx)[p["id"]])
        text, after, rsha = gates.revert_inputs(self.ctx, gates.load_proposals(self.ctx)[p["id"]])
        back = fence.revert(text, fx.home, after, home=fx.home, expect_reverse_sha256=rsha)
        self.assertEqual(back["after"], p["fence"]["before"])
        with self.assertRaises(gates.StateError):
            gates.revert_inputs(self.ctx, gates.new_proposal(self.ctx, "UPDATE", "x", {}))


class MutationKillers(Env):
    """Tests added for the survivors of the verifier's mutation run."""

    def test_apply_window_is_seven_days_not_six(self):
        self.ctx.set_cfg("auto_max_applies_per_week", 1)
        self.ctx.set_cfg("auto_max_in_flight", 5)
        old = self.auto(target="old")
        old.update(state="verified")
        old["history"].append({"ts": core.iso(NOW - dt.timedelta(days=6.5)), "state": "applied", "note": "x", "by": "executor"})
        gates.save_proposal(self.ctx, old)
        self.assertEqual(gates.auto_capacity(self.ctx)["applies_week"], 1)
        p = self.auto(target="new")
        self.walk(p, "accepted", "experiment")
        with self.assertRaises(gates.StateError):
            gates.mark_applied(self.ctx, p, [], [], diff_sha256=H1)
        old["history"][-1]["ts"] = core.iso(NOW - dt.timedelta(days=7.5))
        gates.save_proposal(self.ctx, old)
        self.assertEqual(gates.auto_capacity(self.ctx)["applies_week"], 0)
        gates.mark_applied(self.ctx, p, [], [], diff_sha256=H1)

    def test_the_card_never_asks_an_auto_proposal(self):
        a = self.auto(target="auto-one")
        c = gates.new_proposal(self.ctx, "PATTERN", "ceo-one", {"k": 5, "project_hashes": ["p"]}, code="RETRY_SAME", fingerprint="c1", rec="x")
        txt = card.build(self.ctx, gates.load_proposals(self.ctx))
        self.assertNotIn(a["id"], txt)
        self.assertIn(c["id"], txt)

    def test_yes_on_an_auto_proposal_raises_and_no_still_works(self):
        a = self.auto(target="auto-two")
        with self.assertRaises(gates.StateError) as cm:
            gates.decide(self.ctx, a, "yes", "owner")
        self.assertIn("auto route", str(cm.exception))
        self.assertEqual(gates.load_proposals(self.ctx)[a["id"]]["state"], "pending")
        gates.decide(self.ctx, a, "no", "owner", "nope")
        self.assertEqual(gates.load_proposals(self.ctx)[a["id"]]["state"], "rejected")

    def test_dot_components_are_named_as_such(self):
        import fence
        fx = Fx()
        d = fx.diff(".agents/skills/foo/SKILL.md", edit(SKILL, 10, 1, ["rule changed"]))
        for bad in ("./.agents/skills/foo/SKILL.md", ".agents/skills/./foo/SKILL.md", ".agents/skills/foo/../foo/SKILL.md", "../.agents/skills/foo/SKILL.md"):
            r = fence.check(d.replace(".agents/skills/foo/SKILL.md", bad), fx.home, home=fx.home)
            self.assertFalse(r["inside"], bad)
            self.assertIn("non-normal path", " ".join(r["reasons"]), bad)

    def test_a_file_swapped_for_a_symlink_after_the_stat_is_still_refused(self):
        """O_NOFOLLOW is the second line behind the lstat check (a swap between the two): the stat is made to lie that the file is regular."""
        import fence
        fx = Fx()
        d = fx.diff(".agents/skills/foo/SKILL.md", edit(SKILL, 10, 1, ["rule changed"]))
        target = Path(fx.home) / ".agents/skills/foo/SKILL.md"
        real = Path(fx.home) / ".agents/skills/foo/REAL.md"
        real.write_bytes(target.read_bytes())
        target.unlink()
        target.symlink_to("REAL.md")
        real_stat = os.stat

        def lying(path, *a, **k):
            if path == "SKILL.md" and k.get("follow_symlinks") is False:
                k["follow_symlinks"] = True
            return real_stat(path, *a, **k)
        with mock.patch.object(fence.os, "stat", lying):
            r = fence.check(d, fx.home, home=fx.home)
        self.assertFalse(r["inside"])
        self.assertEqual(real.read_bytes().count(b"rule changed"), 0)

    def test_resume_refusal_names_the_executor_gate_even_without_a_pause(self):
        os.environ["AUDITOR_EXECUTOR"] = "1"
        try:
            with self.assertRaises(core.PolicyRefused):
                auditor.resume(self.ctx)
        finally:
            os.environ.pop("AUDITOR_EXECUTOR")


if __name__ == "__main__":
    unittest.main()
