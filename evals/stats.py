#!/usr/bin/env python3
"""Statistics over results/history.jsonl: paired version comparison, pass^k, power planning. Read-only, stdlib only, no model calls.

  stats.py compare --a V --b V [--account A] [--case SUBSTR] [--seed N] [--cost-passing-only]
  stats.py passk   --k K [--version V] [--account A] [--case SUBSTR] [--seed N]
  stats.py power   --p0 P --delta D --cases N [--rho R]       repeats needed (80% power, alpha 0.05, two-sided)
  stats.py power   --p0 P --repeats R --cases N [--rho R]     minimum detectable effect
  stats.py plan    --case SUBSTR [--account A] [--delta D]    recommend run.py --repeat from observed discordance
  stats.py bands   [--runs N] [--account A] [--case SUBSTR] [--faults PATH] [--json]   classify every (case, account), see below
  (global) --history PATH   read another history file (default: the one ledger.py uses; never written)

Selecting rows. V is a version-hash prefix, an `hver` prefix (the extended harness hash, history rows from Level 3 on; older rows
have none and keep working) or an exact `ablated` tag (e.g. skill:x). Version hashes are per account, so pass
--account unless both sides exist on every account. Without V, ablated rows are excluded. A unit is a (case, account) pair; the
units are the pairing key. Rows that are not objects, or lack a string case/account/version or a boolean ok, are skipped and counted.

compare. Pass rate and, with the same treatment, cost and total tokens (tok_in+tok_out+cache_read+cache_write; a run counts only if
all four were recorded; cost/tokens use all runs that recorded them, or only passing runs with --cost-passing-only).
  * Every paired unit has one run per side: exact two-sided McNemar test (= exact sign test on discordant pairs, binomial p=0.5).
  * Otherwise: per-unit mean difference B-A, units as clusters, seeded percentile bootstrap (10,000 resamples of units, 95% CI).
    Cost and tokens always use the bootstrap. Fewer than 5 paired units: not estimable (the percentile bootstrap is unreliable below that).
  * Verdict `B better` / `B worse` only when the exact test has p < 0.05 or the CI excludes 0; otherwise `inconclusive`.
  * Units present on one side only are listed, never dropped silently. Units weigh equally, whatever their run count.
  * The Wilson intervals on the per-side pass rates pool the runs of the paired units and IGNORE clustering: with repeats they are
    too narrow; the bootstrap CI is the one to read. Version hashes cover the config, not the model's sampling: different dates
    mean different model drift too, which no test here can separate.

passk. pass^k = chance that k runs drawn without replacement from a unit's n runs all pass = C(s,k)/C(n,k) (unbiased; s passes).
Units with n < k are listed as not estimable. Overall = unweighted mean over estimable units, with a seeded cluster-bootstrap 95% CI
(not estimable below 5 units). Without --version, all non-ablated rows pool (versions mix).

power / plan. Normal approximation, two-sided alpha 0.05, power 0.80, paired design: one pair = one run of A and one of B on the same
unit; the difference in pass rate has variance s2 = vA + vB - 2*rho*sqrt(vA*vB), v = p(1-p), pB = p0 + delta.
Pairs needed = (z(0.975)+z(0.80))^2 * s2 / delta^2; repeats = ceil(pairs / cases). ASSUMPTIONS: the true effect is the same in
every unit (heterogeneous effects, and unit-level clustering, make real power LOWER); runs of a unit are independent; the normal
approximation is rough when expected discordant pairs (pairs*s2) are below ~10 (a warning is printed), and the exact McNemar used by
`compare` is a little less powerful. --rho (default 0.5) is an ASSUMPTION unless you measured it. `plan` replaces rho by the observed
rate of discordant pairs q (s2 := q) from adjacent versions of the same account that share units; with fewer than 5 shared units it
says "not estimable" instead of guessing.
"""
import argparse
import json
import math
import random
import sys
from math import comb, sqrt
from pathlib import Path
from statistics import NormalDist

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import ledger  # noqa: E402

MIN_UNITS = 5
BOOT = 10000
ALPHA, POWER = 0.05, 0.80
TOKENS = ("tok_in", "tok_out", "tok_cache_read", "tok_cache_write")
Z = NormalDist().inv_cdf


# ---------- loading and selection ----------
def load(path=None):
    """(valid rows, skipped count). Unparseable lines and rows of the wrong shape are skipped and counted; the file is only read."""
    p = Path(path) if path else ledger.HISTORY
    rows, bad = [], 0
    if p.exists():
        for line in p.read_text(errors="replace").splitlines():
            if not line.strip():
                continue
            try:
                r = json.loads(line)
            except ValueError:
                bad += 1
                continue
            if (isinstance(r, dict) and all(isinstance(r.get(k), str) and r[k] for k in ("case", "account", "version"))
                    and isinstance(r.get("ok"), bool)):
                rows.append(r)
            else:
                bad += 1
    return rows, bad


def num(v):
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) else None


def metric(r, name):
    if name == "cost":
        return num(r.get("cost"))
    vals = [num(r.get(t)) for t in TOKENS]
    return None if any(v is None for v in vals) else sum(vals)


def matcher(spec):
    """Predicate over a row: version-hash prefix, or exact ablated tag. No spec: non-ablated rows only."""
    if spec is None:
        return lambda r: not r.get("ablated")
    return lambda r: str(r.get("version", "")).startswith(spec) or str(r.get("hver", "")).startswith(spec) or r.get("ablated") == spec


def select(rows, pred, account=None, case=None):
    return [r for r in rows if pred(r) and (not account or r["account"] == account) and (not case or case in r["case"])]


def units(rows, getter=None, passing_only=False):
    """{(case, account): [values]}; getter None counts runs as 1/0 for ok. Rows with no value for the getter are skipped."""
    out = {}
    for r in rows:
        if passing_only and not r["ok"]:
            continue
        v = float(r["ok"]) if getter is None else getter(r)
        if v is not None:
            out.setdefault((r["case"], r["account"]), []).append(v)
    return out


# ---------- statistics ----------
def wilson(s, n, conf=0.95):
    """Wilson score interval (lo, hi) for s successes in n trials; None when n == 0."""
    if n <= 0 or not 0 <= s <= n:
        return None
    z = Z(0.5 + conf / 2)
    p, d = s / n, 1 + z * z / n
    c, h = (p + z * z / (2 * n)) / d, z * sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return max(0.0, c - h), min(1.0, c + h)


def mcnemar_p(b, c):
    """Exact two-sided McNemar / sign-test p-value on b, c discordant counts: min(1, 2*P(Bin(b+c, 1/2) <= min(b, c)))."""
    n = b + c
    if n == 0:
        return 1.0
    return min(1.0, sum(comb(n, i) for i in range(min(b, c) + 1)) / 2 ** (n - 1))


def boot_ci(diffs, seed, boots=BOOT, conf=0.95):
    """(mean, lo, hi) percentile bootstrap over the clusters in `diffs`; None below MIN_UNITS clusters. Seeded, deterministic."""
    n = len(diffs)
    if n < MIN_UNITS:
        return None
    rng = random.Random(seed)
    means = sorted(sum(rng.choices(diffs, k=n)) / n for _ in range(boots))
    tail = (1 - conf) / 2
    return sum(diffs) / n, means[int(tail * boots)], means[math.ceil((1 - tail) * boots) - 1]


def passk_unit(s, n, k):
    """Unbiased pass^k = C(s,k)/C(n,k); None when n < k (not estimable)."""
    return None if k < 1 or n < k else comb(s, k) / comb(n, k)


def pair_var(p0, delta, rho):
    va, vb = p0 * (1 - p0), (p0 + delta) * (1 - p0 - delta)
    return max(va + vb - 2 * rho * sqrt(max(va * vb, 0)), 0.0)


def _zz(alpha=ALPHA, power=POWER):
    return Z(1 - alpha / 2) + Z(power)


def repeats_needed(p0, delta, cases, rho=0.5):
    """Smallest repeats R so that cases*R pairs give 80% power at alpha 0.05 (normal approximation, see --help)."""
    _check(p0, delta, cases, rho)
    if delta == 0:
        raise ValueError("delta must be non-zero")
    pairs = _zz() ** 2 * pair_var(p0, abs(delta), rho) / delta ** 2
    return max(1, math.ceil(pairs / cases - 1e-9))


def mde(p0, repeats, cases, rho=0.5):
    """Smallest delta > 0 (step 1e-4, up to 1-p0) with power >= 0.80 for cases*repeats pairs; None if none reaches it."""
    _check(p0, 0.0, cases, rho)
    pairs = cases * repeats
    for i in range(1, int((1 - p0) * 10000 + 1e-9) + 1):
        d = i / 10000
        s = sqrt(pair_var(p0, d, rho))
        if s == 0 or NormalDist().cdf(d * sqrt(pairs) / s - Z(1 - ALPHA / 2)) >= POWER - 1e-12:
            return d
    return None


def _check(p0, delta, cases, rho):
    if not 0 <= p0 <= 1 or not 0 <= p0 + delta <= 1:
        raise ValueError("need 0 <= p0 and p0+delta <= 1")
    if cases < 1 or not -1 <= rho <= 1:
        raise ValueError("need cases >= 1 and -1 <= rho <= 1")


def mde_pairs(s2, pairs):
    """Closed-form MDE when the pair variance s2 is fixed (plan)."""
    return _zz() * sqrt(s2 / pairs)


# ---------- compare ----------
def paired(ua, ub):
    """(per-unit mean differences B-A over units present on both sides, units only in A, units only in B, matched keys)."""
    both = sorted(set(ua) & set(ub))
    return [sum(ub[k]) / len(ub[k]) - sum(ua[k]) / len(ua[k]) for k in both], sorted(set(ua) - set(ub)), sorted(set(ub) - set(ua)), both


def fmt(x, nd=3):
    return "-" if x is None else f"{x:.{nd}g}"


def side_desc(rows):
    vs = sorted({(r["account"], r["version"]) for r in rows})
    return f"{len(rows)} rows; " + (", ".join(f"{a}:{v}" for a, v in vs[:6]) + (" ..." if len(vs) > 6 else "") if vs else "no rows")


def compare(rows, a, b, account=None, case=None, seed=1, passing_only=False):
    """(lines, verdict). A pure function of `rows`."""
    pa, pb = matcher(a), matcher(b)
    ra, rb = select(rows, pa, account, case), select(rows, pb, account, case)
    out = [f"A = {a}: {side_desc(ra)}", f"B = {b}: {side_desc(rb)}"]
    if any(pa(r) and pb(r) for r in ra):
        raise ValueError(f"--a {a!r} and --b {b!r} select the same rows; use distinct versions or tags")
    ua, ub = units(ra), units(rb)
    d, only_a, only_b, both = paired(ua, ub)
    out.append(f"paired units (case, account): {len(both)}; only in A: {len(only_a)}; only in B: {len(only_b)}")
    if not ra or not rb or not both:
        out += _unpaired(only_a, only_b, ua, ub)
        v = f"not estimable: {'a side has no rows' if not ra or not rb else 'no unit has runs on both sides'}"
        return out + ["", f"verdict: {v}"], v
    sa = sum(sum(ua[k]) for k in both), sum(len(ua[k]) for k in both)
    sb = sum(sum(ub[k]) for k in both), sum(len(ub[k]) for k in both)
    wa, wb = wilson(int(sa[0]), sa[1]), wilson(int(sb[0]), sb[1])
    single = all(len(ua[k]) == 1 and len(ub[k]) == 1 for k in both)
    hdr = ["| metric | A | B | B-A | 95% CI / exact p | paired units |", "|---|---|---|---|---|---|"]
    w = lambda s, ci: f"{s[0] / s[1]:.3f} [{ci[0]:.3f}, {ci[1]:.3f}] n={s[1]}"  # noqa: E731
    if single:
        bb = sum(1 for k in both if ua[k][0] == 0 and ub[k][0] == 1)
        cc = sum(1 for k in both if ua[k][0] == 1 and ub[k][0] == 0)
        p = mcnemar_p(bb, cc)
        verdict = ("B better" if bb > cc else "B worse") if p < ALPHA else "inconclusive"
        how = f"exact McNemar p={p:.4f} (A fail/B pass={bb}, A pass/B fail={cc})"
        row = f"| pass rate | {w(sa, wa)} | {w(sb, wb)} | {sb[0] / sb[1] - sa[0] / sa[1]:+.3f} | {how} | {len(both)} |"
    else:
        ci = boot_ci(d, seed)
        if ci is None:
            verdict, how = f"not estimable: {len(both)} paired units (< {MIN_UNITS})", f"bootstrap needs >= {MIN_UNITS} units"
            row = f"| pass rate | {w(sa, wa)} | {w(sb, wb)} | {sb[0] / sb[1] - sa[0] / sa[1]:+.3f} | {how} | {len(both)} |"
        else:
            verdict = "B better" if ci[1] > 0 else "B worse" if ci[2] < 0 else "inconclusive"
            row = (f"| pass rate | {w(sa, wa)} | {w(sb, wb)} | {ci[0]:+.3f} | [{ci[1]:+.3f}, {ci[2]:+.3f}] "
                   f"bootstrap seed={seed} | {len(both)} |")
    rows_out = [row]
    for name, label in (("cost", "cost $"), ("tokens", "total tokens")):
        g = lambda r, n=name: metric(r, n)  # noqa: E731
        xa, xb = units(ra, g, passing_only), units(rb, g, passing_only)
        dd, _, _, bk = paired(xa, xb)
        ci = boot_ci(dd, seed)
        mean = lambda x: sum(sum(x[k]) / len(x[k]) for k in bk) / len(bk)  # noqa: E731
        if ci is None:
            rows_out.append(f"| {label} | - | - | - | not estimable ({len(bk)} paired units with the metric, need {MIN_UNITS}) | {len(bk)} |")
        else:
            word = "B higher" if ci[1] > 0 else "B lower" if ci[2] < 0 else "inconclusive"
            rows_out.append(f"| {label} | {fmt(mean(xa))} | {fmt(mean(xb))} | {ci[0]:+.3g} | [{ci[1]:+.3g}, {ci[2]:+.3g}] {word} | {len(bk)} |")
    out += ["", f"{'exact test' if single else f'bootstrap: {BOOT} resamples of units'}; unit means weigh equally; "
            f"Wilson intervals pool runs and ignore clustering"] + hdr + rows_out
    differ = [(k, ua[k], ub[k]) for k in both if sum(ua[k]) / len(ua[k]) != sum(ub[k]) / len(ub[k])]
    if differ:
        out += ["", f"units whose pass rate differs ({len(differ)} of {len(both)}), passes/runs A -> B:"]
        out += [f"  {k[0]} [{k[1]}]: {int(sum(x))}/{len(x)} -> {int(sum(y))}/{len(y)}" for k, x, y in differ]
    out += _unpaired(only_a, only_b, ua, ub)
    return out + ["", f"verdict: {verdict}"], verdict


def _unpaired(only_a, only_b, ua, ub):
    out = []
    for tag, ks, u in (("A", only_a, ua), ("B", only_b, ub)):
        if ks:
            out += ["", f"unpaired, only in {tag} ({len(ks)}):"] + [f"  {k[0]} [{k[1]}] runs={len(u[k])}" for k in ks]
    return out


# ---------- passk ----------
def passk(rows, k, version=None, account=None, case=None, seed=1):
    pred = matcher(version)
    u = units(select(rows, pred, account, case))
    out = [f"pass^{k} (unbiased C(s,k)/C(n,k)); rows: {side_desc(select(rows, pred, account, case))}"]
    if version is None:
        out.append("no --version: all non-ablated rows pool, so versions mix")
    if not u:
        return out + ["no rows selected", "overall: not estimable"], None
    est = {}
    out += ["", "| case | account | passes/runs | pass^k |", "|---|---|---|---|"]
    for key in sorted(u):
        s, n = int(sum(u[key])), len(u[key])
        v = passk_unit(s, n, k)
        if v is not None:
            est[key] = v
        out.append(f"| {key[0]} | {key[1]} | {s}/{n} | {'not estimable (n < k)' if v is None else f'{v:.3f}'} |")
    if not est:
        return out + ["", f"overall: not estimable (no unit has n >= {k})"], None
    vals = [est[x] for x in sorted(est)]
    ci = boot_ci(vals, seed)
    overall = sum(vals) / len(vals)
    tail = f"95% bootstrap CI [{ci[1]:.3f}, {ci[2]:.3f}] (seed={seed})" if ci else f"CI not estimable ({len(vals)} units < {MIN_UNITS})"
    return out + ["", f"overall: {overall:.3f} over {len(vals)} estimable of {len(u)} units; {tail}"], overall


# ---------- plan ----------
def observed_discordance(rows, account=None, case=None):
    """Pooled (units, p0, q): adjacent versions (by first ts) of each account, paired on shared units. q = P(a random A run and a
    random B run of the unit disagree), averaged over shared units."""
    rows = [r for r in select(rows, matcher(None), account, case) if isinstance(r.get("ts"), str)]
    by = {}
    for r in rows:
        by.setdefault(r["account"], {}).setdefault(r["version"], []).append(r)
    ps, qs = [], []
    for vers in by.values():
        order = sorted(vers, key=lambda v: min(r["ts"] for r in vers[v]))
        for x, y in zip(order, order[1:]):
            ux, uy = units(vers[x]), units(vers[y])
            for k in set(ux) & set(uy):
                ra, rb = sum(ux[k]) / len(ux[k]), sum(uy[k]) / len(uy[k])
                ps.append(ra)
                qs.append(ra * (1 - rb) + rb * (1 - ra))
    return (len(qs), sum(ps) / len(ps), sum(qs) / len(qs)) if qs else (0, None, None)


def plan(rows, case, account=None, delta=0.10):
    sel = select(rows, matcher(None), account, case)
    cases = len(units(sel))
    out = [f"plan for case ~ {case!r}" + (f", account {account}" if account else "") + f": {cases} units (case, account) with history"]
    n, p0, q = observed_discordance(rows, account, case)
    if cases == 0 or n < MIN_UNITS:
        return out + [f"not estimable: {n} units shared by two adjacent versions of one account (need {MIN_UNITS}); "
                      "use `power` with an assumed --rho instead"], None
    out.append(f"observed: baseline pass rate {p0:.3f}, discordance q={q:.3f} over {n} shared units (adjacent versions pooled)")
    if q == 0:
        return out + ["q=0: no run ever disagreed across versions; nothing to size a repeat count on (not estimable)"], None
    if p0 + delta > 1:
        return out + [f"delta {delta} unreachable from baseline {p0:.3f}"], None
    pairs = _zz() ** 2 * q / delta ** 2
    rec = max(1, math.ceil(pairs / cases - 1e-9))
    out += [f"recommend: --repeat {rec} (to detect delta={delta:g} with 80% power over {cases} units; s2 := q)",
            "", "| --repeat | min detectable effect |", "|---|---|"]
    out += [f"| {r} | {mde_pairs(q, cases * r):.3f} |" for r in sorted({1, 3, 5, rec})]
    if pairs * q < 10:
        out.append("warning: fewer than ~10 expected discordant pairs; the normal approximation is rough here")
    out.append("assumes the same effect in every unit; real power is lower when effects differ (see --help)")
    return out, rec


# ---------- bands ----------
BAND_RUNS = 40  # default window: saturation (Wilson lower bound > 0.90) needs >= 35 straight passes, so a smaller default could never reach it
SAT_LO, SAT_MIN = 0.90, 8
DEC_MIN = 5  # decision: 0.30 <= pass rate <= 0.80 with at least 5 runs (integer arithmetic, no float edge)
SUS_MIN = 5  # suspect: pass rate < 0.10 with at least 5 runs, or an open grader fault


def classify(s, n, fault=False):
    """(band, reason) for s passes in n runs. Order: open fault -> suspect; Wilson lower bound > 0.90 with n >= 8 -> saturated;
    n >= 5 and 0.30 <= s/n <= 0.80 -> decision; n >= 5 and s/n < 0.10 -> suspect; everything else -> unknown (too few runs, or a rate that
    falls between the bands: 0.10-0.30, above 0.80 without a Wilson bound over 0.90)."""
    if fault:
        return "suspect", "open grader fault"
    if n >= SAT_MIN:
        lo = wilson(s, n)[0]
        if lo > SAT_LO:
            return "saturated", f"Wilson lower bound {lo:.3f} > {SAT_LO:.2f} with n={n}"
    if n >= DEC_MIN:
        if 10 * s >= 3 * n and 5 * s <= 4 * n:
            return "decision", f"pass rate {s / n:.2f} in [0.30, 0.80] with n={n}"
        if 10 * s < n:
            return "suspect", f"pass rate {s / n:.2f} < 0.10 with n={n}"
        if 5 * s > 4 * n:
            return "unknown", f"pass rate {s / n:.2f} with n={n}: Wilson lower bound {wilson(s, n)[0]:.2f} is not above {SAT_LO:.2f} yet"
        return "unknown", f"pass rate {s / n:.2f} with n={n} falls between 0.10 and 0.30, outside every band"
    return "unknown", f"only {n} runs (need {DEC_MIN} for decision or suspect, {SAT_MIN} for saturated)"


def bands(rows, runs=BAND_RUNS, faults=(), account=None, case=None):
    """[{case, account, n, passed, rate, wilson_lo, band, reason}] sorted by (case, account), from each unit's last `runs` non-ablated
    runs (row order, stable by ts). `faults`: case ids with an open grader fault (always `suspect`). A pure function of its inputs."""
    if runs < 1:
        raise ValueError("--runs must be >= 1")
    by = {}
    for r in sorted(select(rows, matcher(None), account, case), key=lambda r: str(r.get("ts", ""))):
        if isinstance(r.get("case"), str) and isinstance(r.get("account"), str) and isinstance(r.get("ok"), bool):  # a malformed row is skipped, never a crash
            by.setdefault((r["case"], r["account"]), []).append(r["ok"])
    out = []
    for (c, a), oks in sorted(by.items()):
        oks = oks[-runs:]
        s, n = sum(oks), len(oks)
        band, why = classify(s, n, c in set(faults))
        out.append({"case": c, "account": a, "n": n, "passed": s, "rate": round(s / n, 4), "wilson_lo": round(wilson(s, n)[0], 4),
                    "band": band, "reason": why})
    return out


def bands_lines(units):
    count = {}
    for u in units:
        count[u["band"]] = count.get(u["band"], 0) + 1
    out = [f"bands over {len(units)} units: " + ", ".join(f"{b}={count.get(b, 0)}" for b in ("saturated", "decision", "suspect", "unknown")), "",
           "| case | account | passes/runs | rate | Wilson lo | band | why |", "|---|---|---|---|---|---|---|"]
    return out + [f"| {u['case']} | {u['account']} | {u['passed']}/{u['n']} | {u['rate']:.2f} | {u['wilson_lo']:.2f} | {u['band']} | {u['reason']} |" for u in units]


# ---------- cli ----------
def main(argv=None, rows=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--history", help="history file to read (default: the one ledger.py uses)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("compare")
    c.add_argument("--a", required=True)
    c.add_argument("--b", required=True)
    c.add_argument("--cost-passing-only", action="store_true")
    k = sub.add_parser("passk")
    k.add_argument("--k", type=int, required=True)
    k.add_argument("--version")
    pw = sub.add_parser("power")
    pw.add_argument("--p0", type=float, required=True)
    pw.add_argument("--cases", type=int, required=True)
    pw.add_argument("--delta", type=float)
    pw.add_argument("--repeats", type=int)
    pw.add_argument("--rho", type=float, default=0.5)
    pl = sub.add_parser("plan")
    pl.add_argument("--case", required=True)
    pl.add_argument("--delta", type=float, default=0.10)
    bd = sub.add_parser("bands")
    bd.add_argument("--runs", type=int, default=BAND_RUNS)
    bd.add_argument("--json", action="store_true")
    bd.add_argument("--faults", help="grader fault ledger (default: results/grader_faults.jsonl)")
    bd.add_argument("--account")
    bd.add_argument("--case")
    for p in (c, k, pl):
        p.add_argument("--account")
    for p in (c, k):
        p.add_argument("--case")
        p.add_argument("--seed", type=int, default=1)
    a = ap.parse_args(argv)
    try:
        if a.cmd == "power":
            if (a.delta is None) == (a.repeats is None):
                ap.error("give exactly one of --delta (repeats needed) or --repeats (minimum detectable effect)")
            if a.delta is not None:
                if a.delta == 0:
                    ap.error("--delta must be non-zero")
                r = repeats_needed(a.p0, a.delta, a.cases, a.rho)
                s2 = pair_var(a.p0, abs(a.delta), a.rho)
                print(f"need --repeat {r} for 80% power, alpha 0.05 two-sided: p0={a.p0}, delta={a.delta}, cases={a.cases}, rho={a.rho} (rho assumed)")
                if (a.cases * r) * s2 < 10:
                    print("warning: fewer than ~10 expected discordant pairs; the normal approximation is rough here")
            else:
                d = mde(a.p0, a.repeats, a.cases, a.rho)
                print(f"minimum detectable effect with --repeat {a.repeats}, cases={a.cases}, p0={a.p0}, rho={a.rho} (rho assumed): "
                      + (f"{d:.4f}" if d is not None else f"not estimable (no delta up to {1 - a.p0:.2f} reaches 80% power)"))
            return 0
        if a.cmd == "passk" and a.k < 1:
            ap.error("--k must be >= 1")
        if rows is None:
            rows, bad = load(a.history)
            if bad:
                print(f"note: skipped {bad} malformed history line(s)", file=sys.stderr)
        if a.cmd == "compare":
            lines, _ = compare(rows, a.a, a.b, a.account, a.case, a.seed, a.cost_passing_only)
        elif a.cmd == "passk":
            lines, _ = passk(rows, a.k, a.version, a.account, a.case, a.seed)
        elif a.cmd == "bands":
            import lifecycle
            units_ = bands(rows, a.runs, lifecycle.open_fault_cases(a.faults), a.account, a.case)
            lines = [json.dumps(units_, indent=1)] if a.json else bands_lines(units_)
        else:
            lines, _ = plan(rows, a.case, a.account, a.delta)
        print("\n".join(lines))
        return 0
    except ValueError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
