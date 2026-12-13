"""The harness outside Claude Code: hooks for Codex and Cursor, and the payloads those tools send to file-jail."""
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent


def run(*args):
    return subprocess.run([sys.executable, str(REPO / "lib" / "harness.py"), *args], cwd=REPO, capture_output=True, text=True)


def cfg(p, jail=True, secrets=True):
    c = p / "h.yaml"
    c.write_text("accounts:\n  - name: a\n    config_dir: ~/.claude\n    profile: corporate-ops\n"
                 f"hooks:\n  file_jail: {'true' if jail else 'false'}\n  protect_secrets: {'true' if secrets else 'false'}\n")
    return c


class Hooks(unittest.TestCase):
    def setUp(self):
        self.p = Path(tempfile.mkdtemp(prefix="hx-")).resolve()

    def inst(self, c):
        r = run("install", "--prefix", str(self.p), "--config", str(c))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_codex_and_cursor_get_the_jail_when_it_is_on(self):
        self.inst(cfg(self.p))
        cx = json.loads((self.p / ".codex/hooks.json").read_text())["hooks"]["PreToolUse"]
        cmds = [h["command"] for g in cx for h in g["hooks"]]
        self.assertTrue(all(g["matcher"] == "Bash|apply_patch" for g in cx))
        self.assertTrue(any(c.endswith("bin/file-jail.py codex") for c in cmds), cmds)
        self.assertTrue(any(c.endswith("core/hooks/protect_secrets.py") for c in cmds), cmds)
        cu = json.loads((self.p / ".cursor/hooks.json").read_text())
        self.assertEqual(cu["version"], 1)
        self.assertTrue(cu["hooks"]["beforeShellExecution"][0]["command"].endswith("bin/file-jail.py cursor"))

    def test_with_the_jail_off_cursor_gets_nothing(self):
        self.inst(cfg(self.p, jail=False))
        self.assertFalse((self.p / ".cursor/hooks.json").exists())
        cmds = [h["command"] for g in json.loads((self.p / ".codex/hooks.json").read_text())["hooks"]["PreToolUse"] for h in g["hooks"]]
        self.assertFalse(any("file-jail" in c for c in cmds))

    def test_existing_user_hooks_are_kept_and_restored_on_uninstall(self):
        own = {"hooks": {"Stop": [{"hooks": [{"type": "command", "command": "say done"}]}]}}
        (self.p / ".codex").mkdir()
        (self.p / ".codex/hooks.json").write_text(json.dumps(own))
        self.inst(cfg(self.p))
        merged = json.loads((self.p / ".codex/hooks.json").read_text())["hooks"]
        self.assertEqual(merged["Stop"], own["hooks"]["Stop"])
        self.assertIn("PreToolUse", merged)
        r = run("uninstall", "--prefix", str(self.p))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(json.loads((self.p / ".codex/hooks.json").read_text()), own)
        self.assertFalse((self.p / ".cursor/hooks.json").exists())


class JailPayloads(unittest.TestCase):
    """The payload shapes Codex and Cursor send, as their sources and published types describe them."""
    @classmethod
    def setUpClass(cls):
        cls.repo = Path(tempfile.mkdtemp(prefix="jailrepo-", dir=os.path.expanduser("~"))).resolve()
        subprocess.run(["git", "init", "-q", str(cls.repo)], check=True)

    @classmethod
    def tearDownClass(cls):
        import shutil
        shutil.rmtree(cls.repo, ignore_errors=True)

    def jail(self, harness, payload):
        r = subprocess.run([sys.executable, str(REPO / "bin" / "file-jail.py"), harness], input=json.dumps(payload), capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        return json.loads(r.stdout) if r.stdout.strip() else None

    def test_codex_apply_patch_outside_the_repo_is_denied(self):
        patch = "*** Begin Patch\n*** Add File: " + os.path.expanduser("~/Desktop/n.txt") + "\n+hi\n*** End Patch"
        out = self.jail("codex", {"hook_event_name": "PreToolUse", "cwd": str(self.repo), "tool_name": "apply_patch", "tool_input": {"command": patch}})
        self.assertEqual(out["hookSpecificOutput"]["permissionDecision"], "deny")

    def test_codex_apply_patch_inside_the_repo_is_allowed_silently(self):
        patch = "*** Begin Patch\n*** Add File: notes.txt\n+hi\n*** End Patch"
        self.assertIsNone(self.jail("codex", {"cwd": str(self.repo), "tool_name": "apply_patch", "tool_input": {"command": patch}}))

    def test_cursor_shell_write_outside_the_workspace_is_denied(self):
        out = self.jail("cursor", {"hook_event_name": "beforeShellExecution", "command": "echo hi > ~/Desktop/n.txt", "workspace_roots": [str(self.repo)]})
        self.assertEqual(out["permission"], "deny")
        self.assertIn("File jail", out["agentMessage"])
        ok = self.jail("cursor", {"hook_event_name": "beforeShellExecution", "command": "echo hi > notes.txt", "workspace_roots": [str(self.repo)]})
        self.assertEqual(ok, {"permission": "allow"})


def codex_adapter():
    spec = importlib.util.spec_from_file_location("codex_adapter", REPO / "adapters" / "codex" / "adapter.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def role(md):
    import tomllib
    return tomllib.loads(codex_adapter().render(md, "x.md"))


class CodexRoles(unittest.TestCase):
    def test_every_core_agent_renders_to_a_valid_codex_role(self):
        import tomllib
        cx = codex_adapter()
        names = sorted(p.stem for p in (REPO / "core" / "agents").glob("*.md"))
        for fname, text in cx.build(REPO, names).items():
            d = tomllib.loads(text)
            fm, body = cx.frontmatter((REPO / "core" / "agents" / fname.replace(".toml", ".md")).read_text())
            self.assertEqual((d["name"], d["description"]), (fm["name"], fm["description"]), fname)
            self.assertEqual(d["developer_instructions"].strip(), body.strip(), fname)
            self.assertNotIn("model", d, "Claude model names never reach Codex")

    def test_sandbox_follows_the_write_tools(self):
        self.assertEqual(role("---\nname: x\ndescription: d\ntools: Read, Grep, Bash\n---\nbody\n")["sandbox_mode"], "read-only")
        self.assertEqual(role("---\nname: x\ndescription: d\ntools: Read, Edit\n---\nbody\n")["sandbox_mode"], "workspace-write")
        self.assertEqual(role("---\nname: x\ndescription: d\n---\nbody\n")["sandbox_mode"], "workspace-write", "no tools line: every tool")

    def test_awkward_bodies_survive_the_round_trip(self):
        body = 'quotes "x", triple \'\'\' and """ and a backslash \\ end\n'
        d = role('---\nname: x\ndescription: say "hi"\n---\n' + body)
        self.assertEqual(d["developer_instructions"].strip(), body.strip())
        self.assertEqual(d["description"], 'say "hi"')

    def test_install_writes_core_roles_and_the_seat_sync_leaves_them_alone(self):
        p = Path(tempfile.mkdtemp(prefix="hx-")).resolve()
        r = run("install", "--prefix", str(p))   # the example config: company-os and corporate-ops
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        got = {x.name for x in (p / ".codex" / "agents").glob("*.toml")}
        self.assertTrue({"builder.toml", "planner.toml", "researcher.toml", "reviewer.toml", "tester.toml"} <= got, got)
        self.assertTrue(any(n.startswith("a1-") for n in got), "seats are still installed")
        self.assertTrue((p / ".claude" / "agents" / "researcher.md").is_symlink(), "Claude keeps reading the .md source")


class Grok(unittest.TestCase):
    def setUp(self):
        self.p = Path(tempfile.mkdtemp(prefix="hx-")).resolve()

    def test_with_a_claude_home_grok_needs_nothing_written(self):
        r = run("install", "--prefix", str(self.p), "--config", str(cfg(self.p)))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("grok: reads ~/.claude", r.stdout)
        self.assertFalse((self.p / ".grok").exists())

    def test_without_one_grok_gets_its_own_rules_and_hooks(self):
        c = self.p / "h.yaml"
        c.write_text("accounts:\n  - name: w\n    config_dir: ~/.config/claude-work\n    profile: corporate-ops\nhooks:\n  file_jail: true\n")
        r = run("install", "--prefix", str(self.p), "--config", str(c))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        rules = (self.p / ".grok/rules/agent-harness.md").read_text()
        self.assertEqual(rules.strip()[:40], (self.p / ".config/claude-work/CLAUDE.md").read_text().split("\n", 1)[1].strip()[:40])
        cmds = [h["command"] for g in json.loads((self.p / ".grok/hooks/agent-harness.json").read_text())["hooks"]["PreToolUse"] for h in g["hooks"]]
        self.assertTrue(all("~" not in x and str(self.p) in x for x in cmds), cmds)
        u = run("uninstall", "--prefix", str(self.p))
        self.assertEqual(u.returncode, 0, u.stdout + u.stderr)
        self.assertFalse((self.p / ".grok/rules/agent-harness.md").exists())


class SecretsHookPayloads(unittest.TestCase):
    """protect_secrets.py reads Claude's, Codex's and Grok Build's payload shapes."""
    def rc(self, payload):
        return subprocess.run([sys.executable, "-I", str(REPO / "core" / "hooks" / "protect_secrets.py")],
                              input=json.dumps(payload), capture_output=True, text=True).returncode

    def test_claude(self):
        self.assertEqual(self.rc({"tool_name": "Read", "tool_input": {"file_path": "/r/.env"}}), 2)

    def test_grok_camel_case_and_tool_names(self):
        self.assertEqual(self.rc({"toolName": "read_file", "toolInput": {"path": "/r/.env.local"}}), 2)
        self.assertEqual(self.rc({"toolName": "run_terminal_command", "toolInput": {"command": "cat .env"}}), 2)
        self.assertEqual(self.rc({"toolName": "run_terminal_command", "toolInput": {"command": "ls -la"}}), 0)

    def test_codex_patch_on_a_env_file(self):
        patch = lambda f: {"tool_name": "apply_patch", "tool_input": {"command": f"*** Begin Patch\n*** Update File: {f}\n@@\n-a\n+b\n*** End Patch"}}  # noqa: E731
        self.assertEqual(self.rc(patch("app/.env")), 2)
        self.assertEqual(self.rc(patch("app/.env.example")), 0)
        self.assertEqual(self.rc(patch("app/main.py")), 0)


if __name__ == "__main__":
    unittest.main()
