"""A fresh install never applies a change on its own: autonomy starts at "propose" and only a person turns on "fence".
Self-contained (no fence.json, no sandbox module), so it runs from a plain clone."""
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import core  # noqa: E402


class SafeDefaults(unittest.TestCase):
    def test_the_default_policy_is_propose(self):
        self.assertEqual(core.DEFAULTS["autonomy"], "propose")

    def test_the_config_written_on_the_first_run_says_propose(self):
        d = Path(tempfile.mkdtemp(prefix="aud-defaults-"))
        c = core.Ctx(d)
        self.assertEqual(json.loads((d / "config.json").read_text())["autonomy"], "propose")
        self.assertEqual(c.policy()["autonomy"], "propose")

    def test_a_config_without_the_key_reads_as_propose(self):
        d = Path(tempfile.mkdtemp(prefix="aud-defaults-"))
        (d / "config.json").write_text(json.dumps({"hash_salt": "s"}))
        self.assertEqual(core.Ctx(d).policy()["autonomy"], "propose")

    def test_a_person_still_turns_fence_on_explicitly(self):
        d = Path(tempfile.mkdtemp(prefix="aud-defaults-"))
        c = core.Ctx(d)
        c.set_cfg("autonomy", "fence")
        self.assertEqual(core.Ctx(d).policy()["autonomy"], "fence")


if __name__ == "__main__":
    unittest.main()
