"""A2.21: kernel attribution of leaf processes. A leaf profile carries a rule unique to its phase (a Mach service name that does not exist); at phase end
the kernel is asked, for every process of this user that started at or after the phase, whether it runs under that profile; a match is the phase's own
process and is killed through the A2.15 guards. An unsandboxed process and a sandboxed process of another phase are never matched.
  python3 -B -m unittest ~/.agents/auditor/tests/test_executor_kernel.py"""
import os
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import exec_fakes as X  # noqa: E402  (installs the suite-wide signal guard)
import executor as E  # noqa: E402

S = E.sandbox
needs_attr = unittest.skipUnless(S.available() and S.attribution_available(), "the kernel cannot attribute sandboxed processes here")

# a detached survivor: double fork, setsid, no environment (the marker is gone), every descriptor closed, cwd / (no hold path), argv carries a tag
DETACH = ("import os,time\nif os.fork(): os._exit(0)\nos.setsid()\nif os.fork(): os._exit(0)\nos.chdir('/')\n"
          "for i in range(0,256):\n  try: os.close(i)\n  except OSError: pass\ntime.sleep(120) # {tag}")


def find(tag):
    out = subprocess.run(["/bin/ps", "-axwwo", "pid=,command="], capture_output=True, text=True).stdout
    return [int(ln.split()[0]) for ln in out.splitlines() if tag in ln and "/bin/ps" not in ln and "unittest" not in ln]


def find_pids():
    out = subprocess.run(["/bin/ps", "-axo", "pid="], capture_output=True, text=True).stdout
    return {int(x) for x in out.split()}


def kill(pids):
    for p in pids:
        if p not in find_pids():
            continue
        try:
            os.kill(p, signal.SIGKILL)
        except OSError:
            pass


@needs_attr
class Attribution(unittest.TestCase):
    def setUp(self):
        self.work = E.phase_dir("kern-")
        self.addCleanup(lambda: __import__("shutil").rmtree(self.work, ignore_errors=True))
        self.pids = []
        self.addCleanup(lambda: kill(self.pids))

    def leaf(self, tok, argv, **kw):
        p = subprocess.Popen(S.prefix(self.work, token=tok) + argv, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True, **kw)
        self.addCleanup(lambda: (p.kill(), p.wait()))
        return p

    def test_the_phases_own_leaf_is_matched_and_an_unsandboxed_decoy_and_another_phases_leaf_are_not(self):
        t1, t2 = S.phase_token(), S.phase_token()
        since = time.time() - 2
        mine, other = self.leaf(t1, ["/bin/sleep", "60"]), self.leaf(t2, ["/bin/sleep", "60"])
        decoy = subprocess.Popen(["/bin/sleep", "60"], stdin=subprocess.DEVNULL, start_new_session=True)
        self.addCleanup(lambda: (decoy.kill(), decoy.wait()))
        time.sleep(0.8)
        self.assertEqual(E.kernel_attributed(t1, since), [mine.pid])
        self.assertEqual(E.kernel_attributed(t2, since), [other.pid])
        self.assertEqual(E.kernel_attributed(S.phase_token(), since), [])
        self.assertTrue(S.of_phase(mine.pid, t1) and not S.of_phase(mine.pid, t2) and not S.of_phase(decoy.pid, t1) and not S.of_phase(decoy.pid, t2))
        for bad in (None, "", "zz", "../x", t1.upper()):
            self.assertFalse(S.of_phase(mine.pid, bad))
        self.assertFalse(S.of_phase(1, t1) or S.of_phase(0, t1) or S.of_phase(-5, t1) or S.of_phase(2 ** 30, t1))
        self.assertEqual(E.kernel_attributed(t1, None), [])
        self.assertEqual(E.kernel_attributed(None, since), [])
        self.assertEqual(E.kernel_attributed(t1, time.time() + 60), [])  # a process of an earlier time is not the phase's
        self.assertIsNone(decoy.poll())

    def test_a_token_must_be_hex_and_lands_in_the_profile_once(self):
        t = S.phase_token()
        self.assertEqual(S.profile(self.work, token=t).count(S.PHASE_PREFIX + t), 1)
        self.assertNotIn(S.PHASE_PREFIX, S.profile(self.work))
        for bad in ('x")(allow default', "ABCDEF0123456789AB", "abc", "g" * 20):
            with self.assertRaises(S.Refused):
                S.profile(self.work, token=bad)

    def survive(self, kernel):
        tag = "kerntag" + os.urandom(4).hex()
        argv = ["/usr/bin/env", "-i", sys.executable, "-c", DETACH.format(tag=tag)]
        ctx = mock.patch.object(E, "kernel_attributed", lambda *a, **k: []) if not kernel else mock.patch.object(E, "kernel_attributed", E.kernel_attributed)
        with ctx:
            old = os.environ.pop("EXECUTOR_KEEP_ENV", None)
            try:
                r = E.claude_session(self.work, ["/bin/sh", "-c", " ".join(map(__import__("shlex").quote, argv)) + " ; exit 0"], 0.0, root=self.work, kind="builder")
            finally:
                if old is not None:
                    os.environ["EXECUTOR_KEEP_ENV"] = old
        time.sleep(1.0)
        left = find(tag)
        self.pids.extend(left)
        return r, left

    def test_a_detached_process_of_a_leaf_that_left_no_marker_no_hold_and_no_parent_is_killed_at_phase_end(self):
        r, left = self.survive(kernel=True)
        self.assertEqual(left, [], r)

    def test_without_the_kernel_step_the_same_survivor_outlives_the_phase(self):
        r, left = self.survive(kernel=False)
        self.assertTrue(left, "the control did not survive: the proof above would prove nothing")  # the survivor is killed by the cleanup

    def test_a_matched_process_goes_through_the_kill_guards(self):
        t = S.phase_token()
        mine = self.leaf(t, ["/bin/sleep", "60"])
        time.sleep(0.8)
        seen = []
        with mock.patch.object(E, "_kill", lambda pid, since: seen.append(pid)):
            skipped = {}
            E.reap(os.getpid() + 10 ** 6, {}, "none-" + t, since=time.time() - 2, skipped=skipped, ktoken=t, wait=0.2)
        self.assertIn(mine.pid, seen)
        self.assertNotIn(os.getpid(), seen)
        with mock.patch.object(E, "kill_refusal", lambda pid, since: "refused for the test"):
            skipped = {}
            ok = E.reap(os.getpid() + 10 ** 6, {}, "none-" + t, since=time.time() - 2, skipped=skipped, ktoken=t, wait=0.2)
        self.assertFalse(ok)  # a matched process that the guards refuse leaves the phase unclean: the loop halts
        self.assertIn(mine.pid, skipped)


@unittest.skipUnless(S.available(), "no sandbox-exec")
class GraderKindEnvironment(unittest.TestCase):
    """F7: the grader kind gets the same allow-listed environment as every other leaf: no agent socket, no token, no inherited PATH or HOME."""

    def test_the_executors_grader_runner_starts_with_the_reduced_environment(self):
        ctx = X.make_ctx(now=X.NOW)
        home = X.make_home()
        self.addCleanup(os.environ.pop, "AUDITOR_EXECUTOR", None)
        self.addCleanup(lambda: __import__("shutil").rmtree(home, ignore_errors=True))
        scratch = E.phase_dir("gr-env-")
        self.addCleanup(lambda: __import__("shutil").rmtree(scratch, ignore_errors=True))
        ex = E.Executor(ctx, home=home, fence_mod=X.FakeFence(), evals=X.FakeEvals(home), builder=lambda *a: (0, None), run=E.run_cmd, budget=X.FakeBudget(),
                        on_ac=lambda: True, out=lambda s: None)
        with mock.patch.dict(os.environ, {"SSH_AUTH_SOCK": "/tmp/agent.sock", "GITHUB_TOKEN": "ghp_x", "AWS_SECRET_ACCESS_KEY": "k", "ANTHROPIC_API_KEY": "sk-x",
                                          "DESIGN_PROBE_ALLOW_APP": "1"}):
            rc, text = ex.sandbox_runner(scratch)(["/usr/bin/env"], 30)
        self.assertEqual(rc, 0, text)
        names = {ln.split("=", 1)[0] for ln in text.splitlines() if "=" in ln}
        for bad in ("SSH_AUTH_SOCK", "GITHUB_TOKEN", "AWS_SECRET_ACCESS_KEY", "ANTHROPIC_API_KEY", "DESIGN_PROBE_ALLOW_APP"):
            self.assertNotIn(bad, names)
        self.assertLessEqual(names - {"PATH", "HOME", "TMPDIR", "TMP", "TEMP", "LANG", "LC_ALL", "TERM", "USER", "LOGNAME", "SHELL", "PWD", "SHLVL", "_", "AUDITOR_EXECUTOR",
                                      "PYTHONDONTWRITEBYTECODE", "PYTHONPYCACHEPREFIX", "EXECUTOR_PHASE", "EVAL_SANDBOX_TOKEN", "XDG_CACHE_HOME", "CLAUDE_CODE_TMPDIR", "LC_CTYPE", "TMPPREFIX"}, set(), names)


class Seam(unittest.TestCase):
    def test_run_group_hands_the_token_to_the_child_environment_and_the_session_profile_carries_the_same_one(self):
        got = {}
        rc, out, err = E.run_group(["/usr/bin/env"], 20, cwd=str(E.phase_dir("seam-")), env=E.child_env())
        self.assertEqual(rc, 0)
        tok = [ln.split("=", 1)[1] for ln in out.splitlines() if ln.startswith("EVAL_SANDBOX_TOKEN=")]
        self.assertEqual(len(tok), 1)
        self.assertRegex(tok[0], r"^[0-9a-f]{24}$")
        orig = E.run_group
        with mock.patch.object(E, "run_group", lambda argv, *a, **k: got.update(argv=argv, k=k) or (124, "", "")):
            w = E.phase_dir("seam2-")
            E.claude_session(w, ["/bin/true"], 0.0, root=w)
        self.assertIn(S.PHASE_PREFIX + got["k"]["ktoken"], " ".join(got["argv"]))
        self.assertNotIn("EVAL_SANDBOX_TOKEN", " ".join(got["k"].get("env") or {}))  # a leaf's environment never carries its own token
        self.assertTrue(orig)


if __name__ == "__main__":
    unittest.main()
