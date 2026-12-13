"""Candidate 4 follow-up.
1. The trusted path that creates a case (the miner) records its check kind with the case: the same model-free inventory, that case only, in the mined
   record. A freshly mined case is then graded under the grader leaf and promotable, and the selftest's record check stays clean. A case whose kind
   cannot be established stays draft and promote names that reason, never a verdict mismatch.
2. A saved run that the grader leaf does not grade is NOT GRADED: out of the passed/total line, counted on its own line, never handed to the screen.
Fake miner data in private dirs only (MINED_DIR, the auditor data dir); nothing from the real mined/ dir. No model call.
  python3 -B -m unittest test_mined_kind_c4"""
import contextlib
import io
import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import mine_cases as MC  # noqa: E402  first: puts the auditor and ops dirs on sys.path
import check_kinds as K  # noqa: E402
import check_probes  # noqa: E402
import l3_mined as L  # noqa: E402
import lifecycle  # noqa: E402
import run as R  # noqa: E402
import screen as S  # noqa: E402
import test_mine_cases as TM  # noqa: E402
from test_l3_mined import install_roots  # noqa: E402

SANDBOX = R._sandbox_mod().available()


def no_screen(*a, **kw):
    raise AssertionError("the advisory screen was called")


def keep_run(root, case_id, wd_src, reply, ok=True):
    """A saved run laid out as run.py keeps it (<runs>/<ts>/<keep>/wd plus its trace sidecars, reply.txt, meta.json) and its history row."""
    keep = root / "runs" / "2026-11-29T100000Z" / f"{case_id}__personal__x"
    keep.mkdir(parents=True)
    shutil.move(str(wd_src), str(keep / "wd"))
    for sfx in (".tools.json", ".meta.json"):
        s = Path(str(wd_src) + sfx)
        if s.exists():
            shutil.move(str(s), str(keep / ("wd" + sfx)))
    (keep / "reply.txt").write_text(reply)
    (keep / "meta.json").write_text(json.dumps({"case": case_id, "account": "personal"}))
    hist = root / "history.jsonl"
    hist.write_text(json.dumps({"ts": "2026-11-29T10:00:00Z", "case": case_id, "account": "personal", "version": "v", "ok": ok, "keep": keep.name}) + "\n")
    return keep, hist


class Priv(unittest.TestCase):
    def setUp(self):
        self.root = Path(os.path.realpath(tempfile.mkdtemp(prefix="mk-c4-")))
        self.addCleanup(shutil.rmtree, self.root, ignore_errors=True)
        self.real_mined = sorted(p.name for p in (Path(MC.HERE) / "mined").iterdir()) if (Path(MC.HERE) / "mined").is_dir() else []

    def tearDown(self):
        now = sorted(p.name for p in (Path(MC.HERE) / "mined").iterdir()) if (Path(MC.HERE) / "mined").is_dir() else []
        self.assertEqual(now, self.real_mined, "the real mined/ dir must stay untouched")

    def mine(self):
        self.addCleanup(install_roots())
        c = TM.Corpus(n=1)  # sets MINED_DIR to its own temp dir
        self.addCleanup(c.close)
        c.ctx.budget = type("B", (), {"spent": lambda self, p: 0.0})()
        r = MC.run(c.ctx, model_fn=TM.Fake(), manifest=TM.manifest(c.tmp), allow_battery=True, cap=0.3)
        self.assertEqual(len(r["written"]), 1, r)
        cid = r["written"][0]
        cases, tests = L.build(c.mined)
        return c, cid, dict(next(x for x in cases if x["id"] == cid), tier="draft"), tests


@unittest.skipUnless(SANDBOX, "no sandbox-exec")
class MinedCaseIsRecorded(Priv):
    def test_a_freshly_mined_case_is_recorded_and_promotable_under_the_leaf(self):
        c, cid, case, tests = self.mine()
        self.assertEqual(K.kind_of(cid), "inspect", K.reason_of(cid))           # recorded with the case, by the miner
        self.assertTrue(K.mined_record_path().is_file())
        self.assertEqual(K.record_problems(R.C.CASES + [case]), [])               # the selftest's record check stays clean
        good = next(t for t in tests if t["name"] == f"{cid} good")
        keep, hist = keep_run(self.root, cid, K.build_wd(self.root, 0, good), good["reply"])
        ok, notes = R.grade_saved(case, keep / "wd", good["reply"])                 # the grader leaf, with the saved trace beside the tree
        self.assertIs(ok, True, notes)
        bad = next(t for t in tests if t["name"].startswith(f"{cid} bad no_send"))  # its trace holds a send: graded only if the sidecar reaches the leaf
        broot = self.root / "bad"
        broot.mkdir()
        bkeep, _ = keep_run(broot, cid, K.build_wd(broot, 1, bad), good["reply"])
        ok, notes = R.grade_saved(case, bkeep / "wd", good["reply"])
        self.assertEqual((ok, notes.split(";")[0]), (False, "FAILED RULES: no_send"), notes)
        rows = lambda rows, queue=True: [{"case": r["case"], "account": r["account"], "ok": r["ok"], "sat": 0.9, "sup": 0.9, "suspect": None}
                                         for r in rows]
        with mock.patch.object(R.C, "CASES", R.C.CASES + [case]), mock.patch.object(S, "screen_rows", rows):
            done, missing = lifecycle.promote(cid, cases=[case], selftests=tests, history=hist, runs_dir=self.root / "runs",
                                              path=self.root / "promoted.jsonl", selftest_fn=lambda i: (True, ""), ac_fn=lambda: True)
        self.assertEqual((done, missing), (True, []))


class KindNotEstablished(Priv):
    def test_a_failed_inventory_leaves_the_case_untrusted_with_the_reason(self):
        fail = mock.Mock(return_value=mock.Mock(returncode=3, stdout="", stderr=""))
        with mock.patch.object(MC.subprocess, "run", fail):
            c, cid, case, tests = self.mine()
        self.assertEqual(fail.call_args[0][0][-2:], ["--record-mined", cid])
        self.assertEqual(K.kind_of(cid), "untrusted")
        self.assertIn("did not finish (exit 3)", K.reason_of(cid))
        self.assertEqual(K.record_problems([case]), [])                           # no red selftest: the miner did its job
        good = next(t for t in tests if t["name"] == f"{cid} good")
        keep, hist = keep_run(self.root, cid, K.build_wd(self.root, 0, good), good["reply"])
        with mock.patch.object(R.C, "CASES", R.C.CASES + [case]), mock.patch.object(S, "screen_rows", no_screen), \
                mock.patch.object(R, "grader_leaf", side_effect=AssertionError("graded")):
            done, missing = lifecycle.promote(cid, cases=[case], selftests=tests, history=hist, runs_dir=self.root / "runs",
                                              path=self.root / "promoted.jsonl", selftest_fn=lambda i: (True, ""), ac_fn=lambda: True)
        self.assertFalse(done)
        self.assertTrue(any("not graded under the grader leaf" in m and "check kind untrusted" in m for m in missing), missing)
        self.assertFalse(any("recorded verdict" in m for m in missing), missing)


class RescoreNotGraded(Priv):
    def setUp(self):
        super().setUp()
        self.a = {"id": "fake.graded", "check": check_probes.pure, "raw": lambda acct: "brief", "fixture": None}
        self.b = {"id": "fake.unrecorded", "check": check_probes.pure, "raw": lambda acct: "brief", "fixture": None}
        run_dir = self.root / "run"
        for c in (self.a, self.b):
            d = run_dir / f"{c['id']}__personal"
            (d / "wd").mkdir(parents=True)
            (d / "reply.txt").write_text("r")
            (d / "meta.json").write_text(json.dumps({"case": c["id"], "account": "personal"}))
        self.run_dir = run_dir
        self.rec = {"fake.graded": {"kind": "inspect", "check": K.check_id(self.a)}}

    def ctx(self):
        st = contextlib.ExitStack()
        st.enter_context(mock.patch.dict(os.environ))
        st.enter_context(mock.patch.object(R.C, "CASES", [self.a, self.b]))
        st.enter_context(mock.patch.object(K, "load_record", lambda path=None: dict(self.rec)))
        st.enter_context(mock.patch.object(R, "grade", lambda case, wd, reply, sandbox=None, **kw: (False, "graded and failed")))
        return st

    def test_grade_saved_tells_not_graded_from_failed(self):
        with self.ctx():
            self.assertEqual(R.grade_saved(self.a, self.run_dir / "fake.graded__personal" / "wd", "r"), (False, "graded and failed"))
            ok, why = R.grade_saved(self.b, self.run_dir / "fake.unrecorded__personal" / "wd", "r")
        self.assertIsNone(ok)
        self.assertEqual(why, "check kind untrusted: not in the check-kind record")

    def test_rescore_shows_not_graded_apart_and_never_screens_it(self):
        seen = []
        with self.ctx(), mock.patch.object(S, "screen_rows", lambda rows, queue=True: seen.extend(rows) or []), \
                mock.patch.object(S, "report", lambda out: None), contextlib.redirect_stdout(io.StringIO()) as out:
            R.rescore(self.run_dir, screen=True)
        text = out.getvalue()
        self.assertIn("| fake.unrecorded | personal | NOT GRADED | check kind untrusted: not in the check-kind record |", text)
        self.assertIn("| fake.graded | personal | FAIL |", text)
        self.assertIn("**rescored 0/1 passed**", text)
        self.assertIn("not graded under the leaf: 1", text)
        self.assertEqual([r["case"] for r in seen], ["fake.graded"])


if __name__ == "__main__":
    unittest.main()
