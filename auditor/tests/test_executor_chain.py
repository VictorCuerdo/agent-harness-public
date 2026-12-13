"""A2.18: journal and loop-ledger rows are chained (each MAC covers a sequence number and the MAC of the row before); the state seals the heads it last
saw. A replayed row, a second begin for a finished transaction (mutant 21), an older state put back, a state behind the journal, a shorter ledger and an
empty future-dated ledger file all end as corruption (halt) or as a spend that reads as the cap; a crash between an append and the state write, and a
ledger that validly extends the sealed head, are accepted.
  python3 -B -m unittest ~/.agents/auditor/tests/test_executor_chain.py"""
import json
import os
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import exec_fakes as X  # noqa: E402
import executor as E  # noqa: E402
import mac  # noqa: E402
from test_executor import Base  # noqa: E402


class Chained(Base):
    def applied(self):
        p = self.pattern()
        self.assertEqual(self.ex().cycle(), E.OK, self.out)
        self.assertEqual(self.prop(p["id"])["state"], "applied")
        return p

    def lines(self, f):
        return Path(f).read_text().splitlines(keepends=True)

    def journal(self):
        return self.ctx.p("executor-journal.jsonl")

    def test_rows_carry_a_sequence_and_the_previous_mac(self):
        self.applied()
        rows = [json.loads(x) for x in self.lines(self.journal())]
        self.assertEqual([r["seq"] for r in rows], list(range(1, len(rows) + 1)))
        self.assertEqual(rows[0]["prev"], mac.GENESIS)
        self.assertTrue(all(b["prev"] == a["mac"] for a, b in zip(rows, rows[1:])))
        led = next(Path(os.environ["EXECUTOR_LEDGER_DIR"]).glob("ledger-*.jsonl"))
        lr = [json.loads(x) for x in self.lines(led)]
        self.assertEqual([r["seq"] for r in lr], list(range(1, len(lr) + 1)))

    def test_r1_a_byte_copy_of_a_sealed_begin_row_is_corruption_and_nothing_is_written(self):
        self.applied()
        ls = self.lines(self.journal())
        begin = next(x for x in ls if json.loads(x)["step"] == "begin")
        self.journal().write_text("".join(ls) + begin)
        skill, cl = self.file(), self.changelog()
        ex = self.ex()
        self.assertEqual(ex.cycle(), E.BLOCKED, self.out)
        self.assertEqual((self.file(), self.changelog()), (skill, cl))

    def test_mutant_21_a_validly_chained_second_begin_for_a_finished_transaction_is_corruption(self):
        self.applied()
        ex = self.ex()
        txn = ex.J.rows()[0]["txn"]
        ex.J.rec(txn, "begin", "done", kind="apply", proposal="x", diff_sha256="0" * 64, diff_file="/nonexistent", path="/nonexistent", key="k", before={}, after_expected="0" * 64)
        with self.assertRaises(mac.Corrupt):
            ex.J.rows()
        skill = self.file()
        self.assertEqual(self.ex().cycle(), E.BLOCKED, self.out)
        self.assertEqual(self.file(), skill)

    def test_a_dropped_or_reordered_journal_row_is_corruption(self):
        self.applied()
        ls = self.lines(self.journal())
        for mutate in (lambda x: x[:2] + x[3:], lambda x: [x[1], x[0], *x[2:]], lambda x: x[1:]):
            self.journal().write_text("".join(mutate(ls)))
            with self.assertRaises(mac.Corrupt):
                self.ex().J.rows()
        self.journal().write_text("".join(ls))

    def test_r3_an_older_sealed_state_cannot_drop_a_halt(self):
        self.applied()
        older = self.ctx.p("executor.json").read_bytes()
        ex = self.ex()
        ex.health("r3_test", "a halt only a person clears", halt=True)
        self.assertEqual(self.ex().cycle(), E.BLOCKED)
        self.ctx.p("executor.json").write_bytes(older)  # the older sealed state: no halt
        ex2 = self.ex()
        self.assertEqual(ex2.cycle(), E.BLOCKED, self.out)
        self.assertIn("executor.json", " ".join(self.out))

    def test_a_state_behind_the_journal_by_finished_transactions_is_corruption(self):
        self.applied()
        older = self.ctx.p("executor.json").read_bytes()
        ex = self.ex()
        for t in ("t-a", "t-b"):
            ex.J.rec(t, "begin", "done", kind="apply", proposal="p")
            ex.J.rec(t, "done", "done")
        self.ctx.p("executor.json").write_bytes(older)  # the older sealed state is put back
        self.assertEqual(self.ex().cycle(), E.BLOCKED, self.out)

    def test_a_crash_between_the_journal_append_and_the_state_write_is_accepted(self):
        self.applied()
        ex = self.ex()
        ex.J.rec("crash-txn", "begin", "start", kind="apply", proposal="p", diff_sha256="0" * 64)  # appended; the state was never saved
        ex.check_heads()  # does not raise: one transaction's rows after the sealed head
        ex.J.rec("crash-txn", "snapshot", "start")
        ex.check_heads()

    def test_two_transactions_after_the_sealed_head_are_not_accepted(self):
        self.applied()
        ex = self.ex()
        ex.J.rec("t-a", "begin", "start", kind="apply", proposal="p")
        ex.J.rec("t-b", "begin", "start", kind="apply", proposal="p")
        with self.assertRaises(mac.Corrupt):
            ex.check_heads()

    def test_a_journal_shorter_than_the_sealed_head_is_corruption(self):
        self.applied()
        ls = self.lines(self.journal())
        self.journal().write_text("".join(ls[:-2]))  # a valid prefix of the chain
        with self.assertRaises(mac.Corrupt):
            self.ex().check_heads()

    def ledger_file(self):
        return next(Path(os.environ["EXECUTOR_LEDGER_DIR"]).glob("ledger-*.jsonl"))

    def test_spend_reads_as_the_cap_for_a_shorter_ledger_a_replayed_row_and_a_removed_file(self):
        self.applied()
        ex = self.ex()
        self.assertGreater(ex.week_spend()[0], 0)
        self.assertEqual(ex.week_spend()[1], 0)
        f = self.ledger_file()
        ls = self.lines(f)
        for name, text in (("shorter", "".join(ls[:-1])), ("emptied", ""), ("replayed", "".join(ls) + ls[-1]), ("dropped", "".join(ls[1:]))):
            f.write_text(text)
            with self.subTest(name):
                ex = self.ex()
                self.assertGreater(ex.week_spend()[1], 0)
                self.assertEqual(ex.spend_left(), 0.0)
        f.unlink()
        ex = self.ex()
        self.assertGreater(ex.week_spend()[1], 0, "a sealed ledger file that is gone")
        self.assertEqual(ex.spend_left(), 0.0)

    def test_spend_py_truncating_a_ledger_right_after_a_booking_is_detected(self):
        ex = self.ex()
        ph = ex.reserve("executor-builder", "haiku", 1.0)
        ex.settle(ph, "executor-builder", "haiku", 0.2, "ok", 1)
        self.assertEqual(self.ex().week_spend(), (0.2, 0))
        self.ledger_file().write_text("")  # every row gone; no other state write happened since the booking
        self.assertEqual(self.ex().spend_left(), 0.0)

    def test_a_ledger_that_validly_extends_the_sealed_head_is_accepted(self):
        self.applied()
        ex = self.ex()
        ex.save(ex.state())  # heads sealed
        ph = ex.reserve("executor-builder", "haiku", 0.5)  # a crash between this append and the next state write
        ex.settle(ph, "executor-builder", "haiku", 0.1, "ok", 1)
        ex2 = self.ex()
        self.assertEqual(ex2.week_spend()[1], 0)
        ex2.check_heads()

    def test_an_empty_or_unreadable_future_dated_ledger_file_reads_as_the_cap(self):
        ex = self.ex()
        d = Path(os.environ["EXECUTOR_LEDGER_DIR"])
        d.mkdir(parents=True, exist_ok=True)
        f = d / "ledger-2099-01-01.jsonl"
        f.write_text("")
        self.assertEqual(self.ex().spend_left(), 0.0)
        f.unlink()
        f.mkdir()  # unreadable as a file
        self.assertEqual(self.ex().spend_left(), 0.0)
        f.rmdir()
        self.assertGreater(self.ex().spend_left(), 0.0)

    def test_the_halt_and_its_clearing_are_rows_of_the_chain(self):
        ex = self.ex()
        ex.health("some_halt", "text", halt=True)
        kinds = [r.get("kind") for r in ex.J.rows()]
        self.assertEqual(kinds, ["halt"])
        ex.save(ex.state())
        ex.check_heads()


if __name__ == "__main__":
    unittest.main()
