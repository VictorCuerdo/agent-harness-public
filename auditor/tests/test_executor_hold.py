"""A process the executor did not start must never be signalled (the defect that killed an owner's browser renderers): hold paths are refused unless
the executor created the dir for the phase, kill targets are refused when they are old, foreign or unreadable, and decoy processes started BEFORE a
phase, one holding a descriptor directly under the temp dir and one with its cwd in the temp dir, are alive after every kind of phase.
  python3 -B -m unittest ~/.agents/auditor/tests/test_executor_hold.py"""
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import exec_fakes as X  # noqa: E402
import executor as E  # noqa: E402

needs_sandbox = unittest.skipUnless(E.sandbox.available(), "sandbox-exec is not available")


def alive(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


class Decoys(unittest.TestCase):
    """Two sleepers of this test, started before the phase: they stand for the unrelated processes of the owner's session."""

    def setUp(self):
        self.tmp = tempfile.gettempdir()
        self.held_file = open(os.path.join(self.tmp, f"decoy-fd-{os.getpid()}-{time.time_ns()}.txt"), "w")
        self.fd_decoy = subprocess.Popen(["/bin/sleep", "300"], stdout=self.held_file, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL)
        self.cwd_decoy = subprocess.Popen(["/bin/sleep", "300"], cwd=self.tmp, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL)
        self.decoys = [self.fd_decoy, self.cwd_decoy]
        for d in self.decoys:
            self.addCleanup(self.stop, d)
        self.addCleanup(self.drop_file)
        time.sleep(1.3)  # they started more than one second (ps resolution) before any phase of the test

    def stop(self, d):
        d.kill()
        d.wait()

    def drop_file(self):
        self.held_file.close()
        os.unlink(self.held_file.name)

    def decoys_alive(self, where=""):
        for d in self.decoys:
            self.assertIsNone(d.poll(), f"a decoy died {where}")
            self.assertTrue(alive(d.pid), f"a decoy died {where}")

    # ---- (a) the refusal ----------------------------------------------------------------------------------------------------------------
    def test_a_the_temp_dir_the_home_the_root_and_any_dir_the_executor_did_not_create_are_refused_and_nothing_starts(self):
        other = tempfile.mkdtemp(prefix="not-a-phase-")
        self.addCleanup(shutil.rmtree, other, ignore_errors=True)
        bad = [self.tmp, os.path.dirname(self.tmp.rstrip("/")), str(Path.home()), "/", "/tmp", "/private/tmp", "/var", other, os.path.join(self.tmp, "..")]
        with mock.patch.object(subprocess, "Popen", side_effect=AssertionError("a process was started")), \
                mock.patch.object(E.subprocess, "run", side_effect=AssertionError("lsof or ps ran")), \
                mock.patch.object(os, "kill", side_effect=AssertionError("a signal was sent")), mock.patch.object(os, "killpg", side_effect=AssertionError("a group signal was sent")):
            for p in bad:
                with self.subTest(p=p):
                    rc, out, err = E.run_group(["/bin/echo", "x"], 5, hold=[p])
                    self.assertEqual(rc, 127)
                    self.assertIn("refused", err)
                    r = E.claude_session(p, ["/bin/echo", "x"], 0.05, root=p)
                    self.assertEqual((r["usd"], r["result"]), (0.0, None))
                    self.assertIn("refused", r["error"])
                    self.assertEqual(E.claude_builder(p, "p", "sonnet", 0.2)[0], 0.0)
                    self.assertIn("refused", E.claude_builder(p, "p", "sonnet", 0.2)[1])
                    with self.assertRaises(E.HoldRefused):
                        E.held([p])
                    with self.assertRaises(E.HoldRefused):
                        E.reap(os.getpid() + 1, {}, "tok", hold=[p], since=time.time())
        self.decoys_alive("after the refusals")

    def test_a_the_exact_calls_of_the_defect_are_refused(self):
        usd, err = E.claude_builder(tempfile.gettempdir(), "p", "sonnet", 0.2)
        self.assertEqual(usd, 0.0)
        self.assertIn("refused", err)
        self.decoys_alive("after claude_builder(tempfile.gettempdir())")

    def test_a_a_registered_dir_is_still_refused_when_it_is_the_temp_dir_or_the_home(self):
        with mock.patch.object(E, "_PHASE_DIRS", [os.path.realpath(self.tmp), os.path.realpath(str(Path.home()))]):
            for p in (self.tmp, str(Path.home())):
                with self.assertRaises(E.HoldRefused):
                    E.hold_check([p])

    # ---- (b) a normal phase in a private dir --------------------------------------------------------------------------------------------
    def test_b_a_normal_phase_in_a_private_dir_leaves_the_decoys_alone_and_still_ends_its_own_stragglers(self):
        work = E.phase_dir("hold-b-")
        self.addCleanup(shutil.rmtree, work, ignore_errors=True)
        pf = work / "pid"
        code = (f"import subprocess\np = subprocess.Popen(['/bin/sleep', '300'], cwd='{work}', start_new_session=True, stdout=subprocess.DEVNULL)\n"
                f"open('{pf}', 'w').write(str(p.pid))\nprint('ok')\n")
        rc, out, err = E.run_group([sys.executable, "-B", "-c", code], 30, cwd=str(work), env=E.child_env(), hold=[work])
        self.assertEqual((rc, out.strip()), (0, "ok"))
        straggler = int(pf.read_text())
        end = time.time() + 5
        while alive(straggler) and time.time() < end:
            time.sleep(0.05)
        self.assertFalse(alive(straggler), "the phase's own straggler (cwd in its private dir) survived")
        self.decoys_alive("after a normal phase")

    @needs_sandbox
    def test_b_a_sandboxed_session_in_a_private_dir_leaves_the_decoys_alone(self):
        work = E.phase_dir("hold-b2-")
        self.addCleanup(shutil.rmtree, work, ignore_errors=True)
        argv = ["/bin/sh", "-c", 'echo \'{"total_cost_usd": 0.0, "result": "x"}\'']
        r = E.claude_session(work, argv, 0.05, root=work, home=work)
        self.assertIsNone(r["error"], r)
        self.decoys_alive("after a sandboxed session")

    # ---- (c) the setsid grandchild ----------------------------------------------------------------------------------------------------------
    def test_c_a_setsid_grandchild_is_killed_and_the_decoys_are_not(self):
        pf = Path(self.tmp) / f"hold-c-{os.getpid()}-{time.time_ns()}"
        self.addCleanup(lambda: pf.exists() and pf.unlink())
        code = (f"import subprocess,sys\np=subprocess.Popen([sys.executable,'-c','import time\\ntime.sleep(300)'], start_new_session=True, stdout=subprocess.DEVNULL)\n"
                f"open('{pf}','w').write(str(p.pid)+'\\n')\n")
        rc, out, err = E.run_group([sys.executable, "-B", "-c", code], 30, env=E.child_env())
        self.assertEqual(rc, 0)
        gc = int(pf.read_text())
        end = time.time() + 5
        while alive(gc) and time.time() < end:
            time.sleep(0.05)
        self.assertFalse(alive(gc), "the setsid grandchild survived the phase")
        self.decoys_alive("after the setsid-grandchild phase")


class KillRefusal(unittest.TestCase):
    def test_every_class_of_target_the_phase_does_not_own_is_refused(self):
        now = time.time()
        sleeper = subprocess.Popen(["/bin/sleep", "300"], stdout=subprocess.DEVNULL, stdin=subprocess.DEVNULL)
        self.addCleanup(lambda: (sleeper.kill(), sleeper.wait()))
        time.sleep(1.3)
        root_pid = next((int(f[0]) for f in (ln.split() for ln in subprocess.run(["/bin/ps", "-axo", "pid=,uid="], capture_output=True, text=True).stdout.splitlines())
                         if len(f) == 2 and f[1] == "0" and int(f[0]) > 1), None)
        cases = {"pid 0": (0, now), "pid 1": (1, now), "negative": (-1, now), "this process": (os.getpid(), now), "its parent": (os.getppid(), now),
                 "no start time given": (sleeper.pid, None), "started before the phase": (sleeper.pid, time.time()),
                 "unreadable (no such pid)": (2 ** 22 - 3, now)}
        if root_pid:
            cases["another user's process"] = (root_pid, 0)
        for name, (pid, since) in cases.items():
            with self.subTest(name):
                self.assertIsNotNone(E.kill_refusal(pid, since))
        self.assertIsNone(E.kill_refusal(sleeper.pid, now - 600))  # a process of this user that started after the phase began is the only kind allowed
        self.assertIsNone(E._kill(sleeper.pid, now - 600))
        sleeper.wait(timeout=5)
        self.assertEqual(sleeper.returncode, -signal.SIGKILL)

    def test_a_refused_target_is_never_signalled_never_waited_for_and_makes_the_phase_not_clean(self):
        decoy = subprocess.Popen(["/bin/sleep", "300"], stdout=subprocess.DEVNULL, stdin=subprocess.DEVNULL)
        self.addCleanup(lambda: (decoy.kill(), decoy.wait()))
        time.sleep(1.3)
        lstart = E.proc_table()[decoy.pid][2]
        sk, t0 = {}, time.time()
        clean = E.reap(2 ** 22 - 7, {decoy.pid: lstart}, "no-such-token", None, wait=5, since=time.time(), skipped=sk)
        self.assertFalse(clean)
        self.assertEqual(list(sk), [decoy.pid])
        self.assertIn("started before the phase", sk[decoy.pid])
        self.assertLess(time.time() - t0, 4)  # not waited for
        self.assertIsNone(decoy.poll())

    def test_run_group_turns_a_skipped_target_into_a_stuck_phase_with_the_reason(self):
        def fake_reap(root, seen, token, proc=None, wait=None, hold=(), since=None, skipped=None, ktoken=None):
            skipped[4242] = "started before the phase"
            return False
        with mock.patch.object(E, "reap", fake_reap):
            with self.assertRaises(E.Stuck) as c:
                E.run_group(["/bin/echo", "x"], 10)
        self.assertIn("pid 4242: started before the phase", str(c.exception))


class SignalGuard(unittest.TestCase):
    """The suite-wide guard of exec_fakes: a signal to an old process is not delivered and is reported."""

    def old_process(self):
        mine = X._lstart(os.getpid())
        best = None
        for ln in subprocess.run(["/bin/ps", "-axo", "pid=,uid="], capture_output=True, text=True).stdout.splitlines():
            f = ln.split()
            if len(f) == 2 and int(f[1]) == os.getuid() and int(f[0]) > 1 and int(f[0]) != os.getpid():
                t = X._lstart(int(f[0]))
                if t is not None and t < mine - 5 and (best is None or t < best[0]):
                    best = (t, int(f[0]))
        return best[1] if best else None

    def test_a_signal_to_an_older_process_or_pid_1_is_refused_before_delivery(self):
        old = self.old_process()
        targets = [1] + ([old] if old else [])
        for pid in targets:
            with self.subTest(pid=pid), X.expect_signal_violation() as v:
                with self.assertRaises(AssertionError):
                    os.kill(pid, signal.SIGCONT)  # SIGCONT: harmless if the guard were ever broken
            self.assertEqual(len(v.seen), 1)
        with X.expect_signal_violation() as v:
            with self.assertRaises(AssertionError):
                os.killpg(1, signal.SIGCONT)
        self.assertEqual(len(v.seen), 1)

    def test_signal_zero_and_a_signal_to_a_newer_process_pass(self):
        os.kill(os.getppid(), 0)
        p = subprocess.Popen(["/bin/sleep", "300"], stdin=subprocess.DEVNULL)
        time.sleep(1.1)
        p.kill()
        p.wait()


if __name__ == "__main__":
    unittest.main()
