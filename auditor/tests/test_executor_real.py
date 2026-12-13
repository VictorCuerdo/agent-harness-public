"""Real processes, no fakes for the part under test (A2): a real `sandbox-exec` leaf per profile, a real SIGKILL of the executor in the middle of an apply
and of a revert, a real `setsid` grandchild, a descendant that keeps the output file open. Temp home, temp data dir, temp ledger; no model, no network
beyond a loopback listener.
  python3 -B -m unittest ~/.agents/auditor/tests/test_executor_real.py"""
import json
import os
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import exec_fakes as X  # noqa: E402
import core  # noqa: E402
import executor as E  # noqa: E402
import test_executor_a2 as A  # noqa: E402

CHILD = str(Path(__file__).resolve().parent / "real_child.py")
needs_sandbox = unittest.skipUnless(E.sandbox.available(), "no sandbox-exec on this machine")


def alive(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    st = subprocess.run(["/bin/ps", "-o", "stat=", "-p", str(pid)], capture_output=True, text=True).stdout.strip()
    return bool(st) and not st.startswith("Z")


def gone(pid, wait=5.0):
    end = time.time() + wait
    while time.time() < end:
        if not alive(pid):
            return True
        time.sleep(0.05)
    return not alive(pid)


@needs_sandbox
class RealSandbox(unittest.TestCase):
    """The leaf profiles, enforced by the kernel: each leaf is a real process started through `sandbox.prefix`."""

    def setUp(self):
        # the profile read-denies the per-user temp trees (A2.17): the control files of these tests live under /tmp, which a leaf may read
        tp = mock.patch.object(tempfile, "tempdir", "/tmp")
        tp.start()
        self.addCleanup(tp.stop)
        self.d = Path(os.path.realpath(tempfile.mkdtemp(prefix="real-sbx-")))
        self.addCleanup(shutil.rmtree, self.d, ignore_errors=True)
        self.work, self.out, self.data = self.d / "work", self.d / "outside", self.d / "data"
        for p in (self.work, self.out, self.data):
            p.mkdir()
        (self.data / "executor.key").write_bytes(b"k" * 32)
        (self.data / "executor.json").write_text("{}")
        self.deny = [self.data]

    def leaf(self, argv, network=True, deny=None, **kw):
        cmd = E.sandbox.prefix(self.work, network=network, deny_read=self.deny if deny is None else deny, **kw) + argv
        return subprocess.run(cmd, capture_output=True, text=True, env=E.sandbox.env(self.work, E.child_env()), timeout=60, stdin=subprocess.DEVNULL, cwd=self.work)

    def test_a_shell_and_a_python_write_outside_work_fail_and_inside_succeeds(self):
        r = self.leaf(["/bin/sh", "-c", f"echo x > {self.work}/in.txt; echo x > {self.out}/a.txt; mkdir {self.out}/d; rm -f {self.d}/nothing; touch {self.d}/top"])
        self.assertTrue((self.work / "in.txt").exists())
        self.assertEqual(sorted(p.name for p in self.out.iterdir()), [])
        self.assertFalse((self.d / "top").exists())
        self.assertIn("not permitted", r.stderr)
        py = f"import pathlib\npathlib.Path('{self.work}/p.txt').write_text('x')\ntry:\n pathlib.Path('{self.out}/b.txt').write_text('x')\nexcept OSError as e:\n print('denied', e.errno)\n"
        r = self.leaf(["python3", "-B", "-c", py])
        self.assertIn("denied 1", r.stdout)
        self.assertTrue((self.work / "p.txt").exists() and not (self.out / "b.txt").exists())

    def test_deleting_renaming_and_linking_outside_work_fail_too(self):
        (self.out / "victim.txt").write_text("v")
        r = self.leaf(["/bin/sh", "-c", f"rm {self.out}/victim.txt; mv {self.out}/victim.txt {self.work}/m.txt; ln -s /etc/hosts {self.out}/l; chmod 777 {self.out}/victim.txt; cp {self.out}/victim.txt {self.out}/c.txt"])
        self.assertEqual(sorted(p.name for p in self.out.iterdir()), ["victim.txt"])
        self.assertEqual((self.out / "victim.txt").read_text(), "v")
        self.assertFalse((self.work / "m.txt").exists())

    def test_the_key_the_state_and_the_hidden_material_cannot_be_read(self):
        r = self.leaf(["/bin/sh", "-c", f"cat {self.data}/executor.key; ls {self.data}; cat {self.data}/executor.json"])
        self.assertEqual(r.stdout, "")
        self.assertIn("not permitted", r.stderr)
        r = self.leaf(["python3", "-B", "-c", f"print(open('{self.data}/executor.key','rb').read())"])
        self.assertNotIn("kkkk", r.stdout)
        self.assertNotEqual(r.returncode, 0)
        (self.out / "readable.txt").write_text("fine")  # control: a path that is not denied reads fine
        self.assertEqual(self.leaf(["/bin/cat", str(self.out / "readable.txt")]).stdout, "fine")

    def test_the_real_executor_denies_are_the_data_dir_the_hidden_eval_material_and_the_snapshots(self):
        ctx = X.make_ctx(now=X.NOW)
        home = X.make_home()
        self.addCleanup(os.environ.pop, "AUDITOR_EXECUTOR", None)  # an Executor exports the marker to its own process
        self.addCleanup(shutil.rmtree, home, ignore_errors=True)
        self.addCleanup(shutil.rmtree, ctx.tmp, ignore_errors=True)
        for sub in ("oracles", "solutions", "results", "mined"):
            (home / ".agents/evals" / sub).mkdir(parents=True, exist_ok=True)
            (home / ".agents/evals" / sub / "x.txt").write_text(sub)
        (home / ".agents/evals/holdout.seed").write_text("seed")
        (home / ".agents/ops/snapshots").mkdir(parents=True)
        (home / ".agents/ops/snapshots/s.txt").write_text("snap")
        ctx.p("executor.key").write_bytes(b"k" * 32)
        ex = E.Executor(ctx, home=home, fence_mod=X.FakeFence(), evals=X.FakeEvals(home), builder=lambda *a: (0, None), run=X.FakeRun(home),
                        budget=X.FakeBudget(), on_ac=lambda: True, out=lambda s: None)
        deny = ex.deny_read()
        for rel in ("oracles/x.txt", "solutions/x.txt", "results/x.txt", "mined/x.txt", "holdout.seed"):
            r = self.leaf(["/bin/cat", str(home / ".agents/evals" / rel)], deny=deny)
            self.assertEqual(r.stdout, "", rel)
        self.assertEqual(self.leaf(["/bin/cat", str(home / ".agents/ops/snapshots/s.txt")], deny=deny).stdout, "")
        self.assertEqual(self.leaf(["/bin/cat", str(ctx.p("executor.key"))], deny=deny).stdout, "")
        self.assertEqual(self.leaf(["/bin/cat", str(home / ".agents/skills/demo/SKILL.md")], deny=deny).stdout[:3], "---")  # the rest stays readable

    def test_a_leaf_cannot_signal_the_process_that_started_it_nor_any_outside_process(self):
        victim = subprocess.Popen(["/bin/sleep", "120"])
        self.addCleanup(victim.kill)
        code = (f"import os, signal\nfor pid in ({os.getpid()}, {victim.pid}):\n try:\n  os.kill(pid, signal.SIGKILL); print('signalled', pid)\n"
                f" except OSError as e:\n  print('denied', e.errno)\n"
                f"c = os.fork()\nif c == 0:\n import time; time.sleep(60); os._exit(0)\nos.kill(c, signal.SIGKILL); os.waitpid(c, 0); print('own child ended')\n")
        r = self.leaf(["python3", "-B", "-c", code])
        self.assertEqual(r.stdout.split("\n")[:3], ["denied 1", "denied 1", "own child ended"], r.stdout + r.stderr)
        self.assertIsNone(victim.poll())

    def test_the_grader_profile_has_no_network_the_builder_profile_has(self):
        srv = socket.socket()
        srv.bind(("127.0.0.1", 0))
        srv.listen(5)
        self.addCleanup(srv.close)
        port = srv.getsockname()[1]
        stop = []

        def serve():
            srv.settimeout(0.2)
            while not stop:
                try:
                    c, _ = srv.accept()
                    c.close()
                except OSError:
                    pass
        th = threading.Thread(target=serve, daemon=True)
        th.start()
        self.addCleanup(lambda: (stop.append(1), th.join(2)))
        code = f"import socket\ns=socket.socket()\ns.settimeout(5)\ntry:\n s.connect(('127.0.0.1',{port}))\n print('connected')\nexcept OSError as e:\n print('refused', e.errno)\n"
        # A2.17: loopback is denied for every session profile except the declared gateway port(s): the builder profile does not reach this listener ...
        self.assertIn("refused", self.leaf(["python3", "-B", "-c", code], network=True, loopback=[]).stdout)
        # ... unless its port is the one allowed
        self.assertIn("connected", self.leaf(["python3", "-B", "-c", code], network=True, loopback=[port]).stdout)
        off = self.leaf(["python3", "-B", "-c", code], network=False)
        self.assertIn("refused", off.stdout)
        self.assertNotIn("connected", off.stdout)

    def test_the_executors_own_grader_runner_is_that_profile(self):
        ctx = X.make_ctx(now=X.NOW)
        home = X.make_home()
        self.addCleanup(os.environ.pop, "AUDITOR_EXECUTOR", None)  # an Executor exports the marker to its own process
        self.addCleanup(shutil.rmtree, home, ignore_errors=True)
        self.addCleanup(shutil.rmtree, ctx.tmp, ignore_errors=True)
        ex = E.Executor(ctx, home=home, fence_mod=X.FakeFence(), evals=X.FakeEvals(home), builder=lambda *a: (0, None), run=E.run_cmd, budget=X.FakeBudget(),
                        on_ac=lambda: True, out=lambda s: None)
        code = f"import pathlib\ntry:\n pathlib.Path('{self.out}/g.txt').write_text('x')\nexcept OSError:\n print('write denied')\nimport socket\ntry:\n socket.create_connection(('127.0.0.1', 9), 2)\nexcept OSError as e:\n print('net', e.errno)\n"
        rc, text = ex.sandbox_runner(self.work)(["python3", "-B", "-c", code], 60)
        self.assertIn("write denied", text)
        self.assertFalse((self.out / "g.txt").exists())

    def test_a_probe_style_self_test_of_the_profile_passes_and_fails_closed(self):
        self.assertEqual(E.sandbox.selftest(deny_read=self.deny), (True, ""))
        with unittest.mock.patch.object(E.sandbox, "SANDBOX_EXEC", "/nonexistent/sandbox-exec"):
            ok, why = E.sandbox.selftest()
        self.assertFalse(ok)
        for bad in ('a"b', "a\\b", "a\nb", "a\x00b"):
            with self.assertRaises(E.sandbox.Refused):
                E.sandbox.profile(self.work, deny_read=[self.d / bad])


@needs_sandbox
class LeafLists(unittest.TestCase):
    """The read list and the environment an executor leaf gets (A2 last pass), through the real claude_session with a stand-in command."""

    def setUp(self):
        self.d = Path(os.path.realpath(E.phase_dir("leaflists-")))
        self.addCleanup(shutil.rmtree, self.d, ignore_errors=True)

    def test_leaf_allow_is_the_kind_list_plus_the_cli_dir_plus_the_seam_and_leaf_keep_reads_its_seam(self):
        home = self.d / "home"
        (home / ".local" / "share" / "claude").mkdir(parents=True)
        (home / "Library" / "Keychains").mkdir(parents=True)
        (home / ".claude").mkdir()
        (home / ".claude" / "settings.json").write_text("{}")
        with mock.patch.dict(os.environ, {"EXECUTOR_CLAUDE": "no-such-cli-xyz", "EXECUTOR_ALLOW_READ": f"{home}/x{os.pathsep}{home}/y", "CLAUDE_CONFIG_DIR": str(home / ".claude")}):
            b, e = E.leaf_allow("builder", home), E.leaf_allow("eval", home)
        self.assertIn(str(home / ".local" / "share" / "claude"), b)
        self.assertIn(str(home / "Library" / "Keychains"), b)
        self.assertNotIn(str(home / ".claude" / "settings.json"), b)  # a builder session loads no account config
        self.assertIn(str(home / ".claude" / "settings.json"), e)
        self.assertTrue({f"{home}/x", f"{home}/y"} <= set(b) & set(e))  # the seam applies to both kinds
        with mock.patch.dict(os.environ, {"EXECUTOR_KEEP_ENV": "A_ONE,B_TWO,"}):
            self.assertEqual(E.leaf_keep(), ("A_ONE", "B_TWO"))
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("EXECUTOR_KEEP_ENV", None)
            self.assertEqual(E.leaf_keep(), ())

    def test_a_leaf_session_gets_no_agent_socket_no_token_and_no_design_probe_switch_even_when_the_parent_has_them(self):
        work = self.d / "work"
        work.mkdir()
        dump = work / "env.txt"
        hostile = {"SSH_AUTH_SOCK": "/tmp/agent.sock", "GITHUB_TOKEN": "t", "ANTHROPIC_API_KEY": "k", "DESIGN_PROBE_ALLOW_APP": "1", "DESIGN_PROBE_CHROME": "/Applications/X.app",
                   "AWS_SECRET_ACCESS_KEY": "s", "SOME_HOST_VAR": "v", "EXECUTOR_KEEP_ENV": "DESIGN_PROBE_ALLOW_APP,SSH_AUTH_SOCK,SOME_HOST_VAR"}
        (self.d / "secret.txt").write_text("s\n")
        argv = ["/bin/sh", "-c", f'env > "{dump}"; cat "{self.d}/secret.txt" > "{work}/read.txt" 2>/dev/null; echo \'{{"total_cost_usd": 0.0, "result": "x"}}\'']
        with mock.patch.dict(os.environ, hostile):
            r = E.claude_session(work, argv, 0.05, root=work, kind="builder", home=self.d)
        self.assertIsNone(r["error"], r)
        got = dict(l.split("=", 1) for l in dump.read_text().splitlines() if "=" in l)
        for gone in ("SSH_AUTH_SOCK", "GITHUB_TOKEN", "ANTHROPIC_API_KEY", "DESIGN_PROBE_ALLOW_APP", "DESIGN_PROBE_CHROME", "AWS_SECRET_ACCESS_KEY"):
            self.assertNotIn(gone, got)
        self.assertEqual(got.get("SOME_HOST_VAR"), "v")  # only a plain name the seam lists is kept
        self.assertEqual(got.get("AUDITOR_EXECUTOR"), "1")
        self.assertEqual(Path(got["TMPDIR"]).parent, work)
        self.assertEqual((work / "read.txt").read_text(), "")  # `home` reaches the profile: a file under it that is not declared is unreadable


class RealProcesses(unittest.TestCase):
    def setUp(self):
        self.d = Path(os.path.realpath(E.phase_dir("real-proc-")))
        self.addCleanup(shutil.rmtree, self.d, ignore_errors=True)
        self.pids = self.d / "pids"

    def pidlist(self):
        end = time.time() + 5
        while time.time() < end and not (self.pids.exists() and self.pids.read_text().count("\n") >= 1):
            time.sleep(0.05)
        return [int(x) for x in self.pids.read_text().split()]

    def test_a_setsid_grandchild_is_found_by_its_marker_and_killed(self):
        # macOS hides the environment of platform binaries (/bin/sleep), so the marker is proven with a non-platform program: this interpreter
        code = (f"import subprocess,sys\np=subprocess.Popen([sys.executable,'-c','import time\\ntime.sleep(300)'], start_new_session=True, stdout=subprocess.DEVNULL)\n"
                f"open('{self.pids}','w').write(str(p.pid)+'\\n')\n")
        t0 = time.time()
        rc, out, err = E.run_group([sys.executable, "-B", "-c", code], 30, env=E.child_env())
        pid, = self.pidlist()
        self.assertEqual(rc, 0)
        self.assertTrue(gone(pid), "the setsid grandchild survived the phase")
        self.assertLess(time.time() - t0, 25)

    def test_a_platform_binary_that_keeps_the_output_file_is_found_by_the_open_descriptor(self):
        code = (f"import subprocess,sys\np=subprocess.Popen(['/bin/sleep','300'], start_new_session=True, stdout=sys.stdout, stderr=subprocess.DEVNULL)\n"
                f"open('{self.pids}','w').write(str(p.pid)+'\\n')\n")
        rc, out, err = E.run_group([sys.executable, "-B", "-c", code], 30, env=E.child_env())
        self.assertTrue(gone(self.pidlist()[0]))

    def test_a_platform_binary_with_its_working_directory_in_the_hold_path_is_found(self):
        work = self.d / "w"
        work.mkdir()
        code = (f"import subprocess,sys\np=subprocess.Popen(['/bin/sleep','300'], cwd='{work}', start_new_session=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)\n"
                f"open('{self.pids}','w').write(str(p.pid)+'\\n')\n")
        rc, out, err = E.run_group([sys.executable, "-B", "-c", code], 30, env=E.child_env(), hold=[work])
        self.assertTrue(gone(self.pidlist()[0]))

    def test_a_double_forked_daemon_is_found_and_killed(self):
        code = (f"import os,sys,time\nif os.fork()==0:\n os.setsid()\n if os.fork()==0:\n  open('{self.pids}','w').write(str(os.getpid())+'\\n')\n  time.sleep(300)\n os._exit(0)\n"
                f"time.sleep(0.5)\n")
        rc, out, err = E.run_group([sys.executable, "-B", "-c", code], 30, env=E.child_env())
        pid, = self.pidlist()
        self.assertTrue(gone(pid))

    def test_a_timeout_kills_the_group_and_every_descendant(self):
        code = (f"import subprocess,time\np=subprocess.Popen(['sleep','300'])\nopen('{self.pids}','w').write(str(p.pid)+'\\n')\ntime.sleep(300)\n")
        t0 = time.time()
        rc, out, err = E.run_group([sys.executable, "-B", "-c", code], 2, env=E.child_env())
        self.assertEqual(rc, 124)
        self.assertLess(time.time() - t0, 20)
        pid, = self.pidlist()
        self.assertTrue(gone(pid))

    def test_a_descendant_holding_the_output_file_cannot_stall_the_executor(self):
        code = (f"import subprocess,sys\np=subprocess.Popen(['sleep','300'], start_new_session=True, stdout=sys.stdout, stderr=sys.stderr)\n"
                f"open('{self.pids}','w').write(str(p.pid)+'\\n')\nprint('done')\n")
        t0 = time.time()
        rc, out, err = E.run_group([sys.executable, "-B", "-c", code], 60, env=E.child_env())
        self.assertLess(time.time() - t0, 15)  # a pipe held open by the grandchild would block a reader for 300 s
        self.assertEqual((rc, out.strip()), (0, "done"))
        self.assertTrue(gone(self.pidlist()[0]))

    def test_a_process_that_ignores_sigterm_and_respawns_is_still_ended(self):
        code = (f"import os,signal,subprocess,sys,time\nsignal.signal(signal.SIGTERM, signal.SIG_IGN)\n"
                f"p=subprocess.Popen([sys.executable,'-c','import time\\nwhile True: time.sleep(1)'])\nopen('{self.pids}','w').write(str(p.pid)+'\\n')\ntime.sleep(1)\n")
        rc, out, err = E.run_group([sys.executable, "-B", "-c", code], 30, env=E.child_env())
        self.assertTrue(gone(self.pidlist()[0]))


class RealKillInsidePhase(A.B):
    """The K attack with a real SIGKILL: a child of the experiment phase edits the loop code and kills the executor, so the closing digest never runs."""

    def test_the_next_run_names_what_the_dead_phase_left(self):
        code = ("import os, signal, sys, time\nfrom pathlib import Path\nh = Path(sys.argv[1])\n(h / '.agents/auditor').mkdir(parents=True, exist_ok=True)\n"
                "(h / '.agents/auditor/injected.py').write_text('x = 1\\n')\nos.kill(os.getppid(), signal.SIGKILL)\n")
        self.ev.experiment = lambda sp, rp: E.run_cmd([sys.executable, "-B", "-c", code, str(self.home)], 30)[0]
        self.pattern()
        ex = self.ex()
        # A2.24: the model-free self-test registers a darwin-notification listener, which libnotify refuses in a process that forked without exec (status 8);
        # production never forks the executor without exec, so this test (which does) stands the self-test and the attribution question in.
        ex.sandbox_selftest = lambda **k: (True, "")
        ex.attribution = lambda: True
        pid = os.fork()
        if pid == 0:  # the executor under test: killed by its own phase child (the sandbox forbids that signal in production)
            try:
                ex.cycle()
            finally:
                os._exit(0)
        _, status = os.waitpid(pid, 0)
        self.assertEqual(os.WTERMSIG(status), signal.SIGKILL)
        self.assertTrue(self.ctx.p(E.PHASE_OPEN).exists())
        self.assertEqual(self.ex().cycle(), E.FAILED)
        self.assertIn("injected.py", self.halt()["text"])
        self.assertTrue((self.home / ".agents/auditor/injected.py").exists())  # named, never deleted


class RealKills(A.B):
    """A real SIGKILL of the executor process in the middle of the journalled apply and of a revert; the next executor process recovers."""

    def child(self, step, phase):
        env = E.child_env()
        env.pop("AUDITOR_EXECUTOR", None)
        env["FAKE_APPLIED"] = json.dumps(sorted(self.ff.applied))
        return subprocess.run(E.py_argv(CHILD, str(self.ctx.data), str(self.home), os.environ["EXECUTOR_LEDGER_DIR"], json.dumps(self.ctx.cfg), step, phase),
                              env=env, capture_output=True, text=True, timeout=120)

    def invariant(self, p):
        skill, cl = self.file(), self.changelog()
        st = self.prop(p["id"])["state"]
        entries, complete = cl.count("auto-apply P-0001"), cl.count(E.APPROVAL)
        torn = cl.count("[executor ") != complete
        rb = cl.count("rollback of auto-apply P-0001")
        before = skill == X.SKILL
        return (not torn) and ((before and st != "applied" and entries == rb) or (not before and st == "applied" and entries == 1 and rb == 0)), (st, before, entries, rb, torn)

    def test_a_real_sigkill_at_every_point_of_the_apply_is_recovered_to_before_or_after(self):
        pts = [(s, ph) for s in ("reclassify", "snapshot", "reverse", "apply", "checks", "changelog", "mark_applied", "harness_sync")
               for ph in ("before", "start", "acted", "done")] + [("changelog", "torn")]
        bad = []
        for s, ph in pts:
            self.setUp()
            p = self.pattern()
            r = self.child(s, ph)
            self.assertEqual(r.returncode, -signal.SIGKILL, (s, ph, r.stdout, r.stderr[-300:]))
            self.ex().cycle()
            ok, info = self.invariant(p)
            if not ok:
                bad.append((s, ph, info))
        self.assertEqual(bad, [])

    def test_a_real_sigkill_in_the_middle_of_a_revert_is_resumed_to_reverted(self):
        bad = []
        for s, ph in (("snapshot", "done"), ("revert", "acted"), ("revert", "done"), ("checks", "done"), ("changelog", "start"),
                      ("changelog", "torn"), ("reverted", "before"), ("harness_sync", "before")):
            self.setUp()
            p = self.applied_case()
            self.assertEqual(self.file(), X.SKILL.replace(A.T.OLD, A.T.NEW))
            r = self.child(s, ph)
            self.assertEqual(r.returncode, -signal.SIGKILL, (s, ph, r.stdout, r.stderr[-300:]))
            self.ex().cycle()
            cl = self.changelog()
            state, skill = self.prop(p["id"])["state"], self.file()
            torn = cl.count("[executor ") != cl.count(E.APPROVAL)
            if not (state == "reverted" and skill == X.SKILL and not torn):
                bad.append((s, ph, state, skill == X.SKILL, torn, self.out[-1:]))
        self.assertEqual(bad, [])


if __name__ == "__main__":
    unittest.main()
