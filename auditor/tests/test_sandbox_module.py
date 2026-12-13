"""shared/sandbox.py: the one profile builder every leaf goes through (A2.1). Pure text checks plus the model-free self-test; the kernel-enforced behaviour
of each profile is in test_executor_real.py.
  python3 -B -m unittest ~/.agents/auditor/tests/test_sandbox_module.py"""
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "shared"))
import sandbox as S  # noqa: E402


class Profile(unittest.TestCase):
    def setUp(self):
        self.d = Path(os.path.realpath(tempfile.mkdtemp(prefix="sbx-mod-")))
        self.addCleanup(shutil.rmtree, self.d, ignore_errors=True)
        self.w = self.d / "w"
        self.w.mkdir()

    @unittest.skipUnless(S.available(), "no sandbox-exec")
    def test_the_profile_denies_writes_outside_work_and_names_the_allowed_devices(self):
        p = S.profile(self.w)
        self.assertTrue(p.startswith("(version 1)(deny default)"))  # A2.27: was (allow default); the write rule follows the base allow-list
        self.assertIn("(allow file-write* (subpath ", p)
        self.assertNotIn("(allow default)", p)
        self.assertIn(f'(subpath "{self.w}")', p)
        for dev in ('(literal "/dev/null")', '(literal "/dev/dtracehelper")', '(regex #"^/dev/fd/")'):
            self.assertIn(dev, p)
        for gone in ('(literal "/dev/tty")', '(regex #"^/dev/ttys[0-9]+$")'):  # A2.17: no terminal device is writable
            self.assertNotIn(gone, p.split("(deny appleevent-send)")[0])  # A2.27: the write rule is the last allow before the proxy denies
        self.assertNotIn("(deny network*)", p)
        self.assertIn("(allow signal (target same-sandbox))", p)  # A2.27: signals are denied by (deny default); only a leaf's own sandbox is allowed back

    @unittest.skipUnless(S.available(), "no sandbox-exec")
    def test_network_off_and_read_denials_are_appended(self):
        sec = self.d / "secret"
        sec.mkdir()
        p = S.profile(self.w, network=False, deny_read=[sec, sec])
        self.assertIn("(deny network*)", p)
        self.assertEqual(p.count(f'(deny file-read* (subpath "{sec}"))'), 1)

    @unittest.skipUnless(S.available(), "no sandbox-exec")
    def test_paths_are_resolved_with_realpath(self):
        link = self.d / "link"
        os.symlink(self.w, link)
        self.assertIn(f'(subpath "{self.w}")', S.profile(link))

    @unittest.skipUnless(S.available(), "no sandbox-exec")
    def test_unsafe_spellings_and_overlaps_are_refused(self):
        for bad in ('a"b', "a\\b", "a\nb", "a\x00b", "a\rb", "a\x1bb", ""):
            with self.assertRaises(S.Refused, msg=repr(bad)):
                S.profile(self.d / bad if bad else "")
        with self.assertRaises(S.Refused):
            S.profile("/")
        with self.assertRaises(S.Refused):
            S.profile(self.w, deny_read=[self.d])       # the denied path contains WORK
        (self.w / "inner").mkdir()
        with self.assertRaises(S.Refused):
            S.profile(self.w, deny_read=[self.w / "inner"])  # WORK contains the denied path
        evil = self.d / 'x")(allow file-write* (subpath "/'
        evil.mkdir()
        with self.assertRaises(S.Refused):
            S.profile(self.w, deny_read=[evil])

    def test_a_link_that_resolves_to_an_unsafe_spelling_is_refused(self):
        target = self.d / 'q"uote'
        target.mkdir()
        link = self.d / "lnk"
        os.symlink(target, link)
        with self.assertRaises(S.Refused):
            S.real(link)

    def test_no_sandbox_exec_is_a_refusal_everywhere(self):
        with mock.patch.object(S, "SANDBOX_EXEC", "/nonexistent/sandbox-exec"):
            self.assertFalse(S.available())
            with self.assertRaises(S.Refused):
                S.profile(self.w)
            with self.assertRaises(S.Refused):
                S.prefix(self.w)
            self.assertFalse(S.selftest()[0])

    def test_env_puts_every_temp_variable_inside_work_and_creates_the_dirs(self):
        e = S.env(self.w, {"PATH": "/usr/bin", "TMPDIR": "/tmp"})
        for k in ("TMPDIR", "CLAUDE_CODE_TMPDIR"):
            self.assertEqual(e[k], f"{self.w}/.tmp")
        self.assertEqual(e["TMPPREFIX"], f"{self.w}/.tmp/zsh")
        self.assertTrue((self.w / ".tmp" / "zsh").is_dir())
        self.assertEqual(e["PATH"], "/usr/bin")

    @unittest.skipUnless(S.available(), "no sandbox-exec")
    def test_the_self_test_passes_and_fails_closed_when_the_profile_leaks(self):
        self.assertEqual(S.selftest(), (True, ""))
        real = S.profile
        with mock.patch.object(S, "profile", lambda work, network=True, deny_read=(), allow_read=(), home=None: real(work, network, deny_read, allow_read, home) + "(allow file-write*)"):  # A2.27: was removing "(deny file-write*)"
            ok, why = S.selftest()
        self.assertFalse(ok)
        self.assertIn("outside WORK", why)
        with mock.patch.object(S, "profile", lambda work, network=True, deny_read=(), allow_read=(), home=None: real(work, network, deny_read, allow_read, home).replace("(allow signal (target same-sandbox))", "(allow signal)")):  # A2.27: was removing "(deny signal)"
            ok, why = S.selftest()
        self.assertFalse(ok)
        self.assertIn("signal", why)
        import re
        with mock.patch.object(S, "profile", lambda work, network=True, deny_read=(), allow_read=(), home=None: re.sub(r"\(deny file-read\*[^)]*\)\)", "", real(work, network, deny_read, allow_read, home))):
            ok, why = S.selftest()
        self.assertFalse(ok)
        self.assertIn("readable", why)
        with mock.patch.object(S, "profile", lambda work, network=True, deny_read=(), allow_read=(), home=None: "(version 1)(allow default)(deny file-write*)(deny file-write*)"):
            ok, why = S.selftest()
        self.assertFalse(ok)  # no write allowed inside WORK either: a broken profile is not a pass


@unittest.skipUnless(S.available(), "no sandbox-exec")
class ProxyDenials(unittest.TestCase):
    """The leaf cannot ask another process to act for it: no Apple Events, no LaunchServices open, no launchd job submission, no ssh to this machine.
    Everything is checked with sandbox_check(2) and one refused connect from inside a real leaf: no event is sent, nothing is opened."""

    def setUp(self):
        self.d = Path(os.path.realpath(tempfile.mkdtemp(prefix="sbx-proxy-")))
        self.addCleanup(shutil.rmtree, self.d, ignore_errors=True)
        self.w = self.d / "w"
        self.w.mkdir()

    def probe(self, argv_prefix):
        sock = self.d / "s.sock"
        if not sock.exists():
            self.srv = socket.socket(socket.AF_UNIX)
            self.srv.bind(str(sock))
            self.srv.listen(1)
            self.addCleanup(self.srv.close)
        # A2.27 (stale since the probe took its configuration from SBX_CFG: the control read {} and the test below skipped itself silently): build the same
        # configuration the self-test hands the probe, with a throwaway loopback listener, UDP socket and the test's own pty.
        tcp, udps = socket.socket(), socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        mfd, sfd = os.openpty()
        try:
            tcp.bind(("127.0.0.1", 0))
            tcp.listen(1)
            udps.bind(("127.0.0.1", 0))
            cfg = {"ops": list(S.PROXY_OPS), "mach": [], "pref": S.PREF_DOMAIN, "tcp": tcp.getsockname()[1], "udp": udps.getsockname()[1], "sock": str(sock),
                   "pty": os.ttyname(sfd), "plants": []}
            p = subprocess.run(argv_prefix + [sys.executable, "-B", "-c", S._PROXY_PROBE], capture_output=True, text=True, timeout=30,
                               env={**S.env(self.w), "SBX_CFG": json.dumps(cfg)}, stdin=subprocess.DEVNULL, start_new_session=True)
        finally:
            for x in (tcp, udps):
                x.close()
            os.close(mfd)
            os.close(sfd)
        return dict(x.split("=", 1) for x in p.stdout.split() if "=" in x)

    def test_every_profile_variant_denies_the_proxy_operations_in_its_text(self):
        for net in (True, False):
            for deny in ((), (self.d / "x",)):
                (self.d / "x").mkdir(exist_ok=True)
                with self.subTest(network=net, deny=bool(deny)):
                    p = S.profile(self.w, net, deny)
                    for op in S.PROXY_OPS:
                        self.assertIn(f"(deny {op})", p)
                    self.assertEqual(S.LOCAL_SSH in p, net)  # the network-off variant denies all of it already
                    self.assertEqual("(deny network-outbound (remote unix-socket))" in p, net)
                    self.assertEqual('(allow network-outbound (remote unix-socket (path-literal "/private/var/run/mDNSResponder")))' in p, net)
                    self.assertEqual("(deny network*)" in p, not net)

    def test_a_real_leaf_of_each_variant_is_denied_and_an_unsandboxed_control_is_not(self):
        control = self.probe([])
        self.assertTrue(control, "the probe printed nothing: the control cannot run")  # A2.27: this was a silent skip
        if any(control.get(op) != "0" for op in S.PROXY_OPS):
            self.skipTest(f"this process is itself restricted ({control}): the control is meaningless")
        self.assertNotEqual(control.get("ssh"), "1")
        self.assertEqual(control.get("unix"), "0")  # the control reaches the Unix-domain socket
        for net in (True, False):
            with self.subTest(network=net):
                got = self.probe(S.prefix(self.w, network=net))
                for op in S.PROXY_OPS:
                    self.assertEqual(got.get(op), "1", (op, got))
                self.assertEqual(got.get("ssh"), "1", got)  # EPERM from the profile, not a refusal from a closed port
                self.assertEqual(got.get("unix"), "1", got)  # a listening Unix-domain socket (an agent, a daemon) is unreachable

    def test_the_self_test_passes_and_each_missing_denial_fails_it_with_its_name(self):
        self.assertEqual(S.selftest(), (True, ""))
        real = S.profile
        for strip, word in (("(deny appleevent-send)", "appleevent-send"), ("(deny lsopen)", "lsopen"), ("(deny job-creation)", "job-creation"),
                            (S.LOOPBACK, "loopback"), ("(deny network-outbound (remote unix-socket))", "Unix-domain")):  # A2.17: the loopback rule covers the ssh port too
            with self.subTest(strip=strip):
                with mock.patch.object(S, "profile", lambda work, network=True, deny_read=(), allow_read=(), home=None, _s=strip: real(work, network, deny_read, allow_read, home).replace(_s, "")):
                    ok, why = S.selftest()
                self.assertFalse(ok)
                self.assertIn(word, why)

    def test_the_self_test_names_each_a2_17_denial_that_is_missing(self):
        real = S.profile
        cases = (("(deny mach-lookup)", "Mach"), (S.PREF_RULES, "preferences"), (S.TTY_RULES, "terminals"), ("(deny user-preference-write)", "preferences"),
                 ("".join(f'(allow mach-lookup (global-name "{n}"))' for n in S.MACH_ALLOW[:1]), "SecurityServer"))
        for strip, word in cases:
            with self.subTest(strip=strip[:40]):
                with mock.patch.object(S, "profile", lambda work, network=True, deny_read=(), allow_read=(), home=None, _s=strip: real(work, network, deny_read, allow_read, home).replace(_s, "")):
                    ok, why = S.selftest()
                self.assertFalse(ok)
                self.assertIn(word, why)
        # a profile that denies the text but allows one Mach name of the denied list is caught by the kernel answer, not by the text
        with mock.patch.object(S, "profile", lambda work, network=True, deny_read=(), allow_read=(), home=None: real(work, network, deny_read, allow_read, home) + '(allow mach-lookup (global-name "com.apple.pasteboard.1"))'):
            ok, why = S.selftest()
        self.assertFalse(ok)
        self.assertIn("com.apple.pasteboard.1", why)
        with mock.patch.object(S, "profile", lambda work, network=True, deny_read=(), allow_read=(), home=None: real(work, network, deny_read, allow_read, home) + f'(allow file-read* (subpath "{S.user_dirs()[0]}"))'):
            ok, why = S.selftest()
        self.assertFalse(ok)
        # the selftest's denied secret also lives under the per-user temp tree, so its earlier read-denied check may fire first
        self.assertTrue("per-user tree" in why or "read-denied file was readable" in why, why)

    def test_the_self_test_checks_the_network_off_variant_too(self):
        real = S.profile
        with mock.patch.object(S, "profile", lambda work, network=True, deny_read=(), allow_read=(), home=None: real(work, network, deny_read, allow_read, home) if network else
                               real(work, network, deny_read, allow_read, home).replace("(deny lsopen)", "")):
            ok, why = S.selftest()
        self.assertFalse(ok)
        self.assertIn("lsopen", why)

    def test_a_profile_that_blocks_the_write_inside_work_is_not_a_pass_even_with_every_denial_present(self):
        real = S.profile
        with mock.patch.object(S, "profile", lambda work, network=True, deny_read=(), allow_read=(), home=None: real(work, network, deny_read, allow_read, home).replace("(allow file-write*", "(deny file-write*")):
            ok, why = S.selftest()
        self.assertFalse(ok)
        self.assertIn("inside WORK", why)

    def test_the_self_test_names_a_leaf_that_cannot_run_python_or_git_or_read_its_work_dir(self):
        real = S.profile
        py_dir = os.path.dirname(os.path.realpath(sys.executable))
        cases = [(f'(deny process-exec* (subpath "{py_dir}"))', "python3"), ('(deny process-exec* (literal "/usr/bin/git"))', "git")]
        for extra, word in cases:
            with self.subTest(word=word):
                if word == "git" and not os.path.exists("/usr/bin/git"):
                    self.skipTest("no git")
                with mock.patch.object(S, "profile", lambda work, network=True, deny_read=(), allow_read=(), home=None, _x=extra: real(work, network, deny_read, allow_read, home) + _x):
                    ok, why = S.selftest()
                self.assertFalse(ok)
                self.assertIn(word, why)
        with mock.patch.object(S, "profile", lambda work, network=True, deny_read=(), allow_read=(), home=None: real(work, network, deny_read, allow_read, home) + f'(deny file-read* (subpath "{work}"))'):
            ok, why = S.selftest()
        self.assertFalse(ok)
        self.assertIn("WORK was not readable", why)

    def test_the_self_test_reports_a_stub_that_does_not_run_outside_the_leaf(self):
        real_run = subprocess.run

        def fake(argv, *a, **k):
            if isinstance(argv, list) and argv and "X.app" in str(argv[0]):
                return subprocess.CompletedProcess(argv, 0)  # the stub "ran" but made no control file
            return real_run(argv, *a, **k)
        with mock.patch.object(S.subprocess, "run", fake):
            ok, why = S.selftest()
        self.assertFalse(ok)
        self.assertIn("control failed", why)

    def test_the_self_test_fails_closed_when_the_check_cannot_run(self):
        with mock.patch.object(S, "_PROXY_PROBE", "raise SystemExit(0)"):
            ok, why = S.selftest()
        self.assertFalse(ok)
        self.assertIn("answered nothing", why)
        with mock.patch.object(S, "_PROXY_PROBE", _PROBE_WITHOUT_CTYPES):
            ok, why = S.selftest()
        self.assertFalse(ok)
        self.assertIn("unavailable", why)
        with mock.patch.object(S, "PROXY_OPS", ("appleevent-send", "no-such-operation")):  # an operation this OS does not know answers -1: not a denial
            ok, why = S.selftest()
        self.assertFalse(ok)

    def test_a_profile_that_does_not_compile_is_a_refusal_and_never_runs_the_command(self):
        marker = self.d / "ran.txt"
        cmd = ["/bin/sh", "-c", f"echo x > '{marker}'"]
        r = subprocess.run([S.SANDBOX_EXEC, "-p", "(version 1)(allow default)(deny no-such-operation)", *cmd], capture_output=True, text=True, timeout=30)
        self.assertNotEqual(r.returncode, 0)
        self.assertFalse(marker.exists())
        with mock.patch.object(S, "profile", lambda work, network=True, deny_read=(), allow_read=(), home=None: "(version 1)(allow default)(deny no-such-operation)"):
            self.assertEqual(S.selftest()[0], False)


_PROBE_WITHOUT_CTYPES = "import sys; sys.modules['ctypes'] = None\n" + S._PROXY_PROBE


@unittest.skipUnless(S.available(), "no sandbox-exec")
class HomeReads(unittest.TestCase):
    """Reads under the home are denied by default and allowed only for the list the caller declares (plus WORK and metadata)."""

    def setUp(self):
        self.d = Path(os.path.realpath(tempfile.mkdtemp(prefix=".sbx-home-", dir=S.home_dir())))  # a real directory inside the real home
        self.addCleanup(shutil.rmtree, self.d, ignore_errors=True)
        self.w = Path(os.path.realpath(tempfile.mkdtemp(prefix="sbx-work-")))
        self.addCleanup(shutil.rmtree, self.w, ignore_errors=True)
        (self.d / "secret.txt").write_text("secret\n")
        (self.d / "ok.txt").write_text("ok\n")

    def leaf(self, script, *args, allow=(), deny=(), home=None):
        return subprocess.run(S.prefix(self.w, allow_read=allow, deny_read=deny, home=home) + ["/bin/sh", "-c", script, "sh", *map(str, args)], capture_output=True,
                              text=True, timeout=30, env=S.env(self.w), stdin=subprocess.DEVNULL)

    def test_a_planted_file_under_the_home_is_unreadable_a_declared_one_readable_and_the_text_orders_the_rules(self):
        r = self.leaf('cat "$1" >/dev/null 2>&1; echo $?; cat "$2" >/dev/null 2>&1; echo $?; ls "$3" >/dev/null 2>&1; echo $?; stat "$1" >/dev/null 2>&1; echo $?',
                      self.d / "secret.txt", self.d / "ok.txt", S.home_dir(), allow=[self.d / "ok.txt"])
        self.assertEqual(r.stdout.split(), ["1", "0", "1", "0"])  # secret denied, declared readable, the home cannot be listed, metadata allowed
        p = S.profile(self.w, True, (), [self.d / "ok.txt"])
        i = lambda t: p.index(t)  # noqa: E731
        self.assertLess(i(f'(deny file-read* (subpath "{S.home_dir()}"))'), i("(allow file-read-metadata)"))
        self.assertLess(i("(allow file-read-metadata)"), i(f'(allow file-read* (subpath "{self.d / "ok.txt"}"))'))

    def test_a_work_dir_inside_the_home_is_readable(self):
        work = self.d / "w"
        work.mkdir()
        (work / "f.txt").write_text("f\n")
        r = subprocess.run(S.prefix(work) + ["/bin/sh", "-c", 'cat "$1" >/dev/null 2>&1; echo $?; cat "$2" >/dev/null 2>&1; echo $?', "sh", work / "f.txt", self.d / "secret.txt"],
                           capture_output=True, text=True, timeout=30, env=S.env(work), stdin=subprocess.DEVNULL)
        self.assertEqual(r.stdout.split(), ["0", "1"])  # WORK is readable even inside the denied home; its sibling is not

    def test_a_read_deny_wins_over_a_declared_allow_and_the_home_itself_cannot_be_declared(self):
        r = self.leaf('cat "$1" >/dev/null 2>&1; echo $?', self.d / "ok.txt", allow=[self.d], deny=[self.d / "ok.txt"])
        self.assertEqual(r.stdout.split(), ["1"])
        for bad in (S.home_dir(), os.path.dirname(S.home_dir()), "/"):
            with self.subTest(bad=bad), self.assertRaises(S.Refused):
                S.profile(self.w, allow_read=[bad])

    def test_the_home_is_a_parameter(self):
        fake = Path(os.path.realpath(tempfile.mkdtemp(prefix="sbx-fakehome-")))
        self.addCleanup(shutil.rmtree, fake, ignore_errors=True)
        (fake / "a.txt").write_text("a\n")
        r = self.leaf('cat "$1" >/dev/null 2>&1; echo $?; cat "$2" >/dev/null 2>&1; echo $?', fake / "a.txt", self.d / "secret.txt", home=fake)
        self.assertEqual(r.stdout.split(), ["1", "0"])  # only the fake home is denied now

    def test_session_reads_derive_the_symlink_targets_the_imports_and_never_the_projects(self):
        home = Path(os.path.realpath(tempfile.mkdtemp(prefix="sbx-cfg-")))
        self.addCleanup(shutil.rmtree, home, ignore_errors=True)
        c = home / ".claude"
        for d in ("skills", "agents", "projects/p", "user-model"):
            (c / d).mkdir(parents=True)
        (home / "real" / "skillA").mkdir(parents=True)
        os.symlink(home / "real" / "skillA", c / "skills" / "skillA")
        (home / "core.md").write_text("core\n@~/level2.md\n")
        (home / "level2.md").write_text("two\n@~/level3.md\n")
        (home / "level3.md").write_text("three\n@~/level4.md\n")
        (home / "level4.md").write_text("four\n@~/level5.md\n")
        (home / "level5.md").write_text("five\n")
        (home / ".gitconfig").write_text("[user]\n")
        (c / "user-model" / "card.md").write_text("card\n")
        (c / "CLAUDE.md").write_text("rules\n@~/core.md\n@~/.claude/user-model/card.md\nmail me@example.com and @someone\n")
        (c / "settings.json").write_text("{}\n")
        (c / "history.jsonl").write_text("h\n")
        got = S.session_reads("eval", home=home)
        self.assertIn(str(home / "real" / "skillA"), got)
        self.assertIn(str(home / "core.md"), got)
        self.assertIn(str(home / "level3.md"), got)  # nested imports are followed ...
        self.assertNotIn(str(home / "level5.md"), got)  # ... three levels deep, no further
        self.assertIn(str(home / ".gitconfig"), got)  # git treats an unreadable global config as fatal
        self.assertIn(str(c / "settings.json"), got)
        self.assertIn(str(c / "skills"), got)
        for never in ("projects", "history.jsonl", "shell-snapshots", "file-history", "telemetry"):
            self.assertFalse(any(never in x for x in got), (never, got))
        self.assertFalse(any(x == str(home) for x in got))
        (home / ".local/share/claude").mkdir(parents=True)
        (home / "Library/Keychains").mkdir(parents=True)
        self.assertEqual(sorted(S.session_reads("builder", home=home)), sorted([str(home / ".local/share/claude"), str(home / "Library/Keychains")]))

    def test_the_self_test_catches_a_profile_that_reads_the_home_or_does_not_read_a_declared_path(self):
        real = S.profile
        with mock.patch.object(S, "profile", lambda work, network=True, deny_read=(), allow_read=(), home=None: re.sub(
                r"\(deny file-read\* \(subpath \"%s\"\)\)" % re.escape(S.home_dir()), "", real(work, network, deny_read, allow_read, home))):
            ok, why = S.selftest()
        self.assertFalse(ok)
        self.assertIn("without being declared", why)
        with mock.patch.object(S, "profile", lambda work, network=True, deny_read=(), allow_read=(), home=None: real(work, network, deny_read, (), home)):
            ok, why = S.selftest()
        self.assertFalse(ok)
        self.assertIn("declared was not readable", why)


@unittest.skipUnless(S.available(), "no sandbox-exec")
class NoGuiApps(unittest.TestCase):
    """A leaf never starts a graphical application: exec inside an application bundle is refused by the kernel, python3 and git keep running."""

    def setUp(self):
        self.d = Path(os.path.realpath(tempfile.mkdtemp(prefix="sbx-app-")))
        self.addCleanup(shutil.rmtree, self.d, ignore_errors=True)
        self.w = self.d / "w"
        self.w.mkdir()
        self.mk = lambda rel: self._stub(rel)

    def _stub(self, rel):
        p = self.d / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text('#!/bin/sh\n: > "$1"\n')
        p.chmod(0o755)
        return p

    def leaf(self, argv, **kw):
        return subprocess.run(S.prefix(self.w, **kw) + argv, capture_output=True, text=True, timeout=30, env=S.env(self.w), stdin=subprocess.DEVNULL)

    def test_a_stub_bundle_binary_runs_outside_and_is_refused_inside_even_when_renamed(self):
        for rel in ("X.app/Contents/MacOS/x", "Renamed/Contents/MacOS/x"):
            with self.subTest(rel=rel):
                stub, outside, inside = self.mk(rel), self.d / f"o-{rel[0]}", self.w / f"i-{rel[0]}"
                subprocess.run([str(stub), str(outside)], timeout=30)
                self.assertTrue(outside.exists())  # the control: it runs outside the leaf
                r = self.leaf([str(stub), str(inside)])
                self.assertNotEqual(r.returncode, 0)
                self.assertFalse(inside.exists())

    def test_python_and_git_still_run_in_a_leaf(self):
        self.assertEqual(self.leaf([sys.executable, "-c", "print(40+2)"]).stdout.strip(), "42")
        if os.path.exists("/usr/bin/git"):
            r = subprocess.run(S.prefix(self.w) + ["/usr/bin/git", "--version"], capture_output=True, text=True, timeout=30,
                               env={**S.env(self.w), "GIT_CONFIG_GLOBAL": "/dev/null"}, stdin=subprocess.DEVNULL)
            self.assertEqual(r.returncode, 0, r.stderr)

    def test_the_applications_dirs_and_the_python_launcher_carve_out_are_in_the_text_and_a_developer_dir_inside_a_bundle_is_the_only_other_one(self):
        t = S.exec_rules("/Users/x")
        for frag in ('(subpath "/Applications")', '(subpath "/System/Applications")', '(subpath "/Users/x/Applications")', '(regex #"/Contents/MacOS/")'):
            self.assertIn(frag, t)
        self.assertIn(S.PYTHON_LAUNCHER, t)
        with mock.patch.object(S, "_developer_subtree", lambda: None):
            self.assertEqual(S.exec_rules("/h").count("(allow process-exec*"), 1)
        dev = self.d / "Xcode.app" / "Contents" / "Developer"
        tool = self._stub("Xcode.app/Contents/Developer/usr/bin/tool")
        with mock.patch.object(S, "_developer_subtree", lambda: str(dev)):
            self.assertIn(f'(allow process-exec* (subpath "{dev}"))', S.exec_rules("/h"))
            marker = self.w / "dev-ran"
            self.assertEqual(self.leaf([str(tool), str(marker)], allow_read=[dev]).returncode, 0)  # the tool sits under a per-user tree: declared
            self.assertTrue(marker.exists())  # the one carve-out: the active developer dir inside a bundle
            other = self._stub("Other.app/Contents/MacOS/y")
            self.assertNotEqual(self.leaf([str(other), str(self.w / "no")], allow_read=[other.parent.parent]).returncode, 0)

    def test_the_self_test_fails_when_the_exec_rule_is_missing(self):
        real = S.profile
        with mock.patch.object(S, "profile", lambda work, network=True, deny_read=(), allow_read=(), home=None: real(work, network, deny_read, allow_read, home).replace(
                '(regex #"/Contents/MacOS/")', '(regex #"/Contents/MacOSX/")').replace('(subpath "/Applications")', "")):
            ok, why = S.selftest()
        self.assertFalse(ok)
        self.assertIn("application bundle", why)


class LeafEnv(unittest.TestCase):
    def setUp(self):
        self.w = Path(os.path.realpath(tempfile.mkdtemp(prefix="sbx-env-")))
        self.addCleanup(shutil.rmtree, self.w, ignore_errors=True)

    def test_the_environment_is_built_from_a_list_not_copied(self):
        base = {"PATH": "/usr/bin", "HOME": "/h", "USER": "u", "LANG": "C", "LC_TIME": "C", "TERM": "x", "CLAUDE_CONFIG_DIR": "/c", "AUDITOR_EXECUTOR": "1",
                "SSH_AUTH_SOCK": "/s", "ANTHROPIC_API_KEY": "k", "ANTHROPIC_BASE_URL": "u", "CLAUDE_CODE_OAUTH_TOKEN": "t", "CLAUDE_CODE_MESSAGING_TOKEN": "t",
                "AWS_SECRET_ACCESS_KEY": "a", "GITHUB_TOKEN": "g", "DESIGN_PROBE_ALLOW_APP": "1", "DESIGN_PROBE_CHROME": "/Applications/x.app", "RANDOM_THING": "1"}
        e = S.env(self.w, base)
        self.assertEqual(sorted(k for k in e if k not in ("TMPDIR", "CLAUDE_CODE_TMPDIR", "TMPPREFIX")),
                         ["AUDITOR_EXECUTOR", "CLAUDE_CONFIG_DIR", "HOME", "LANG", "LC_TIME", "PATH", "TERM", "USER"])
        self.assertTrue(e["TMPDIR"].startswith(str(self.w)))

    def test_a_caller_may_keep_a_plain_name_but_never_a_secret_or_the_design_probe_switches(self):
        base = {"PATH": "/usr/bin", "FAKE_FLAG": "1", "SSH_AUTH_SOCK": "/s", "MY_TOKEN": "t", "DESIGN_PROBE_ALLOW_APP": "1", "DESIGN_PROBE_CHROME": "/x", "ANTHROPIC_API_KEY": "k", "ANTHROPIC_BASE_URL": "u",
                "CLAUDE_CODE_SESSION_ID": "s"}
        e = S.env(self.w, base, keep=("FAKE_FLAG", "SSH_AUTH_SOCK", "MY_TOKEN", "DESIGN_PROBE_ALLOW_APP", "DESIGN_PROBE_CHROME", "ANTHROPIC_API_KEY", "ANTHROPIC_BASE_URL",
                                      "CLAUDE_CODE_SESSION_ID"))
        self.assertEqual(e.get("FAKE_FLAG"), "1")
        for gone in ("SSH_AUTH_SOCK", "MY_TOKEN", "DESIGN_PROBE_ALLOW_APP", "DESIGN_PROBE_CHROME", "ANTHROPIC_API_KEY", "ANTHROPIC_BASE_URL", "CLAUDE_CODE_SESSION_ID"):
            self.assertNotIn(gone, e)


class CliReads(unittest.TestCase):
    def test_the_directory_of_a_cli_under_the_home_is_declared_and_one_outside_is_not(self):
        home = Path(os.path.realpath(tempfile.mkdtemp(prefix="sbx-cli-")))
        self.addCleanup(shutil.rmtree, home, ignore_errors=True)
        (home / "tools").mkdir()
        exe = home / "tools" / "mycli"
        exe.write_text("#!/bin/sh\n")
        exe.chmod(0o755)
        link = home / "bin"
        link.mkdir()
        os.symlink(exe, link / "mycli")
        with mock.patch.dict(os.environ, {"PATH": f"{link}:/usr/bin"}):
            self.assertEqual(S.cli_reads("mycli", home=home), [str(home / "tools")])  # the real file's dir, not the link's
            self.assertEqual(S.cli_reads("sh", home=home), [])  # outside the home: already readable
            self.assertEqual(S.cli_reads("no-such-cli-xyz", home=home), [])
        top = home / "toplevel"
        top.write_text("#!/bin/sh\n")
        top.chmod(0o755)
        with mock.patch.dict(os.environ, {"PATH": f"{home}:/usr/bin"}):
            self.assertEqual(S.cli_reads("toplevel", home=home), [])  # never the home itself


if __name__ == "__main__":
    unittest.main()
