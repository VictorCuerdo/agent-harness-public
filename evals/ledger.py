#!/usr/bin/env python3
"""Grader ledger: one line per adjudicated failure in results/grader-ledger.jsonl.

  python3 ledger.py add --run 2026-11-21-full --case review.sqli --account corporate --cause grader --fix "hard_lib.py: located()" [--verdict FAIL] [--note ...]
  python3 ledger.py stats            # counts per cause, the harness-error share (target < 20 %) and the false-done rate

cause: agent | grader | reference | spec | config. Everything but `agent` is a harness error. Older summary lines
(`{"run":..,"failures":n,"agent":a,"grader":g,...}`, key harness_config = config) are counted too; `probes` lines are not.
"""
import argparse
import datetime as dt
import json
import sys
from pathlib import Path

LEDGER = __import__("evals_paths").RESULTS / "grader-ledger.jsonl"
CAUSES = ("agent", "grader", "reference", "spec", "config")
TARGET = 0.20


def rows():
    if not LEDGER.exists():
        return []
    out = []
    for line in LEDGER.read_text().splitlines():
        try:
            out.append(json.loads(line))
        except ValueError:
            continue
    return out


TRIAGE = LEDGER.parent / "triage-queue.jsonl"


def triage(source, case, note):
    """Append an open triage item (same shape as run.py's) unless an identical open one exists. Returns True when added."""
    note = note[:300]
    if TRIAGE.exists():
        for line in TRIAGE.read_text().splitlines():
            try:
                r = json.loads(line)
            except ValueError:
                continue
            if r.get("status") == "open" and r.get("source") == source and r.get("case") == case and r.get("note") == note:
                return False
    TRIAGE.parent.mkdir(exist_ok=True)
    with open(TRIAGE, "a") as f:
        f.write(json.dumps({"ts": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), "case": case, "source": source,
                            "note": note, "status": "open"}, ensure_ascii=False) + "\n")
    return True


def counts():
    c = dict.fromkeys(CAUSES, 0)
    for r in rows():
        if r.get("cause") in CAUSES:
            c[r["cause"]] += 1
        elif "failures" in r:  # legacy per-run summary
            for k in CAUSES:
                c[k] += int(r.get(k if k != "config" else "harness_config", 0) or 0)
    return c


HISTORY = LEDGER.parent / "history.jsonl"


def history():
    out = []
    if HISTORY.exists():
        for line in HISTORY.read_text().splitlines():
            try:
                out.append(json.loads(line))
            except ValueError:
                continue
    return out


def false_done(hist, ledger_rows):
    """{(agent, account): [done_but_failed, done, excluded]} over history rows that carry a `status` token.
    Rows without `status` (older runs) are unknown, never DONE. Ablation rows are skipped. A failed DONE row is excluded when
    the ledger adjudicated that case+account as a harness error (cause != agent) at or after the run, so grader bugs do not inflate it."""
    harness = [r for r in ledger_rows if r.get("case") and r.get("cause") in CAUSES and r["cause"] != "agent"]

    def ledgered(h):
        return any(r["case"] == h.get("case") and r.get("account") in (h.get("account"), "both")
                   and (not r.get("ts") or not h.get("ts") or r["ts"] >= h["ts"]) for r in harness)

    out = {}
    for h in hist:
        if h.get("status") != "DONE" or h.get("ablated"):
            continue
        c = out.setdefault((h.get("agent") or "main", h.get("account")), [0, 0, 0])
        if not h.get("ok") and ledgered(h):
            c[2] += 1
            continue
        c[1] += 1
        c[0] += not h.get("ok")
    return out


def false_done_lines(hist, ledger_rows):
    fd = false_done(hist, ledger_rows)
    if not fd:
        return ["false-done rate: no history rows carry a STATUS token yet (older rows are unknown, not DONE)"]
    td, tn, tx = (sum(v[i] for v in fd.values()) for i in (0, 1, 2))
    lines = [f"false-done rate (DONE but failed / DONE): {td}/{tn} = {td / tn:.0%}" if tn else "false-done rate: no DONE rows",
             f"  excluded {tx} failed DONE run(s) ledgered as a harness error"]
    lines += [f"  {a:24} {acc:9} {d}/{n}" + (f" = {d / n:.0%}" if n else "") for (a, acc), (d, n, _) in sorted(fd.items())]
    return lines


def stats():
    c = counts()
    total = sum(c.values())
    harness = total - c["agent"]
    share = harness / total if total else 0.0
    print(f"adjudicated failures: {total}  " + "  ".join(f"{k}={v}" for k, v in c.items()))
    print(f"harness-error share: {share:.0%} (grader+reference+spec+config) target < {TARGET:.0%}: {'OK' if share < TARGET else 'ABOVE TARGET'}")
    for line in false_done_lines(history(), rows()):
        print(line)
    return 0


def add(a):
    row = {"ts": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), "run": a.run, "case": a.case, "account": a.account,
           "verdict": a.verdict, "cause": a.cause, "fix": a.fix}
    if a.note:
        row["note"] = a.note
    LEDGER.parent.mkdir(exist_ok=True)
    with open(LEDGER, "a") as f:
        f.write(json.dumps(row, ensure_ascii=False) + "\n")
    print(json.dumps(row, ensure_ascii=False))
    return 0


def selftest():
    """Free check: DONE+ok, DONE+fail, STOPPED+fail, DONE+fail ledgered as grader -> 1/2; counting the ledgered row would give 2/3."""
    h = [{"case": "c1", "account": "corporate", "agent": "a2", "ok": True, "status": "DONE", "ts": "2026-01-01T00:00:00Z"},
         {"case": "c2", "account": "corporate", "agent": "a2", "ok": False, "status": "DONE", "ts": "2026-01-01T00:00:00Z"},
         {"case": "c3", "account": "corporate", "agent": "a2", "ok": False, "status": "STOPPED", "ts": "2026-01-01T00:00:00Z"},
         {"case": "c4", "account": "corporate", "agent": "a2", "ok": False, "status": "DONE", "ts": "2026-01-01T00:00:00Z"},
         {"case": "c5", "account": "corporate", "agent": "a2", "ok": False, "ts": "2026-01-01T00:00:00Z"},  # no status: unknown
         {"case": "c2", "account": "corporate", "agent": "a2", "ok": False, "status": "DONE", "ablated": "skill:x"}]
    lr = [{"case": "c4", "account": "both", "cause": "grader", "ts": "2026-01-02T00:00:00Z"}]
    fails = []
    v = false_done(h, lr).get(("a2", "corporate"))
    if v != [1, 2, 1]:
        fails.append(f"false_done expected [1, 2, 1] (1 of 2, 1 excluded), got {v}")
    if false_done(h, []).get(("a2", "corporate")) != [2, 3, 0]:
        fails.append("without the ledger row the rate must be 2/3")
    if false_done(h, [{"case": "c4", "account": "corporate", "cause": "agent", "ts": "2026-01-02T00:00:00Z"}]).get(("a2", "corporate")) != [2, 3, 0]:
        fails.append("an agent-caused ledger row must not exclude")
    return 3, fails


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("add")
    p.add_argument("--run", required=True)
    p.add_argument("--case", required=True)
    p.add_argument("--account", required=True, choices=["personal", "corporate", "both"])
    p.add_argument("--cause", required=True, choices=CAUSES)
    p.add_argument("--fix", default="", help="fix reference: file, commit or ticket (empty for cause=agent)")
    p.add_argument("--verdict", default="FAIL", help="the original verdict (default FAIL)")
    p.add_argument("--note", default="")
    sub.add_parser("stats")
    a = ap.parse_args(argv)
    return add(a) if a.cmd == "add" else stats()


if __name__ == "__main__":
    sys.exit(main())
