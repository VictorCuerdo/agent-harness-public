"""The brake text (Freno) is where the prompts say it is, the class gate is in the seats, the file jail denies what it
promises, and the protected-paths pre-commit template blocks. No model calls.
"""
import importlib.util
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "lib"))
import harness  # noqa: E402
import render  # noqa: E402


def read(*p):
    return (REPO.joinpath(*p)).read_text(encoding="utf-8")


class Brake(unittest.TestCase):
    def render(self, profile, name):
        args = type("A", (), dict(prefix=None, config=str(REPO / "harness.example.yaml"), dry_run=True))()
        cx = harness.Ctx(args)
        acc = next(a for a in harness.accounts(cx) if a["profile"] == profile)
        return render.render(read("profiles", profile, name), harness.context(cx, acc), name)

    def test_claude_md_leads_with_the_brake(self):
        t = self.render("company-os", "CLAUDE.md.tmpl")
        self.assertLess(t.index("# Freno"), t.index("# One-person company OS"))
        self.assertLess(t.index("# User model"), t.index("# Freno"))
        for cls in ("Responder", "Parche", "Feature", "Release"):
            self.assertIn(cls + ":", t)
        self.assertIn("go down, never up", t)
        self.assertIn("This brake beats any product work", t)
        self.assertNotIn("On ANY", t)

    def test_agents_md_starts_with_the_brake_and_carries_red_lines(self):
        t = self.render("company-os", "AGENTS.md.tmpl")
        self.assertTrue(t.startswith("# Freno"))
        self.assertIn("Delegation depth is 1", t)
        self.assertIn("1. Nothing publishes publicly", t)

    def test_skills_and_seats_keep_the_class_gate(self):
        company = read("skills", "company-os", "SKILL.md")
        self.assertLess(company.index("## Brake"), company.index("## Playbooks"))
        self.assertIn("Playbooks are not the default", company)
        self.assertIn("Two review rounds", company.replace("two review rounds", "Two review rounds"))
        for seat in ("a2-builder", "a3-qa-compliance", "a13-test-engineering"):
            self.assertIn("CLASS GATE", read("profiles", "company-os", "codex-agents", seat + ".toml"))
        self.assertIn("When this file applies", read("skills", "construction-standards", "SKILL.md"))
        adv = read("skills", "adversarial-verification", "SKILL.md")
        self.assertLess(adv.index("Class gate"), adv.index("Product verification model"))
        self.assertNotIn("must NEVER apply this", read("skills", "lazy-ladder", "SKILL.md"))

    def test_every_profile_skill_and_core_agent_exists(self):
        import miniyaml
        for prof in ("company-os", "corporate-ops"):
            p = miniyaml.load(REPO / "profiles" / prof / "profile.yaml")
            for s in p["skills"]:
                self.assertTrue((REPO / "skills" / s / "SKILL.md").is_file(), s)
            for a in p["core_agents"]:
                self.assertTrue((REPO / "core" / "agents" / f"{a}.md").is_file(), a)


class Jail(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        spec = importlib.util.spec_from_file_location("file_jail", REPO / "bin" / "file-jail.py")
        cls.j = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cls.j)
        cls.home = os.path.expanduser("~")

    def test_denies_desktop_home_root_and_tmp(self):
        cwd = str(REPO)
        self.assertEqual(self.j.decide(os.path.join(self.home, "Desktop", "note.txt"), cwd), "deny")
        self.assertEqual(self.j.decide(os.path.join(self.home, "stray.txt"), cwd), "deny")
        self.assertEqual(self.j.decide("/tmp/out.json", cwd), "deny")

    def test_allows_the_repo_handoffs_and_constitution(self):
        cwd = str(REPO)
        self.assertEqual(self.j.decide(str(REPO / "memory" / "handoffs" / "x.md"), cwd), "allow")
        self.assertEqual(self.j.decide(str(REPO / "README.md"), cwd), "allow")
        self.assertEqual(self.j.decide(os.path.join(self.home, ".agents", "skills", "company-os", "SKILL.md"), cwd), "allow")
        self.assertEqual(self.j.decide(os.path.join(self.home, ".claude", "CLAUDE.md"), cwd), "allow")

    def test_shell_redirects_are_caught(self):
        _, paths = self.j.paths_from_payload({"cwd": str(REPO), "command": f"echo hi > {self.home}/Desktop/n.txt"})
        self.assertTrue(paths and self.j.decide(paths[0], str(REPO)) == "deny")
        _, paths = self.j.paths_from_payload({"cwd": str(REPO), "tool_input": {"command": "echo hi > notes.txt"}})
        self.assertTrue(paths and self.j.decide(paths[0], str(REPO)) == "allow")


class PreCommitTemplate(unittest.TestCase):
    def test_blocks_protected_paths_unless_approved(self):
        hook = REPO / "skills" / "company-bootstrap" / "templates" / "pre-commit"
        d = Path(tempfile.mkdtemp())
        sh = lambda *a, **k: subprocess.run(a, cwd=d, capture_output=True, text=True, **k)  # noqa: E731
        sh("git", "init", "-q")
        (d / "PROTECTED_PATHS.md").write_text("# protected\nauth/\n**/.env*\n")
        (d / "auth").mkdir()
        (d / "auth" / "x.py").write_text("a")
        (d / "src.py").write_text("b")
        sh("git", "add", "src.py")
        self.assertEqual(sh("bash", str(hook)).returncode, 0)
        sh("git", "add", "auth/x.py")
        r = sh("bash", str(hook))
        self.assertEqual(r.returncode, 1)
        self.assertIn("auth/x.py", r.stderr)
        self.assertEqual(subprocess.run(["bash", str(hook)], cwd=d, env=dict(os.environ, APPROVED_BY_CEO="1")).returncode, 0)


if __name__ == "__main__":
    unittest.main()
