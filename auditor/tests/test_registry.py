"""Self-updating registry: add, remove, change, park, unpark, rename, caps, OVER_CAP when a skill appears unannounced."""
import shutil
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from fixtures import jl, make_ctx  # noqa: E402

import gates  # noqa: E402
import registry  # noqa: E402


def write_skill(root, name, desc="Do the thing. Use when asked.", body="# Title\nline one\nline two\n", extra="", dirname=None):
    d = Path(root) / (dirname or name)
    d.mkdir(parents=True, exist_ok=True)
    (d / "SKILL.md").write_text(f"---\nname: {name}\ndescription: {desc}\n{extra}---\n\n{body}")
    return d


class Registry(unittest.TestCase):
    def setUp(self):
        self.ctx = make_ctx()
        t = self.ctx.tmp
        self.active, self.parked, self.synced = t / "skills", t / "parked", t / "skills" / "synced"
        self.ctx.cfg["skill_roots"] = [{"path": str(self.active), "state": "active", "kind": "first_party"},
                                       {"path": str(self.parked), "state": "parked", "kind": "first_party"}]
        self.active.mkdir()
        self.parked.mkdir()
        write_skill(self.active, "alpha")
        write_skill(self.active, "beta", extra="disable-model-invocation: true\n")
        write_skill(self.synced / "bucket-1", "vendor-x")  # one level deeper, under a third-party dir
        (self.ctx.tmp / "agents").mkdir()
        (self.ctx.tmp / "agents" / "worker.md").write_text("---\nname: worker\nmodel: sonnet\n---\nbody\n")
        self.ctx.cfg["agent_roots"] = [str(self.ctx.tmp / "agents")]

    def events(self):
        return [(e["event"], e["name"]) for e in jl(self.ctx.p("registry_events.jsonl"))]

    def test_first_run_discovers_kinds_caps_and_agents(self):
        reg, ev, _ = registry.refresh(self.ctx)
        self.assertEqual({k: (s["kind"], s["state"]) for k, s in reg["skills"].items()},
                         {"alpha": ("first_party", "active"), "beta": ("first_party", "active"), "vendor-x": ("third_party", "active")})
        self.assertTrue(reg["skills"]["beta"]["disable_model_invocation"])
        self.assertEqual(self.ctx.cfg["skill_cap"], 2)  # measured active first-party count, third-party excluded
        n, b = registry.standing(reg["skills"])
        self.assertEqual(n, 2)
        self.assertEqual(self.ctx.cfg["desc_bytes_cap"], -(-b * 103 // 100))  # only model-invocable descriptions count, +3%
        self.assertIn("worker", reg["agents"])
        self.assertEqual(reg["skills"]["alpha"]["first_seen_basis"], "birthtime" if reg["skills"]["alpha"]["birth_basis"] == "birthtime" else "mtime")
        self.assertEqual(registry.refresh(self.ctx)[1], [])  # nothing changed: no events

    def test_add_remove_change_park_unpark_rename(self):
        registry.refresh(self.ctx)
        write_skill(self.active, "gamma")
        self.assertEqual(registry.refresh(self.ctx)[1][0]["event"], "added")
        write_skill(self.active, "alpha", body="# Title\nchanged\n")
        self.assertIn(("changed", "alpha"), [(e["event"], e["name"]) for e in registry.refresh(self.ctx)[1]])
        shutil.rmtree(self.active / "gamma")
        reg, ev, removed = registry.refresh(self.ctx)
        self.assertEqual(([e["event"] for e in ev], removed), (["removed"], ["gamma"]))
        shutil.move(str(self.active / "alpha"), str(self.parked / "alpha"))
        reg, ev, _ = registry.refresh(self.ctx)
        self.assertEqual([(e["event"], e["state"]) for e in ev], [("parked", "parked")])
        self.assertEqual(reg["skills"]["alpha"]["state"], "parked")
        shutil.move(str(self.parked / "alpha"), str(self.active / "alpha"))
        self.assertEqual([e["event"] for e in registry.refresh(self.ctx)[1]], ["unparked"])
        # rename: same body, new name; history (first_seen) is kept
        first = registry.refresh(self.ctx)[0]["skills"]["beta"]["first_seen"]
        shutil.rmtree(self.active / "beta")
        write_skill(self.active, "beta-renamed", extra="disable-model-invocation: true\n")
        reg, ev, removed = registry.refresh(self.ctx)
        self.assertEqual([(e["event"], e.get("old_name")) for e in ev], [("renamed", "beta")])
        self.assertEqual((removed, reg["skills"]["beta-renamed"]["first_seen"]), ([], first))

    def test_unannounced_skill_triggers_over_cap_proposal(self):
        reg, _, _ = registry.refresh(self.ctx)  # caps measured now: 2 skills
        write_skill(self.active, "hand-added")  # the owner adds one by hand, no notice
        reg, ev, _ = registry.refresh(self.ctx)
        self.assertEqual([(e["event"], e["name"]) for e in ev], [("added", "hand-added")])
        self.assertEqual(reg["skills"]["hand-added"]["first_seen_basis"], "observed")
        new, _, _ = gates.sync(self.ctx, reg, [], [], {}, [])
        oc = [p for p in new if p["kind"] == "OVER_CAP"]
        self.assertEqual(len(oc), 1)
        self.assertEqual(oc[0]["numbers"]["count"], 3)
        self.assertEqual(oc[0]["numbers"]["skill_cap"], 2)
        self.assertTrue(oc[0]["numbers"]["lowest_use"])
        # the owner raises the cap: the next run resolves the proposal
        self.ctx.cfg["skill_cap"], self.ctx.cfg["desc_bytes_cap"] = 3, 100_000
        gates.sync(self.ctx, reg, [], [], {}, [])
        self.assertEqual(gates.load_proposals(self.ctx)[oc[0]["id"]]["state"], "resolved")

    def test_removed_skill_supersedes_its_open_update(self):
        registry.refresh(self.ctx)
        p = gates.new_proposal(self.ctx, "UPDATE", "alpha", {})
        shutil.rmtree(self.active / "alpha")
        reg, _, removed = registry.refresh(self.ctx)
        gates.sync(self.ctx, reg, [], [], {}, removed)
        q = gates.load_proposals(self.ctx)[p["id"]]
        self.assertEqual(q["state"], "superseded")
        self.assertEqual(q["history"][0]["state"], "pending")  # history kept

    def test_external_skills_are_tracked_never_retired(self):
        reg, _, _ = registry.refresh(self.ctx)
        reg = registry.add_externals(self.ctx, reg, {"plugin:docs": "2026-11-01T00:00:00Z", "alpha": "2026-11-01T00:00:00Z"})
        self.assertEqual(reg["skills"]["plugin:docs"]["kind"], "external")
        self.assertNotEqual(reg["skills"]["alpha"]["kind"], "external")
        reg2, _, _ = registry.refresh(self.ctx)  # externals survive a refresh
        self.assertIn("plugin:docs", reg2["skills"])
        u = gates.skill_usage(self.ctx, [], reg2)
        self.assertNotIn("plugin:docs", [c["name"] for c in gates.retire_candidates(self.ctx, u)])

    def test_frontmatter_variants(self):
        fm, body = registry.parse_frontmatter('---\nname: x\ndescription: >\n  folded text\n  continues\ndisable-model-invocation: "true"\n---\nbody\n')
        self.assertEqual((fm["name"], fm["description"], fm["disable-model-invocation"]), ("x", "folded text continues", "true"))
        self.assertEqual(registry.parse_frontmatter("no frontmatter")[0], {})

    def test_hidden_dirs_are_not_skills(self):
        # Claude Code moves removed skills to <root>/.trash/<id>/<name>/; they are not loaded, so they must not count (P-0006)
        write_skill(self.active / ".trash" / "1796405157924-x", "ghost", desc="x" * 700)
        names = {d.name for d, _ in registry.walk_skills(str(self.active), [])}
        self.assertIn("alpha", names)
        self.assertNotIn("ghost", names)

    def test_other_account_root_skips_third_party_and_cap(self):
        # The corporate skills folder is tracked as kind project; its synced Anthropic copies are skipped; caps unchanged (CEO 2026-12-08)
        corp = self.ctx.tmp / "corp-skills"
        write_skill(corp, "ops-request")
        write_skill(corp / "synced" / "bucket", "docx")
        before = registry.standing(registry.discover_skills(self.ctx))
        self.ctx.cfg["skill_roots"].append({"path": str(corp), "state": "active", "kind": "project", "skip_third_party": True})
        found = registry.discover_skills(self.ctx)
        self.assertEqual(found["ops-request"]["kind"], "project")
        self.assertFalse(any(k.startswith("docx") for k in found))
        self.assertEqual(registry.standing(found), before)


if __name__ == "__main__":
    unittest.main()
