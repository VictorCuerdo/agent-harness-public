"""scripts/harness_update.py: installs only release tags, snapshots and verifies, schedules per OS without running it."""
import importlib.util
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("harness_update", REPO / "scripts" / "harness_update.py")
U = importlib.util.module_from_spec(spec)
spec.loader.exec_module(U)


def sh(cwd, *args):
    return subprocess.run(list(args), cwd=cwd, capture_output=True, text=True, check=True).stdout


class Tags(unittest.TestCase):
    def test_newest_is_by_version_not_by_text(self):
        self.assertEqual(U.newest_tag(["harness-v2", "harness-v10", "harness-v9.1", "v99", "harness-vx"]), "harness-v10")
        self.assertEqual(U.newest_tag(["harness-v1.2", "harness-v1.10"]), "harness-v1.10")
        self.assertIsNone(U.newest_tag(["main", "v1"]))


class Plans(unittest.TestCase):
    def setUp(self):
        self.home = Path(tempfile.mkdtemp(prefix="hu-plan-")).resolve()
        self.cfg = self.home / "agent-harness" / "harness.yaml"

    def test_macos_launchd(self):
        files, cmds = U.plan("darwin", "09:41", self.cfg, None, self.home)
        (p, text), = files.items()
        self.assertEqual(p, self.home / "Library" / "LaunchAgents" / "com.agent-harness.update.plist")
        self.assertIn("<integer>9</integer>", text)
        self.assertIn("<integer>41</integer>", text)
        self.assertIn("<string>run</string>", text)
        self.assertEqual(cmds[-1][:2], ["launchctl", "bootstrap"])

    def test_linux_cron_and_systemd(self):
        _, cmds = U.plan("linux-cron", "07:05", self.cfg, None, self.home)
        line = cmds[0][2]
        self.assertTrue(line.startswith("5 7 * * * "), line)
        self.assertIn("harness_update.py run --config", line)
        self.assertTrue(line.endswith(U.MARK))
        files, cmds = U.plan("linux-systemd", "07:05", self.cfg, None, self.home)
        timer = files[self.home / ".config" / "systemd" / "user" / "agent-harness-update.timer"]
        self.assertIn("OnCalendar=*-*-* 07:05:00", timer)
        self.assertIn(["systemctl", "--user", "enable", "--now", "agent-harness-update.timer"], cmds)

    def test_windows_task_scheduler(self):
        _, cmds = U.plan("windows", "18:30", self.cfg, None, self.home)
        c = cmds[0]
        self.assertEqual(c[:2], ["schtasks", "/Create"])
        self.assertEqual(c[c.index("/SC") + 1], "DAILY")
        self.assertEqual(c[c.index("/ST") + 1], "18:30")
        self.assertIn("harness_update.py", c[c.index("/TR") + 1])

    def test_schedule_dry_run_writes_nothing(self):
        r = subprocess.run([sys.executable, str(REPO / "scripts" / "harness_update.py"), "schedule", "--system", "linux-systemd",
                            "--dry-run", "--prefix", str(self.home)], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertFalse((self.home / ".config").exists())
        self.assertIn("OnCalendar", r.stdout)


class Run(unittest.TestCase):
    """A shallow clone of this commit stands in for a machine's checkout; tags are made in it (no remote, no fetch)."""

    @classmethod
    def setUpClass(cls):
        cls.t = Path(tempfile.mkdtemp(prefix="hu-run-")).resolve()
        cls.co = cls.t / "checkout"
        sh(cls.t, "git", "clone", "-q", "--no-tags", "--depth", "1", f"file://{REPO}", str(cls.co))   # a release tag in this repo must not leak in
        sh(cls.co, "git", "remote", "remove", "origin")
        for k, v in (("user.name", "t"), ("user.email", "t@example.invalid")):
            sh(cls.co, "git", "config", k, v)
        cls.home = cls.t / "home"
        (cls.home / ".claude").mkdir(parents=True)
        (cls.home / ".claude" / "CLAUDE.md").write_text("My own rule.\n")
        (cls.co / "harness.yaml").write_text("accounts:\n  - name: a\n    config_dir: ~/.claude\n    profile: corporate-ops\n"
                                             "schedules:\n  enabled: false\n")

    def up(self, *extra):
        return subprocess.run([sys.executable, str(self.co / "scripts" / "harness_update.py"), "run", "--prefix", str(self.home), *extra],
                              capture_output=True, text=True, env={"PATH": "/usr/bin:/bin", "HOME": str(self.home)})

    def test_1_no_tag_installs_nothing(self):
        r = self.up()
        self.assertEqual(r.returncode, 1)
        self.assertIn("no harness-v* tag", r.stdout)
        self.assertFalse((self.home / ".agents").exists())

    def test_2_installs_the_tag_then_is_idle(self):
        sh(self.co, "git", "tag", "harness-v1")
        r = self.up()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        state = json.loads((self.home / ".local" / "share" / "agent-harness" / "harness-update.json").read_text())
        self.assertEqual(state["tag"], "harness-v1")
        self.assertTrue((Path(state["snapshot"]) / "inventory.json").is_file())          # snapshot before install
        self.assertTrue((self.home / ".claude" / "CLAUDE.md").read_text().startswith("My own rule."))
        log = (self.home / ".local" / "share" / "agent-harness" / "logs" / "harness-update.log").read_text()
        self.assertIn("verify: verify: nothing local lost", log)
        r = self.up()
        self.assertEqual(r.returncode, 0)
        self.assertIn("up to date at harness-v1", r.stdout)

    def test_3_local_edits_block_the_next_release(self):
        (self.co / "README.md").write_text((self.co / "README.md").read_text() + "\nlocal edit\n")
        sh(self.co, "git", "commit", "-qam", "next")          # a newer commit, tagged as the next release
        sh(self.co, "git", "tag", "harness-v2")
        sh(self.co, "git", "checkout", "-q", "harness-v1")
        (self.co / "README.md").write_text("edited by hand\n")
        try:
            r = self.up()
            self.assertEqual(r.returncode, 1)
            self.assertIn("local edits", r.stdout)
            self.assertEqual(sh(self.co, "git", "describe", "--tags").strip(), "harness-v1")   # stayed where it was
        finally:
            sh(self.co, "git", "checkout", "-q", "--", "README.md")


if __name__ == "__main__":
    unittest.main()
