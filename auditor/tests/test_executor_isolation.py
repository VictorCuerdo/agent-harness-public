"""A2.19 (the key never leaves its file: status and --dry-run hold it in memory; the copy's location is read-denied to every leaf) and A2.20 (the executor
runs isolated: -I, and refuses when a compiled extension or a bytecode file would shadow a source module it imports).
  python3 -B -m unittest ~/.agents/auditor/tests/test_executor_isolation.py"""
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import exec_fakes as X  # noqa: E402
import executor as E  # noqa: E402
import mac  # noqa: E402

AUD = Path(E.__file__).resolve().parent


class KeyCopy(unittest.TestCase):
    def setUp(self):
        self.ctx, self.home, self.ff, self.ev, self.run, self.bud = X.make_env(self)
        self.key = mac.load_key(self.ctx.data, create=True)

    def test_status_and_dry_run_never_copy_the_key_and_still_verify_sealed_rows(self):
        seen = []

        def go(ex):
            seen.append((sorted(os.listdir(ex.ctx.data)), ex.key(), [str(x) for x in ex.deny_read()], str(ex.ctx.data)))
            return ex.J.rows()  # a sealed read works with the key held in memory
        E.Journal(self.ctx.p("executor-journal.jsonl")).rec("t", "begin", "done", kind="apply")
        before = (self.ctx.data / mac.KEY_NAME).stat()
        with mock.patch.dict(os.environ, {"AUDITOR_DATA": str(self.ctx.data)}):
            rows = E._temp_data(go, home=self.home)
        names, key, denied, copy = seen[0]
        self.assertNotIn(mac.KEY_NAME, names)  # no executor.key in the copy
        self.assertEqual(key, self.key)  # held in memory
        self.assertIn(copy, denied)  # the copy's location is read-denied to every leaf profile
        self.assertEqual(len(rows), 1)
        self.assertFalse(Path(copy).exists())  # and the copy is gone afterwards
        self.assertEqual((self.ctx.data / mac.KEY_NAME).stat().st_mtime_ns, before.st_mtime_ns)

    def test_a_data_dir_without_a_key_gets_no_key_in_the_copy(self):
        os.unlink(self.ctx.data / mac.KEY_NAME)
        seen = []
        with mock.patch.dict(os.environ, {"AUDITOR_DATA": str(self.ctx.data)}):
            E._temp_data(lambda ex: seen.append((ex.key(), mac.KEY_NAME in os.listdir(ex.ctx.data))), home=self.home)
        self.assertEqual(seen, [(None, False)])
        self.assertFalse((self.ctx.data / mac.KEY_NAME).exists())

    def test_the_copy_is_made_through_phase_dir_so_no_other_path_is_ever_killed_by_it(self):
        src = Path(E.__file__).read_text()
        body = src[src.index("def _temp_data"):src.index("def dry_run")]
        self.assertIn('phase_dir("executor-dry-")', body)
        self.assertIn("mac.KEY_NAME", body)  # the ignore pattern
        self.assertNotIn("copyfile", body)


class Isolated(unittest.TestCase):
    def py(self, flags, code):
        pyc = tempfile.mkdtemp(prefix="iso-pyc-")
        self.addCleanup(shutil.rmtree, pyc, True)
        r = subprocess.run([sys.executable, *flags, "-B", "-X", f"pycache_prefix={pyc}", "-c", f"import sys; sys.path[:0] = [{str(AUD)!r}, {str(AUD / 'tests')!r}]\n{code}"],
                           capture_output=True, text=True, timeout=120, stdin=subprocess.DEVNULL, env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"})
        return r

    def test_the_real_check_refuses_a_process_that_is_not_isolated_and_accepts_one_that_is(self):
        code = "import executor as E; print(E.isolated(), repr(E.bytecode_refusal()))"
        r = self.py(["-I"], code)
        self.assertEqual(r.stdout.split(None, 1), ["True", "None\n"], r.stderr[-300:])
        r = self.py([], code)
        self.assertIn("False", r.stdout)
        self.assertIn("not isolated", r.stdout, r.stderr[-300:])

    def test_a_compiled_extension_or_sourceless_bytecode_in_an_import_dir_is_refused_naming_the_path(self):
        d = Path(tempfile.mkdtemp(prefix="iso-shadow-"))
        self.addCleanup(shutil.rmtree, d, True)
        (d / "__pycache__").mkdir()
        (d / "__pycache__" / "core.cpython-314.pyc").write_bytes(b"\0")  # the cache dir is not an import shadow
        (d / "core.py").write_text("x = 1\n")
        self.assertIsNone(E.shadow_refusal([d]))
        for bad in ("core.cpython-314-darwin.so", "mac.abi3.so", "fence.pyc", "gates.pyd"):
            f = d / bad
            f.write_bytes(b"\0")
            with self.subTest(bad):
                self.assertEqual(E.shadow_refusal([d]), str(f))
            f.unlink()
        self.assertIn("unreadable", E.shadow_refusal([d / "nope"]))

    def test_the_cycle_refusal_carries_the_shadow_path(self):
        ctx, home, ff, ev, run, bud = X.make_env(self)
        d = Path(tempfile.mkdtemp(prefix="iso-shadow2-"))
        self.addCleanup(shutil.rmtree, d, True)
        (d / "sandbox.cpython-314-darwin.so").write_bytes(b"\0")
        with mock.patch.object(E, "IMPORT_DIRS", [d]):
            ex = E.Executor(ctx, home=home, fence_mod=ff, evals=ev, run=run, budget=bud, on_ac=lambda: True, out=lambda s: None)
            r = ex.refusal()
        self.assertEqual(r[0], E.BLOCKED)
        self.assertIn(str(d / "sandbox.cpython-314-darwin.so"), r[1])

    def test_the_real_import_dirs_hold_no_shadow(self):
        self.assertIsNone(E.shadow_refusal())
        self.assertTrue(E.IMPORT_DIRS and E.IMPORT_DIRS[0] == AUD)

    def test_improve_sh_starts_python_isolated(self):
        text = (AUD.parent / "ops" / "improve.sh").read_text()
        self.assertRegex(text, r'python3 -I -B -X "pycache_prefix=\$PYC"')


if __name__ == "__main__":
    unittest.main()
