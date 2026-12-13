"""A2.22: text edits are proposals. With fence.json `text_auto_apply` false (the default) a text edit that the fence classifies inside is measured as before and
ends as a proposal with its evidence; only seat-pin downgrades auto-apply. The switch is read from the fence's own data file, strictly (the JSON literal
true), and nothing the loop writes can turn it on. Mutant 51: fence.recorded fails closed on an unreadable store, against the real fence.
  python3 -B -m unittest ~/.agents/auditor/tests/test_executor_text_switch.py"""
import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import exec_fakes as X  # noqa: E402,F401
import executor as E  # noqa: E402
import fence  # noqa: E402
import gates  # noqa: E402
from test_executor import Base, DEMO, NEW, OLD  # noqa: E402


class SwitchOff(Base):
    def setUp(self):
        super().setUp()
        self.ff.RULES_FILE = self.ff.rules_file(False)

    def test_a_text_edit_is_measured_and_ends_as_a_proposal_never_applied(self):
        p = self.pattern()
        before = self.file()
        self.ex().cycle()
        q = self.prop(p["id"])
        self.assertEqual(q["route"], "ceo")
        self.assertNotEqual(q["state"], "applied")
        self.assertEqual(self.file(), before)  # the live tree is untouched
        self.assertNotIn("apply", [c[0] for c in self.ff.calls])
        self.assertEqual(len(self.ev.specs), 1)  # measured as before
        self.assertEqual(q["rec"], "measured-propose-only")
        self.assertIn("text_auto_apply", q["note"])
        self.assertIn("better", q["note"])  # the evidence travels with the proposal
        self.assertFalse((self.home / E.CHANGELOG).exists() and "auto-apply" in self.changelog())

    def test_a_delete_edit_is_a_text_edit_too(self):
        p = self.pattern(change="Step three runs the check.\n", rung="delete_or_simplify")
        self.ex().cycle()
        self.assertEqual(self.prop(p["id"])["route"], "ceo")
        self.assertIn("Step three", self.file())
        self.assertNotIn("apply", [c[0] for c in self.ff.calls])

    def test_the_apply_itself_refuses_a_text_diff_whatever_path_reached_it(self):
        self.ff.RULES_FILE = self.ff.rules_file(True)  # on while the candidate is measured and admitted ...
        self.between = lambda: setattr(self.ff, "RULES_FILE", self.ff.rules_file(False))  # ... off at the door of the apply
        p = self.pattern()
        self.ex().cycle()
        self.assertEqual(self.file(), X.SKILL)
        self.assertNotIn("apply", [c[0] for c in self.ff.calls])
        self.assertNotEqual(self.prop(p["id"])["state"], "applied")

    def test_strict_reading_only_the_json_true_turns_it_on(self):
        f = E.Fence(self.ff)
        for value, want in ((True, True), (False, False), ("true", False), (1, False), ("yes", False), (None, False), ([True], False)):
            path = Path(tempfile.mkstemp(suffix=".json")[1])
            self.addCleanup(path.unlink)
            path.write_text(json.dumps({"text_auto_apply": value}))
            self.ff.RULES_FILE = str(path)
            self.assertIs(f.text_auto_apply(), want, value)
        for raw in ("", "{", "[]", "null", '"true"'):
            path = Path(tempfile.mkstemp(suffix=".json")[1])
            self.addCleanup(path.unlink)
            path.write_text(raw)
            self.ff.RULES_FILE = str(path)
            self.assertFalse(f.text_auto_apply(), raw)
        self.ff.RULES_FILE = "/nonexistent/rules.json"
        self.assertFalse(f.text_auto_apply())
        del self.ff.RULES_FILE
        self.assertFalse(f.text_auto_apply())  # a fence without a data file never turns it on

    def test_a_seat_pin_downgrade_still_auto_applies(self):
        self.ev.agents = {f"c{i}": "a2-builder" for i in range(3)}
        self.ev.bands_rows = [{"case": f"c{i}", "account": "personal", "band": "saturated"} for i in range(3)]
        self.ev.exp = lambda s: X.result(s, verdict="inconclusive")
        self.assertIs(self.ex().fence.text_auto_apply(), False)
        self.ex().cycle()
        self.assertIn('"effort": "medium"', (self.home / E.PINS).read_text())  # the one kind the loop applies with the switch off
        self.assertIn("apply", [c[0] for c in self.ff.calls])


class RealFence(unittest.TestCase):
    """The real fence.json and the real fence module."""

    def test_the_shipped_switch_is_off_and_the_data_file_is_outside_the_fence(self):
        d = json.loads(Path(fence.RULES_FILE).read_text())
        self.assertIs(d.get("text_auto_apply"), False)
        self.assertIs(E.Fence(fence).text_auto_apply(), False)
        home = Path(os.path.realpath(tempfile.mkdtemp(prefix="sw-home-")))
        self.addCleanup(shutil.rmtree, home, True)
        rel = ".agents/auditor/fence.json"
        (home / ".agents" / "auditor").mkdir(parents=True)
        (home / rel).write_text(Path(fence.RULES_FILE).read_text())
        new = (home / rel).read_text().replace('"text_auto_apply": false', '"text_auto_apply": true')
        diff = E.unified(rel, (home / rel).read_text(), new)
        with mock.patch.dict(os.environ, {"HOME": str(home)}):
            v = E.Fence(fence).check(diff, home, home)
        self.assertFalse(v["inside"], v)  # nothing the loop writes can turn the switch on

    def test_recorded_fails_closed_on_an_unreadable_store_real_fence(self):  # mutant 51
        data = Path(tempfile.mkdtemp(prefix="sw-rec-"))
        self.addCleanup(shutil.rmtree, data, True)
        with mock.patch.dict(os.environ, {"AUDITOR_DATA": str(data)}):
            store = fence._store_path() if hasattr(fence, "_store_path") else None
            self.assertIsNotNone(store, "the fence names its store path")
            for kind in ("garbage", "directory", "badjson", "truncated"):
                if Path(store).is_dir():
                    shutil.rmtree(store)
                elif Path(store).exists():
                    Path(store).unlink()
                if kind == "garbage":
                    Path(store).write_bytes(b"\x00\xff not a record\n")
                elif kind == "directory":
                    Path(store).mkdir()
                elif kind == "badjson":
                    Path(store).write_text('{"files": 1, "reverse_sha256": "' + "a" * 64 + '"}\n{')
                else:
                    Path(store).write_text('{"files": {}, "reverse_sha256": "' + "a" * 64)
                with self.subTest(kind=kind):
                    self.assertIs(fence.recorded("a" * 64), False)
                    self.assertIs(E.Fence(fence).recorded("a" * 64), False)
            self.assertIs(E.Fence(fence).recorded(None), False)

    def test_the_adapter_never_turns_an_error_or_a_truthy_non_true_into_recorded(self):
        for ret in (RuntimeError("boom"), MemoryError(), "yes", 1, ["x"]):
            class M:
                @staticmethod
                def recorded(sha):
                    if isinstance(ret, BaseException):
                        raise ret
                    return ret
            self.assertIs(E.Fence(M).recorded("a" * 64), False, ret)
        class T:
            recorded = staticmethod(lambda sha: True)
        self.assertIs(E.Fence(T).recorded("a" * 64), True)


if __name__ == "__main__":
    unittest.main()
