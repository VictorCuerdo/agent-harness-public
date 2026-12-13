"""Candidate 4 of shared/sandbox.py: A2.28 (nothing local in any spelling or family), A2.31 (the per-user root is denied as a tree), A2.32 F-G (confined()
recognises only our own profile), F-F (a leaf with no network has no keychain service, keychain files or account config), F-E (System V objects a leaf did
not make are out of reach, and the probe leaves nothing behind). Real leaves, model-free, only this process's own listeners and objects.
  python3 -B -m unittest ~/.agents/auditor/tests/test_sandbox_c4.py"""
import json
import os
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

LEAF = S.available()
CHECK = """
import ctypes, json, os, sys
f = ctypes.CDLL("/usr/lib/libsandbox.dylib").sandbox_check
f.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_int]
print(json.dumps({"mach": f(os.getpid(), b"mach-lookup", 0x40000002, sys.argv[1].encode()), "read": f(os.getpid(), b"file-read-data", 0x40000001, sys.argv[2].encode())}))
"""


class Leaf(unittest.TestCase):
    def setUp(self):
        self.d = Path(os.path.realpath(tempfile.mkdtemp(prefix="sbx-c4-")))
        self.addCleanup(shutil.rmtree, self.d, ignore_errors=True)
        self.w = self.d / "w"
        self.w.mkdir()

    def leaf(self, code, *args, network=True, prof=None, **kw):
        pre = [S.SANDBOX_EXEC, "-p", prof] if prof else S.prefix(self.w, network=network, **kw)
        return subprocess.run(pre + [sys.executable, "-I", "-B", "-c", code, *map(str, args)], capture_output=True, text=True, timeout=120, env=S.env(self.w),
                              cwd=self.w, stdin=subprocess.DEVNULL, start_new_session=True)


@unittest.skipUnless(LEAF, "no sandbox-exec")
class Loopback(Leaf):
    ATTEMPT = """
import json, socket, sys
cfg = json.loads(sys.argv[1]); out = {}
for host, fam, which in cfg["t"]:
    s = socket.socket(fam); s.settimeout(2)
    try:
        s.connect((host, cfg["tcp" + which])); out["tcp " + host] = 0
    except OSError as e:
        out["tcp " + host] = e.errno
    finally:
        s.close()
    u = socket.socket(fam, socket.SOCK_DGRAM)
    try:
        u.sendto(b"x", (host, cfg["udp" + which])); out["udp " + host] = 0
    except OSError as e:
        out["udp " + host] = e.errno
    finally:
        u.close()
print(json.dumps(out))
"""

    def listeners(self):
        socks = []
        for fam, host in ((socket.AF_INET, "127.0.0.1"), (socket.AF_INET6, "::1")):  # loopback only: nothing is offered to the network
            t = socket.socket(fam)
            t.bind((host, 0))
            t.listen(16)
            u = socket.socket(fam, socket.SOCK_DGRAM)
            u.bind((host, 0))
            socks += [t, u]
        for s in socks:
            self.addCleanup(s.close)
        return {"tcp4": socks[0].getsockname()[1], "udp4": socks[1].getsockname()[1], "tcp6": socks[2].getsockname()[1], "udp6": socks[3].getsockname()[1]}

    def targets(self):
        t = [("127.0.0.1", 2, "4"), ("0.0.0.0", 2, "4"), ("::1", 30, "6"), ("::", 30, "6"), ("fe80::1%lo0", 30, "6"), ("::ffff:127.0.0.1", 30, "4"),
             ("::ffff:7f00:1", 30, "4"), ("::ffff:0.0.0.0", 30, "4"), ("::127.0.0.1", 30, "4")]
        v4, v6 = S.own_addresses()
        t += [(a, 2, "4") for a in v4[:2]] + [(f"::ffff:{a}", 30, "4") for a in v4[:2]] + [(a, 30, "6") for a in v6[:2]]
        return t

    def test_every_local_spelling_and_family_is_refused_by_the_profile(self):
        cfg = {**self.listeners(), "t": self.targets()}
        gw = socket.socket()
        gw.bind(("127.0.0.1", 0))
        self.addCleanup(gw.close)
        for net_ports in ([], [gw.getsockname()[1]]):  # with and without an allowed gateway port: no other port comes back in any spelling
            with self.subTest(loopback=net_ports):
                p = self.leaf(self.ATTEMPT, json.dumps(cfg), network=True, loopback=net_ports)
                got = json.loads(p.stdout)
                for host, _, which in cfg["t"]:
                    for proto in ("tcp", "udp"):
                        self.assertEqual(got[f"{proto} {host}"], 1, (proto, host, got))

    def test_the_gateway_port_comes_back_on_v4_loopback_only(self):
        cfg = {**self.listeners(), "t": [("127.0.0.1", 2, "4"), ("::ffff:127.0.0.1", 30, "4")]}
        got = json.loads(self.leaf(self.ATTEMPT, json.dumps(cfg), network=True, loopback=[cfg["tcp4"]]).stdout)
        self.assertEqual((got["tcp 127.0.0.1"], got["tcp ::ffff:127.0.0.1"]), (0, 1))

    def test_the_self_test_names_a_v6_allow_rule(self):
        real = S.profile
        with mock.patch.object(S, "profile", lambda *a, **k: real(*a, **k).replace(S.NET_ALLOW, S.NET_ALLOW + '(allow network-outbound (remote tcp6 "*:*"))')):
            ok, why = S.selftest()
        self.assertFalse(ok)
        self.assertIn("v6", why)


@unittest.skipUnless(LEAF, "no sandbox-exec")
class UserRoot(Leaf):
    def test_the_per_user_root_is_denied_as_a_tree_and_work_comes_back(self):
        dud = subprocess.run(["/usr/bin/getconf", "DARWIN_USER_DIR"], capture_output=True, text=True).stdout.strip()
        root = os.path.dirname(os.path.realpath(dud.rstrip("/")))  # from the system, not from the module under test
        self.assertTrue(os.path.isdir(root))
        code = ("import json, os, sys\nout = {}\nfor p in sys.argv[1:]:\n    try:\n        os.listdir(p); out[p] = 0\n    except OSError as e:\n        out[p] = e.errno\n"
                "print(json.dumps(out))")
        subs = [os.path.join(root, n) for n in ("0", "C", "T", "X") if os.path.isdir(os.path.join(root, n))]
        got = json.loads(self.leaf(code, root, *subs, self.w, network=False).stdout)
        for p in [root, *subs]:
            self.assertEqual(got[p], 1, (p, got))
        self.assertEqual(got[str(self.w)], 0)

    def test_the_root_is_the_parent_of_the_per_user_dir_and_never_shallow(self):
        r = subprocess.run(["/usr/bin/getconf", "DARWIN_USER_DIR"], capture_output=True, text=True).stdout.strip()
        self.assertEqual(S.user_dirs()[0], os.path.dirname(os.path.realpath(r.rstrip("/"))))
        self.assertGreaterEqual(S.user_dirs()[0].count("/"), 3)


@unittest.skipUnless(LEAF, "no sandbox-exec")
class Confined(Leaf):
    CODE = f"import sys; sys.path.insert(0, {str(Path(S.__file__).parent)!r}); import sandbox; print(sandbox.confined())"

    def test_only_our_own_profile_reads_as_confined(self):
        self.assertFalse(S.confined())
        foreign = '(version 1)(allow default)(deny mach-lookup (global-name "com.apple.pasteboard.1"))'
        self.assertEqual(self.leaf(self.CODE, prof=foreign).stdout.strip(), "False")
        forged = foreign + f'(allow mach-lookup (global-name "{S.OWN_ABSENT[:-len(".absent")]}"))'  # names our rule but allows everything else too
        self.assertEqual(self.leaf(self.CODE, prof=forged).stdout.strip(), "False")
        ours = S.profile(self.w, network=False, allow_read=[Path(S.__file__).parent])
        self.assertEqual(self.leaf(self.CODE, prof=ours).stdout.strip(), "True")


@unittest.skipUnless(LEAF, "no sandbox-exec")
class Keychain(Leaf):
    def test_a_leaf_with_no_network_has_no_credential_reads_even_when_its_allow_list_names_them(self):
        home = self.d / "home"  # a home of our own that has every credential path, so the allow-list really names them
        for f in ("Library/Keychains/login.keychain-db", ".claude/settings.json", ".claude/CLAUDE.md", ".local/share/claude/x"):
            (home / f).parent.mkdir(parents=True, exist_ok=True)
            (home / f).write_text("x\n")
        home = str(home)
        allow = S.session_reads("eval", config_dir=f"{home}/.claude", home=home)
        self.assertIn(f"{home}/Library/Keychains", allow)
        for net, want in ((False, 1), (True, 0)):
            with self.subTest(network=net):
                got = json.loads(self.leaf(CHECK, S.KEYCHAIN_SERVICE, f"{home}/Library/Keychains", network=net, allow_read=allow, home=home).stdout)
                self.assertEqual(got["mach"], want, got)
                if not net:
                    self.assertEqual(got["read"], 1, got)
        conf = json.loads(self.leaf(CHECK, S.KEYCHAIN_SERVICE, f"{home}/.claude/settings.json", network=False, allow_read=allow, home=home).stdout)
        self.assertEqual(conf["read"], 1, conf)
        kept = json.loads(self.leaf(CHECK, S.KEYCHAIN_SERVICE, f"{home}/.claude/settings.json", network=True, allow_read=allow, home=home).stdout)
        self.assertEqual(kept["read"], 0, kept)  # a session still reads it


@unittest.skipUnless(LEAF, "no sandbox-exec")
class SystemV(Leaf):
    @staticmethod
    def count():
        return sum(1 for ln in subprocess.run(["/usr/bin/ipcs", "-a"], capture_output=True, text=True).stdout.splitlines() if ln[:2] in ("m ", "s ", "q "))

    def test_a_leaf_reaches_no_object_it_did_not_make_and_the_probe_leaves_nothing(self):
        n = self.count()
        self.assertIsNone(S._sysv_probe(self.w, S.env(self.w), 30))
        self.assertEqual(self.count(), n)

    def test_a_profile_that_allows_system_v_fails_the_probe(self):
        n = self.count()
        real = S.profile
        with mock.patch.object(S, "profile", lambda *a, **k: real(*a, **k) + "(allow ipc-sysv*)"):
            why = S._sysv_probe(self.w, S.env(self.w), 30)
        self.assertIn("did not make", why or "")
        self.assertEqual(self.count(), n)

    def test_an_object_the_probe_cannot_prove_it_made_is_never_removed(self):
        """A leaf that reports someone else's ids as `made` (here: keyed objects this TEST makes, standing in for the owner's) gets nothing removed; the
        fake leaf run still writes the pid pipe, so the creator pid matches and only the rest of the proof stands in the way."""
        import ctypes
        import secrets
        libc = ctypes.CDLL(None, use_errno=True)
        mine = {}
        for kind, get in (("shm", lambda k: libc.shmget(k, 4096, 0o3600)), ("sem", lambda k: libc.semget(k, 1, 0o3600)), ("msg", lambda k: libc.msgget(k, 0o3600))):
            for _ in range(20):  # IPC_CREAT | IPC_EXCL with a random non-zero key: never an existing object
                i = get(0x10000000 | secrets.randbits(27))
                if i >= 0:
                    mine[kind] = i
                    break
            self.assertIn(kind, mine)
        rm = {"shm": lambda i: libc.shmctl(i, 0, None), "sem": lambda i: libc.semctl(i, 0, 0), "msg": lambda i: libc.msgctl(i, 0, None)}
        for kind, i in mine.items():
            self.addCleanup(rm[kind], i)
        alive = lambda kind, i: (libc.shmctl(i, 2, ctypes.create_string_buffer(76)) if kind == "shm" else  # noqa: E731
                                 libc.msgctl(i, 2, ctypes.create_string_buffer(116)) if kind == "msg" else libc.semctl(i, 0, 3)) == 0  # sem: GETNCNT (3) needs no buffer

        real_run = subprocess.run

        def fake_leaf(argv, **kw):
            if "preexec_fn" not in kw:  # not the probe's leaf (e.g. the per-user dir lookup of the profile): the real call
                return real_run(argv, **kw)
            kw["preexec_fn"]()  # the pid pipe gets this process's pid: the creator of the test's own segment
            return subprocess.CompletedProcess(argv, 0, json.dumps({"shmat": 1, "msgsnd": 1, "semctl": 1, "made": [mine["shm"], mine["sem"], mine["msg"]]}), "")
        n = self.count()
        with mock.patch.object(S.subprocess, "run", fake_leaf):
            why = S._sysv_probe(self.w, S.env(self.w), 30)
        self.assertEqual(why, f"System V ids this self-test cannot prove it made were reported and left in place: shm {mine['shm']}, sem {mine['sem']}, msg {mine['msg']}")
        for kind, i in mine.items():
            self.assertTrue(alive(kind, i), f"{kind} {i} was removed")
        self.assertEqual(self.count(), n)  # the probe's own three are gone, the test's three are still there


if __name__ == "__main__":
    unittest.main()
