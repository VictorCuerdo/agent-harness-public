"""RETIRE carries a deterministic 'referenced by' signal: whole-token counts per label, review vs park, no paths in any journal."""
import datetime as dt
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from fixtures import jl, make_ctx  # noqa: E402
from test_gates import NOW, cyc, skill  # noqa: E402
from test_registry import write_skill  # noqa: E402

import auditor  # noqa: E402
import card  # noqa: E402
import gates  # noqa: E402
import registry  # noqa: E402


def setup(ctx, names, agent_text="", eval_text="", **bodies):
    t = ctx.tmp
    root = t / "skills"
    root.mkdir(exist_ok=True)
    (t / "ag").mkdir(exist_ok=True)
    (t / "ev").mkdir(exist_ok=True)
    (t / "ag" / "worker.md").write_text(agent_text)
    (t / "ev" / "cases.py").write_text(eval_text)
    ctx.cfg["skill_roots"] = [{"path": str(root), "state": "active", "kind": "first_party"}]
    ctx.cfg["reference_roots"] = [{"glob": str(t / "ag" / "*.md"), "label": "agent"}, {"glob": str(t / "ev" / "*.py"), "label": "eval"},
                                  {"glob": "@active-skills", "label": "skill"}]
    for n in names:
        write_skill(root, n, body=bodies.get(n.replace("-", "_"), "# T\nline\n"))


class WholeToken(unittest.TestCase):
    def test_no_substring_hit_and_own_file_never_counts(self):
        ctx = make_ctx()
        setup(ctx, ["tone-x", "tone-x-v2", "other"], agent_text="uses tone-x-v2 only", eval_text='EXPECT = ["tone-x", "x"]',
              other="see tone-x, and tone_x-y")
        found = registry.discover_skills(ctx)
        registry.compute_refs(ctx, found)
        self.assertEqual(found["tone-x"]["refs"], {"eval": 1, "skill": 1})  # the agent file only has tone-x-v2; own SKILL.md excluded
        self.assertEqual(found["tone-x-v2"]["refs"], {"agent": 1})
        self.assertEqual(found["other"]["refs"], {})


def retire_reg(refs):
    s = {n: dict(skill(n, 120, size=100 + i), refs=r) for i, (n, r) in enumerate(refs.items())}
    return {"skills": s, "agents": {}}


class ReviewVsPark(unittest.TestCase):
    def setUp(self):
        self.ctx = make_ctx(now=NOW)
        self.cycles = [cyc(i, days=1 + i * 1.5) for i in range(40)]

    def test_referenced_skill_is_review_and_not_counted_for_park(self):
        reg = retire_reg({"alpha": {}, "beta": {"eval": 3, "agent": 1}, "gamma": {}})
        new, _, _ = gates.sync(self.ctx, reg, self.cycles, [], {}, [])
        (p,) = [x for x in new if x["kind"] == "RETIRE"]
        self.assertEqual(sorted(p["skills"]), ["alpha", "gamma"])  # beta is not recommended for parking
        self.assertEqual((p["numbers"]["count"], p["numbers"]["unreferenced"], p["numbers"]["referenced"]), (3, 2, 1))
        self.assertEqual({s["name"]: s["refs"] for s in p["numbers"]["skills"]}["beta"], {"eval": 3, "agent": 1})
        line = card.line(p)
        self.assertIn("3 skills idle: 2 unreferenced (rec park", line)
        self.assertIn("1 referenced (rec keep/review)", line)
        shown = auditor.show(self.ctx, p)
        self.assertIn("review (referenced) 1: beta (agent 1, eval 3)", shown)
        self.assertLessEqual(len(card.build(self.ctx, {p["id"]: p}, [])), 900)

    def test_show_prints_every_skill(self):
        reg = retire_reg({f"skill-number-{i:02d}": ({} if i % 2 else {"eval": 1}) for i in range(30)})
        new, _, _ = gates.sync(self.ctx, reg, self.cycles, [], {}, [])
        (p,) = [x for x in new if x["kind"] == "RETIRE"]
        shown = auditor.show(self.ctx, p)
        self.assertTrue(all(f"skill-number-{i:02d}" in shown for i in range(30)))

    def test_all_referenced_batch_opens_no_proposal_but_is_listed(self):
        reg = retire_reg({"alpha": {"eval": 2}, "beta": {"agent": 1}})
        new, queue, _ = gates.sync(self.ctx, reg, self.cycles, [], {}, [])
        self.assertEqual([p for p in new if p["kind"] == "RETIRE"], [])
        self.assertEqual(queue, [])
        u = gates.skill_usage(self.ctx, self.cycles, reg)
        self.assertEqual(u["alpha"]["refs"], {"eval": 2})
        self.ctx.p("registry.json").write_text(__import__("json").dumps(reg))
        self.assertIn("eval:2", auditor.usage_report(self.ctx))


class NoPathsLeak(unittest.TestCase):
    def test_reference_paths_stay_in_registry_json(self):
        ctx = make_ctx(now=dt.datetime(2026, 11, 25, 3, 30, tzinfo=dt.timezone.utc))
        setup(ctx, ["alpha-skill", "beta-skill"], agent_text="alpha-skill is used here", eval_text="beta-skill expected")
        auditor.run_once(ctx, no_llm=True, backfill=True)
        reg = __import__("json").loads(ctx.p("registry.json").read_text())
        self.assertEqual(reg["skills"]["alpha-skill"]["refs"], {"agent": 1})
        gates.new_proposal(ctx, "RETIRE", "retire-batch", {"count": 1, "unreferenced": 0, "referenced": 1,
                                                           "skills": [{"name": "alpha-skill", "refs": {"agent": 1}}]}, skills=[])
        needles = [str(ctx.tmp / "ag"), str(ctx.tmp / "ev"), "worker.md", "cases.py"]
        for f in ctx.data.rglob("*"):
            if f.is_file() and f.name not in ("registry.json", "config.json"):  # config.json holds the glob patterns the owner configured
                txt = f.read_text(errors="replace")
                self.assertFalse([n for n in needles if n in txt], f.name)
        self.assertFalse([n for n in needles if n in card.build(ctx, gates.load_proposals(ctx), [])])


if __name__ == "__main__":
    unittest.main()
