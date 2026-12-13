"""Statistics, G1/G2, proposal limits, RETIRE, usage, state machine, verification. Synthetic data only."""
import datetime as dt
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from fixtures import make_ctx  # noqa: E402

import core  # noqa: E402
import gates  # noqa: E402

NOW = dt.datetime(2026, 11, 25, 0, 0, 0, tzinfo=dt.timezone.utc)


def at(days):
    return core.iso(NOW - dt.timedelta(days=days))


def cyc(i, proj="p1", days=1, session=None, skills=None):
    return {"cycle_id": f"c{i}", "session": session or f"s{i}", "project_hash": proj, "ts_start": at(days), "rev": "r",
            "skills_used": skills or {"invoked": {}, "attributed_turns": {}, "read": {}}, "tool_calls": {}}


def ob(c, code="RETRY_SAME", fp="retry:Bash|e1", skill=None, source="detector", judge=0):
    return {"obs_id": f"{c['cycle_id']}-{code}-{fp}-{judge}", "cycle_id": c["cycle_id"], "session": c["session"], "rev": "r", "ts": c["ts_start"],
            "project_hash": c["project_hash"], "code": code, "fingerprint": fp, "source": source, "judge": judge, "shadow": False, "n": 1,
            "span_s": 30.0, "tokens_est": None, "evidence": {"from": 1, "to": 9}, "skill": skill, "avoidable": "yes"}


def population(n_extra=20, projects=("p1", "p2")):
    return [cyc(1000 + i, proj=projects[i % len(projects)], days=1 + i % 50, session=f"x{i}") for i in range(n_extra)]


def with_obs(specs, **kw):
    """specs: [(session, day, project)] -> (cycles incl. a filler population, obs)"""
    cs = [cyc(i, proj=p, days=d, session=s) for i, (s, d, p) in enumerate(specs)]
    return cs + population(), [ob(c, **kw) for c in cs]


class Stats(unittest.TestCase):
    def test_wilson_known_values(self):
        for k, n, lo, hi in ((3, 30, 0.035, 0.256), (5, 30, 0.073, 0.336)):
            _, l, h = core.wilson(k, n)
            self.assertAlmostEqual(l, lo, places=3)
            self.assertAlmostEqual(h, hi, places=3)
        self.assertAlmostEqual(core.wilson(3, 10)[1], 0.108, places=3)
        self.assertEqual(core.wilson(0, 0), (0.0, 0.0, 1.0))

    def test_kappa(self):
        self.assertAlmostEqual(core.kappa([1, 1, 0, 0], [1, 1, 0, 0]), 1.0)
        self.assertIsNone(core.kappa([0, 0], [0, 0]))  # no variation: undefined, never an unlock
        self.assertAlmostEqual(core.kappa([1, 0, 1, 0], [1, 0, 0, 1]), 0.0)


class G1(unittest.TestCase):
    def cands(self, specs, **kw):
        ctx = make_ctx(now=NOW)
        cs, obs = with_obs(specs, **kw)
        return gates.pattern_candidates(ctx, gates.eligible_obs(ctx, obs, {}), cs)

    def test_three_sessions_is_watch_only(self):
        c, w = self.cands([("a", 1, "p1"), ("b", 2, "p2"), ("c", 3, "p1")])
        self.assertEqual((len(c), len(w)), (0, 1))

    def test_four_sessions_three_days_two_projects_proposes(self):
        c, w = self.cands([("a", 1, "p1"), ("b", 2, "p2"), ("c", 3, "p1"), ("d", 3, "p2")])
        self.assertEqual((len(c), len(w)), (1, 0))
        self.assertEqual((c[0]["sessions"], c[0]["days"], c[0]["projects"], c[0]["k"]), (4, 3, 2, 4))
        self.assertGreater(c[0]["lo"], 0.02)

    def test_four_sessions_one_project_none(self):
        c, w = self.cands([("a", 1, "p1"), ("b", 2, "p1"), ("c", 3, "p1"), ("d", 4, "p1")])
        self.assertEqual((c, w), ([], []))

    def test_four_sessions_two_days_none(self):
        c, w = self.cands([("a", 1, "p1"), ("b", 1, "p2"), ("c", 2, "p1"), ("d", 2, "p2")])
        self.assertEqual((c, w), ([], []))

    def test_rate_floor_g2(self):
        ctx = make_ctx(now=NOW)
        cs, obs = with_obs([("a", 1, "p1"), ("b", 2, "p2"), ("c", 3, "p1"), ("d", 3, "p2")])
        cs += [cyc(5000 + i, proj="p1", days=1 + i % 50) for i in range(3000)]  # huge denominator: rate is tiny
        c, _ = gates.pattern_candidates(ctx, gates.eligible_obs(ctx, obs, {}), cs)
        self.assertEqual(c, [])

    def test_long_cycle_and_shadow_never_count(self):
        ctx = make_ctx(now=NOW)
        cs, obs = with_obs([("a", 1, "p1"), ("b", 2, "p2"), ("c", 3, "p1"), ("d", 3, "p2")], code="LONG_CYCLE", fp="long:active")
        self.assertEqual(gates.eligible_obs(ctx, obs, {}), [])
        cs, obs = with_obs([("a", 1, "p1"), ("b", 2, "p2"), ("c", 3, "p1"), ("d", 3, "p2")], code="CTX_REPEAT", fp="CTX_REPEAT", source="llm", judge=1)
        self.assertEqual(gates.eligible_obs(ctx, obs, {}), [])  # locked
        self.assertEqual(gates.eligible_obs(ctx, obs, {"unlocked": ["CTX_REPEAT"]}), [])  # unlocked but no second judge on these cycles
        j2 = [ob(cyc(i, days=1), code="CTX_REPEAT", fp="CTX_REPEAT", source="llm", judge=2) for i in range(4)]
        j2 = [dict(o, cycle_id=x["cycle_id"]) for o, x in zip(j2, obs)]
        self.assertEqual(len(gates.eligible_obs(ctx, obs + j2, {"unlocked": ["CTX_REPEAT"]})), 4)


class Proposals(unittest.TestCase):
    def setUp(self):
        self.ctx = make_ctx(now=NOW)
        self.reg = {"skills": {}, "agents": {}}

    def specs(self, n, fp):
        base = [("a", 1, "p1"), ("b", 2, "p2"), ("c", 3, "p1"), ("d", 3, "p2")]
        cs = [cyc(f"{fp}{i}", proj=p, days=d, session=f"{fp}-{s}") for i, (s, d, p) in enumerate(base)]
        return cs, [ob(c, fp=fp) for c in cs]

    def feed(self, fps, extra_cycles=()):
        cs, obs = [], []
        for fp in fps:
            a, b = self.specs(4, fp)
            cs += a
            obs += b
        cs += population() + list(extra_cycles)
        return cs, obs

    def test_one_pattern_open_and_queue(self):
        cs, obs = self.feed(["retry:A|e1", "retry:B|e1", "retry:C|e1"])
        new, queue, _ = gates.sync(self.ctx, self.reg, cs, obs, {}, [])
        self.assertEqual([p["kind"] for p in new], ["PATTERN"])
        self.assertEqual(len(queue), 2)
        # idempotent: the same data creates nothing more
        new2, queue2, _ = gates.sync(self.ctx, self.reg, cs, obs, {}, [])
        self.assertEqual((new2, len(queue2)), ([], 2))

    def test_one_new_pattern_per_14_days(self):
        cs, obs = self.feed(["retry:A|e1", "retry:B|e1"])
        (p,), _, _ = gates.sync(self.ctx, self.reg, cs, obs, {}, [])
        gates.decide(self.ctx, p, "no", "owner")
        self.ctx.now = NOW + dt.timedelta(days=5)
        self.assertEqual(gates.sync(self.ctx, self.reg, cs, obs, {}, [])[0], [])  # gap not elapsed
        self.ctx.now = NOW + dt.timedelta(days=15)
        new, _, _ = gates.sync(self.ctx, self.reg, cs, obs, {}, [])
        self.assertEqual(len(new), 1)
        self.assertNotEqual(new[0]["target"], p["target"])  # the rejected fingerprint stays blocked

    def test_rejected_fingerprint_90_days_unless_count_doubles(self):
        cs, obs = self.feed(["retry:A|e1"])
        (p,), _, _ = gates.sync(self.ctx, self.reg, cs, obs, {}, [])
        gates.decide(self.ctx, p, "reject", "main", "ladder")
        self.ctx.now = NOW + dt.timedelta(days=40)
        self.assertEqual(gates.sync(self.ctx, self.reg, cs, obs, {}, [])[0], [])
        # k doubles (4 -> 8 cycles, the 60-day window still covers the old ones)
        more = [cyc(f"m{i}", proj="p1" if i % 2 else "p2", days=-(30 + i), session=f"m{i}") for i in range(4)]
        obs2 = obs + [ob(c, fp="retry:A|e1") for c in more]
        self.assertEqual(len(gates.sync(self.ctx, self.reg, cs + more, obs2, {}, [])[0]), 1)
        # after 90 days with the same count it may come back
        ctx2 = make_ctx(now=NOW)
        (q,), _, _ = gates.sync(ctx2, self.reg, cs, obs, {}, [])
        gates.decide(ctx2, q, "no", "owner")
        ctx2.now = NOW + dt.timedelta(days=91)
        cs3 = [dict(c, ts_start=core.iso(ctx2.now - dt.timedelta(days=1 + i % 3))) for i, c in enumerate(cs)]
        obs3 = [dict(o, ts=c["ts_start"]) for o, c in zip(obs, cs3)]
        self.assertEqual([p["kind"] for p in gates.sync(ctx2, self.reg, cs3, obs3, {}, [])[0] if p["kind"] != "HEALTH"], ["PATTERN"])  # (HEALTH: no applied proposal in 90 d)

    def test_max_three_open_proposals(self):
        for k in ("UPDATE", "RETIRE", "VERIFY_FAIL"):  # counting kinds that sync does not auto-close
            gates.new_proposal(self.ctx, k, "t-" + k, {})
        cs, obs = self.feed(["retry:A|e1"])
        new, queue, _ = gates.sync(self.ctx, self.reg, cs, obs, {}, [])
        self.assertEqual(new, [])
        self.assertEqual(len(queue), 1)

    def test_ids_are_never_reused(self):
        a = gates.new_proposal(self.ctx, "RETIRE", "x", {})
        (self.ctx.p("proposals") / f"{a['id']}.json").unlink()
        b = gates.new_proposal(self.ctx, "RETIRE", "y", {})
        self.assertNotEqual(a["id"], b["id"])


def skill(name, first_seen_days, dmi=False, kind="first_party", state="active", size=100):
    return {"name": name, "key": name, "kind": kind, "state": state, "first_seen": at(first_seen_days), "desc_bytes": size,
            "disable_model_invocation": dmi}


class RetireAndUsage(unittest.TestCase):
    def setUp(self):
        self.ctx = make_ctx(now=NOW)
        self.cycles = [cyc(i, days=1 + i * 1.5) for i in range(40)]  # 40 cycles over ~60 days

    def reg(self, **extra):
        s = {"old": skill("old", 120, size=300), "young": skill("young", 5), "dmi": skill("dmi", 120, dmi=True), "recent": skill("recent", 120),
             "ext": skill("ext", 120, kind="third_party"), "parked": skill("parked", 120, state="parked")}
        s.update(extra)
        return {"skills": s, "agents": {}}

    def test_retire_batch_rules(self):
        self.cycles[1]["skills_used"] = {"invoked": {"recent": 1}, "attributed_turns": {}, "read": {}}
        reg = self.reg()
        u = gates.skill_usage(self.ctx, self.cycles, reg)
        got = gates.retire_filter(self.ctx, gates.retire_candidates(self.ctx, u), self.cycles, {})
        self.assertEqual([c["name"] for c in got], ["old"])  # young, dmi, recently used, third-party and parked all excluded
        self.assertGreaterEqual(got[0]["eligible"], 34)

    def test_too_few_eligible_cycles(self):
        reg = self.reg()
        u = gates.skill_usage(self.ctx, self.cycles[:20], reg)
        self.assertEqual(gates.retire_filter(self.ctx, gates.retire_candidates(self.ctx, u), self.cycles[:20], {}), [])

    def test_one_batched_proposal_and_rejected_skill_is_skipped(self):
        reg = self.reg(old2=skill("old2", 120, size=200))
        new, _, _ = gates.sync(self.ctx, reg, self.cycles, [], {}, [])
        r = [p for p in new if p["kind"] == "RETIRE"]
        self.assertEqual(len(r), 1)
        self.assertEqual(r[0]["skills"], ["old", "old2", "recent"])  # sorted by description bytes, then name
        gates.decide(self.ctx, r[0], "no", "owner")
        new2, _, _ = gates.sync(self.ctx, reg, self.cycles, [], {}, [])
        self.assertEqual([p for p in new2 if p["kind"] == "RETIRE"], [])

    def test_usage_by_each_signal(self):
        for i, sig in enumerate(("invoked", "attributed_turns", "read")):
            self.cycles[i]["skills_used"] = {"invoked": {}, "attributed_turns": {}, "read": {}, sig: {f"s-{sig}": 2}}
        reg = self.reg(**{f"s-{s}": skill(f"s-{s}", 120) for s in ("invoked", "attributed_turns", "read")})
        u = gates.skill_usage(self.ctx, self.cycles, reg)
        for s, field in (("invoked", "invocations"), ("attributed_turns", "attributed_turns"), ("read", "reads")):
            self.assertTrue(u[f"s-{s}"]["used"])
            self.assertEqual(u[f"s-{s}"][field], 2)
            self.assertEqual(u[f"s-{s}"]["sessions"], 1)
        self.assertFalse(u["old"]["used"])

    def test_over_cap(self):
        self.ctx.cfg.update(skill_cap=2, desc_bytes_cap=10_000)
        reg = self.reg()
        u = gates.skill_usage(self.ctx, self.cycles, reg)
        oc = gates.over_cap(self.ctx, reg, u)
        self.assertEqual(oc["count"], 4)  # old, young, dmi, recent: active first-party only (third-party and parked excluded)
        self.assertTrue(oc["lowest_use"])


class StateMachine(unittest.TestCase):
    def setUp(self):
        self.ctx = make_ctx(now=NOW)

    def test_happy_path_and_invalid_transitions(self):
        p = gates.new_proposal(self.ctx, "PATTERN", "fp", {"project_hashes": ["p1"], "k": 4}, code="RETRY_SAME", fingerprint="fp")
        with self.assertRaises(gates.StateError):
            gates.mark_applied(self.ctx, p, [], [])  # not accepted yet
        gates.asked(self.ctx, p)
        self.assertIsNotNone(p["asked_ts"])
        gates.decide(self.ctx, p, "yes", "owner", "ok")
        self.assertEqual(p["state"], "accepted")
        with self.assertRaises(gates.StateError):
            gates.decide(self.ctx, p, "no", "owner")  # already decided
        gates.mark_applied(self.ctx, p, [], [cyc(1)], "done")
        self.assertEqual((p["state"], p["baseline"]["projects"]), ("applied", ["p1"]))
        self.assertIsNotNone(p["applied_ts"])
        rows = core.read_jsonl(self.ctx.p("decisions.jsonl"))
        self.assertEqual([(r["proposal"], r["decision"], r["by"]) for r in rows], [(p["id"], "yes", "owner")])
        with self.assertRaises(gates.StateError):
            gates.decide(self.ctx, p, "maybe", "owner")

    def test_later_snoozes_seven_days_and_reject_is_terminal(self):
        p = gates.new_proposal(self.ctx, "RETIRE", "t", {})
        gates.decide(self.ctx, p, "later", "owner")
        self.assertEqual((p["state"], p["snooze_until"]), ("pending", core.iso(NOW + dt.timedelta(days=7))))
        gates.decide(self.ctx, p, "reject", "main", "ladder says rule line")
        self.assertEqual(p["state"], "rejected")
        self.assertEqual([h["state"] for h in p["history"]], ["pending", "pending", "rejected"])

    def test_health_ack_resolves(self):
        p = gates.new_proposal(self.ctx, "HEALTH", "fill:x", {"text": "x"})
        gates.decide(self.ctx, p, "yes", "owner")
        self.assertEqual(p["state"], "resolved")


class Verification(unittest.TestCase):
    def run_case(self, k_after):
        ctx = make_ctx(now=NOW)
        before = [cyc(i, proj="p1", days=2 + i, session=f"b{i}") for i in range(40)]
        elig = [ob(c) for c in before[:10]]  # 10/40 before
        p = gates.new_proposal(ctx, "PATTERN", "retry:Bash|e1", {"project_hashes": ["p1"], "k": 10}, code="RETRY_SAME", fingerprint="retry:Bash|e1")
        gates.decide(ctx, p, "yes", "owner")
        gates.mark_applied(ctx, p, elig, before)
        ctx.now = NOW + dt.timedelta(days=31)
        after = [dict(cyc(100 + i, proj="p1", session=f"a{i}"), ts_start=core.iso(NOW + dt.timedelta(days=1 + i * 0.7))) for i in range(40)]
        elig2 = elig + [dict(ob(c), ts=c["ts_start"]) for c in after[:k_after]]
        made = gates.verify_all(ctx, gates.load_proposals(ctx), elig2, before + after)
        return gates.load_proposals(ctx)[p["id"]], made

    def test_verified_when_rate_fell_without_overlap(self):
        p, made = self.run_case(1)
        self.assertEqual((p["state"], made), ("verified", []))

    def test_verify_fail_when_intervals_overlap(self):
        p, made = self.run_case(8)
        self.assertEqual(p["state"], "verify_failed")
        self.assertEqual([m["kind"] for m in made], ["VERIFY_FAIL"])
        self.assertTrue(p["verification"]["overlap"])
        self.assertIn("before", made[0]["numbers"])

    def test_waits_until_min_of_days_and_cycles(self):
        ctx = make_ctx(now=NOW)
        p = gates.new_proposal(ctx, "PATTERN", "fp", {"project_hashes": ["p1"]}, code="RETRY_SAME", fingerprint="fp")
        gates.decide(ctx, p, "yes", "owner")
        gates.mark_applied(ctx, p, [], [cyc(1)])
        ctx.now = NOW + dt.timedelta(days=5)
        self.assertEqual(gates.verify_all(ctx, gates.load_proposals(ctx), [], [cyc(2)]), [])
        self.assertEqual(gates.load_proposals(ctx)[p["id"]]["state"], "applied")

    def test_retire_verification_watches_for_the_retired_name(self):
        ctx = make_ctx(now=NOW)
        p = gates.new_proposal(ctx, "RETIRE", "retire-batch", {}, skills=["old"])
        gates.decide(ctx, p, "yes", "owner")
        gates.mark_applied(ctx, p, [], [])
        ctx.now = NOW + dt.timedelta(days=3)
        c = cyc(1, days=-1, skills={"invoked": {"old": 1}, "attributed_turns": {}, "read": {}})
        made = gates.verify_all(ctx, gates.load_proposals(ctx), [], [c])
        self.assertEqual([m["kind"] for m in made], ["VERIFY_FAIL"])
        self.assertEqual(gates.load_proposals(ctx)[p["id"]]["state"], "verify_failed")


class AutoPause(unittest.TestCase):
    def test_no_applied_proposal_in_90_days_raises_health(self):
        ctx = make_ctx(now=NOW)
        st = {"started": core.iso(NOW - dt.timedelta(days=91))}
        self.assertIn("no_applied", [t for t, _, _ in gates.health_items(ctx, {}, st)])
        st = {"started": core.iso(NOW - dt.timedelta(days=10))}
        self.assertEqual(gates.health_items(ctx, {}, st), [])



class UsageOnlyRoots(unittest.TestCase):
    def test_usage_only_roots_count_names_and_dates(self):
        # Skills used only from another account's transcripts must count as used (CEO 2026-12-08), from names and dates alone
        import json
        ctx = make_ctx()
        root = ctx.tmp / "corp"
        (root / "proj").mkdir(parents=True)
        rows = [{"type": "assistant", "timestamp": "2026-12-07T10:00:00Z",
                 "message": {"content": [{"type": "tool_use", "name": "Skill", "input": {"skill": "alpha"}}]}},
                {"type": "user", "timestamp": "2026-12-06T09:00:00Z", "message": {"content": "<command-name>/beta</command-name>"}},
                {"type": "assistant", "timestamp": "2026-12-05T08:00:00Z",
                 "message": {"content": [{"type": "tool_use", "name": "Read", "input": {"file_path": "/x/skills/alpha/SKILL.md"}}]}}]
        (root / "proj" / "s1.jsonl").write_text("\n".join(json.dumps(r) for r in rows) + "\n")
        ctx.cfg["usage_only_roots"] = [str(root)]
        reg = {"skills": {n: {"name": n, "kind": "first_party", "state": "active", "first_seen": "2026-11-01T00:00:00Z", "desc_bytes": 10}
                          for n in ("alpha", "beta", "gamma")}}
        u = gates.skill_usage(ctx, [], reg)
        self.assertEqual((u["alpha"]["invocations"], u["alpha"]["reads"], u["alpha"]["last_use"]), (1, 1, "2026-12-07T10:00:00Z"))
        self.assertEqual((u["beta"]["invocations"], u["beta"]["sessions"]), (1, 1))
        self.assertTrue(u["alpha"]["used"] and u["beta"]["used"])
        self.assertFalse(u["gamma"]["used"])


if __name__ == "__main__":
    unittest.main()
