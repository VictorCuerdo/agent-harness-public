"""Candidate 3 lows (P4). N4 the fence's `ops` import directory is scanned for shadowing files; N5 a phase with leaves is refused when the kernel cannot
attribute sandboxed processes; N7 the HomeReads tests pass under the per-user temp dir and a private one; F23 revert counting is ordered across proposals
(`seq` on every history row); and the tests for the round-2 surviving mutants: the `of_phase` token test cannot skip itself, the suite FAILS (does not skip)
when attribution is unavailable on Darwin, `check_heads` refuses a shortened ledger, `kill_refusal` refuses the parent whatever the start-time check says.
  python3 -B -m unittest ~/.agents/auditor/tests/test_executor_c3.py"""
import os
import shutil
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
import mac  # noqa: E402
import test_sandbox_module as TSM  # noqa: E402
from test_executor import Base  # noqa: E402

S = E.sandbox


class N4(unittest.TestCase):
    def test_the_ops_dir_the_fence_imports_from_is_scanned_and_a_shadow_there_refuses_the_cycle(self):
        self.assertIn(Path.home() / ".agents" / "ops", E.FENCE_IMPORT_DIRS)
        d = Path(tempfile.mkdtemp(prefix="c3-ops-"))
        self.addCleanup(shutil.rmtree, d, ignore_errors=True)
        (d / "export_harness.py").write_text("x = 1\n")
        with mock.patch.object(E, "FENCE_IMPORT_DIRS", [d]), mock.patch.object(E, "IMPORT_DIRS", []):
            self.assertIsNone(E.shadow_refusal())
            for name in ("export_harness.cpython-312-darwin.so", "export_harness.pyc", "x.dylib"):
                (d / name).write_bytes(b"\0")
                with self.subTest(name):
                    self.assertEqual(E.shadow_refusal(), os.path.join(str(d), name))
                    with mock.patch.object(E, "isolated", lambda: True), mock.patch.object(sys, "pycache_prefix", "/x"), mock.patch.object(sys, "dont_write_bytecode", True):
                        self.assertIn(name, E.bytecode_refusal())
                (d / name).unlink()
        with mock.patch.object(E, "FENCE_IMPORT_DIRS", [d / "missing"]), mock.patch.object(E, "IMPORT_DIRS", []):
            self.assertIn("unreadable", E.shadow_refusal())


class N5(Base):
    def test_a_phase_with_leaves_is_refused_when_the_kernel_cannot_attribute_and_the_selftest_still_runs_first(self):
        ex = self.ex()
        ex.sandbox_selftest = lambda **k: (True, "")
        ex.attribution = lambda: False
        with self.assertRaises(E.ExecError) as c:
            ex.sandbox_ok()
        self.assertEqual(c.exception.code, "no_attribution")
        ex.attribution = lambda: True
        ex.sandbox_ok()  # fine when it can
        ex.sandbox_selftest = lambda **k: (False, "boom")
        with self.assertRaises(E.ExecError) as c:
            ex.sandbox_ok()
        self.assertEqual(c.exception.code, "no_sandbox")

    def test_a_paid_phase_does_not_start_without_attribution(self):
        ex = self.ex()
        ex.attribution = lambda: False
        ex.sandbox_selftest = lambda **k: (True, "")
        started = []
        ex.run = lambda *a, **k: (started.append(a), (0, "", ""))[1]
        with self.assertRaises(E.ExecError):
            ex.sandbox_ok()
        self.assertEqual(started, [])


class _TempMixin:
    """HomeReads under a given temp dir (N7)."""
    temp = None

    def setUp(self):
        old = tempfile.tempdir
        self.addCleanup(setattr, tempfile, "tempdir", old)
        tempfile.tempdir = self.temp()
        super().setUp()


def _user_temp():
    return S.user_dirs()[0] if sys.platform == "darwin" else tempfile.gettempdir()


class HomeReadsUserTemp(_TempMixin, TSM.HomeReads):
    """The default per-user temp dir (/var/folders/..., what mkdtemp picks without TMPDIR)."""
    def temp(self):
        return _user_temp()


class HomeReadsPrivateTemp(_TempMixin, TSM.HomeReads):
    """A private temp dir (what the suite runs under)."""
    def temp(self):
        d = tempfile.mkdtemp(prefix="c3-priv-", dir="/private/tmp")
        self.addCleanup(shutil.rmtree, d, ignore_errors=True)
        return os.path.realpath(d)


class F23(Base):
    def prop(self, i, state):
        p = gates.new_proposal(self.ctx, "PATTERN", f"t{i}", {"k": 4}, code="X", fingerprint=f"fp{i}")
        p["route"] = "auto"
        gates.save_proposal(self.ctx, p)
        return p

    def write(self, order):
        """The transitions written in `order` ((index, state)...), all in the same second."""
        ps = {i: self.prop(i, s) for i, s in order}
        for i, s in order:
            gates._write_state(self.ctx, ps[i], s, "", "t")

    def test_the_sequence_orders_two_events_of_one_second_across_proposals(self):
        self.write([(0, "reverted"), (1, "reverted"), (2, "reverted"), (3, "verified")])  # the newest event is a verify: no run of reverts
        seqs = [h["seq"] for q in gates.load_proposals(self.ctx).values() for h in q["history"] if "seq" in h]
        self.assertEqual(sorted(seqs), list(range(1, 5)))
        self.ex().three_reverts()
        self.assertEqual(self.ctx.policy()["autonomy"], "fence")

    def test_three_reverts_written_after_a_verify_switch_autonomy(self):
        self.write([(3, "verified"), (0, "reverted"), (1, "reverted"), (2, "reverted")])  # the verified proposal has the newest id and was written first
        self.ex().three_reverts()
        self.assertEqual(self.ctx.policy()["autonomy"], "propose")

    def test_two_reverts_do_not(self):
        self.write([(0, "verified"), (1, "reverted"), (2, "reverted")])
        self.ex().three_reverts()
        self.assertEqual(self.ctx.policy()["autonomy"], "fence")

    def test_without_a_sequence_a_tie_in_a_second_counts_the_reverts_as_the_later_events(self):
        ts = "2026-11-25T00:00:00Z"
        for i, st in enumerate(("reverted", "reverted", "reverted", "verified")):
            p = self.prop(i, st)
            p["state"], p["created"], p["history"] = st, f"2026-11-24T00:00:0{i}Z", [{"ts": ts, "state": st, "by": "t", "note": ""}]
            gates.save_proposal(self.ctx, p)
        self.ex().three_reverts()
        self.assertEqual(self.ctx.policy()["autonomy"], "propose")


class Mutants(Base):
    def test_check_heads_refuses_a_shortened_ledger(self):
        p = self.pattern()
        self.assertEqual(self.ex().cycle(), E.OK, self.out)
        ex = self.ex()
        ex.save(ex.state())  # heads sealed
        ex.check_heads()
        f = next(Path(os.environ["EXECUTOR_LEDGER_DIR"]).glob("ledger-*.jsonl"))
        ls = f.read_text().splitlines(keepends=True)
        self.assertGreater(len(ls), 1)
        for name, text in (("one row short", "".join(ls[:-1])), ("emptied", ""), ("first row dropped", "".join(ls[1:]))):
            f.write_text(text)
            with self.subTest(name), self.assertRaises(mac.Corrupt):
                self.ex().check_heads()
        f.write_text("".join(ls))
        self.ex().check_heads()
        f.unlink()
        with self.assertRaises(mac.Corrupt):
            self.ex().check_heads()

    def test_kill_refusal_refuses_the_parent_and_this_process_even_when_the_start_time_check_would_pass(self):
        now = time.time()
        with mock.patch.object(E, "proc_facts", lambda pid: (os.getuid(), int(now) + 1000)):  # same user, started after the phase: only the identity guard can refuse
            for pid in (os.getppid(), os.getpid()):
                with self.subTest(pid=pid):
                    self.assertEqual(E.kill_refusal(pid, now), "this process or its parent")
            self.assertIsNone(E.kill_refusal(os.getpid() + 12345, now), "another process in the same situation is allowed (the mock proves the time check would have passed)")


class Attribution(unittest.TestCase):
    """No decorator, no skip: on a Mac this machine must be able to answer, or the suite fails (a silent skip hid a dead attribution in round 2)."""

    def test_the_kernel_can_attribute_sandboxed_processes_on_darwin(self):
        if sys.platform != "darwin":
            self.skipTest("not a Mac: no sandbox-exec")
        self.assertTrue(S.available(), "sandbox-exec is missing on a Mac")
        self.assertTrue(S.attribution_available(), "the kernel does not answer sandbox_check for other processes: no leaf can be attributed to a phase")

    def test_of_phase_matches_only_the_profile_built_with_its_token(self):
        if sys.platform != "darwin":
            self.skipTest("not a Mac")
        work = E.phase_dir("c3-attr-")
        self.addCleanup(shutil.rmtree, work, ignore_errors=True)
        t1, t2 = S.phase_token(), S.phase_token()
        p = subprocess.Popen(S.prefix(work, token=t1) + ["/bin/sleep", "30"], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                             start_new_session=True)
        self.addCleanup(lambda: (p.kill(), p.wait()))
        time.sleep(0.6)
        self.assertTrue(S.of_phase(p.pid, t1), "the leaf is not attributed to its own token")
        self.assertFalse(S.of_phase(p.pid, t2))
        self.assertFalse(S.of_phase(os.getpid(), t1), "an unsandboxed process (this one) is never matched")
        for bad in (None, "", "zz", "../x", t1.upper(), t1 + "0"):
            self.assertFalse(S.of_phase(p.pid, bad))


if __name__ == "__main__":
    unittest.main()
