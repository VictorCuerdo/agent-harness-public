"""Inbox card (cap, cooldown, snooze), CLI (pause/resume, decide, run end to end, failure path), export hygiene."""
import datetime as dt
import io
import json
import os
import re
import sys
import unittest
from contextlib import redirect_stdout, redirect_stderr
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from fixtures import Tx, jl, make_ctx, put  # noqa: E402

import auditor  # noqa: E402
import card  # noqa: E402
import core  # noqa: E402
import gates  # noqa: E402
import ingest  # noqa: E402

NOW = dt.datetime(2026, 11, 25, 3, 30, 0, tzinfo=dt.timezone.utc)
LONG = [f"very-long-skill-name-number-{i:03d}-with-padding" for i in range(30)]


def pend(ctx, n, kind="RETIRE"):
    out = []
    for i in range(n):
        if kind == "RETIRE":
            out.append(gates.new_proposal(ctx, "RETIRE", f"retire-batch-{i}", {"count": 30, "idle_days_min": 75, "eligible_cycles_min": 412, "desc_bytes": 4000,
                                                                              "skills": []}, rec="park", skills=LONG))
        else:
            out.append(gates.new_proposal(ctx, "PATTERN", f"retry:{'Tool' * 10}{i}|e{i}", {"k": 90, "n": 1321, "sessions": 48, "days": 31, "projects": 13,
                                                                                         "p": 0.068, "lo": 0.056, "hi": 0.083}, code="RETRY_SAME",
                                          fingerprint=f"retry:{'Tool' * 10}{i}|e{i}", rec="patch_existing_skill"))
    return out


class Card(unittest.TestCase):
    def setUp(self):
        self.ctx = make_ctx(now=NOW)

    def render(self, queue=None):
        return card.build(self.ctx, gates.load_proposals(self.ctx), queue)

    def test_empty_card_is_header_and_pending_zero(self):
        txt = self.render()
        self.assertEqual(txt.splitlines(), [f"# Auditor inbox (generated {core.iso(NOW)}; generated file, do not edit)", "PENDING 0"])

    def test_cap_with_1_3_10_pending(self):
        for n in (1, 3, 10):
            self.ctx = make_ctx(now=NOW)
            pend(self.ctx, n)
            pend(self.ctx, n, "PATTERN")
            txt = self.render(queue=[{"kind": "PATTERN"}] * 4)
            self.assertLessEqual(len(txt), 900, n)
            self.assertIn(f"PENDING {2 * n}", txt)
            self.assertIn("auditor.py", txt)
            self.assertLessEqual(len([l for l in txt.splitlines() if re.match(r"\d\. ", l)]), 3)
            if 2 * n > 3:
                self.assertRegex(txt, r"\+\d+ queued")
            self.assertTrue(txt.splitlines()[0].startswith("# Auditor inbox (generated "))

    def test_each_listed_item_names_its_follow_up(self):
        (p,) = pend(self.ctx, 1)
        self.assertIn(f"→ show {p['id']}", self.render())

    def test_ask_cooldown_and_snooze(self):
        a, b, c = pend(self.ctx, 3)
        gates.asked(self.ctx, a)  # asked just now: hidden for 20 h
        gates.decide(self.ctx, b, "later", "owner")  # snoozed 7 days
        txt = self.render()
        self.assertIn("PENDING 1", txt)
        self.assertIn(c["id"], txt)
        self.assertNotIn(a["id"], txt)
        self.assertNotIn(b["id"], txt)
        self.ctx.now = NOW + dt.timedelta(hours=21)
        self.assertIn("PENDING 2", self.render())  # cooldown over, still pending: asked again
        self.ctx.now = NOW + dt.timedelta(days=8)
        self.assertIn("PENDING 3", self.render())

    def test_health_first_and_accepted_nag(self):
        (p,) = pend(self.ctx, 1)
        h = gates.new_proposal(self.ctx, "HEALTH", "fill:x", {"text": "field x filled 10%"}, rec="check parser")
        self.assertLess(self.render().index(h["id"]), self.render().index(p["id"]))
        gates.decide(self.ctx, p, "yes", "owner")
        self.assertNotIn(p["id"], self.render())  # accepted just now: not nagged yet
        self.ctx.now = NOW + dt.timedelta(hours=25)
        self.assertIn("accepted, not applied", self.render())

    def test_paused_and_failure_cards(self):
        self.assertIn("PAUSED", card.build(self.ctx, {}, [], "2026-11-25T00:00:00Z"))
        txt = card.build(self.ctx, {}, [], None, {"last_error": "ValueError: x" * 30, "consecutive_failures": 2})
        self.assertIn("HEALTH run failed (2 in a row)", txt)
        self.assertLessEqual(len(txt), 900)


class Cli(unittest.TestCase):
    def setUp(self):
        self.ctx = make_ctx(now=NOW)
        self.env = dict(os.environ)
        os.environ["AUDITOR_DATA"] = str(self.ctx.data)
        os.environ["HARNESS_OSASCRIPT"] = "/usr/bin/true"
        tx = Tx(session="sess-cli")
        tx.human("hello")
        tx.call("Read", {"file_path": "/p/a"})
        put(self.ctx, tx)

    def tearDown(self):
        os.environ.clear()
        os.environ.update(self.env)

    def cli(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            rc = auditor.main(list(args))
        return rc, out.getvalue(), err.getvalue()

    def test_pause_resume(self):
        self.assertEqual(self.cli("pause")[0], 0)
        self.assertIn("PAUSED", (self.ctx.data / "inbox.md").read_text())
        before = len(jl(self.ctx.p("cycles.jsonl")))
        rc, out, _ = self.cli("run", "--no-llm", "--backfill")
        self.assertEqual((rc, before, len(jl(self.ctx.p("cycles.jsonl")))), (0, 0, 0))  # exits 0 immediately, ingests nothing
        self.assertIn("PAUSED", (self.ctx.data / "inbox.md").read_text())
        self.cli("resume")
        self.assertNotIn("PAUSED", (self.ctx.data / "inbox.md").read_text())
        self.assertEqual(self.cli("run", "--no-llm", "--backfill")[0], 0)
        self.assertEqual(len(jl(self.ctx.p("cycles.jsonl"))), 1)

    def test_run_is_idempotent_and_never_calls_a_model_with_no_llm(self):
        import llm
        saved = llm.call_model
        llm.call_model = lambda *a, **k: (_ for _ in ()).throw(AssertionError("model call under --no-llm"))
        try:
            self.assertEqual(self.cli("run", "--no-llm", "--backfill")[0], 0)
            sizes = {f: (self.ctx.data / f).stat().st_size for f in ("cycles.jsonl", "observations.jsonl") if (self.ctx.data / f).exists()}
            self.assertEqual(self.cli("run", "--no-llm", "--backfill")[0], 0)
            self.assertEqual(sizes, {f: (self.ctx.data / f).stat().st_size for f in sizes})
        finally:
            llm.call_model = saved
        rc, out, _ = self.cli("status")
        self.assertLessEqual(len(out.splitlines()), 25)
        self.assertIn("cycles audited 1", out)

    def test_decide_applied_flow_regenerates_card_and_config(self):
        self.cli("run", "--no-llm", "--backfill")
        p = pend(self.ctx, 1)[0]
        self.assertEqual(self.cli("decide", p["id"], "yes", "--note", "ok")[0], 0)
        self.assertEqual(gates.load_proposals(self.ctx)[p["id"]]["state"], "accepted")
        rc, _, err = self.cli("decide", p["id"], "no")
        self.assertEqual(rc, 2)  # already decided
        self.assertEqual(self.cli("applied", p["id"], "--note", "done")[0], 0)
        self.assertEqual(gates.load_proposals(self.ctx)[p["id"]]["state"], "applied")
        self.assertNotIn(p["id"], (self.ctx.data / "inbox.md").read_text())
        rc, out, _ = self.cli("show", p["id"])
        self.assertLessEqual(len(out.splitlines()), 60)
        self.assertIn("decide", out)
        self.assertEqual(self.cli("config", "skill_cap", "7")[1].strip(), "7")
        self.assertEqual(json.loads((self.ctx.data / "config.json").read_text())["skill_cap"], 7)
        self.assertEqual(self.cli("config", "nope")[0], 2)

    def test_failure_writes_health_card_and_exits_nonzero(self):
        saved = ingest.run
        ingest.run = lambda *a, **k: (_ for _ in ()).throw(RuntimeError("synthetic failure"))
        try:
            with self.assertRaises(RuntimeError):
                self.cli("run", "--no-llm")
        finally:
            ingest.run = saved
        txt = (self.ctx.data / "inbox.md").read_text()
        self.assertIn("HEALTH run failed", txt)
        self.assertEqual(json.loads((self.ctx.data / "health.json").read_text())["last_status"], "failed")
        self.assertEqual(self.cli("run", "--no-llm", "--backfill")[0], 0)  # recovers and clears the alert
        self.assertNotIn("HEALTH run failed", (self.ctx.data / "inbox.md").read_text())

    def test_second_run_while_locked_does_nothing(self):
        lock = core.RunLock(self.ctx)
        self.assertTrue(lock.__enter__())
        try:
            rc, out, _ = self.cli("run", "--no-llm", "--backfill")
        finally:
            lock.__exit__()
        self.assertEqual((rc, "lock" in out, (self.ctx.data / "cycles.jsonl").exists()), (0, True, False))

    def test_battery_skips_model_calls(self):
        import llm
        saved_llm, saved_ac = llm.call_model, auditor.on_ac
        llm.call_model = lambda *a, **k: (_ for _ in ()).throw(AssertionError("model call on battery"))
        auditor.on_ac = lambda: False
        try:
            s = auditor.run_once(self.ctx, no_llm=False, backfill=True)
        finally:
            llm.call_model, auditor.on_ac = saved_llm, saved_ac
        self.assertEqual(s["labeller"]["stopped"], "battery")

    def test_notification_only_for_new_pending_items(self):
        sent = []
        ctx = make_ctx(now=NOW)
        ctx.notify = sent.append
        put(ctx, Tx(session="x1"))
        auditor.run_once(ctx, no_llm=True, backfill=True)
        self.assertEqual(sent, [])  # nothing pending: no notification


class ExportHygiene(unittest.TestCase):
    """The export fails closed on employer/person terms and a hardcoded portfolio would defeat the self-updating registry."""

    def files(self):
        root = Path(__file__).resolve().parents[1]
        return [p for p in list(root.glob("*.py")) + list(root.glob("tests/*.py")) + [root / "README.md"] if p.exists()]

    def test_no_denied_terms_in_code_and_tests(self):
        man = Path.home() / ".agents" / "EXPORT_MANIFEST"
        if not man.exists():
            self.skipTest("no manifest")
        deny = [l.split(None, 1)[1].strip() for l in man.read_text().splitlines() if l.startswith("deny ")]
        for p in self.files():
            text = p.read_text()
            for rx in deny:
                self.assertIsNone(re.search(rx, text, re.I), f"{p.name}: matches deny term {rx}")

    def test_no_hardcoded_skill_names(self):
        sk = Path.home() / ".agents" / "skills"
        if not sk.is_dir():
            self.skipTest("no skills dir")
        names = [d.name for d in sk.iterdir() if d.is_dir() and "-" in d.name]
        for p in self.files():
            if p.name == "test_card_cli.py":
                continue  # this file builds the list from disk
            text = p.read_text()
            for n in names:  # a path component (`x/bin/y`, "x" / "y") is not a skill reference
                self.assertIsNone(re.search(rf"(?<![/\w\"-]){re.escape(n)}(?![\w/\"-])", text), f"{p.name} names skill {n}")


if __name__ == "__main__":
    unittest.main()
