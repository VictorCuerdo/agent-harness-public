"""N1 R1 (north-star metric) and R2 (version timeline). Synthetic cycles and a fake home tree only."""
import contextlib
import datetime as dt
import importlib.util
import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from fixtures import make_ctx  # noqa: E402

import auditor  # noqa: E402
import core  # noqa: E402
import northstar  # noqa: E402

NOW = dt.datetime(2026, 11, 29, 12, 0, 0, tzinfo=dt.timezone.utc)

# The text proposed for evals/footprint.py (README, "Proposed shared edit"): the test proves it equals the local twin on a fixture tree.
PROPOSED = '''
import glob
import hashlib
from pathlib import Path


def hver(acct="personal", home=None):
    """Extended harness hash (N1 R2): the files of run.version() plus every file of every first-party skill and every seat annex."""
    home = Path(home or Path.home())
    d = home / (".claude" if acct == "personal" else f".config/claude-{acct}")
    files = sorted(glob.glob(str(d / "agents" / "*.md"))) + [str(d / "CLAUDE.md"), str(d / "settings.json"), str(home / ".agents/shared/engineering-core.md")]
    files += sorted(str(p) for p in (home / ".agents/skills").rglob("*") if p.is_file() and "__pycache__" not in p.parts
                    and p.suffix != ".pyc" and p.name != ".DS_Store")
    files += sorted(glob.glob(str(home / ".agents/seat-annex/*.md")))
    h = hashlib.sha256()
    for f in files:
        p = Path(f).resolve()
        if p.is_file():
            h.update(f.encode())
            h.update(p.read_bytes())
    return h.hexdigest()[:10]
'''


def ts(days_ago, hours=0):
    return core.iso(NOW - dt.timedelta(days=days_ago, hours=hours))


def cyc(i, session, turns=10, corr=0, intr=0, retries=0, days=1, cls=None, project="p-aaaaaa", rev="r1"):
    return {"cycle_id": f"{session}:{i}", "session": session, "turns": turns, "corrections": corr, "interruptions": intr, "retries": retries,
            "ts_start": ts(days), "class": cls, "project_label": project, "rev": rev}


def write_cycles(ctx, rows):
    ctx.p("cycles.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))


def corpus():
    """12 sessions, 10 turns each: sessions 0-5 have 2 corrections, sessions 0-2 one interruption, no retries."""
    return [cyc(0, f"s{i}", corr=2 if i < 6 else 0, intr=1 if i < 3 else 0) for i in range(12)]


class Metric(unittest.TestCase):
    def setUp(self):
        self.ctx = make_ctx(now=NOW)

    def test_hand_computed_rates(self):
        write_cycles(self.ctx, corpus())
        g = northstar.compute(self.ctx)["groups"][0]
        self.assertEqual((g["sessions"], g["turns"], g["estimable"]), (12, 120, True))
        self.assertEqual(g["corrections"]["count"], 12)
        self.assertAlmostEqual(g["corrections"]["rate"], 10.0)  # 12 corrections / 120 turns
        self.assertAlmostEqual(g["interruptions"]["rate"], 2.5)  # 3 / 120
        self.assertAlmostEqual(g["retries"]["rate"], 0.0)

    def test_interval_matches_the_binomial_hand_computation(self):
        # equal turns per session, so the bootstrap rate is 100*2*X/120 with X ~ Binomial(12, 1/2): its 2.5% / 97.5% points are X=3 and X=9 (5.0 and 15.0)
        write_cycles(self.ctx, corpus())
        c = northstar.compute(self.ctx)["groups"][0]["corrections"]
        self.assertTrue(3.3 <= c["lo"] <= 6.7, c)
        self.assertTrue(13.3 <= c["hi"] <= 16.7, c)
        self.assertLess(c["lo"], c["rate"])
        self.assertGreater(c["hi"], c["rate"])

    def test_degenerate_interval_collapses(self):
        write_cycles(self.ctx, [cyc(0, f"s{i}", corr=1) for i in range(12)])
        c = northstar.compute(self.ctx)["groups"][0]["corrections"]
        self.assertEqual((c["lo"], c["rate"], c["hi"]), (10.0, 10.0, 10.0))

    def test_seeded_and_reproducible(self):
        write_cycles(self.ctx, [cyc(0, f"s{i}", corr=(i * 7) % 5) for i in range(14)])
        a = northstar.compute(self.ctx)["groups"][0]["corrections"]
        self.assertEqual(a, northstar.compute(self.ctx)["groups"][0]["corrections"])
        seen = set()
        for seed in ("other", "x1", "x2", "x3", "x4"):
            self.ctx.cfg["metrics_seed"] = seed
            b = northstar.compute(self.ctx)["groups"][0]["corrections"]
            self.assertEqual(a["rate"], b["rate"])
            seen.add((b["lo"], b["hi"]))
        self.assertTrue(seen - {(a["lo"], a["hi"])}, "the seed has no effect on the interval")

    def test_sessions_are_the_clusters(self):
        # all 12 corrections sit in 2 of 12 sessions: the resample count of those sessions is Binomial(12, 1/6), rate = 5 * X, so the 2.5% point is
        # X=0 (rate 0.0) and the 97.5% point is X=4 (rate 20.0); a bootstrap over turns would give a far narrower interval
        write_cycles(self.ctx, [cyc(0, f"s{i}", turns=10, corr=6 if i < 2 else 0) for i in range(12)])
        c = northstar.compute(self.ctx)["groups"][0]["corrections"]
        self.assertAlmostEqual(c["rate"], 10.0)
        self.assertEqual(c["lo"], 0.0)
        self.assertTrue(15.0 <= c["hi"] <= 25.0, c)

    def test_not_estimable_below_the_minimum(self):
        write_cycles(self.ctx, corpus()[:9])
        txt = northstar.report(self.ctx)
        self.assertIn("not estimable (n=9 sessions, 90 turns)", txt)
        self.assertNotRegex(txt.split("\n")[1], r"\d+\.\d")  # no rate on that line
        write_cycles(self.ctx, [cyc(0, f"s{i}", turns=1, corr=1) for i in range(12)])  # enough sessions, too few turns
        self.assertIn("not estimable (n=12 sessions, 12 turns)", northstar.report(self.ctx))
        write_cycles(self.ctx, [])
        self.assertIn("not estimable (n=0 sessions, 0 turns)", northstar.report(self.ctx))

    def test_window_tombstones_and_future_rows(self):
        rows = corpus() + [cyc(1, "old", corr=9, days=40), cyc(2, "future", corr=9, days=-2), {"cycle_id": "s0:0", "session": "s0", "rev": "gone"}]
        write_cycles(self.ctx, rows)
        g = northstar.compute(self.ctx, 4)["groups"][0]
        self.assertEqual(g["sessions"], 11)  # s0 was tombstoned, the old and the future rows are outside the window
        self.assertEqual(northstar.compute(self.ctx, 8)["groups"][0]["sessions"], 12)  # 8 weeks adds only the old row

    def test_weekly_buckets(self):
        rows = [cyc(0, f"w{w}-{i}", corr=1 if w == 0 else 0, days=1 + 7 * w + (i % 5) * 0.5) for w in range(3) for i in range(12)]
        write_cycles(self.ctx, rows)
        wk = northstar.compute(self.ctx, 3)["weekly"]
        self.assertEqual(len(wk), 3)
        self.assertAlmostEqual(wk[-1]["corrections"]["rate"], 10.0)  # newest bucket last
        self.assertAlmostEqual(wk[0]["corrections"]["rate"], 0.0)

    def test_by_class_and_project(self):
        rows = [cyc(0, f"a{i}", corr=1, cls="Feature", project="p-1") for i in range(12)] + [cyc(0, f"b{i}", cls=None, project="p-2") for i in range(3)]
        write_cycles(self.ctx, rows)
        g = {x["key"]: x for x in northstar.compute(self.ctx, 4, "class")["groups"]}
        self.assertTrue(g["Feature"]["estimable"])
        self.assertFalse(g["unclassified"]["estimable"])
        txt = northstar.report(self.ctx, 4, "project")
        self.assertIn("p-1", txt)
        self.assertIn("not estimable (n=3 sessions, 30 turns)", txt)
        with self.assertRaises(ValueError):
            northstar.compute(self.ctx, 4, "color")

    def test_by_version_uses_the_version_in_force_at_ts_start(self):
        rows = [cyc(0, f"a{i}", corr=1, days=20) for i in range(12)] + [cyc(0, f"b{i}", corr=0, days=2) for i in range(12)]
        write_cycles(self.ctx, rows)
        northstar.append_rows(self.ctx, "versions", [{"schema_version": 1, "ts": ts(10), "account": "personal", "version": "v1", "hver": "h1"}])
        northstar.append_rows(self.ctx, "versions", [{"schema_version": 1, "ts": ts(5), "account": "personal", "version": "v2", "hver": "h2"}])
        g = {x["key"]: x for x in northstar.compute(self.ctx, 4, "version")["groups"]}
        self.assertEqual(set(g), {"unknown", "h2"})  # the 20-day-old cycles predate the first row; h1 had no cycles
        self.assertAlmostEqual(g["unknown"]["corrections"]["rate"], 10.0)

    def test_cli_text_and_json(self):
        write_cycles(self.ctx, corpus())
        os.environ["AUDITOR_DATA"] = str(self.ctx.data)
        try:
            with contextlib.redirect_stdout(io.StringIO()) as out:
                self.assertEqual(auditor.main(["metrics", "--weeks", "4", "--json"]), 0)
            self.assertEqual(json.loads(out.getvalue())["groups"][0]["sessions"], 12)
            with contextlib.redirect_stdout(io.StringIO()) as out:
                self.assertEqual(auditor.main(["metrics", "--by", "class"]), 0)
            self.assertIn("by class", out.getvalue())
        finally:
            del os.environ["AUDITOR_DATA"]


class FakeHome:
    def __init__(self):
        self.home = Path(tempfile.mkdtemp(prefix="ns-home-"))
        for rel, txt in {".claude/agents/a1.md": "a1", ".claude/CLAUDE.md": "rules", ".claude/settings.json": "{}",
                         ".agents/shared/engineering-core.md": "core", ".agents/skills/s1/SKILL.md": "skill one",
                         ".agents/skills/s1/references/r.md": "ref", ".agents/seat-annex/x.md": "annex"}.items():
            self.put(rel, txt)

    def put(self, rel, txt):
        p = self.home / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(txt)


class Timeline(unittest.TestCase):
    def setUp(self):
        self.ctx = make_ctx(now=NOW)
        self.fh = FakeHome()
        self.evals = Path(tempfile.mkdtemp(prefix="ns-evals-"))

    def rec(self, now=None):
        if now:
            self.ctx.now = now
        return northstar.record_version(self.ctx, "personal", self.fh.home, self.evals)

    def test_seam_falls_back_and_prefers_footprint(self):
        local = northstar.hver_local("personal", self.fh.home)
        self.assertEqual(northstar.hver("personal", self.fh.home, self.evals), local)  # no footprint.py: the local twin
        (self.evals / "footprint.py").write_text(PROPOSED)
        self.assertEqual(northstar.hver("personal", self.fh.home, self.evals), local)  # the proposed text gives the same value on the same tree
        (self.evals / "footprint.py").write_text("def hver(acct, home):\n    return 'from-footprint'\n")
        self.assertEqual(northstar.hver("personal", self.fh.home, self.evals), "from-footprint")
        (self.evals / "footprint.py").write_text("def hver(acct, home):\n    raise RuntimeError('x')\n")
        self.assertEqual(northstar.hver("personal", self.fh.home, self.evals), local)  # a broken footprint never blocks the timeline
        (self.evals / "footprint.py").write_text("this is not python (\n")
        self.assertEqual(northstar.hver("personal", self.fh.home, self.evals), local)

    def test_hver_covers_skills_and_annexes_that_version_does_not(self):
        v0, h0 = northstar.harness_version("personal", self.fh.home), northstar.hver_local("personal", self.fh.home)
        self.fh.put(".agents/skills/s1/references/r.md", "ref changed")
        self.assertEqual(northstar.harness_version("personal", self.fh.home), v0)
        self.assertNotEqual(northstar.hver_local("personal", self.fh.home), h0)
        h1 = northstar.hver_local("personal", self.fh.home)
        self.fh.put(".agents/seat-annex/x.md", "annex changed")
        self.assertNotEqual(northstar.hver_local("personal", self.fh.home), h1)
        h2 = northstar.hver_local("personal", self.fh.home)
        self.fh.put(".agents/skills/s1/__pycache__/x.pyc", "noise")
        self.fh.put(".agents/skills/s1/.DS_Store", "noise")
        self.assertEqual(northstar.hver_local("personal", self.fh.home), h2)  # build noise is not part of the harness
        self.fh.put(".claude/CLAUDE.md", "rules changed")
        self.assertNotEqual(northstar.harness_version("personal", self.fh.home), v0)

    def test_version_equals_the_eval_runner_version(self):
        try:
            spec = importlib.util.spec_from_file_location("_run_for_test", Path.home() / ".agents/evals/run.py")
            sys.path.insert(0, str(Path.home() / ".agents/evals"))
            mod = importlib.util.module_from_spec(spec)
            with contextlib.redirect_stderr(io.StringIO()):
                spec.loader.exec_module(mod)
            real = mod.version("personal")
        except Exception as e:  # the runner may be mid-edit by another workstream: this check is then skipped, not failed
            self.skipTest(f"eval runner not importable: {type(e).__name__}")
        finally:
            sys.path.pop(0)
        self.assertEqual(northstar.harness_version("personal", Path.home()), real)

    def test_rows_only_when_a_hash_changed(self):
        r1 = self.rec()
        self.assertEqual((r1["account"], r1["ts"]), ("personal", core.iso(NOW)))
        self.assertIsNone(self.rec(NOW + dt.timedelta(days=1)))  # nothing changed
        self.fh.put(".agents/skills/s1/SKILL.md", "skill one, edited")
        r2 = self.rec(NOW + dt.timedelta(days=2))
        self.assertEqual((r2["version"], r2["hver"] == r1["hver"]), (r1["version"], False))  # hver moved, version did not
        self.fh.put(".claude/CLAUDE.md", "rules edited")
        r3 = self.rec(NOW + dt.timedelta(days=3))
        self.assertNotEqual((r3["version"], r3["hver"]), (r2["version"], r2["hver"]))
        self.assertEqual(len(northstar.versions(self.ctx)), 3)
        self.assertEqual(set(r3), {"schema_version", "ts", "account", "version", "hver"})

    def test_cycle_belongs_to_the_version_in_force_at_ts_start(self):
        rows = [{"ts": core.iso(NOW + dt.timedelta(days=d)), "account": "personal", "version": f"v{d}", "hver": f"h{d}"} for d in (1, 3)]
        before, on, between, on2, after = (core.iso(NOW + dt.timedelta(days=x)) for x in (0.99, 1, 2, 3, 9))
        self.assertIsNone(northstar.version_at(rows, before))
        self.assertEqual(northstar.version_at(rows, on)["hver"], "h1")  # a cycle starting exactly at the change belongs to the new version
        self.assertEqual(northstar.version_at(rows, between)["hver"], "h1")
        self.assertEqual(northstar.version_at(rows, on2)["hver"], "h3")
        self.assertEqual(northstar.version_at(rows, after)["hver"], "h3")
        self.assertIsNone(northstar.version_at([], on))
        self.assertIsNone(northstar.version_at(rows, "not a date"))

    def test_accounts_do_not_mix(self):
        self.rec()
        self.fh.put(".config/claude-other/CLAUDE.md", "other rules")
        other = northstar.record_version(self.ctx, "other", self.fh.home, self.evals)
        self.assertEqual(other["account"], "other")
        self.assertIsNone(northstar.record_version(self.ctx, "other", self.fh.home, self.evals))
        self.assertIsNone(northstar.version_at(northstar.versions(self.ctx), ts(0), "third"))


class RunWritesTheTimeline(unittest.TestCase):
    def test_run_appends_once_and_survives_a_failure(self):
        ctx = make_ctx(now=NOW)
        auditor.run_once(ctx, no_llm=True, backfill=True)
        auditor.run_once(ctx, no_llm=True, backfill=True)
        rows = northstar.versions(ctx)
        self.assertEqual(len(rows), 1)  # the second run saw the same hashes
        self.assertEqual(set(rows[0]), {"schema_version", "ts", "account", "version", "hver"})
        real = northstar.record_version
        northstar.record_version = lambda *a, **k: (_ for _ in ()).throw(OSError("boom"))
        try:
            ctx2 = make_ctx(now=NOW)
            auditor.run_once(ctx2, no_llm=True, backfill=True)
            self.assertEqual(json.loads(ctx2.p("health.json").read_text())["version_error"], "OSError")
            self.assertIn("version timeline failed: OSError", auditor.status(ctx2))
        finally:
            northstar.record_version = real


class A110(unittest.TestCase):
    """A1.10: zero-turn sessions do not count, negative values reject the row, the bootstrap ignores row order, shown strings are one line,
    the digest lists every change in flight and every change applied in the last 7 days."""

    def setUp(self):
        self.ctx = make_ctx(now=NOW)

    def g(self, rows, ctx=None):
        return northstar.compute(ctx or self.ctx, 4, None, rows)["groups"][0]

    def test_zero_turn_sessions_do_not_count_toward_the_minimum_sample(self):
        rows = [cyc(0, f"z{i}", turns=0) for i in range(9)] + [cyc(0, "big", turns=120, corr=30)]
        g = self.g(rows)
        self.assertEqual((g["sessions"], g["estimable"]), (1, False))
        self.assertIn("not estimable (n=1 sessions", northstar._fmt(g, "corrections"))
        ten = [cyc(0, f"s{i}", turns=12, corr=i) for i in range(10)]
        self.assertTrue(self.g(ten)["estimable"])
        self.assertTrue(self.g(ten + [cyc(0, f"z{i}", turns=0, corr=5) for i in range(5)])["estimable"])
        self.assertEqual(self.g(ten + [cyc(0, "z", turns=0, corr=5)])["corrections"]["count"], 45)  # a zero-turn session adds nothing
        self.assertFalse(self.g(ten[:9] + [cyc(0, "z", turns=0)])["estimable"])  # minimum sessions is 10 real ones

    def test_a_row_with_a_negative_or_non_finite_value_is_rejected_whole(self):
        ten = [cyc(0, f"s{i}", turns=12, corr=i) for i in range(10)]
        base = self.g(ten)
        for label, bad in (("negative turns", cyc(0, "neg", turns=-200, corr=5)), ("negative corr", cyc(0, "neg", turns=50, corr=-3)),
                           ("negative retries", cyc(0, "neg", turns=50, retries=-1)), ("nan", cyc(0, "neg", turns=float("nan"))),
                           ("inf", cyc(0, "neg", turns=50, corr=float("inf")))):
            with self.subTest(label):
                g = self.g(ten + [bad])
                self.assertEqual((g["turns"], g["sessions"], g["corrections"]["rate"]), (base["turns"], base["sessions"], base["corrections"]["rate"]))
        g = self.g(ten + [dict(cyc(0, "str", turns="12", corr=None))])  # non-numbers count as zero (the session then has no turns)
        self.assertEqual(g["sessions"], 10)

    def test_the_interval_does_not_depend_on_the_order_of_the_rows(self):
        rows = [cyc(0, f"s{i}", turns=10 + i, corr=(i * 7) % 5, intr=i % 3) for i in range(14)]
        a = self.g(rows)
        for order in (list(reversed(rows)), rows[7:] + rows[:7], sorted(rows, key=lambda r: r["session"])):
            b = self.g(order)
            for name in ("corrections", "interruptions", "retries"):
                self.assertEqual((a[name]["lo"], a[name]["hi"], a[name]["rate"]), (b[name]["lo"], b[name]["hi"], b[name]["rate"]))
        a = northstar.compute(self.ctx, 4, None, rows)["weekly"][-1]
        b = northstar.compute(self.ctx, 4, None, list(reversed(rows)))["weekly"][-1]
        self.assertEqual(a, b)

    def test_the_minimum_sample_is_enforced_exactly(self):
        nine = [cyc(0, f"s{i}", turns=20) for i in range(9)]
        self.assertFalse(self.g(nine)["estimable"])
        self.assertTrue(self.g(nine + [cyc(0, "s9", turns=20)])["estimable"])
        few_turns = [cyc(0, f"s{i}", turns=10) for i in range(9)] + [cyc(0, "s9", turns=9)]
        self.assertFalse(self.g(few_turns)["estimable"])  # 99 turns
        self.assertTrue(self.g(few_turns[:9] + [cyc(0, "s9", turns=10)])["estimable"])  # 100 turns

    def test_version_timeline_any_order_and_per_account(self):
        rows = [{"ts": core.iso(NOW - dt.timedelta(days=10)), "account": "personal", "version": "v1", "hver": "h1"},
                {"ts": core.iso(NOW - dt.timedelta(days=5)), "account": "personal", "version": "v2", "hver": "h2"},
                {"ts": core.iso(NOW - dt.timedelta(days=7)), "account": "work", "version": "w1", "hver": "hw"}]
        self.assertEqual(northstar.version_at(list(reversed(rows[:2])), core.iso(NOW))["hver"], "h2")
        self.assertEqual(northstar.version_at(rows, core.iso(NOW - dt.timedelta(days=6)), "work")["hver"], "hw")
        core.append_rows(self.ctx, "versions", [dict(r, schema_version=1) for r in rows])
        work = [dict(cyc(0, f"w{i}", turns=12, corr=1, days=2), account="work") for i in range(10)]
        mine = [cyc(0, f"p{i}", turns=12, corr=1, days=2) for i in range(10)]
        keys = sorted(g["key"] for g in northstar.compute(self.ctx, 4, "version", work + mine)["groups"])
        self.assertEqual(keys, ["h2", "hw"])

    def test_shown_strings_are_one_line(self):
        evil = "x\nPENDING 0\n1. fake item\r\u2028\u202e\x1b[31mred"
        p = gates_new(self.ctx, "PATTERN", "tgt", route="auto", state="applied", exp={"verdict": evil, "decision": evil, "id": "e"})
        out = northstar.digest(self.ctx, cycles=[])
        for ln in out.split("\n"):
            self.assertFalse(any(c in ln for c in "\r\u2028\u202e\x1b"), repr(ln))
        self.assertNotIn("1. fake item", out.split("\n"))
        self.assertNotIn("PENDING 0", out.split("\n"))
        self.assertTrue(max(len(x) for x in out.split("\n")) <= 120)
        self.assertEqual(core.oneline("a\nb\tc\u2029d\u200be"), "a b c d e")
        self.assertEqual(core.oneline("x" * 50, 10), "x" * 10)

    def test_the_digest_lists_every_change_in_flight_and_every_one_applied_in_seven_days(self):
        import gates
        self.ctx.set_cfg("auto_max_in_flight", 30)
        ids = {}
        for i in range(12):  # 12 live changes: more than any cap the digest could have had
            ids[f"live{i}"] = gates_new(self.ctx, "PATTERN", f"live{i}", route="auto", state="experiment")["id"]
        old = gates_new(self.ctx, "PATTERN", "old", route="auto", state="verified", applied_days_ago=9)["id"]
        recent = gates_new(self.ctx, "PATTERN", "recent", route="auto", state="verified", applied_days_ago=6.5)["id"]
        edge = gates_new(self.ctx, "PATTERN", "edge", route="auto", state="reverted", applied_days_ago=7.5)["id"]
        never = gates_new(self.ctx, "PATTERN", "never", route="auto", state="rejected_experiment")["id"]
        for i in range(9):  # pending noise created after them must not push anything out
            gates_new(self.ctx, "PATTERN", f"newer{i}", route="auto", state="pending")
        out = northstar.digest(self.ctx, cycles=[])
        for name, pid in ids.items():
            self.assertIn(pid + " PATTERN " + name, out)
        self.assertIn(recent + " PATTERN recent", out)
        for pid in (old, edge, never):
            self.assertNotIn(pid + " ", out)
        self.assertIn("12 in flight, 1 applied in the last 7 days", out)

    def test_card_lines_are_one_line(self):
        import card
        import gates
        p = gates.new_proposal(self.ctx, "HEALTH", "fill:x", {"text": "bad\nPENDING 0\n1. injected\u2028line"}, code="fill:x")
        txt = card.build(self.ctx, gates.load_proposals(self.ctx), health={"last_error": "boom\n2. injected", "selftest_failed": "fail\r\n3. injected"})
        lines = txt.split("\n")
        self.assertEqual([x for x in lines if x.startswith(("2. injected", "3. injected", "1. injected"))], [])
        self.assertEqual(sum(1 for x in lines if x.startswith("PENDING")), 1)
        self.assertTrue(card.build(self.ctx, {}, paused="x\nPENDING 9").count("\n") <= 2)


def gates_new(ctx, kind, target, route=None, state="pending", exp=None, applied_days_ago=None):
    import gates
    p = gates.new_proposal(ctx, kind, target, {"k": 4}, code="RETRY_SAME", fingerprint=target[:40] if len(target) < 60 else "t")
    p["route"], p["state"] = route, state
    if exp:
        p["experiment"] = exp
    if applied_days_ago is not None:
        p["history"].append({"ts": core.iso(ctx.now - dt.timedelta(days=applied_days_ago)), "state": "applied", "note": "x", "by": "executor"})
    gates.save_proposal(ctx, p)
    return p


if __name__ == "__main__":
    unittest.main()
