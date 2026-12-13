"""ops/machine_merge.py: snapshot an existing machine, install over it, prove nothing local was lost, promote safely."""
import json
import subprocess
import sys
import tarfile
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
MM = REPO / "ops" / "machine_merge.py"


def run(*args):
    return subprocess.run([sys.executable, *map(str, args)], cwd=REPO, capture_output=True, text=True)


def put(p, text):
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text)
    return p


def machine(root, agents_home=False):
    """A laptop that already has its own setup."""
    h = root / "home"
    c = h / ".claude"
    put(c / "CLAUDE.md", "My own rule.\n")
    put(c / "skills" / "my-skill" / "SKILL.md", "---\nname: my-skill\ndescription: x\n---\n")
    put(c / "skills" / "recall" / "SKILL.md", "---\nname: recall\ndescription: mine\n---\n")      # same name as a harness skill
    put(c / "agents" / "builder.md", "---\nname: builder\ndescription: mine\n---\n")              # same name as a core agent
    put(c / "agents" / "mine.md", "---\nname: mine\ndescription: m\n---\n")
    put(c / "commands" / "x.md", "hi\n")
    put(c / "settings.json", json.dumps({"hooks": {"Stop": [{"hooks": [{"type": "command", "command": "say done"}]}]},
                                         "mcpServers": {"svc": {"env": {"TOKEN": "fake-value-123"}}}}))
    put(c / ".credentials.json", "{}")
    put(c / "projects" / "-w-foo" / "memory" / "a.md", "note\n")
    put(c / "projects" / "-w-foo" / "s.jsonl", "{}\n")
    put(h / ".codex" / "agents" / "builder.toml", 'name = "builder"\n')
    put(h / ".codex" / "agents" / "custom.toml", 'name = "custom"\n')
    put(h / ".codex" / "AGENTS.md", "Codex rule.\n")
    put(h / "work" / "foo" / "CLAUDE.md", "project rule\n")
    put(h / ".claude.json", json.dumps({"projects": {str(h / "work" / "foo"): {}}}))
    if agents_home:
        put(h / ".agents" / "skills" / "grok-skill" / "SKILL.md", "s\n")
    cfg = put(root / "h.yaml", "accounts:\n  - name: a\n    config_dir: ~/.claude\n    profile: corporate-ops\n")
    return h, cfg


class Flow(unittest.TestCase):
    def setUp(self):
        self.t = Path(tempfile.mkdtemp(prefix="mm-")).resolve()

    def snap(self, h, cfg):
        r = run(MM, "snapshot", "--prefix", h, "--config", cfg, "--out", self.t / "snap")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        return json.loads((self.t / "snap" / "inventory.json").read_text())

    def status(self, inv, name):
        return next(i["status"] for i in inv["items"] if i["name"] == name)

    def test_snapshot_classifies_and_changes_nothing(self):
        h, cfg = machine(self.t, agents_home=True)
        before = sorted(str(p) for p in h.rglob("*"))
        inv = self.snap(h, cfg)
        self.assertEqual(sorted(str(p) for p in h.rglob("*")), before)          # read-only
        self.assertEqual(self.status(inv, "my-skill"), "kept")
        self.assertEqual(self.status(inv, "recall"), "shadowed")
        self.assertEqual(self.status(inv, "builder.md"), "shadowed")
        self.assertEqual(self.status(inv, "builder.toml"), "replaced")
        self.assertEqual(self.status(inv, "custom.toml"), "kept")
        self.assertEqual(self.status(inv, "CLAUDE.md (own text)"), "merged")
        self.assertEqual(self.status(inv, "grok-skill"), "blocker")
        self.assertEqual(self.status(inv, "svc"), "outside")
        self.assertEqual(self.status(inv, "foo/CLAUDE.md"), "outside")
        report = (self.t / "snap" / "report.md").read_text()
        self.assertNotIn("fake-value-123", report + (self.t / "snap" / "inventory.json").read_text())
        names = tarfile.open(self.t / "snap" / "backup.tar.gz").getnames()
        self.assertIn(".claude/CLAUDE.md", names)
        self.assertIn(".claude/projects/-w-foo/memory/a.md", names)
        self.assertNotIn(".claude/.credentials.json", names)                    # credential files stay out
        self.assertNotIn(".claude/projects/-w-foo/s.jsonl", names)              # transcripts only on request

    def test_install_then_verify_keeps_everything_local(self):
        h, cfg = machine(self.t)
        self.snap(h, cfg)
        r = run(REPO / "lib" / "harness.py", "install", "--prefix", h, "--config", cfg, "--no-schedules")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        v = run(MM, "verify", self.t / "snap" / "inventory.json", "--prefix", h)
        self.assertEqual(v.returncode, 0, v.stdout)
        self.assertIn("nothing local lost", v.stdout)
        self.assertTrue(list((h / ".codex" / "agents").glob("builder.toml.bak-*")))
        self.assertTrue((h / ".claude" / "CLAUDE.md").read_text().startswith("My own rule."))

    def test_verify_flags_what_adopt_moved_away(self):
        h, cfg = machine(self.t, agents_home=True)
        self.snap(h, cfg)
        r = run(REPO / "lib" / "harness.py", "install", "--prefix", h, "--config", cfg, "--no-schedules", "--adopt")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        v = run(MM, "verify", self.t / "snap" / "inventory.json", "--prefix", h)
        self.assertEqual(v.returncode, 1)
        self.assertIn("grok-skill", v.stdout)
        self.assertIn("moved by --adopt", v.stdout)

    def test_verify_flags_lost_local_text(self):
        h, cfg = machine(self.t)
        self.snap(h, cfg)
        (h / ".claude" / "skills" / "my-skill" / "SKILL.md").unlink()
        (h / ".claude" / "CLAUDE.md").write_text("something else\n")
        v = run(MM, "verify", self.t / "snap" / "inventory.json", "--prefix", h)
        self.assertEqual(v.returncode, 1)
        self.assertIn("my-skill", v.stdout)
        self.assertIn("CLAUDE.md", v.stdout)


class Promote(unittest.TestCase):
    def setUp(self):
        self.t = Path(tempfile.mkdtemp(prefix="mmp-")).resolve()
        self.repo = self.t / "repo"
        (self.repo / "skills").mkdir(parents=True)
        (self.repo / "core" / "agents").mkdir(parents=True)

    def test_dry_run_then_copy(self):
        s = put(self.t / "s" / "nice" / "SKILL.md", "---\nname: nice\ndescription: d\n---\n").parent
        r = run(MM, "promote", s, "--as", "skill", "--repo", self.repo)
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertIn("dry-run", r.stdout)
        self.assertFalse((self.repo / "skills" / "nice").exists())
        r = run(MM, "promote", s, "--as", "skill", "--repo", self.repo, "--yes")
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertTrue((self.repo / "skills" / "nice" / "SKILL.md").is_file())
        r = run(MM, "promote", s, "--as", "skill", "--repo", self.repo, "--yes")
        self.assertEqual(r.returncode, 2)                                         # never overwrites

    def test_refuses_credentials(self):
        s = put(self.t / "s" / "leaky" / "SKILL.md", "---\nname: leaky\ndescription: d\n---\n").parent
        put(s / "notes.md", "key: AKIA" + "ABCDEFGHIJKLMNOP\n")
        r = run(MM, "promote", s, "--as", "skill", "--repo", self.repo, "--yes")
        self.assertEqual(r.returncode, 1, r.stdout)
        self.assertIn("REFUSED", r.stdout)
        self.assertNotIn("ABCDEFGHIJKLMNOP", r.stdout)
        self.assertFalse((self.repo / "skills" / "leaky").exists())

    def test_agent_needs_frontmatter(self):
        bad = put(self.t / "a" / "x.md", "no header\n")
        self.assertEqual(run(MM, "promote", bad, "--as", "agent", "--repo", self.repo, "--yes").returncode, 1)
        good = put(self.t / "a" / "y.md", "---\nname: y\ndescription: d\n---\nbody\n")
        self.assertEqual(run(MM, "promote", good, "--as", "agent", "--repo", self.repo, "--yes").returncode, 0)
        self.assertTrue((self.repo / "core" / "agents" / "y.md").is_file())


if __name__ == "__main__":
    unittest.main()
