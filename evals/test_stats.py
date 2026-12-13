"""Known-answer tests for stats.py. Run: python3 -m unittest ~/.agents/evals/test_stats.py (or from the evals dir: python3 -m unittest test_stats)."""
import contextlib
import io
import json
import math
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import stats  # noqa: E402


def mk(case, ok, ver, acct="corporate", ts="2026-01-01T00:00:00Z", **k):
    return {"case": case, "account": acct, "version": ver, "ok": ok, "ts": ts, **k}


def single(pairs, a="va", b="vb"):
    """pairs: [(ok_a, ok_b)] one run per side per unit c0, c1, ..."""
    rows = []
    for i, (x, y) in enumerate(pairs):
        rows += [mk(f"c{i}", x, a, ts="2026-01-01T00:00:00Z"), mk(f"c{i}", y, b, ts="2026-02-01T00:00:00Z")]
    return rows


def run(argv, rows=None):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            code = stats.main(argv, rows)
        except SystemExit as e:
            code = e.code
    return code, out.getvalue(), err.getvalue()


class Exact(unittest.TestCase):
    def test_mcnemar_known_answers(self):
        self.assertAlmostEqual(stats.mcnemar_p(0, 5), 0.0625)
        self.assertAlmostEqual(stats.mcnemar_p(1, 9), 11 / 512)  # 2 * (1 + 10) / 1024 = 0.021484375
        self.assertAlmostEqual(stats.mcnemar_p(2, 8), 0.109375)  # 2 * (1 + 10 + 45) / 1024
        self.assertEqual(stats.mcnemar_p(0, 0), 1.0)
        self.assertEqual(stats.mcnemar_p(5, 5), 1.0)
        self.assertEqual(stats.mcnemar_p(0, 1), 1.0)
        self.assertEqual(stats.mcnemar_p(9, 1), stats.mcnemar_p(1, 9))

    def test_wilson_published(self):
        for (s, n), (lo, hi) in {(81, 263): (0.2553, 0.3662), (5, 10): (0.2366, 0.7634), (1, 10): (0.0179, 0.4042),
                                 (0, 10): (0.0, 0.2775), (10, 10): (0.7225, 1.0)}.items():
            got = stats.wilson(s, n)
            self.assertAlmostEqual(got[0], lo, places=4, msg=(s, n))
            self.assertAlmostEqual(got[1], hi, places=4, msg=(s, n))
        self.assertIsNone(stats.wilson(0, 0))

    def test_passk_unbiased(self):
        self.assertAlmostEqual(stats.passk_unit(3, 5, 2), 3 / 10)
        self.assertAlmostEqual(stats.passk_unit(3, 5, 1), 0.6)
        self.assertAlmostEqual(stats.passk_unit(4, 6, 3), 4 / 20)
        self.assertEqual(stats.passk_unit(5, 5, 5), 1.0)
        self.assertEqual(stats.passk_unit(1, 5, 2), 0.0)
        self.assertIsNone(stats.passk_unit(2, 2, 3))

    def test_bootstrap_deterministic(self):
        d = [0.5, 0.0, 0.25, 0.75, -0.25, 0.5, 0.1, -0.4, 0.9, 0.3, 0.05, -0.15]
        self.assertEqual(stats.boot_ci(d, 7), stats.boot_ci(d, 7))
        self.assertNotEqual(stats.boot_ci(d, 7), stats.boot_ci(d, 8))
        m, lo, hi = stats.boot_ci(d, 7)
        self.assertLessEqual(lo, m)
        self.assertLessEqual(m, hi)
        self.assertEqual(stats.boot_ci([1.0] * 5, 1), (1.0, 1.0, 1.0))
        self.assertIsNone(stats.boot_ci([1.0] * 4, 1))

    def test_power_known_and_round_trip(self):
        self.assertEqual(stats.repeats_needed(0.5, 0.1, 1, 0), 385)  # (2.8016^2 * 0.49) / 0.01 = 384.6 pairs
        self.assertEqual(stats.repeats_needed(0.5, 0.1, 100, 0), 4)
        self.assertEqual(stats.repeats_needed(0.5, 0.1, 1, 0.5), 193)  # s2 = 0.49 - sqrt(0.06) = 0.24505
        for p0, delta, cases, rho in ((0.7, 0.1, 20, 0.5), (0.5, 0.15, 10, 0.3), (0.9, 0.05, 40, 0.6)):
            r = stats.repeats_needed(p0, delta, cases, rho)
            self.assertLessEqual(stats.mde(p0, r, cases, rho), delta + 1e-4)
            if r > 1:
                self.assertGreater(stats.mde(p0, r - 1, cases, rho), delta)
        self.assertIsNone(stats.mde(0.9, 1, 1, 0.0))
        for bad in ((0.5, 0.0, 10, 0.5), (0.95, 0.1, 10, 0.5), (0.5, 0.1, 0, 0.5), (0.5, 0.1, 10, 1.5)):
            with self.assertRaises(ValueError):
                stats.repeats_needed(*bad)


class Compare(unittest.TestCase):
    def verdict(self, rows, **k):
        lines, v = stats.compare(rows, "va", "vb", **k)
        return "\n".join(lines), v

    def test_single_run_not_significant_is_inconclusive(self):
        text, v = self.verdict(single([(True, False)] * 5 + [(True, True)] * 3))  # b=0, c=5 -> p=0.0625
        self.assertEqual(v, "inconclusive")
        self.assertIn("p=0.0625", text)
        self.assertNotIn("B worse", text)
        self.assertNotIn("B better", text)

    def test_single_run_significant(self):
        text, v = self.verdict(single([(True, False)] * 9 + [(False, True)]))  # b=1, c=9 -> p=0.0215
        self.assertEqual(v, "B worse")
        self.assertIn("p=0.0215", text)
        _, v = stats.compare(single([(False, True)] * 9 + [(True, False)]), "va", "vb")
        self.assertEqual(v, "B better")
        _, v = stats.compare(single([(False, True)] * 9 + [(True, False)]), "vb", "va")
        self.assertEqual(v, "B worse")

    def test_repeats_cluster_bootstrap(self):
        rows = []
        for i in range(6):  # A passes half the time, B always
            rows += [mk(f"c{i}", j % 2 == 0, "va") for j in range(4)] + [mk(f"c{i}", True, "vb") for j in range(4)]
        text, v = self.verdict(rows)
        self.assertEqual(v, "B better")
        self.assertIn("bootstrap seed=1", text)
        rows = []
        for i in range(6):  # effect of +/-0.5 alternating by unit: CI contains 0
            a, b = (True, False) if i % 2 else (False, True)
            rows += [mk(f"c{i}", a, "va")] * 1 + [mk(f"c{i}", a, "va")] + [mk(f"c{i}", b, "vb")] * 2
        text, v = self.verdict(rows)
        self.assertEqual(v, "inconclusive")
        self.assertNotIn("B better", text)
        self.assertNotIn("B worse", text)

    def test_too_few_units_not_estimable(self):
        rows = [mk(f"c{i}", True, "va") for i in range(3)] + [mk(f"c{i}", False, "vb") for i in range(3)]
        rows += [mk("c0", True, "va"), mk("c0", False, "vb")]  # repeats on c0 -> bootstrap path with 3 units
        _, v = self.verdict(rows)
        self.assertTrue(v.startswith("not estimable"), v)

    def test_unpaired_are_listed(self):
        rows = single([(True, True)] * 3) + [mk("onlyA", True, "va"), mk("onlyB", False, "vb"), mk("onlyB", True, "vb")]
        text, _ = self.verdict(rows)
        self.assertIn("only in A (1)", text)
        self.assertIn("onlyA [corporate] runs=1", text)
        self.assertIn("only in B (1)", text)
        self.assertIn("onlyB [corporate] runs=2", text)

    def test_empty_and_one_sided(self):
        for rows in ([], [mk("c", True, "va")], [mk("c", True, "vb")], [mk("x", True, "va"), mk("y", True, "vb")]):
            _, v = self.verdict(rows)
            self.assertTrue(v.startswith("not estimable"), (rows, v))

    def test_cost_and_tokens_paired(self):
        rows = []
        for i in range(8):
            t = dict(tok_in=1, tok_out=10, tok_cache_read=100, tok_cache_write=10)
            rows += [mk(f"c{i}", True, "va", cost=1.0 + i / 100, **t), mk(f"c{i}", True, "vb", cost=2.0 + i / 100, **dict(t, tok_out=110))]
        text, _ = self.verdict(rows)
        self.assertIn("B higher", text)  # cost and tokens both rise; no better/worse wording for them
        self.assertIn("| total tokens | 121 | 221 |", text)
        text, _ = self.verdict(single([(True, True)] * 8))
        self.assertIn("not estimable (0 paired units with the metric", text)

    def test_ablated_tag_and_account_scope(self):
        rows = single([(True, True)] * 6) + [mk(f"c{i}", False, "vz", ablated="skill:x") for i in range(6)]
        lines, v = stats.compare(rows, "va", "skill:x")
        self.assertIn("B-A", "\n".join(lines))
        self.assertEqual(v, "B worse")  # A passes 6/6, ablated B fails 6/6: b=0, c=6, p=0.03125
        _, v = stats.compare(rows, "va", "skill:x", account="personal")
        self.assertTrue(v.startswith("not estimable"))
        with self.assertRaises(ValueError):
            stats.compare(rows, "v", "va")  # prefixes overlap -> same rows


class PassK(unittest.TestCase):
    def test_per_case_and_overall(self):
        rows = [mk("a", ok, "v1") for ok in (True, True, False, True, False)] + [mk("b", True, "v1")] * 2 + [mk("c", True, "v1")]
        lines, overall = stats.passk(rows, 2)
        text = "\n".join(lines)
        self.assertIn("| a | corporate | 3/5 | 0.300 |", text)
        self.assertIn("| b | corporate | 2/2 | 1.000 |", text)
        self.assertIn("| c | corporate | 1/1 | not estimable (n < k) |", text)
        self.assertAlmostEqual(overall, (0.3 + 1.0) / 2)
        self.assertIn("CI not estimable", text)

    def test_empty_and_all_short(self):
        self.assertIsNone(stats.passk([], 2)[1])
        self.assertIsNone(stats.passk([mk("a", True, "v1")], 2)[1])
        self.assertIsNone(stats.passk([mk("a", True, "v1")], 2, version="zzz")[1])

    def test_version_filter_and_ablation_excluded(self):
        rows = [mk("a", True, "v1"), mk("a", True, "v1"), mk("a", False, "v2"), mk("a", False, "v2"), mk("a", False, "v3", ablated="t")]
        self.assertEqual(stats.passk(rows, 2, "v1")[1], 1.0)
        self.assertEqual(stats.passk(rows, 2, "v2")[1], 0.0)
        self.assertAlmostEqual(stats.passk(rows, 2)[1], 1 / 6)  # 4 non-ablated rows pooled: s=2, n=4


class Plan(unittest.TestCase):
    def test_observed_discordance_drives_repeat(self):
        rows = single([(True, True)] * 6 + [(False, False)] * 5 + [(True, False)])  # q = 1/12 over 12 shared units
        lines, rec = stats.plan(rows, "c", delta=0.10)
        pairs = stats._zz() ** 2 * (1 / 12) / 0.01
        self.assertEqual(rec, max(1, math.ceil(pairs / 12 - 1e-9)))
        self.assertIn(f"--repeat {rec}", "\n".join(lines))

    def test_not_estimable_without_shared_units(self):
        for rows in ([], [mk("c", True, "va")], single([(True, True)] * 3)):
            lines, rec = stats.plan(rows, "c")
            self.assertIsNone(rec)
            self.assertIn("not estimable", "\n".join(lines))

    def test_zero_discordance_not_estimable(self):
        lines, rec = stats.plan(single([(True, True)] * 8), "c")
        self.assertIsNone(rec)
        self.assertIn("q=0", "\n".join(lines))


class Files(unittest.TestCase):
    def test_malformed_rows_skipped_and_counted(self):
        good = mk("c", True, "va")
        lines = [json.dumps(good), "not json", "[1, 2]", "7", json.dumps({"case": "c"}), json.dumps(dict(good, ok="yes")),
                 json.dumps(dict(good, case="")), "", json.dumps(dict(good, cost="x", tok_out=float("nan")))]
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "h.jsonl"
            p.write_text("\n".join(lines) + "\n")
            rows, bad = stats.load(p)
            self.assertEqual((len(rows), bad), (2, 6))
            self.assertIsNone(stats.metric(rows[1], "cost"))
            self.assertIsNone(stats.metric(rows[1], "tokens"))

    def test_missing_file_and_cli_is_read_only(self):
        self.assertEqual(stats.load("/nonexistent/h.jsonl"), ([], 0))
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "h.jsonl"
            body = "\n".join(json.dumps(r) for r in single([(True, False)] * 6 + [(True, True)] * 6)) + "\njunk\n"
            p.write_text(body)
            before = p.stat().st_mtime_ns
            for argv in (["compare", "--a", "va", "--b", "vb"], ["passk", "--k", "1"], ["plan", "--case", "c"]):
                code, out, err = run(["--history", str(p)] + argv)
                self.assertEqual(code, 0, (argv, err))
                self.assertIn("skipped 1 malformed", err)
            self.assertEqual(p.read_text(), body)
            self.assertEqual(p.stat().st_mtime_ns, before)
            self.assertEqual(sorted(x.name for x in Path(d).iterdir()), ["h.jsonl"])
            self.assertIn("verdict:", run(["--history", str(p), "compare", "--a", "va", "--b", "vb"])[1])

    def test_cli_power_and_errors(self):
        code, out, _ = run(["power", "--p0", "0.5", "--delta", "0.1", "--cases", "100", "--rho", "0"])
        self.assertEqual(code, 0)
        self.assertIn("need --repeat 4", out)
        code, out, _ = run(["power", "--p0", "0.5", "--repeats", "4", "--cases", "100", "--rho", "0"])
        self.assertEqual(code, 0)
        self.assertIn("minimum detectable effect", out)
        self.assertEqual(run(["power", "--p0", "0.95", "--delta", "0.2", "--cases", "10"])[0], 2)
        self.assertEqual(run(["power", "--p0", "0.5", "--cases", "10"])[0], 2)
        self.assertEqual(run(["passk", "--k", "0"], [])[0], 2)
        self.assertEqual(run(["compare", "--a", "v", "--b", "va"], [mk("c", True, "va")])[0], 2)
        self.assertEqual(run(["compare", "--a", "va", "--b", "vb"], [])[0], 0)
        self.assertIn("approximation", stats.__doc__.lower())


if __name__ == "__main__":
    unittest.main()
