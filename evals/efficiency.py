#!/usr/bin/env python3
"""Advisory efficiency delta between two harness versions, per case, from results/history.jsonl. Read-only.

  python3 efficiency.py --from <version-hash> --to <version-hash> [--account A]
  python3 efficiency.py --split <date | snap:<sha>> [--account A]     # rows before the split vs rows from it on

A side needs >= 3 PASSING runs of a case to be shown (failed runs are excluded: they are cheaper or costlier for other reasons).
A metric needs >= 3 runs that recorded it (token and tool counts exist only for runs after they were added to the history rows).
Ablation rows are ignored. A version hash is per account; a date is a CHANGELOG date (UTC midnight); snap:<sha> is a commit of the
local snapshot repo (~/.agents/ops/snapshots/repo), resolved to its commit time. One mean over a few runs is a hint, not a result.
"""
import argparse
import datetime as dt
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import ledger  # noqa: E402

MIN_RUNS = 3
METRICS = (("cost", "cost $"), ("turns", "turns"), ("secs", "secs"), ("tok_out", "out tok"),
           ("tok_cache_read", "cache-read tok"), ("tok_cache_write", "cache-write tok"), ("n_tools", "tool calls"))
SNAPSHOTS = Path.home() / ".agents/ops/snapshots/repo"


def split_ts(spec):
    if spec.startswith("snap:"):
        out = subprocess.run(["git", "-C", str(SNAPSHOTS), "show", "-s", "--format=%cI", spec[5:]], capture_output=True, text=True)
        if out.returncode:
            raise ValueError(f"unknown snapshot {spec[5:]!r}: {out.stderr.strip()[:100]}")
        d = dt.datetime.fromisoformat(out.stdout.strip())
    else:
        d = dt.datetime.fromisoformat(spec)
    d = d if d.tzinfo else d.replace(tzinfo=dt.timezone.utc)
    return d.astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def mean(rows, key):
    xs = [r[key] for r in rows if isinstance(r.get(key), (int, float)) and not isinstance(r.get(key), bool)]
    return sum(xs) / len(xs) if len(xs) >= MIN_RUNS else None


def delta(hist, sides, account=None):
    """[(case, account, nA, nB, {metric: (a, b)})]: `sides` = (pred_a, pred_b) over history rows; only cases with >= 3 passing runs on both."""
    groups = {}
    for r in hist:
        if r.get("ablated") or not r.get("ok") or (account and r.get("account") != account):
            continue
        for i, pred in enumerate(sides):
            if pred(r):
                groups.setdefault((r["case"], r["account"]), ([], []))[i].append(r)
    out = []
    for (case, acct), (a, b) in sorted(groups.items()):
        if len(a) >= MIN_RUNS and len(b) >= MIN_RUNS:
            out.append((case, acct, len(a), len(b), {k: (mean(a, k), mean(b, k)) for k, _ in METRICS}))
    return out


def lines(res):
    if not res:
        return [f"no case has >= {MIN_RUNS} passing runs on both sides"]
    ls = ["advisory: means over passing runs; '-' = fewer than 3 runs recorded the metric", "",
          "| case | account | n A/B | " + " | ".join(h for _, h in METRICS) + " |", "|---|---|---|" + "---|" * len(METRICS)]
    for case, acct, na, nb, m in res:
        cells = []
        for k, _ in METRICS:
            a, b = m[k]
            cells.append("-" if a is None or b is None else f"{a:.3g} -> {b:.3g}" + (f" ({(b - a) / a:+.0%})" if a else ""))
        ls.append(f"| {case} | {acct} | {na}/{nb} | " + " | ".join(cells) + " |")
    return ls


def selftest():
    fails = []
    mk = lambda ts, ok=True, cost=1.0, **k: {"case": "c", "account": "corporate", "ts": ts, "version": "v1" if ts < "2026-02" else "v2", "ok": ok, "cost": cost, **k}  # noqa: E731
    pa = lambda r: r["ts"] < "2026-02"  # noqa: E731
    pb = lambda r: r["ts"] >= "2026-02"  # noqa: E731
    h = [mk("2026-01-01", cost=1.0, tok_out=100) for _ in range(3)] + [mk("2026-03-01", cost=2.0, tok_out=300) for _ in range(3)]
    r = delta(h, (pa, pb))
    if len(r) != 1 or r[0][4]["cost"] != (1.0, 2.0) or r[0][4]["tok_out"] != (100, 300) or r[0][4]["turns"] != (None, None):
        fails.append(f"delta wrong: {r}")
    if "+100%" not in "\n".join(lines(r)):
        fails.append("delta line must show +100%")
    if delta(h[:5], (pa, pb)):
        fails.append("2 runs on one side must not be shown")
    if delta(h[:3] + [mk("2026-03-01", ok=False) for _ in range(3)], (pa, pb)):
        fails.append("failed runs must not count as passing runs")
    if delta(h + [mk("2026-03-01", ablated="skill:x") for _ in range(5)], (pa, pb))[0][3] != 3:
        fails.append("ablation rows must be ignored")
    if delta(h, (pa, pb), account="personal"):
        fails.append("account filter")
    if split_ts("2026-11-22") != "2026-11-22T00:00:00Z":
        fails.append("split date parse")
    return 7, fails


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--from", dest="a")
    ap.add_argument("--to", dest="b")
    ap.add_argument("--split")
    ap.add_argument("--account")
    a = ap.parse_args(argv)
    if a.split:
        t = split_ts(a.split)
        sides = (lambda r: r["ts"] < t, lambda r: r["ts"] >= t)
        print(f"A = runs before {t}, B = runs from {t}")
    elif a.a and a.b:
        sides = (lambda r: str(r.get("version", "")).startswith(a.a), lambda r: str(r.get("version", "")).startswith(a.b))
        print(f"A = version {a.a}, B = version {a.b}")
    else:
        ap.error("give --from and --to, or --split")
    print("\n".join(lines(delta(ledger.history(), sides, a.account))))
    return 0


if __name__ == "__main__":
    sys.exit(main())
