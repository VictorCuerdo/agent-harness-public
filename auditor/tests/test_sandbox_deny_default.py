"""A2.27 / A2.24 / N5: the profile starts from (deny default); the classes it leaves allowed are denied explicitly and asserted by the self-test."""
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "shared"))
import sandbox as S  # noqa: E402


class DenyDefault(unittest.TestCase):
    def setUp(self):
        self.w = os.path.realpath(tempfile.mkdtemp(prefix="sbx-dd-"))
        self.addCleanup(shutil.rmtree, self.w, ignore_errors=True)

    def test_profile_starts_from_deny_default_for_every_network_variant(self):
        for net in (True, False):
            p = S.profile(self.w, net)
            self.assertTrue(p.startswith("(version 1)(deny default)"))
            self.assertNotIn("(allow default)", p)
            for rule, _ in S.DENY_RULES:
                self.assertIn(rule, p)
            # the explicit denies come BEFORE the same-sandbox allows (last match wins)
            self.assertLess(p.index("(deny process-info*)"), p.index("(allow process-info* (target same-sandbox))"))

    def test_every_allow_rule_has_evidence(self):
        for rule, why in (*S.ALLOW_RULES, *S.DENY_RULES):
            self.assertTrue(rule.startswith("(") and len(why) > 20, rule)

    @unittest.skipUnless(S.available(), "no sandbox-exec")
    def test_selftest_fails_when_any_explicit_deny_is_dropped_or_re_allowed(self):
        real = S.profile
        e = S.env(Path(self.w))
        for rule, _ in S.DENY_RULES:
            with mock.patch.object(S, "profile", lambda *a, _r=rule, **k: real(*a, **k).replace(_r, "")):
                self.assertIn("explicit deny", S._deny_selftest(Path(self.w), True, [], e, 30) or "")
        for extra, word in (("(allow process-info*)", "process-info"), ("(allow iokit-get-properties)", "iokit"), ("(allow nvram*)", "nvram"),
                            ("(allow darwin-notification-post)", "darwin"), ("(allow network-bind)(allow network-inbound)", "network"),
                            ("(allow ipc-posix-shm)", "ipc-posix-shm"), ("(allow ipc-posix-sem)", "ipc-posix-sem"), ("(allow sysctl-read)", "outside the sandbox")):
            with mock.patch.object(S, "profile", lambda *a, _x=extra, **k: real(*a, **k) + _x):
                got = S._deny_selftest(Path(self.w), True, [], e, 30)
                self.assertIsNotNone(got, extra)
                self.assertIn(word, got, extra)

    @unittest.skipUnless(S.available(), "no sandbox-exec")
    def test_a_leaf_cannot_read_a_process_outside_its_sandbox_but_reads_itself(self):
        e = S.env(Path(self.w))
        self.assertIsNone(S._deny_selftest(Path(self.w), True, [], e, 30))
        self.assertIsNone(S._deny_selftest(Path(self.w), False, [], e, 30))


class UserDirsNeverPartial(unittest.TestCase):
    def test_a_failed_getconf_is_not_cached_and_the_profile_refuses(self):
        orig = list(S._USER_DIRS)
        S._USER_DIRS.clear()
        self.addCleanup(lambda: (S._USER_DIRS.clear(), S._USER_DIRS.extend(orig)))
        calls = []

        def run(argv, **k):
            calls.append(argv[-1])
            if argv[-1] == "DARWIN_USER_CACHE_DIR":
                raise subprocess.TimeoutExpired(argv, 10)
            return subprocess.CompletedProcess(argv, 0, stdout="/private/var/folders/xx/T/\n", stderr="")

        with mock.patch.object(S.subprocess, "run", run):
            partial = S.user_dirs()
            self.assertEqual(S._USER_DIRS, [])  # nothing cached
            with self.assertRaises(S.Refused):
                S.user_dirs(require=True)
            with self.assertRaises(S.Refused):
                S.profile(tempfile.gettempdir())
        self.assertEqual(calls.count("DARWIN_USER_TEMP_DIR"), 3)  # asked again each time
        self.assertTrue(any("claude-" in d for d in partial))
        S._USER_DIRS.clear()
        full = S.user_dirs()  # the real getconf: complete, and then cached
        self.assertEqual(S._USER_DIRS, full)


if __name__ == "__main__":
    unittest.main()
