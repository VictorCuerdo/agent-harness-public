#!/usr/bin/env python3
"""FOAR and CPT from labels.jsonl, per account / project / request type -> metrics.jsonl + baseline.md.

Task = NEW_TASK turn (or the first turn of a session) up to the next NEW_TASK in the same session.
FOAR (first-output acceptance rate) = tasks whose first decisive follow-up (APPROVE, APPROVE_PARTIAL, REJECT, CORRECT)
  is APPROVE, or that end in a new task, over tasks with an observable verdict. Tasks that simply end the session with no
  follow-up are `open_end`: excluded from FOAR (foar_incl_open counts them as accepted).
CPT = CORRECT labels per task. Also: status checks, approvals and answers per task, unnecessary-question rate
  (CORRECT/unnecessary_question per task). Rows for the same date are replaced, so reruns are idempotent.

Outcome metric: weekly correction rate per account = CORRECT turns / labelled user turns per ISO week (scope "week" rows in
metrics.jsonl, a table in baseline.md, last weeks in the weekly digest). Improvement of the labelling loop is judged by this, not by kappa.
(Repeated-request rate is not computed: labels carry no turn text; add a text-similarity pass when the correction rate is not enough.)

  metrics.py [--account a] | --selftest
"""
import argparse
import datetime as dt
import json
import sys
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import umlib  # noqa: E402

DECISIVE = {"APPROVE", "APPROVE_PARTIAL", "REJECT", "CORRECT"}


def tasks_of(rows):
    by = defaultdict(list)
    for r in rows:
        by[r["s"]].append(r)
    out = []
    for s, turns in by.items():
        turns.sort(key=lambda r: r["t"])
        cur = None
        for r in turns:
            if r["label"] == "NEW_TASK" or cur is None:
                if cur:
                    cur["ended_by_new_task"] = True
                    out.append(cur)
                cur = {"s": s, "proj": r["proj"], "rt": (r.get("rt") if r["label"] == "NEW_TASK" else None) or "other",
                       "labels": [], "subs": [], "ended_by_new_task": False}
                continue
            cur["labels"].append(r["label"])
            if r["label"] == "CORRECT":
                cur["subs"].append(r.get("sub"))
        if cur:
            out.append(cur)
    return out


def verdict(t):
    for lab in t["labels"]:
        if lab in DECISIVE:
            return lab == "APPROVE"
    return True if t["ended_by_new_task"] else None  # None = open_end


def agg(ts):
    n = len(ts)
    if not n:
        return None
    v = [verdict(t) for t in ts]
    obs = [x for x in v if x is not None]
    cnt = lambda lab: sum(t["labels"].count(lab) for t in ts)  # noqa: E731
    corrections = cnt("CORRECT")
    return {"tasks": n, "turns": sum(len(t["labels"]) + 1 for t in ts),
            "foar": round(sum(obs) / len(obs), 3) if obs else None, "foar_n": len(obs),
            "foar_incl_open": round((sum(obs) + v.count(None)) / n, 3), "open_end": v.count(None),
            "cpt": round(corrections / n, 3), "corrections": corrections,
            "status_checks_per_task": round(cnt("STATUS_CHECK") / n, 3),
            "approvals_per_task": round((cnt("APPROVE") + cnt("APPROVE_PARTIAL")) / n, 3),
            "answers_per_task": round(cnt("ANSWER") / n, 3),
            "unnecessary_question_rate": round(sum(s.count("unnecessary_question") for s in (t["subs"] for t in ts)) / n, 3)}


def weekly(rows):
    """[(ISO week, user turns, CORRECT turns, rate)] in week order, from label rows with a timestamp."""
    by = {}
    for r in rows:
        try:
            y, w, _ = dt.datetime.fromisoformat(r["ts"].replace("Z", "+00:00")).isocalendar()
        except (KeyError, AttributeError, ValueError):
            continue
        c = by.setdefault(f"{y}-W{w:02d}", [0, 0])
        c[0] += 1
        c[1] += r["label"] == "CORRECT"
    return [(k, n, c, round(c / n, 3)) for k, (n, c) in sorted(by.items())]


def groups(ts):
    g = {("all", "all"): ts}
    for t in ts:
        g.setdefault(("project", t["proj"]), []).append(t)
        g.setdefault(("request_type", t["rt"]), []).append(t)
    return g


def fmt(x):
    return "-" if x is None else str(x)


def run(acct):
    d = umlib.DATA[acct]
    rows = umlib.read_jsonl(d / "labels.jsonl")
    if not rows:
        print(f"{acct}: no labels")
        return None
    ts = tasks_of(rows)
    date = umlib.today()
    new = [dict(date=date, account=acct, scope=k[0], key=k[1], **a) for k, v in sorted(groups(ts).items()) if (a := agg(v))]
    new += [{"date": date, "account": acct, "scope": "week", "key": k, "user_turns": n, "corrections": c, "correction_rate": rate}
            for k, n, c, rate in weekly(rows)]
    old = [r for r in umlib.read_jsonl(d / "metrics.jsonl") if r.get("date") != date]
    umlib.write_if_changed(d / "metrics.jsonl", umlib.jsonl_text(old + new))
    dist = defaultdict(int)
    for r in rows:
        dist[r["label"]] += 1
    lines = [f"# Baseline FOAR / CPT, {acct} account ({date})", "",
             f"Labelled turns: {len(rows)} (pass-1 model {rows[0].get('model')}; labeller not yet human-validated). Tasks: {len(ts)}.", "",
             "Label distribution: " + ", ".join(f"{k} {v}" for k, v in sorted(dist.items(), key=lambda x: -x[1])), "",
             "FOAR excludes `open_end` tasks (no follow-up in the session). CPT = CORRECT turns per task.", ""]
    lines += ["## weekly correction rate (CORRECT turns / labelled user turns)", "", "| week | user turns | corrections | rate |", "|---|---|---|---|"]
    lines += [f"| {k} | {n} | {c} | {rate} |" for k, n, c, rate in weekly(rows)] + [""]
    for scope in ("all", "request_type", "project"):
        lines += [f"## {scope}", "", "| key | tasks | FOAR | n | FOAR incl. open | CPT | status/task | approvals/task | unnecessary-q/task |",
                  "|---|---|---|---|---|---|---|---|---|"]
        for r in new:
            if r["scope"] == scope:
                lines.append(f"| {r['key']} | {r['tasks']} | {fmt(r['foar'])} | {r['foar_n']} | {r['foar_incl_open']} | {r['cpt']} | "
                             f"{r['status_checks_per_task']} | {r['approvals_per_task']} | {r['unnecessary_question_rate']} |")
        lines.append("")
    umlib.write_if_changed(d / "baseline.md", "\n".join(lines))
    allr = next(r for r in new if r["scope"] == "all")
    wk = weekly(rows)[-4:]
    print(f"{acct}: correction rate by week: " + ", ".join(f"{k} {c}/{n}={rate}" for k, n, c, rate in wk))
    print(f"{acct}: tasks {allr['tasks']}, FOAR {allr['foar']} (n={allr['foar_n']}; incl. open {allr['foar_incl_open']}), CPT {allr['cpt']}, "
          f"status/task {allr['status_checks_per_task']}, unnecessary-q/task {allr['unnecessary_question_rate']}")
    return allr


def _selftest():
    rows = [{"ts": "2026-11-16T10:00:00Z", "label": "CORRECT"}, {"ts": "2026-11-17T10:00:00.5Z", "label": "APPROVE"}, {"ts": "2026-11-18T10:00:00Z", "label": "STEER"},
            {"ts": "2026-11-23T10:00:00Z", "label": "CORRECT"}, {"label": "CORRECT"}]
    got = weekly(rows)
    ok = [("weekly: ISO weeks, rate = CORRECT / turns, rows without ts skipped", got == [("2026-W47", 3, 1, 0.333), ("2026-W48", 1, 1, 1.0)])]
    for n, g in ok:
        print(("PASS " if g else "FAIL ") + n)
    return all(g for _, g in ok)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--account", choices=umlib.ACCOUNTS)
    ap.add_argument("--selftest", action="store_true")
    a = ap.parse_args()
    if a.selftest:
        sys.exit(0 if _selftest() else 1)
    for acct in [a.account] if a.account else umlib.ACCOUNTS:
        run(acct)


if __name__ == "__main__":
    main()
