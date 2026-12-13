"""Mutation survivors 9 and 20 and the low findings F16 to F23 of verification round 1.
  python3 -B -m unittest ~/.agents/auditor/tests/test_executor_lows.py"""
import math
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
import gates  # noqa: E402
from test_executor import Base, Crash  # noqa: E402

PY = sys.executable


def alive(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


class Survivor9(Base):
    def test_mutant_9_a_halt_raised_mid_cycle_is_honoured_by_the_next_gate(self):
        ex = self.ex()
        ex.gate()  # no halt: passes
        ex.health("midcycle", "a halt that appears while a cycle runs", halt=True)
        with self.assertRaises(E.Stop) as c:
            ex.gate()
        self.assertIn("halted", str(c.exception))
        with self.assertRaises(E.Stop):
            ex.gate(spend=True)

    def test_a_halt_set_by_another_process_between_two_steps_stops_the_cycle_before_the_next_write(self):
        p = self.pattern()
        ex = self.ex()
        done = []

        def hook(step, phase):
            done.append((step, phase))
            if (step, phase) == ("snapshot", "done"):
                other = self.ex()  # a second executor object: another process writing the state
                other.health("elsewhere", "halt from elsewhere", halt=True)
        ex.hook = hook
        ex.cycle()
        later = {s for s, ph in done if (s, ph) == ("apply", "start")}
        self.assertFalse(later, done)  # the apply step never started
        self.assertNotEqual(self.prop(p["id"])["state"], "applied")


class Marker20(unittest.TestCase):
    def test_mutant_20_the_phase_marker_finds_a_detached_process_that_nothing_else_remembers(self):
        tok = os.urandom(12).hex()
        since = time.time() - 2
        env = {**os.environ, "EXECUTOR_PHASE": tok}
        mine = subprocess.Popen([PY, "-c", "import time; time.sleep(60)"], env=env, start_new_session=True, stdin=subprocess.DEVNULL)
        env2 = {**os.environ, "EXECUTOR_PHASE": os.urandom(12).hex()}
        other = subprocess.Popen([PY, "-c", "import time; time.sleep(60)"], env=env2, start_new_session=True, stdin=subprocess.DEVNULL)
        # F20: a process whose ARGV carries the bare token is not the phase's: the variable in the environment is what counts
        argv_only = subprocess.Popen([PY, "-c", "import time; time.sleep(60)", tok], start_new_session=True, stdin=subprocess.DEVNULL)
        self.addCleanup(lambda: [(x.kill(), x.wait()) for x in (mine, other, argv_only)])
        time.sleep(1.0)
        self.assertEqual(E.marked(tok), [mine.pid])
        ok = E.reap(os.getpid() + 10 ** 6, {}, tok, since=since, wait=5)
        self.assertTrue(ok)
        time.sleep(0.3)
        self.assertIsNotNone(mine.poll())  # killed by the marker lookup alone
        self.assertIsNone(other.poll())
        self.assertIsNone(argv_only.poll())


class Lows(unittest.TestCase):
    def test_f16_no_group_signal_when_a_process_in_the_group_is_older_than_the_phase_or_since_is_missing(self):
        old = subprocess.Popen(["/bin/sleep", "60"], start_new_session=True, stdin=subprocess.DEVNULL)
        self.addCleanup(lambda: (old.kill(), old.wait()))
        time.sleep(1.3)
        sent = []
        with mock.patch.object(E.os, "killpg", lambda g, s: sent.append(g)):
            skipped = {}
            E.reap(old.pid, {}, "none-" + os.urandom(8).hex(), proc=old, since=time.time(), skipped=skipped, wait=0.3)  # the leader started before the phase
            E.reap(old.pid, {}, "none-" + os.urandom(8).hex(), proc=old, since=None, skipped={}, wait=0.3)
        self.assertEqual(sent, [])
        self.assertIsNone(old.poll())

    def test_f16_a_group_whose_members_all_started_after_the_phase_is_signalled(self):
        since = time.time() - 2
        mine = subprocess.Popen(["/bin/sleep", "60"], start_new_session=True, stdin=subprocess.DEVNULL)
        self.addCleanup(lambda: (mine.kill(), mine.wait()))
        time.sleep(0.5)
        self.assertTrue(E.reap(mine.pid, {}, "none-" + os.urandom(8).hex(), proc=mine, since=since, wait=5))
        self.assertIsNotNone(mine.poll())

    def test_f17_the_real_per_user_dirs_and_var_folders_are_refused_whatever_tmpdir_says(self):
        for d in (*E.sandbox.user_dirs(), "/private/var/folders", "/var/folders", os.path.dirname(E.sandbox.user_dirs()[0])):
            with self.subTest(d):
                with mock.patch.object(E, "_PHASE_DIRS", [os.path.realpath(d)]):
                    with self.assertRaises(E.HoldRefused):
                        E.hold_check([d])
        d = E.phase_dir("lows-")
        self.addCleanup(shutil.rmtree, d, True)
        self.assertEqual(E.hold_check([d]), [os.path.realpath(d)])  # a dir made by phase_dir below them is fine

    def test_f18_a_non_finite_since_refuses_every_kill(self):
        for bad in (math.nan, math.inf, -math.inf, "1", None):
            with self.subTest(bad=bad):
                self.assertTrue(E.kill_refusal(os.getpid() + 10 ** 6, bad))
        self.assertTrue(E.kill_refusal(1, time.time()))

    def test_f19_ps_and_lsof_run_in_the_c_locale(self):
        seen = []
        real = subprocess.run
        with mock.patch.object(E.subprocess, "run", lambda *a, **k: (seen.append((a[0][0], k.get("env"))), real(*a, **k))[1]):
            E._ps(["-o", "pid=", "-p", str(os.getpid())])
            with mock.patch.object(E, "_PHASE_DIRS", [os.path.realpath(tempfile.gettempdir())]), mock.patch.object(E, "hold_check", lambda p: [str(x) for x in p]):
                E.held(["/nonexistent-phase-dir"])
        self.assertTrue(seen and all(env and env.get("LC_ALL") == "C" and "LANG" not in env for _, env in seen), seen)
        with mock.patch.dict(os.environ, {"LC_ALL": "de_DE.UTF-8", "LANG": "de_DE.UTF-8"}):
            self.assertTrue(E.proc_facts(os.getpid()) is not None)


class Chain23(Base):
    def test_f23_three_reverts_in_a_row_are_counted_by_the_order_written_not_by_a_sort_on_ts_and_state(self):
        ts = "2026-11-25T00:00:00Z"

        def prop(i, state):
            p = gates.new_proposal(self.ctx, "PATTERN", f"t{i}", {"k": 4}, code="X", fingerprint=f"fp{i}")
            p["route"], p["state"], p["created"] = "auto", "reverted" if state == "reverted" else "verified", f"2026-11-24T00:00:0{i}Z"
            p["history"] = [{"ts": ts, "state": state, "by": "t", "note": ""}]
            gates.save_proposal(self.ctx, p)
        prop(0, "verified")
        for i in (1, 2, 3):
            prop(i, "reverted")
        ex = self.ex()
        ex.three_reverts()
        self.assertEqual(self.ctx.policy()["autonomy"], "propose")  # the old sort on (ts, state) put "verified" last and counted none


class Changelog21(Base):
    def torn(self, cut):
        p = self.pattern()
        real_write = os.write

        def part(fd, data):
            if b"[executor " in data and not data.startswith(b"{"):
                real_write(fd, data[:cut(data)])
                raise Crash()
            return real_write(fd, data)
        with mock.patch.object(E.os, "write", part):
            with self.assertRaises(Crash):
                self.ex().cycle()
        return p

    def test_f21_a_tail_that_does_not_carry_the_transaction_mark_is_never_cut(self):
        self.torn(lambda data: 20)  # a prefix of the entry that ends long before its mark
        f = self.home / E.CHANGELOG
        before = f.read_bytes()
        self.assertEqual(self.ex().cycle(), E.FAILED)
        self.assertEqual(self.halt()["code"], "changelog_torn")
        self.assertIn("transaction mark", self.halt()["text"])
        self.assertEqual(f.read_bytes(), before)  # nothing cut

    def test_f21_a_tail_that_carries_the_mark_is_cut_back(self):
        self.torn(lambda data: len(data) - 8)
        self.ex().cycle()
        cl = self.changelog()
        self.assertEqual(cl.count("[executor "), cl.count(E.APPROVAL))
        self.assertEqual(self.file(), X.SKILL)


if __name__ == "__main__":
    unittest.main()
