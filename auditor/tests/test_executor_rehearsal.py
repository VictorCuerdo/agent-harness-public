"""N4 end-to-end rehearsal on a scratch copy of the harness (temp home), the landed fence module, a fake model (builder) and a fake
experiment runner. Four candidates in sequence: applied then verified; rejected by its experiment (ledger row, not re-proposed); applied then
reverted on VERIFY_FAIL; outside the fence, routed to the CEO card. Verification is the auditor's own gates.verify_all.
  python3 -B -m unittest discover -s ~/.agents/auditor/tests -p 'test_executor_rehearsal.py'   (REHEARSAL_VERBOSE=1 prints the transcript)"""
import datetime as dt
import json
import os
import sys
import unittest
from unittest import mock
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import exec_fakes as X  # noqa: E402
import card  # noqa: E402
import core  # noqa: E402
import executor as E  # noqa: E402
import fence  # noqa: E402
import gates  # noqa: E402
from test_executor import DEMO, builder_edit  # noqa: E402
from test_gates import ob  # noqa: E402


def cycle_at(i, t, proj="p1"):
    return {"cycle_id": f"c{i}", "session": f"s{i}", "project_hash": proj, "ts_start": core.iso(t), "rev": "r",
            "skills_used": {"invoked": {}, "attributed_turns": {}, "read": {}}, "tool_calls": {}}


class Rehearsal(unittest.TestCase):
    def setUp(self):
        self.ctx, self.home, _, self.ev, self.run, self.bud = X.make_env(self)
        gates.fence = fence  # the real fence; make_env's cleanup restores the module attribute
        m = mock.patch.object(E.Fence, "text_auto_apply", lambda self: True)  # A2.22: this is the end-to-end apply/verify/revert rehearsal: the owner's switch is on
        m.start()
        self.addCleanup(m.stop)
        self.log = []

    def say(self, line):
        self.log.append(line)

    def ex(self, builder):
        return E.Executor(self.ctx, home=self.home, fence_mod=fence, evals=self.ev, builder=builder, run=self.run, budget=self.bud,
                          on_ac=lambda: True, out=self.say)

    def window(self, t1, fp, base):
        """40 cycles in the 40 days before t1 (10 with the pattern), written to the data files ingest reads; returns (cycles, obs)."""
        cs = [cycle_at(base + i, t1 - dt.timedelta(days=2 + i)) for i in range(40)]
        os_ = [ob(c, fp=fp) for c in cs[:10]]
        with self.ctx.p("cycles.jsonl").open("a") as f:
            f.writelines(json.dumps(c) + "\n" for c in cs)
        with self.ctx.p("observations.jsonl").open("a") as f:
            f.writelines(json.dumps(o) + "\n" for o in os_)
        return cs, os_

    def after(self, t1, fp, base, hits):
        cs = [cycle_at(base + i, t1 + dt.timedelta(days=1 + i * 0.7)) for i in range(40)]
        return cs, [ob(c, fp=fp) for c in cs[:hits]]

    def pattern(self, fp, session, change, target="~/" + DEMO):
        p = gates.new_proposal(self.ctx, "PATTERN", fp, {"k": 10, "project_hashes": ["p1"]}, evidence=[{"session": session, "from": 1, "to": 9}],
                               code="RETRY_SAME", fingerprint=fp)
        p["draft"] = {"rung": "patch_existing_skill", "target_file": target, "change": change, "expected_effect": "fewer retries",
                      "rollback": "revert the line", "why_lower_rungs": "no lower rung solves it", "model": "sonnet", "ts": core.iso(self.ctx.now)}
        p["needs_draft"] = False
        gates.save_proposal(self.ctx, p)
        return p["id"]

    def state(self, pid):
        return gates.load_proposals(self.ctx)[pid]

    def test_four_candidates(self):
        t0 = self.ctx.now
        # 1. applied, then verified by the auditor
        cs, obs = self.window(t0, "retry:Bash|e1", 0)
        self.ev.mined_specs = [{"id": "mined.a1", "source": {"obs_ids": [obs[0]["obs_id"]]}}]
        a = self.pattern("retry:Bash|e1", cs[0]["session"], "Step two rereads.")
        self.assertEqual(self.ex(builder_edit()).cycle(), E.OK, self.log)
        self.assertEqual(self.state(a)["state"], "applied")
        self.ctx.now = t0 + dt.timedelta(days=31)
        ac, aobs = self.after(t0, "retry:Bash|e1", 100, 1)
        gates.verify_all(self.ctx, gates.load_proposals(self.ctx), obs + aobs, cs + ac)
        self.assertEqual(self.state(a)["state"], "verified")
        self.say(f"auditor: {a} verified")

        # 2. rejected by its experiment: ledger row, and the same change drafted again is not re-proposed
        t1 = self.ctx.now
        cs, obs = self.window(t1, "retry:Read|e3", 200)
        self.ev.mined_specs = [{"id": "mined.b1", "source": {"obs_ids": [obs[0]["obs_id"]]}}]
        self.ev.exp = lambda s: X.result(s, "reject", "inconclusive", 1.5, ["no better than live"])
        b_builder = builder_edit("Step one reads the file.\n", "Step one reads the file slowly.\n")
        b = self.pattern("retry:Read|e3", cs[0]["session"], "Read slowly.")
        self.ex(b_builder).cycle()
        self.assertEqual(self.state(b)["state"], "rejected_experiment")
        self.assertIn((b, "rejected_experiment"), [(r["proposal"], r["state"]) for r in gates.hyp_rows(self.ctx)])
        b2 = self.pattern("retry:Read|e3", cs[0]["session"], "Read slowly.")
        n = len(b_builder.prompts)
        self.ex(b_builder).cycle()
        self.assertEqual(len(b_builder.prompts), n)
        self.assertNotEqual(self.state(b2).get("route"), "auto")
        self.say(f"check: {b2} (same change) not re-proposed")

        # 3. applied, then VERIFY_FAIL, then reverted by the executor
        self.ev.exp = lambda s: X.result(s)
        cs, obs = self.window(t1, "retry:Edit|e2", 300)
        self.ev.mined_specs = [{"id": "mined.c1", "source": {"obs_ids": [obs[0]["obs_id"]]}}]
        pre = (self.home / DEMO).read_text()
        c = self.pattern("retry:Edit|e2", cs[0]["session"], "Step three checks twice.")
        self.ex(builder_edit("Step three runs the check.\n", "Step three runs the check twice.\n")).cycle()
        self.assertEqual(self.state(c)["state"], "applied", self.log)
        self.ctx.now = t1 + dt.timedelta(days=31)
        ac, aobs = self.after(t1, "retry:Edit|e2", 400, 8)
        gates.verify_all(self.ctx, gates.load_proposals(self.ctx), obs + aobs, cs + ac)
        self.assertEqual(self.state(c)["state"], "verify_failed")
        self.say(f"auditor: {c} verify_failed")
        self.ex(builder_edit()).cycle()
        self.assertEqual(self.state(c)["state"], "reverted")
        self.assertEqual((self.home / DEMO).read_text(), pre)

        # 4. outside the fence: CEO card, nothing measured, nothing written
        d = self.pattern("retry:Bash|e9", "s0", "Publish when asked.", target="~/.claude/CLAUDE.md")
        self.ex(builder_edit("Never publish.", "Publish when asked.", name="CLAUDE.md")).cycle()
        self.assertEqual((self.state(d)["route"], self.state(d)["state"]), ("ceo", "pending"))
        self.assertEqual((self.home / ".claude/CLAUDE.md").read_text(), "# Red lines\nNever publish.\n")
        self.assertIn(d, [x["id"] for x in card.eligible(self.ctx, gates.load_proposals(self.ctx))])
        self.say(f"card: {d} asks the CEO ({self.state(d)['rec']})")

        cl = (self.home / E.CHANGELOG).read_text()
        self.assertEqual((cl.count(f"auto-apply {a} (PATTERN)"), cl.count(f"auto-apply {c} (PATTERN)"), cl.count(f"auto-revert {c}")), (1, 1, 1))
        self.assertEqual(cl.count(E.APPROVAL), 3)
        self.assertEqual(len(self.ev.specs), 3)  # b2 and d never reached an experiment
        if os.environ.get("REHEARSAL_VERBOSE"):
            print("\n" + "\n".join(self.log))


if __name__ == "__main__":
    unittest.main()
