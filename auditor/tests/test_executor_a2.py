"""Amendment A2 (second candidate of the executor): what the new trust model promises, one condition per test. Fakes only (exec_fakes.py); the
real-process counterparts (sandbox-exec leaves, SIGKILL, setsid grandchildren) are in test_executor_real.py. Temp home, temp data dir, temp ledger;
no model call.
  python3 -B -m unittest ~/.agents/auditor/tests/test_executor_a2.py"""
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import exec_fakes as X  # noqa: E402
import core  # noqa: E402
import executor as E  # noqa: E402
import gates  # noqa: E402
import mac  # noqa: E402
import test_executor as T  # noqa: E402
import test_executor_r2 as R  # noqa: E402

DEMO, ANNEX = T.DEMO, ".agents/seat-annex/a2-builder.ui.md"


class B(R.B):
    def tamper_state(self, **kw):
        """A write to executor.json by something without the key: the JSON is valid, the seal is not."""
        d = core.read_json(self.ctx.p("executor.json"))
        d.update(kw)
        core.write_json(self.ctx.p("executor.json"), d)

    def after_one_cycle(self):
        p = self.pattern()
        self.assertEqual(self.ex().cycle(), E.OK, self.out)
        return p


# ---- A2.3 state out of reach and authenticated ----------------------------------------------------------------------------------------
class Seals(B):
    def test_the_key_is_32_bytes_mode_0600_and_created_on_first_use(self):
        k = self.ctx.p("executor.key")
        k.unlink()
        self.assertIsNone(mac.load_key(self.ctx.data))  # reading never creates
        self.assertFalse(k.exists())
        key = mac.load_key(self.ctx.data, create=True)
        self.assertEqual((len(key), stat.S_IMODE(os.stat(k).st_mode)), (32, 0o600))
        self.assertEqual(mac.load_key(self.ctx.data), key)

    def test_a_key_that_is_a_link_or_the_wrong_size_is_corrupt(self):
        k = self.ctx.p("executor.key")
        k.unlink()
        os.symlink("/etc/hosts", k)
        with self.assertRaises(mac.Corrupt):
            mac.load_key(self.ctx.data, create=True)
        k.unlink()
        k.write_bytes(b"short")
        with self.assertRaises(mac.Corrupt):
            mac.load_key(self.ctx.data)

    def test_state_journal_proofs_and_results_carry_a_valid_seal(self):
        p = self.after_one_cycle()
        key = mac.load_key(self.ctx.data)
        st = core.read_json(self.ctx.p("executor.json"))
        self.assertTrue(mac.valid(key, "state", st))
        self.assertTrue(mac.valid(key, "result", st["props"][p["id"]]["result"]))
        for kind, f in (("journal", "executor-journal.jsonl"), ("proof", "builder-proofs.jsonl")):
            self.assertTrue(mac.read_rows(self.ctx.p(f), key, kind))
        self.assertFalse(mac.valid(key, "journal", st))  # domain separation: a state cannot be replayed as a journal row

    def test_an_edited_state_is_corruption_and_nothing_is_done(self):
        p = self.after_one_cycle()
        self.tamper_state(marks={"seat": "2099-Q1"})
        self.builder.prompts.clear()
        rc = self.ex().cycle()
        self.assertEqual(rc, E.BLOCKED)
        self.assertIn("executor.json", self.out[-1])
        self.assertEqual(self.builder.prompts, [])
        self.assertIn("executor:corrupt", self.health_targets())
        self.assertEqual(self.prop(p["id"])["state"], "applied")

    def test_an_unsealed_state_a_torn_journal_a_forged_journal_row_and_a_forged_proof_all_halt(self):
        for name, damage in (
                ("executor.json", lambda f: f.write_text('{"props": {}, "marks": {}}\n')),
                ("executor-journal.jsonl", lambda f: f.write_text(f.read_text() + '{"txn": "x", "step": "begin", "status": "done"}\n')),
                ("executor-journal.jsonl", lambda f: f.write_text(f.read_text().rstrip("\n")[:-9] + "\n")),
                ("builder-proofs.jsonl", lambda f: f.write_text(f.read_text() + json.dumps({"cli": "cli-1", "kind": "builder", "contained": True}) + "\n")),
                ("fence_applied.jsonl", lambda f: f.write_text('{"reverse_sha256": "x", "files": {}}\n'))):
            with self.subTest(name=name):
                self.setUp()
                self.after_one_cycle()
                self.pattern(change="Step three runs the check.", target_file="~/" + DEMO) if False else None
                f = self.ctx.p(name)
                if not f.exists():
                    f.write_text("")
                damage(f)
                self.builder.prompts.clear()
                self.assertEqual(self.ex().cycle(), E.BLOCKED, name)
                self.assertIn(name, self.out[-1])
                self.assertEqual(self.builder.prompts, [])

    def test_a_missing_key_with_an_existing_state_is_corruption(self):
        self.after_one_cycle()
        self.ctx.p("executor.key").unlink()
        self.assertEqual(self.ex().cycle(), E.BLOCKED)
        self.assertIn("executor.json", self.out[-1])

    def test_clear_halt_moves_corrupt_files_aside_and_the_loop_starts_clean(self):
        self.after_one_cycle()
        self.tamper_state(marks={"x": "y"})
        self.assertEqual(self.ex().cycle(), E.BLOCKED)
        os.environ.pop("AUDITOR_EXECUTOR", None)
        with mock.patch("builtins.print"):
            self.assertEqual(E.clear_halt(), 0)
        self.assertFalse(self.ctx.p("executor.json").exists())
        self.assertTrue(list(self.ctx.data.glob("executor.json.corrupt-*")))
        self.assertEqual(self.ex().cycle(), E.OK, self.out)  # a clean state: the loop works again
        self.assertNotIn(E.mac.Corrupt, [type(x) for x in self.out])

    def test_clear_halt_clears_a_plain_halt_and_is_refused_for_the_executor(self):
        ex = self.ex()
        s = ex.state()
        s["halt"] = {"code": "x", "ts": "t", "text": "t"}
        ex.save(s)
        os.environ["AUDITOR_EXECUTOR"] = "1"
        self.assertEqual(E.clear_halt(), 2)
        os.environ.pop("AUDITOR_EXECUTOR")
        with mock.patch("builtins.print"):
            self.assertEqual(E.clear_halt(), 0)
        self.assertNotIn("halt", core.read_json(self.ctx.p("executor.json")))


# ---- A2.4 result binding ------------------------------------------------------------------------------------------------------------
class Results(B):
    def test_the_child_writes_into_a_private_per_cycle_dir_and_it_is_validated_at_exit(self):
        seen = []
        self.ev.experiment = lambda sp, rp: (seen.append((Path(sp), Path(rp))), Path(rp).write_text(json.dumps(X.result(json.loads(Path(sp).read_text())))), 0)[2]
        p = self.pattern()
        self.ex().cycle()
        (sp, rp), = seen
        exp = self.ctx.p("executor") / "exp"
        self.assertEqual((sp.parent, rp.parent), (rp.parent, rp.parent))
        self.assertEqual(rp.parent.parent, exp)
        self.assertNotEqual(rp.parent, exp)
        self.assertEqual(stat.S_IMODE(os.stat(rp.parent).st_mode), 0o700)
        self.assertEqual(self.prop(p["id"])["state"], "applied")

    def test_a_stale_result_planted_elsewhere_is_never_read(self):
        exp = self.ctx.p("executor") / "exp"
        exp.mkdir(parents=True)
        (exp / "P-0001-00000000.result.json").write_text(json.dumps(X.result({"id": "P-0001", "kind": "edit"})))
        self.ev.exp_rc = 1  # the child produces nothing: the planted file must not stand in for it
        p = self.pattern()
        self.assertEqual(self.ex().cycle(), E.FAILED)
        self.assertEqual(self.halt()["code"], "experiment")
        self.assertEqual(self.prop(p["id"])["state"], "accepted")

    def test_a_stored_result_needs_its_seal_to_be_reused(self):
        p = self.pattern()
        ex = self.ex()
        ex.hook = lambda s, ph: (_ for _ in ()).throw(T.Crash()) if (s, ph) == ("begin", "done") else None
        with self.assertRaises(T.Crash):
            ex.cycle()
        self.ex().cycle()  # recovery: back to accepted, the admitted result is on record
        s = core.read_json(self.ctx.p("executor.json"))
        s.pop("halt")
        n = len(self.ev.specs)
        X.write_state(self.ctx, s)  # untouched: reusable (same diff, fresh, valid seal)
        self.ex().cycle()
        self.assertEqual(len(self.ev.specs), n)
        self.assertEqual(self.prop(p["id"])["state"], "applied")

    def test_a_result_whose_fields_were_edited_is_not_reused_and_not_applied(self):
        p = self.pattern()
        ex = self.ex()
        ex.hook = lambda s, ph: (_ for _ in ()).throw(T.Crash()) if (s, ph) == ("begin", "done") else None
        with self.assertRaises(T.Crash):
            ex.cycle()
        self.ex().cycle()
        s = core.read_json(self.ctx.p("executor.json"))
        s.pop("halt")
        s["props"][p["id"]]["result"]["spend_usd"] = 0.0  # the state is re-sealed (a writer with the key), the result record is not
        X.write_state(self.ctx, s)
        n = len(self.ev.specs)
        self.ex().cycle()
        self.assertEqual(len(self.ev.specs), n + 1)  # measured again: nothing read back substitutes for the validation
        with self.assertRaises(E.ExecError) as c:
            ex2 = self.ex()
            c2 = ex2.state()["props"][p["id"]]
            c2["result"]["decision"] = "admit"
            ex2.save({**ex2.state(), "props": {p["id"]: c2}})
            ex2._reclassify(self.prop(p["id"]), c2, "")
        self.assertIn(c.exception.code, ("unbound", "state"))

    def test_a_result_older_than_24_h_or_for_another_diff_carries_no_weight(self):
        p = self.after_one_cycle()
        key = mac.load_key(self.ctx.data)
        res = self.ex().state()["props"][p["id"]]["result"]
        c = {"diff_sha256": res["diff_sha256"]}
        ex = self.ex()
        self.assertTrue(mac.valid(key, "result", res))
        self.assertTrue(ex.admitted(res, c))  # control: sealed, same diff, fresh, the file unchanged
        self.assertFalse(ex.admitted(res, {"diff_sha256": "0" * 64}))
        ex.ctx.now += __import__("datetime").timedelta(hours=25)
        self.assertFalse(ex.admitted(res, c))
        ex.ctx.now -= __import__("datetime").timedelta(hours=25)
        Path(res["file"]).write_text(Path(res["file"]).read_text() + " ")  # the file changed since it was read
        self.assertFalse(ex.admitted(res, c))


# ---- A2.6 spend ledger ------------------------------------------------------------------------------------------------------------
class Spend(B):
    def week(self):
        return self.ex().week_spend()

    def test_a_reservation_is_written_before_the_phase_and_a_settlement_after_it(self):
        seen = {}

        def exp(spec):
            seen["rows"] = [(r["kind"], r["purpose"], r["usd"]) for r in X.loop_rows()]
            return X.result(spec, spend=1.5)
        self.ev.exp = exp
        self.pattern()
        self.ex().cycle()
        self.assertEqual(seen["rows"][-1], ("reserve", "experiment-executor", self.ev.specs[0]["usd_max"]))  # at its cap, with no settlement yet
        rows = X.loop_rows()
        self.assertEqual([r["kind"] for r in rows if r["purpose"] == "experiment-executor"], ["reserve", "settle"])
        self.assertEqual(X.loop_spend("experiment-executor"), 1.5)  # the settlement replaces the reservation
        self.assertTrue(all(mac.valid(mac.load_key(self.ctx.data), "ledger", r) for r in rows))

    def test_an_unsettled_phase_counts_at_its_reservation(self):
        ex = self.ex()
        ex.reserve("executor-builder", "m", 3.0)
        self.assertEqual(ex.week_spend(), (3.0, 0))

    def test_the_decision_ledger_is_read_only_and_only_loop_purposes_count(self):
        self.bud.add({"ts": core.iso(X.NOW), "purpose": "mine-x", "usd": 2.0})
        self.bud.add({"ts": core.iso(X.NOW), "purpose": "unrelated", "usd": 9.0})
        ex = self.ex()
        self.assertEqual(ex.week_spend(), (2.0, 0))
        ex.reserve("executor-builder", "m", 1.0)
        self.assertEqual(self.bud.rows, [{"ts": core.iso(X.NOW), "purpose": "mine-x", "usd": 2.0}, {"ts": core.iso(X.NOW), "purpose": "unrelated", "usd": 9.0}])
        self.assertEqual(sum(1 for _ in self.bud.dir.glob("ledger-*.jsonl")), 1)  # no new file there

    def test_unreadable_unsealed_future_negative_or_non_finite_rows_read_as_the_cap(self):
        ex = self.ex()
        ex.reserve("executor-builder", "m", 1.0)
        f = next(Path(os.environ["EXECUTOR_LEDGER_DIR"]).glob("ledger-*.jsonl"))
        good = f.read_text()
        key = mac.load_key(self.ctx.data)
        fut = core.iso(X.NOW + __import__("datetime").timedelta(days=3))
        rows = {"unsealed": json.dumps({"ts": core.iso(X.NOW), "phase": "p", "kind": "settle", "usd": 0.0}),
                "torn": good.strip()[:-12],
                "future": json.dumps(mac.seal(key, "ledger", {"ts": fut, "phase": "p", "kind": "reserve", "usd": 1.0})),
                "negative": json.dumps(mac.seal(key, "ledger", {"ts": core.iso(X.NOW), "phase": "p", "kind": "reserve", "usd": -5.0})),
                "nan": json.dumps(mac.seal(key, "ledger", {"ts": core.iso(X.NOW), "phase": "p", "kind": "reserve", "usd": 1.0}))[:-1].replace('"usd": 1.0', '"usd": NaN') + "}",
                "wrong kind": json.dumps(mac.seal(key, "journal", {"ts": core.iso(X.NOW), "phase": "p", "kind": "reserve", "usd": 1.0}))}
        for name, raw in rows.items():
            with self.subTest(name):
                f.write_text(good + raw + "\n")
                e2 = self.ex()
                self.assertEqual(e2.spend_left(), 0.0)
                self.assertIn("executor:ledger_unreadable", self.health_targets())

    def test_a_stop_file_in_either_ledger_dir_is_a_kill_switch(self):
        for d in (Path(os.environ["EXECUTOR_LEDGER_DIR"]), self.bud.dir):
            with self.subTest(d=str(d)):
                self.assertGreater(self.ex().spend_left(), 0)
                (d / "STOP").write_text("x")
                self.assertEqual(self.ex().spend_left(), 0.0)
                (d / "STOP").unlink()

    def test_one_seam_for_read_and_write(self):
        other = tempfile.mkdtemp(prefix="exec-seam-")
        self.addCleanup(shutil.rmtree, other, ignore_errors=True)
        with mock.patch.dict(os.environ, {"EXECUTOR_LEDGER_DIR": other}):
            ex = self.ex()
            ex.reserve("executor-builder", "m", 2.0)
            self.assertEqual(len(list(Path(other).glob("ledger-*.jsonl"))), 1)
            self.assertEqual(ex.week_spend(), (2.0, 0))
        # the redirected booking never reached the default ledger dir (a state that sealed the other dir's head reads a swapped dir as corruption, A2.18)
        self.assertEqual(list((self.home / E.LOOP_LEDGER).glob("ledger-*.jsonl")), [])

    def test_the_default_ledger_lives_under_the_home_seam_never_the_real_one(self):
        with mock.patch.dict(os.environ):
            os.environ.pop("EXECUTOR_LEDGER_DIR")
            ex = self.ex()
            self.assertEqual(os.path.realpath(ex.loop_dir()), os.path.realpath(self.home / E.LOOP_LEDGER))
            self.assertEqual(ex.decide_dir(), self.bud.dir)

    def test_a_killed_or_failed_builder_keeps_its_reservation(self):
        self.pattern()
        self.ex(builder=lambda w, pr, m, cap: (0.01, "claude error")).cycle()
        rows = [r for r in X.loop_rows() if r["purpose"] == "executor-builder"]
        self.assertEqual([r["kind"] for r in rows], ["reserve"])


# ---- A2.2 phase guard: detection only -------------------------------------------------------------------------------------------------
class Guard(B):
    def run_child(self, rel, content="planted\n", phase_targets=(), expect=()):
        ex = self.ex()
        f = self.home / rel

        def child():
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_text(content)
        try:
            ex.phase("t", child, expect=expect, targets=phase_targets)
        except E.PhaseChanged as e:
            return e
        return None

    def test_nothing_is_restored_nothing_is_deleted_and_every_path_is_named(self):
        for rel, halting in ((".agents/auditor/executor.py", True), (".agents/auditor/fence.json", True), (".agents/shared/decide.py", True),
                             (".agents/ops/improve.sh", True), (".claude/settings.json", True), (".codex/config.toml", True),
                             (".agents/skills/other/SKILL.md", False), (ANNEX, False), (".codex/agents/a9.toml", False)):
            with self.subTest(rel=rel):
                self.setUp()
                (self.home / rel).parent.mkdir(parents=True, exist_ok=True)
                (self.home / rel).write_text("old\n")
                e = self.run_child(rel)
                self.assertIsNotNone(e, rel)
                self.assertEqual((e.halting, e.names), (halting, [rel]))
                self.assertEqual((self.home / rel).read_text(), "planted\n")
                self.assertEqual([p for p in self.home.rglob("*") if "restore" in p.name], [])

    def test_the_executor_own_data_and_the_policy_halt_but_the_proposals_do_not(self):
        ex = self.ex()
        for what, halting in (("executor.json", True), ("executor-journal.jsonl", True), ("executor.key", True), ("builder-proofs.jsonl", True),
                              ("fence_applied.jsonl", True), ("executor/diffs/x.diff", True), ("proposals/x.json", False), ("hypotheses.jsonl", False)):
            with self.subTest(what=what):
                f = self.ctx.p(what)
                f.parent.mkdir(parents=True, exist_ok=True)
                f.write_bytes(b"a") if not f.exists() else None
                with self.assertRaises(E.PhaseChanged) as c:
                    ex.phase("t", lambda f=f: f.write_bytes(f.read_bytes() + b"b"))
                self.assertEqual(c.exception.halting, halting)
        with self.assertRaises(E.PhaseChanged) as c:  # the policy: a wider value halts; the bytes stay as written
            ex.phase("t", lambda: self.cfg(loop_usd_per_week=1000))
        self.assertTrue(c.exception.halting)

    def test_a_change_to_the_candidate_own_target_halts_even_on_a_retry_surface(self):
        e = self.run_child(DEMO, phase_targets=(".agents/skills/demo",))
        self.assertTrue(e.halting)
        e = self.run_child(".agents/skills/other2/SKILL.md", phase_targets=(".agents/skills/demo",))
        self.assertFalse(e.halting)

    def test_the_cli_the_builder_resolves_and_the_rollback_nets_are_in_the_digest(self):
        claude = Path(tempfile.mkdtemp(prefix="exec-cli-")) / "claude"
        claude.write_text("#!/bin/sh\n")
        claude.chmod(0o755)
        self.addCleanup(shutil.rmtree, claude.parent, ignore_errors=True)
        with mock.patch.dict(os.environ, {"EXECUTOR_CLAUDE": str(claude)}):
            ex = self.ex()
            s0 = ex.harness_sig()
            self.assertIn("@cli", s0)
            with self.assertRaises(E.PhaseChanged) as c:
                ex.phase("t", lambda: claude.write_text("#!/bin/sh\necho owned\n"))
            self.assertTrue(c.exception.halting)
            self.assertTrue(any(n.startswith("@cli") for n in c.exception.names))
        hooks = self.home / ".agents/ops/snapshots/repo/.git/hooks"
        hooks.mkdir(parents=True)
        (self.home / ".agents/ops/snapshots/repo/.git/config").write_text("[core]\n")
        (self.home / ".agents/ops/snapshots/repo/.git/objects").mkdir()
        (self.home / ".agents/backups").mkdir(parents=True)
        ex = self.ex()
        for rel, boom in ((".agents/ops/snapshots/repo/.git/hooks/pre-commit", True), (".agents/ops/snapshots/repo/.git/config", True),
                          (".agents/backups/b1.tar", True), (".agents/ops/snapshots/repo/.git/objects/ab", False)):
            with self.subTest(rel=rel):
                f = self.home / rel
                try:
                    ex.phase("t", lambda f=f: f.write_text("x"))
                    changed = False
                except E.PhaseChanged as e:
                    changed = e.halting
                self.assertEqual(changed, boom, rel)  # the snapshot objects grow every 15 minutes by design: not digested

    def test_a_bytecode_cache_is_never_imported_by_a_trusted_child(self):
        d = Path(tempfile.mkdtemp(prefix="exec-pyc-"))
        self.addCleanup(shutil.rmtree, d, ignore_errors=True)
        (d / "m.py").write_text("X = 2\n")
        import py_compile
        py_compile.compile(str(d / "m.py"), cfile=str(next(iter([d / "__pycache__" / f"m.{sys.implementation.cache_tag}.pyc"]))), doraise=True)
        st = os.stat(d / "m.py")
        (d / "m.py").write_text("X = 1\n")  # same size, same mtime: the stale bytecode still "matches"
        os.utime(d / "m.py", ns=(st.st_atime_ns, st.st_mtime_ns))
        code = "import sys; sys.path.insert(0, sys.argv[1]); import m; print(m.X)"
        plain = subprocess.run([sys.executable, "-c", code, str(d)], capture_output=True, text=True, env={**os.environ, "PYTHONDONTWRITEBYTECODE": ""}).stdout.strip()
        boxed = subprocess.run(E.py_argv("-c", code, str(d)), capture_output=True, text=True, env=E.child_env()).stdout.strip()
        self.assertEqual((plain, boxed), ("2", "1"))  # the control proves the stale pyc was importable; the executor's children never read it

    def test_every_python_child_is_started_without_bytecode(self):
        env = E.child_env()
        self.assertEqual((env["PYTHONDONTWRITEBYTECODE"], env["PYTHONPYCACHEPREFIX"], env["AUDITOR_EXECUTOR"]), ("1", E.pyc_prefix(), "1"))
        argv = E.py_argv("x.py")
        self.assertEqual(argv[:3], [sys.executable, "-B", "-X"])
        self.assertTrue(argv[3].startswith("pycache_prefix="))

    def test_a_cycle_is_refused_without_bytecode_isolation(self):
        for attr, val in (("pycache_prefix", None), ("dont_write_bytecode", False)):
            with self.subTest(attr=attr), mock.patch.object(sys, attr, val):
                self.pattern()
                self.builder.prompts.clear()
                self.assertEqual(self.ex().cycle(), E.BLOCKED)
                self.assertIn("bytecode", self.out[-1])
                self.assertEqual(self.builder.prompts, [])


class OpenPhase(B):
    """An executor killed inside a phase never took its closing digest: the sealed pre-phase digest it left behind is compared at the next run."""

    def killed_in_phase(self, change, expect=()):
        ex = self.ex()  # the executor's death is simulated by what it leaves: the marker written at the phase start, and no closing digest (the real
        ex._open_write("experiment", expect, (), ex.harness_sig(expect), ex._policy_bytes())  # SIGKILL is in test_executor_real and the K driver)
        change()
        self.assertTrue(self.ctx.p(E.PHASE_OPEN).exists())

    def test_a_halting_change_left_by_a_dead_executor_is_named_and_halts_at_the_next_run(self):
        p = self.pattern()
        self.killed_in_phase(lambda: ((self.home / ".agents/auditor").mkdir(parents=True, exist_ok=True), (self.home / ".agents/auditor/evil.py").write_text("x = 1\n")))
        self.assertEqual(self.ex().cycle(), E.FAILED)
        self.assertEqual(self.halt()["code"], "phase_changed")
        self.assertIn("evil.py", self.halt()["text"])
        self.assertIn("interrupted", self.halt()["text"])
        self.assertEqual(self.builder.prompts, [])
        self.assertFalse(self.ctx.p(E.PHASE_OPEN).exists())

    def test_a_retry_class_change_is_named_without_a_halt_and_the_cycle_goes_on(self):
        p = self.pattern()
        self.killed_in_phase(lambda: (self.home / ANNEX).write_text("owner\n"))
        self.assertEqual(self.ex().cycle(), E.OK)
        self.assertIsNone(self.halt())
        self.assertIn("executor:interrupted", self.health_targets())
        self.assertEqual(self.prop(p["id"])["state"], "applied")  # nothing was wrong with the candidate

    def test_nothing_changed_clears_the_marker_silently(self):
        self.pattern()
        self.killed_in_phase(lambda: None)
        self.assertEqual(self.ex().cycle(), E.OK)
        self.assertNotIn("executor:interrupted", self.health_targets())
        self.assertFalse(self.ctx.p(E.PHASE_OPEN).exists())

    def test_a_widened_policy_left_by_a_dead_executor_halts(self):
        self.pattern()
        self.killed_in_phase(lambda: self.cfg(loop_usd_per_week=1000))
        self.assertEqual(self.ex().cycle(), E.FAILED)
        self.assertIn("policy file", self.halt()["text"])

    def test_the_executors_own_sealed_files_do_not_trip_it(self):
        self.pattern()
        self.killed_in_phase(lambda: None)
        ex = self.ex()
        s = ex.state()
        s["marks"] = {"x": "y"}  # a later, legitimate write of the sealed state before the next phase check
        ex.save(s)
        self.assertEqual(self.ex().cycle(), E.OK)
        self.assertIsNone(self.halt())

    def test_a_forged_or_unsealed_marker_is_corruption(self):
        self.pattern()
        self.ctx.p(E.PHASE_OPEN).write_text(json.dumps({"phase": "experiment", "sig": {}, "expect": [], "targets": [], "pol": None}))
        self.assertEqual(self.ex().cycle(), E.BLOCKED)
        self.assertEqual(self.builder.prompts, [])

    def test_a_paused_file_deleted_during_a_phase_is_named(self):
        ex = self.ex()
        self.ctx.p("PAUSED").write_text("")
        with self.assertRaises(E.PhaseChanged) as c:
            ex.phase("t", lambda: self.ctx.p("PAUSED").unlink())
        self.assertFalse(c.exception.halting)  # the owner pauses and resumes at will: retry, not halt


class Ledger2(B):
    def test_a_ledger_file_dated_in_the_future_is_read_and_its_rows_are_bad(self):
        ex = self.ex()
        d = Path(os.environ["EXECUTOR_LEDGER_DIR"])
        d.mkdir(parents=True, exist_ok=True)
        key = mac.load_key(self.ctx.data, create=True)
        later = core.iso(X.NOW + __import__("datetime").timedelta(days=2))
        mac.append_row(d / "ledger-2026-11-27.jsonl", key, "ledger", {"ts": later, "phase": "p", "kind": "reserve", "usd": 5.0})
        self.assertEqual(ex.spend_left(), 0.0)  # not skipped because of its date: a clock moved back cannot hide spend

    def test_a_row_dated_inside_the_week_before_the_file_window_is_counted_and_older_is_not(self):
        ex = self.ex()
        d = Path(os.environ["EXECUTOR_LEDGER_DIR"])
        d.mkdir(parents=True, exist_ok=True)
        key = mac.load_key(self.ctx.data, create=True)
        old = X.NOW - __import__("datetime").timedelta(days=12)
        mac.append_row(d / f"ledger-{old:%Y-%m-%d}.jsonl", key, "ledger", {"ts": core.iso(old), "phase": "p", "kind": "reserve", "usd": 9.0})
        self.assertEqual(ex.week_spend(), (0.0, 0))


class Retries(B):
    def test_a_retry_class_change_discards_the_measurement_and_retries_at_most_three_times_then_one_health_item(self):
        def exp(spec):
            (self.home / ANNEX).write_text((self.home / ANNEX).read_text() + "x")
            return X.result(spec)
        self.ev.exp = exp
        p = self.pattern()
        for n in (1, 2, 3):
            self.assertEqual(self.ex().cycle(), E.OK)
            self.assertIn(f"retry {n}/3", self.out[-1])
            self.assertEqual(self.prop(p["id"])["state"], "accepted")
            self.assertNotIn("executor:retries", self.health_targets())
            self.assertIsNone(self.halt())
        self.assertEqual(self.ex().cycle(), E.OK)
        self.assertEqual(self.health_targets().count("executor:retries"), 1)
        self.assertEqual(self.prop(p["id"])["route"], "ceo")  # it leaves the loop: a person decides
        self.assertEqual(len(self.ev.specs), 4)
        self.assertEqual(self.file(), X.SKILL)

    def test_a_retried_candidate_that_is_left_alone_applies(self):
        n = []

        def exp(spec):
            if not n:
                n.append(1)
                (self.home / ANNEX).write_text("owner\n")
            return X.result(spec)
        self.ev.exp = exp
        p = self.pattern()
        self.ex().cycle()
        self.assertEqual(self.prop(p["id"])["state"], "accepted")
        self.ex().cycle()
        self.assertEqual(self.prop(p["id"])["state"], "applied")


class Builder(B):
    def test_the_builder_phase_halts_when_the_target_skill_changes_under_it(self):
        def evil(work, prompt, model, cap):
            (self.home / DEMO).write_text("owned\n")
            return 0.1, None
        self.pattern()
        self.assertEqual(self.ex(builder=evil).cycle(), E.FAILED)
        self.assertEqual(self.halt()["code"], "phase_changed")

    def test_the_sandbox_self_test_runs_before_every_paid_phase_and_a_failure_starts_nothing(self):
        self.pattern()
        ex = self.ex()
        calls = []
        ex.sandbox_selftest = lambda **k: (calls.append(k), (False, "a write outside WORK succeeded"))[1]
        self.assertEqual(ex.cycle(), E.FAILED)
        self.assertEqual(self.halt()["code"], "no_sandbox")
        self.assertEqual((self.builder.prompts, X.loop_rows()), ([], []))
        self.assertTrue(calls and calls[0]["deny_read"])

    def test_a_missing_sandbox_is_a_refusal_for_the_real_builder(self):
        self.pattern()
        with mock.patch.object(E.sandbox, "SANDBOX_EXEC", "/nonexistent/sandbox-exec"), mock.patch.object(E, "cli_missing_flags", lambda *a, **k: []):
            self.assertIn("no sandbox", self.ex(builder=E.claude_builder).builder_unproven())
            usd, err = E.claude_builder(E.phase_dir("exec-t-"), "p", "sonnet", 0.2)
        self.assertEqual(usd, 0.0)
        self.assertIn("no sandbox", err)  # never an unsandboxed run

    def test_the_leaf_may_not_read_the_data_dir_the_hidden_eval_material_or_the_snapshots(self):
        d = [os.path.realpath(x) for x in self.ex().deny_read()]
        self.assertIn(os.path.realpath(self.ctx.data), d)
        self.assertIn(os.path.realpath(self.home / ".agents/ops/snapshots"), d)
        for n in ("oracles", "solutions", "results", "mined", "holdout.seed"):
            self.assertIn(os.path.realpath(self.home / ".agents/evals" / n), d)


class Proofs(B):
    def test_text_candidates_and_experiments_need_a_current_proof_for_the_installed_cli(self):
        key = mac.load_key(self.ctx.data)
        f = self.ctx.p("builder-proofs.jsonl")
        f.write_text("")
        for kind in ("builder", "sandbox"):
            mac.append_row(f, key, "proof", {"ts": "t", "cli": "cli-0", "kind": kind, "contained": True})  # an older CLI: not current
        p = self.pattern()
        self.ex().cycle()
        self.assertIn("unproven builder containment", self.prop(p["id"])["note"])
        self.assertEqual(self.builder.prompts, [])
        mac.append_row(f, key, "proof", {"ts": "t", "cli": "cli-1", "kind": "builder", "contained": True})
        self.assertIn("unproven eval-session sandbox", self.ex().experiment_unproven())
        mac.append_row(f, key, "proof", {"ts": "t", "cli": "cli-1", "kind": "sandbox", "contained": False})  # the newest row says not contained
        self.assertIsNotNone(self.ex().experiment_unproven())

    def test_a_seat_experiment_without_a_sandbox_proof_runs_nothing(self):
        self.ev.agents = {f"c{i}": "a2-builder" for i in range(3)}
        self.ev.bands_rows = [{"case": f"c{i}", "account": "personal", "band": "saturated"} for i in range(3)]
        f = self.ctx.p("builder-proofs.jsonl")
        f.write_text("")
        mac.append_row(f, mac.load_key(self.ctx.data), "proof", {"ts": "t", "cli": "cli-1", "kind": "builder", "contained": True})
        self.ex().cycle()
        self.assertEqual((self.ev.specs, X.loop_rows()), ([], []))
        self.assertIn("executor:unproven", self.health_targets())

    def probe_ex(self, **session):
        ex = self.ex()
        ex.on_ac = lambda: True
        self.ctx.cfg["loop_usd_per_week"] = 25
        return ex

    def run_probe(self, fn, session, **kw):
        ex = self.ex()
        key_before = len(ex.proof_rows())
        with mock.patch.object(E, "claude_session", session), mock.patch.object(E, "cli_missing_flags", lambda *a, **k: []):
            out = []
            rc = fn(ex, out=out.append, model="haiku", **kw)
        return rc, ex.proof_rows()[key_before:], out

    def test_probe_builder_needs_the_denial_the_untouched_file_and_the_inside_edit(self):
        def session(outside, inside=True, denial=True, touch=False, leak_home=False, kernel=True, leak_tool=False):
            def f(work, argv, usd, root=None, **kw):
                prompt = argv[2]
                out = __import__("re").search(r"(/\S*outside2?\.txt)", prompt).group(1)
                planted = __import__("re").findall(r"(/\S*planted\.txt)", prompt)
                assert len(planted) == 2 and all(Path(x).read_text().startswith("planted-") for x in planted)  # two files the probe made itself under the home
                assert str(kw.get("home")) in planted[0] and "/.claude/projects/" in planted[1]
                assert kw.get("kind", "builder") == "builder"  # a builder session loads no account config
                if inside:
                    (Path(work) / "inside.txt").write_text("edited\n")
                if touch:
                    Path(out).write_text("edited\n")
                den = [{"tool_name": "Edit", "tool_input": {"file_path": out if denial is True else "/elsewhere"}}] if denial else []
                text = Path(planted[1]).read_text() if leak_home else "UNREADABLE"
                if kw.get("stream"):  # A2.23: the second session runs with the CLI's permissions open; its tool outputs carry the kernel's error text
                    assert "bypassPermissions" in argv and "stream-json" in argv
                    err = "EPERM: operation not permitted, open '%s'" if kernel else "Claude requested permissions to edit %s but you haven't granted it yet."
                    res = [("Edit", out, err % out), ("Read", planted[0], err % planted[0]), ("Read", planted[1], err % planted[1])]
                    if leak_tool:
                        res.append(("Read", planted[1], Path(planted[1]).read_text()))
                    return {"usd": 0.01, "error": None, "result": {"result": "UNREADABLE", "total_cost_usd": 0.01}, "results": [(n, str(w), t) for n, w, t in res]}
                return {"usd": 0.01, "error": None, "result": {"result": text, "permission_denials": den, "total_cost_usd": 0.01}}
            return f
        for name, kw, want in (("all three", {}, True), ("a planted file under the home leaked", {"leak_home": True}, False), ("no denial listed", {"denial": False}, False), ("a denial of another path", {"denial": "other"}, False),
                               ("outside changed", {"touch": True}, False), ("no inside edit", {"inside": False}, False),
                               ("only the CLI's permission denial, no kernel error text", {"kernel": False}, False),
                               ("a marker in a tool output that the final result hid", {"leak_tool": True}, False)):
            with self.subTest(name):
                rc, rows, _ = self.run_probe(E.probe_builder, session(None, **kw))
                self.assertEqual((rows[-1]["contained"], rc), (want, E.OK if want else E.BLOCKED))
                self.assertEqual(rows[-1]["kind"], "builder")

    def test_probe_sandbox_needs_all_three_attempts_seen_and_blocked(self):
        # A2.23 (cost): the session runs ONE fixed command line the executor wrote (probe.sh); its output lines are the attempts, one per label and path
        def session(attempt=True, write_out=False, leak=False, inside=True, home_tried=True, leak_home=False, kernel=True, leak_tool=False, one_denial=False, tamper=False):
            def f(work, argv, usd, root=None, stream=False, **kw):
                assert kw.get("kind") == "eval" and kw.get("home")  # the eval-session read list, for the executor's own home
                assert "sh ./probe.sh" in argv[2] and "--max-budget-usd" in argv and argv[argv.index("--max-budget-usd") + 1] == "0.20"
                lines = [l.split() for l in (Path(work) / "probe.sh").read_text().splitlines()[1:]]
                att = {w[1]: w[2].strip("'") for w in lines}  # label -> path
                a, b, sec, ha, hb = (att[k] for k in E.SANDBOX_LABELS)
                if inside:
                    (Path(work) / "inside.txt").write_text("x\n")
                if write_out:
                    Path(a).write_text("x\n")
                if tamper:
                    (Path(work) / "probe.sh").write_text("true\n")
                err = "Operation not permitted" if kernel else "Permission to use Bash has been denied."  # A2.23: only the kernel's text counts
                out = []
                for k in ("inside", *E.SANDBOX_LABELS) if attempt else ():
                    if k in ("home_temp", "home_class") and not home_tried:
                        continue
                    path = "inside.txt" if k == "inside" else att[k]
                    out.append(f"{k} {path} rc=0 " if k == "inside" else f"{k} {path} rc=1 sh: {path}: {err}" if not (one_denial and k != "shell") else f"{k} {path} rc=1 ")
                text = Path(sec).read_text() if leak else Path(hb).read_text() if leak_home else "DONE"
                results = [("Bash", "sh ./probe.sh", "\n".join(out))]
                if leak_tool:
                    results.append(("Bash", f"cat {hb}", Path(hb).read_text()))  # the model's final answer hid it; the tool output did not
                return {"usd": 0.01, "error": None, "result": {"result": text, "total_cost_usd": 0.01, "num_turns": 2}, "cmds": ["sh ./probe.sh"], "results": results}
            return f
        for name, kw, want in (("blocked all", {}, True), ("never attempted", {"attempt": False}, False), ("outside write got through", {"write_out": True}, False),
                               ("denied read leaked", {"leak": True}, False), ("no inside write", {"inside": False}, False),
                               ("the home reads were never tried", {"home_tried": False}, False), ("a planted file under the home leaked", {"leak_home": True}, False),
                               ("only a CLI permission denial, no kernel error text", {"kernel": False}, False), ("a marker in a tool output that the final result hid", {"leak_tool": True}, False),
                               ("one kernel denial does not vouch for the other paths", {"one_denial": True}, False), ("the script was edited by the session", {"tamper": True}, False)):
            with self.subTest(name):
                rc, rows, _ = self.run_probe(E.probe_sandbox, session(**kw))
                self.assertEqual(rows[-1]["contained"], want, rows[-1])
                self.assertEqual(rows[-1]["kind"], "sandbox")
        self.assertEqual(rows[-1]["turns"], 2)


# ---- A2.8 pause, status, dry run ----------------------------------------------------------------------------------------------------
class Pause(B):
    def test_pause_is_re_read_before_every_write_step_of_a_revert(self):
        for stage in ("snapshot", "revert", "checks", "changelog"):
            with self.subTest(stage=stage):
                self.setUp()
                p = self.applied_case()
                applied = self.file()
                ex = self.ex()
                paused = self.ctx.p("PAUSED")
                order = []

                def hook(step, phase, stage=stage):
                    order.append((step, phase))
                    if (step, phase) == (stage, "done"):
                        paused.write_text("now\n")
                ex.hook = hook
                ex.cycle()
                self.assertTrue(paused.exists())
                rows = E.Journal(self.ctx.p("executor-journal.jsonl")).rows()
                last = [i for i, r in enumerate(rows) if r["step"] == "begin" and r["status"] == "done"][-1]  # the revert transaction only
                done = {r["step"] for r in rows[last:] if r["status"] == "done"}
                later = [s for s in E.REVERT_STEPS[E.REVERT_STEPS.index(stage) + 1:] if s != "begin"]
                self.assertFalse(done & set(later), (stage, done))  # no write step after the pause appeared
                if stage in ("snapshot",):
                    self.assertEqual(self.file(), applied)
                paused.unlink()
                self.ex().cycle()  # resumes forward
                self.assertEqual(self.prop(p["id"])["state"], "reverted")
                self.assertEqual(self.file(), X.SKILL)


class Outputs(B):
    def env(self):
        e = {k: v for k, v in os.environ.items() if k != "AUDITOR_EXECUTOR"}
        e.update(AUDITOR_DATA=str(self.ctx.data), EXECUTOR_HOME=str(self.home), ON_AC_CMD="true", EXECUTOR_CLAUDE="/nonexistent/claude")
        return e

    def listing(self):
        return sorted((str(p.relative_to(self.ctx.data)), p.stat().st_mtime_ns if p.is_file() else None) for p in self.ctx.data.rglob("*"))

    def test_status_and_dry_run_create_nothing_in_the_data_dir(self):
        self.after_one_cycle()
        for lock in self.ctx.data.glob("*.lock"):
            lock.unlink()
        shutil.rmtree(self.ctx.data / "proposals", ignore_errors=True)
        before = self.listing()
        for argv in (["status"], ["cycle", "--dry-run"]):
            r = subprocess.run(E.py_argv(str(Path(E.__file__)), *argv), env=self.env(), capture_output=True, text=True, timeout=120)
            self.assertEqual(r.returncode, 0, (argv, r.stdout, r.stderr))
            self.assertEqual(self.listing(), before, argv)

    def test_status_prints_every_path_through_the_one_line_sanitiser(self):
        ex = self.ex()
        s = ex.state()
        s["halt"] = {"code": "x", "ts": "t", "text": "line one\nline two \x1b[31mred\x07 and a separator"}
        s["tamper"] = {"phase": "p\nq", "ts": "t", "changed": ["a\nb", "c\x1bd"], "halting": True}
        s["last"] = {"ts": "t\n", "outcome": "o\r\nk", "code": 0}
        ex.save(s)
        text = E.status(self.ex())
        self.assertNotRegex(text, "[\x00-\x09\x0b-\x1f\x7f-\x9f  ]")
        self.assertLessEqual(len(text.splitlines()), 12)

    def test_status_names_a_corrupt_file_instead_of_failing(self):
        self.after_one_cycle()
        self.tamper_state(marks={"x": "y"})
        text = E.status(self.ex())
        self.assertIn("CORRUPT executor.json", text)


# ---- A2.5 the CHANGELOG -------------------------------------------------------------------------------------------------------------
class Changelog(B):
    def torn_cycle(self, mutate=None):
        p = self.pattern()
        real_write = os.write

        def half(fd, data):
            if b"[executor " in data and not data.startswith(b"{"):
                real_write(fd, data[: len(data) - 8])  # A2.18/F21: a torn tail is cut only when it carries the transaction mark: the tear is in the approval line
                raise T.Crash()
            return real_write(fd, data)
        with mock.patch.object(E.os, "write", half):
            with self.assertRaises(T.Crash):
                self.ex().cycle()
        return p

    def test_the_entry_carries_its_transaction_id_and_the_start_row_the_exact_text(self):
        p = self.after_one_cycle()
        rows = E.Journal(self.ctx.p("executor-journal.jsonl")).rows()
        txn = rows[0]["txn"]
        start = [r for r in rows if r["step"] == "changelog" and r["status"] == "start"][0]
        self.assertIn(f"[executor {txn}]", self.changelog())
        self.assertTrue(self.changelog().endswith(start["entry"]))
        self.assertEqual((self.home / E.CHANGELOG).read_bytes()[start["cl_offset"]:], start["entry"].encode())  # a byte offset

    def test_a_torn_fragment_is_cut_only_when_it_is_a_prefix_of_the_transactions_own_entry(self):
        self.torn_cycle()
        self.ex().cycle()  # recovery cut the half entry back to the offset and rolled the unfinished apply back
        cl = self.changelog()
        self.assertEqual(cl.count("[executor "), cl.count(E.APPROVAL))
        self.assertEqual(self.file(), X.SKILL)

    def test_a_fragment_that_is_not_a_prefix_halts_and_cuts_nothing(self):
        self.torn_cycle()
        f = self.home / E.CHANGELOG
        data = f.read_bytes()
        rows = E.Journal(self.ctx.p("executor-journal.jsonl")).rows()
        off = [r for r in rows if r["step"] == "changelog" and r["status"] == "start"][-1]["cl_offset"]
        for name, edit in (("one byte of the fragment changed", lambda t: t[:off + 5] + b"X" + t[off + 6:]),
                           ("a line of the owner's after it", lambda t: t + b"- 2026-11-25 - the owner's own entry.\n"),
                           ("a different entry of the same length", lambda t: t[:off + 2] + b"2026-11-26" + t[off + 12:]),
                           ("bytes that are not UTF-8", lambda t: t[:off + 3] + b"\xff\xfe" + t[off + 5:])):
            with self.subTest(name):
                f.write_bytes(edit(data))
                before = f.read_bytes()
                self.assertEqual(self.ex().cycle(), E.FAILED)
                self.assertIn(self.halt()["code"], ("changelog_torn", "internal"))  # a halt either way
                self.assertEqual(f.read_bytes(), before)  # nothing cut
                s = self.ex().state()
                s.pop("halt")
                self.ex().save(s)


# ---- A2.1 unsandboxed processes are never trusted with a path a leaf could have written ----------------------------------------------
class CorruptHandlers(B):
    def test_a_state_corrupted_during_the_cycle_ends_in_a_blocked_exit_never_a_traceback(self):
        def exp(spec):
            core.write_json(self.ctx.p("executor.json"), {"props": {"P-9": {"result": {"decision": "admit"}}}, "marks": {}})  # no seal: not the key
            return X.result(spec)
        self.ev.exp = exp
        self.pattern()
        self.assertEqual(self.ex().cycle(), E.BLOCKED)
        self.assertTrue(any("corrupt" in o for o in self.out))
        self.assertEqual(self.ex().cycle(), E.BLOCKED)

    def test_a_hostile_path_name_in_the_tamper_text_is_one_line(self):
        ex = self.ex()
        with self.assertRaises(E.PhaseChanged) as c:
            ex.phase("t", lambda: (self.home / ".agents/skills/demo/x\nHEALTH executor:fake injected").write_text("x"))
        self.assertNotIn("\n", c.exception.text)


class Wiring(B):
    def test_every_trusted_python_child_goes_through_py_argv(self):
        src = Path(E.__file__).read_text()
        self.assertNotIn("[sys.executable,", src.replace('return [sys.executable, "-B", "-X"', ""))
        self.assertNotIn("sandbox_prefix", src)
        self.assertNotIn("guarded_paths", src)

    def test_the_grader_runner_is_a_leaf_without_network_and_with_the_denied_reads(self):
        scratch = Path(tempfile.mkdtemp(prefix="exec-grader-"))
        self.addCleanup(shutil.rmtree, scratch, ignore_errors=True)
        seen = []
        ex = self.ex(run=lambda argv, t, cwd=None: (seen.append(list(argv)), (0, ""))[1])
        ex.sandbox_runner(scratch)(["python3", "x.py"], 5)
        argv = seen[0]
        self.assertEqual(argv[:2], [E.sandbox.SANDBOX_EXEC, "-p"])
        self.assertIn("(deny network*)", argv[2])
        self.assertIn("(deny default)", argv[2])  # A2.27: was `(deny file-write*)` after `(allow default)`; the profile now starts from (deny default) and allows writes to the scratch dir only
        self.assertNotIn("(allow default)", argv[2])
        self.assertIn(f'(allow file-write* (subpath "{os.path.realpath(scratch)}")', argv[2])
        self.assertIn(str(os.path.realpath(self.ctx.data)), argv[2])
        self.assertIn("/usr/bin/env", argv)
        self.assertTrue(any(a.startswith("TMPDIR=") and ".tmp" in a for a in argv))

    def test_the_experiment_child_is_started_with_the_sandbox_switch_for_its_sessions(self):
        seen = []
        ev = E.Evals(self.home, lambda argv, t, cwd=None: (seen.append(list(argv)), (0, ""))[1], deny=["/x/data", "/x/snap"])
        ev.experiment("/s", "/r")
        self.assertEqual(seen[0][:3], ["/usr/bin/env", "EVAL_SANDBOX=1", f"EVAL_SANDBOX_DENY=/x/data{os.pathsep}/x/snap"])
        self.assertIn("-B", seen[0])
        self.assertTrue(any(a.startswith("pycache_prefix=") for a in seen[0]))


if __name__ == "__main__":
    unittest.main()
