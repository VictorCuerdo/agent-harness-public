#!/usr/bin/env python3
"""Regression split: which cases of a run changed against the previous config version of their account. Stdlib, free.

  python3 regressions.py --replay      replay results/history.jsonl run by run and print every REGRESSED transition,
                                       matched against per-case entries of results/grader-ledger.jsonl
  (run.py calls split() after the family table of a normal run; ablation and seat-override runs skip it)

For each (case, account) of the run, the PREVIOUS side is the newest earlier, non-ablated version hash of that account
with rows for that case (its last 3 runs). Classes:
  REGRESSED      previous passed >= 2 of its last 3 (or 1/1), now failing in the majority of this run's repeats
  FIXED          the reverse
  STILL FAILING  failing on both sides
A transition backed by one run on either side is marked "weak". Advisory only: no verdict or exit code changes.
Idea: GUARD's Analyze stage (arXiv 2611.23476), "regressed" vs "unsolved"; see research note dair-ai-x-post.md.
"""
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
HISTORY = __import__("evals_paths").RESULTS / "history.jsonl"
LEDGER = __import__("evals_paths").RESULTS / "grader-ledger.jsonl"


def _rows(path):
    out = []
    for line in Path(path).read_text().splitlines() if Path(path).exists() else []:
        try:
            r = json.loads(line)
        except ValueError:
            continue
        if isinstance(r, dict):
            out.append(r)
    return out


def _passing(rs):
    return sum(bool(r.get("ok")) for r in rs)


def split(history, run_rows):
    """history: rows written before this run; run_rows: this run's rows. -> [(class, case, account, prev 'k/n', now 'k/n', weak)]."""
    now = {}
    for r in run_rows:
        if r.get("ablated") or r.get("seat_override"):
            continue
        now.setdefault((r["case"], r["account"]), []).append(r)
    out = []
    for (case, acct), rs in sorted(now.items()):
        ver = rs[0].get("version")
        prior = [h for h in history if h.get("case") == case and h.get("account") == acct and not h.get("ablated")
                 and not h.get("seat_override") and h.get("version") and h.get("version") != ver]
        if not prior:
            continue
        pv = prior[-1]["version"]  # newest earlier, different version (history is append-only, so file order is time order)
        prev = [h for h in prior if h["version"] == pv][-3:]
        pk, nk = _passing(prev), _passing(rs)
        prev_ok = pk * 2 > len(prev) if len(prev) > 1 else pk == 1
        now_ok = nk * 2 > len(rs)
        cls = ("REGRESSED" if prev_ok and not now_ok else "FIXED" if not prev_ok and now_ok
               else "STILL FAILING" if not prev_ok and not now_ok else None)
        if cls:
            out.append((cls, case, acct, f"{pk}/{len(prev)}", f"{nk}/{len(rs)}", len(prev) == 1 or len(rs) == 1))
    return out


def lines(items):
    if not items:
        return []
    out = ["", "## Changes vs previous config version (advisory)", "", "| class | case | account | previous | now | |", "|---|---|---|---|---|---|"]
    order = {"REGRESSED": 0, "FIXED": 1, "STILL FAILING": 2}
    for cls, case, acct, p, n, weak in sorted(items, key=lambda x: (order[x[0]], x[1], x[2])):
        out.append(f"| {cls} | {case} | {acct} | {p} | {n} | {'weak (one run)' if weak else ''} |")
    return out


def replay(history, ledger):
    """Every run (rows sharing a ts) replayed against the rows before it. -> list of REGRESSED items with ledger matches."""
    runs, order = {}, []
    for i, r in enumerate(history):
        if r.get("ts") not in runs:
            runs[r.get("ts")] = []
            order.append(r.get("ts"))
        runs[r.get("ts")].append(i)
    per_case = [e for e in ledger if e.get("case")]
    found = []
    for ts in order:
        first = runs[ts][0]
        rows = [history[i] for i in runs[ts]]
        for cls, case, acct, p, n, weak in split(history[:first], rows):
            if cls != "REGRESSED":
                continue
            hits = [e for e in per_case if e["case"] == case and e.get("account") in (acct, "both") and str(e.get("ts", "")) >= str(ts)]
            run_pass = f"{_passing(rows)}/{len(rows)}"
            found.append({"run": ts, "case": case, "account": acct, "prev": p, "now": n, "weak": weak, "run_pass": run_pass,
                          "ledger": [f"{e.get('cause')}: {e.get('fix', '')[:70]}" for e in hits]})
    return found


def selftest():
    fails = []
    h = lambda case, ok, v="A", acct="corporate", **k: {"case": case, "account": acct, "ok": ok, "version": v, **k}  # noqa: E731
    hist = [h("c1", True), h("c1", True), h("c1", False), h("c2", False), h("c2", False), h("c3", True), h("c4", False),
            h("c5", True, ablated="skill:x"), h("c6", True, acct="personal")]
    got = {x[1]: x for x in split(hist, [h("c1", False, "B"), h("c1", False, "B"), h("c2", False, "B"), h("c3", False, "B"),
                                         h("c4", True, "B"), h("c5", False, "B"), h("c6", False, "B"), h("c7", False, "B")])}
    want = {"c1": ("REGRESSED", False), "c2": ("STILL FAILING", True), "c3": ("REGRESSED", True), "c4": ("FIXED", True)}
    for c, (cls, weak) in want.items():
        if c not in got or got[c][0] != cls or got[c][5] != weak:
            fails.append(f"regressions split {c}: expected {cls} weak={weak}, got {got.get(c)}")
    for c in ("c5", "c6", "c7"):  # ablated-only previous side, other account, no history: not classified
        if c in got:
            fails.append(f"regressions split {c} must not be classified: {got[c]}")
    if split(hist, [h("c1", False, "A")]):
        fails.append("same version must not be compared with itself")
    if split(hist, [h("c1", False, "B", ablated="skill:x")]):
        fails.append("ablated run rows must be skipped")
    if not lines([("REGRESSED", "c", "corporate", "2/3", "0/1", True)])[-1].startswith("| REGRESSED | c | corporate | 2/3 | 0/1 | weak"):
        fails.append("report line format wrong")
    return 9, fails


if __name__ == "__main__":
    if "--replay" in sys.argv:
        F = replay(_rows(HISTORY), _rows(LEDGER))
        for f in F:
            print(json.dumps(f, ensure_ascii=False))
        print(f"{len(F)} REGRESSED transitions; {sum(bool(f['ledger']) for f in F)} with a later per-case ledger entry; "
              f"{sum(not f['weak'] for f in F)} not weak")
    else:
        n, f = selftest()
        print("PASS" if not f else "\n".join(f), f"({n} checks)")
