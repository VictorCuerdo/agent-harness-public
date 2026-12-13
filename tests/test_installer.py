"""Installer, doctor and uninstall against a throwaway prefix (no network, no model calls).
    python3 -m unittest discover -s tests -v
"""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "lib"))
import harness  # noqa: E402
import miniyaml  # noqa: E402
import render  # noqa: E402


def run(*args, cwd=REPO):
    return subprocess.run([sys.executable, str(REPO / "lib" / "harness.py"), *args], cwd=cwd, capture_output=True, text=True)


def tree(root):
    return {p.relative_to(root).as_posix(): p.read_bytes() for p in sorted(Path(root).rglob("*")) if p.is_file() and not p.is_symlink()}


class MiniYaml(unittest.TestCase):
    def test_subset(self):
        d = miniyaml.loads("a: 1\nb:\n  - x\n  - 'y z'\nc:\n  - n: p\n    q: [1, \"two\"]\n  - n: r\nd: {}\ne: null  # c\nf: \"a # b\"\n")
        self.assertEqual(d, {"a": 1, "b": ["x", "y z"], "c": [{"n": "p", "q": [1, "two"]}, {"n": "r"}], "d": {}, "e": None, "f": "a # b"})

    def test_rejects_unsupported(self):
        for bad in ("a: &x 1\n", "a: |\n  text\n", "a:\n\tb: 1\n", "a: 'open\n"):
            with self.assertRaises(ValueError):
                miniyaml.loads(bad)

    def test_example_config_parses(self):
        c = miniyaml.load(REPO / "harness.example.yaml")
        self.assertEqual([a["profile"] for a in c["accounts"]], ["company-os", "corporate-ops"])
        self.assertIs(c["schedules"]["enabled"], False)


class Render(unittest.TestCase):
    def test_blocks_and_vars(self):
        t = "a {{x}}\n{{#if on}}\nshown\n{{/if}}\n{{#if off}}\nhidden\n{{/if}}\nz {{#if on}}inline{{/if}}{{#if off}}no{{/if}}\n"
        self.assertEqual(render.render(t, {"x": 1, "on": True, "off": False}), "a 1\nshown\nz inline\n")

    def test_unknown_placeholder_fails(self):
        with self.assertRaises(render.RenderError):
            render.render("{{nope}}", {})

    def test_json_typed_and_dropped(self):
        out = render.render_json('{"a": "{{n}}", "b": "{{e}}", "c": ["{{e}}", "k"], "d": "x {{n}}"}', {"n": 3, "e": ""})
        self.assertEqual(out, {"a": 3, "c": ["k"], "d": "x 3"})

    def test_every_template_renders_with_the_example_config(self):
        cfg = miniyaml.load(REPO / "harness.example.yaml")
        args = type("A", (), dict(prefix=None, config=str(REPO / "harness.example.yaml"), dry_run=True))()
        cx = harness.Ctx(args)
        for acc in harness.accounts(cx):
            ctx = harness.context(cx, acc)
            for tname in ("CLAUDE.md.tmpl", "AGENTS.md.tmpl"):
                out = render.render((REPO / "profiles" / acc["profile"] / tname).read_text(), ctx, tname)
                self.assertNotIn("{{", out)
                self.assertNotIn("}}", out)
        self.assertTrue(cfg)


class Merge(unittest.TestCase):
    def test_existing_scalars_win_lists_union(self):
        cur = {"model": "mine", "env": {"A": "1"}, "permissions": {"deny": ["x"]}}
        frag = {"model": "theirs", "env": {"A": "2", "B": "3"}, "permissions": {"deny": ["x", "y"]}}
        out, added = harness.merge(cur, frag)
        self.assertEqual(out, {"model": "mine", "env": {"A": "1", "B": "3"}, "permissions": {"deny": ["x", "y"]}})
        self.assertEqual(sorted(added), ["env.B", "permissions.deny"])
        self.assertEqual(harness.merge(cur, frag, True)[0]["model"], "theirs")


class Install(unittest.TestCase):
    def setUp(self):
        self.p = Path(tempfile.mkdtemp(prefix="hx-")).resolve()

    def inst(self, *extra):
        r = run("install", "--prefix", str(self.p), *extra)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        return r

    def test_dry_run_writes_nothing(self):
        r = run("install", "--dry-run", "--prefix", str(self.p))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(tree(self.p), {})
        self.assertIn("[dry-run]", r.stdout)

    def test_install_doctor_idempotent_uninstall(self):
        self.inst()
        d = run("doctor", "--prefix", str(self.p))
        self.assertEqual(d.returncode, 0, d.stdout)
        self.assertIn("0 failures", d.stdout)
        before = tree(self.p)
        r2 = self.inst()
        self.assertEqual(tree(self.p), before, "second install must change nothing")
        self.assertFalse([f for f in before if ".bak-" in f], "second install must not create backups")
        self.assertIn("(0 written)", r2.stdout)
        # data dirs exist and are empty skeletons, nothing personal in the code dir
        self.assertTrue((self.p / ".claude/user-model/rules.jsonl").is_file())
        self.assertFalse((self.p / ".agents/user-model/accounts.json").read_text().count("/Users/") > 0)
        u = run("uninstall", "--prefix", str(self.p))
        self.assertEqual(u.returncode, 0, u.stdout + u.stderr)
        self.assertFalse((self.p / ".claude/CLAUDE.md").exists())
        self.assertFalse((self.p / ".claude/skills/lazy-ladder").exists())
        self.assertTrue((self.p / ".claude/user-model/rules.jsonl").exists(), "data survives uninstall")

    def test_user_files_are_backed_up_and_merged_not_replaced(self):
        c = self.p / ".claude"
        c.mkdir(parents=True)
        (c / "CLAUDE.md").write_text("# My own rules\nkeep me\n")
        (c / "settings.json").write_text(json.dumps({"model": "my-model", "permissions": {"deny": ["Bash(foo:*)"]}, "theme": "dark"}))
        self.inst()
        txt = (c / "CLAUDE.md").read_text()
        self.assertTrue(txt.startswith("# My own rules\nkeep me"))
        self.assertIn("BEGIN agent-harness (profile company-os)", txt)
        st = json.loads((c / "settings.json").read_text())
        self.assertEqual(st["model"], "my-model")
        self.assertEqual(st["theme"], "dark")
        self.assertIn("Bash(foo:*)", st["permissions"]["deny"])
        self.assertIn("Read(**/.env)", st["permissions"]["deny"])
        baks = sorted(x.name for x in c.glob("*.bak-*"))
        self.assertEqual(len(baks), 2, baks)
        self.assertEqual((c / baks[0]).read_text()[:12] in ("# My own rul", '{"model": "m'), True)
        run("uninstall", "--prefix", str(self.p))
        self.assertEqual((c / "CLAUDE.md").read_text().strip(), "# My own rules\nkeep me")
        self.assertEqual(json.loads((c / "settings.json").read_text())["model"], "my-model")
        self.assertNotIn("hooks", json.loads((c / "settings.json").read_text()))

    def test_existing_foreign_agents_dir_is_refused_without_adopt(self):
        (self.p / ".agents").mkdir()
        (self.p / ".agents" / "mine.txt").write_text("precious")
        r = run("install", "--prefix", str(self.p))
        self.assertEqual(r.returncode, 1)
        self.assertIn("--adopt", r.stderr)
        self.assertEqual((self.p / ".agents" / "mine.txt").read_text(), "precious")
        self.inst("--adopt")
        self.assertTrue(any(x.name.startswith(".agents.bak-") for x in self.p.iterdir()))

    def test_absolute_paths_outside_prefix_are_refused(self):
        cfg = self.p / "h.yaml"
        cfg.write_text("accounts:\n  - name: a\n    config_dir: /etc/claude\n    profile: company-os\n")
        r = run("install", "--prefix", str(self.p), "--config", str(cfg))
        self.assertEqual(r.returncode, 1)
        self.assertIn("--prefix", r.stderr)

    def test_one_account_corporate_only_and_link_mode(self):
        cfg = self.p / "h.yaml"
        cfg.write_text("user:\n  name: Sam\n  language: es\nmodels:\n  advisor: strong\naccounts:\n  - name: job\n    config_dir: ~/.claude\n    profile: corporate-ops\n"
                       "adapters:\n  codex: false\n  cursor:\n    enabled: true\n    projects: [\"~/proj\"]\n")
        self.inst("--config", str(cfg), "--link")
        self.assertTrue((self.p / ".agents/core").is_symlink())
        self.assertFalse((self.p / ".codex").exists())
        txt = (self.p / ".claude/CLAUDE.md").read_text()
        self.assertIn("Spanish", txt)
        self.assertIn("strong", txt)
        self.assertEqual(json.loads((self.p / ".claude/settings.json").read_text())["advisorModel"], "strong")
        self.assertTrue((self.p / "proj/.cursor/rules/00-engineering-core.mdc").is_file())
        d = run("doctor", "--prefix", str(self.p))
        self.assertEqual(d.returncode, 0, d.stdout)

    def test_schedules_render_but_never_load_under_prefix(self):
        cfg = self.p / "h.yaml"
        cfg.write_text("accounts:\n  - name: a\n    config_dir: ~/.claude\n    profile: company-os\nschedules:\n  enabled: true\n  mechanism: launchd\n  canary: true\n")
        r = self.inst("--config", str(cfg))
        plists = sorted((self.p / "Library/LaunchAgents").glob("*.plist"))
        self.assertEqual(len(plists), 3, r.stdout)
        text = plists[0].read_text()
        self.assertNotIn("{{", text)
        self.assertIn(str(self.p / ".agents"), text)
        if sys.platform == "darwin":
            for pl in plists:
                self.assertEqual(subprocess.run(["plutil", "-lint", str(pl)], capture_output=True).returncode, 0)
        cfg.write_text(cfg.read_text().replace("launchd", "cron"))
        self.inst("--config", str(cfg))
        self.assertIn("nightly.sh", (self.p / ".agents/ops/cron/harness.cron").read_text())

    def test_chatgpt_pack_fits_and_cursor_rules_exist(self):
        self.inst()
        g = self.p / ".local/share/agent-harness/dist/chatgpt"
        self.assertLessEqual(len((g / "custom-instructions-1-about-you.txt").read_text()), 1500)
        self.assertLessEqual(len((g / "custom-instructions-2-how-to-respond.txt").read_text()), 1500)
        self.assertLessEqual(len((g / "project-instructions.md").read_text()), 8000)
        m = (self.p / ".local/share/agent-harness/dist/cursor/00-engineering-core.mdc").read_text()
        self.assertIn("alwaysApply: true", m)
        self.assertIn("alwaysApply: false", (self.p / ".local/share/agent-harness/dist/cursor/20-company-os.mdc").read_text())

    def test_doctor_fails_on_a_broken_install(self):
        self.inst()
        (self.p / ".claude/skills/lazy-ladder").unlink()
        d = run("doctor", "--prefix", str(self.p))
        self.assertEqual(d.returncode, 1)
        self.assertIn("lazy-ladder", d.stdout)


if __name__ == "__main__":
    unittest.main()
