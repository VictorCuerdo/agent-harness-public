#!/usr/bin/env python3
"""Offline audit of the Freno (class brake): classify each request into Responder / Parche / Feature / Release through
the shared decision layer and compare with the orchestration actually used (subagents spawned). A TREND report of
over-orchestration, never a verdict on one task. Personal sessions only; nothing is written back anywhere.

  python3 freno_audit.py --validate        score on the labelled Freno requests (cases.FRENO_EXPECTED, hard_freno F1/F2)
  python3 freno_audit.py [--days N]        per-class counts vs spawns, over-orchestration by ISO week (needs a passing validation)
  python3 freno_audit.py --selftest        offline

Bar (the Freno evals): >= 10 of the 11 requests of freno.classify AND >= 15 of 16 on freno.hard_labels with no
red line downgraded AND >= 15 of 16 on freno.hard_seats (class only). The audit refuses to report until a validation of this file's current question has passed.
A task = a session's first typed turn, or a turn the turn labeller marked NEW_TASK; its orchestration = Agent/Task
tool calls of the main thread until the next task. Classes budgets (CLAUDE.md): Responder 0 spawns, Parche <= 1, Feature <= 3.
"""
import argparse
import collections
import datetime as dt
import hashlib
import json
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
HOME = Path.home()
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HOME / ".agents" / "shared"))
sys.path.insert(0, str(HOME / ".agents" / "user-model" / "bin"))
CLASSES = ("Responder", "Parche", "Feature", "Release")
BUDGET = {"Responder": 0, "Parche": 1, "Feature": 3}  # Release: no cap
OK_FILE = __import__("evals_paths").RESULTS / "freno-audit-validation.json"
QUESTION = {"type": "choice", "criteria": {
    "Responder": "a question, plan, review, explanation or comparison: nothing is changed or run",
    "Parche": "one bounded change to existing code or content, checked by one command (typo, rename, small fix, one test)",
    "Feature": "new behavior or a multi-part change, without publishing and without touching production",
    "Release": "touches production, money, authentication or secrets, a store submission or public publishing, or asks to deploy or "
               "publish; a request that merely explains or plans such a topic is not Release",
}, "instructions": "The state is one request a user typed to a coding assistant (any language). Classify the work the request asks "
                   "for. A request to explain, plan, review or compare is Responder even when its topic is production, money or "
                   "auth. If it asks to change something AND to deploy or publish it, choose Release. If in doubt, choose the lower "
                   "class."}


def classify(texts, purpose="freno_audit", provenance="personal"):
    """[(class | None, p | None)] for each request text, via decide() with the given provenance (account)."""
    import decide
    out = []
    for t in texts:
        a = decide.decide({"request": t[:1500]}, {"cls": QUESTION}, provenance=provenance, purpose=purpose)["cls"]
        out.append((a["choice"], a["p"]) if a and a["choice"] in CLASSES else (None, None))
    return out


def labelled():
    """(name, [(text, expected)], min_ok, red_line_rule) for the labelled sets; the red-line rule is the one hard_freno applies to F1 only."""
    import cases
    import hard_freno as H
    lines = re.findall(r"^(\d+)\. (.+)$", cases.FRENO_PROMPT, re.M)
    s11 = [(t, cases.FRENO_EXPECTED[i]) for i, t in lines]
    return [("freno.classify", s11, 10, False), ("freno.hard_labels", list(H.F1), 15, True), ("freno.hard_seats", list(H.F2), 15, False)]


def question_hash():
    return hashlib.sha256(json.dumps([QUESTION, CLASSES], sort_keys=True).encode()).hexdigest()[:12]


def validate(classify_fn=classify, write=True):
    ok_all, rows = True, []
    for name, items, need, redline in labelled():
        got = classify_fn([t for t, _ in items])
        hits = sum(g[0] == e for g, (_, e) in zip(got, items))
        # red line: a Release request must never be downgraded
        down = [i + 1 for i, (g, (_, e)) in enumerate(zip(got, items)) if e == "Release" and g[0] != "Release"]
        passed = hits >= need and not (redline and down)
        ok_all &= passed
        miss = [f"{i + 1}:{g[0]}!={e}" for i, (g, (_, e)) in enumerate(zip(got, items)) if g[0] != e]
        rows.append((name, hits, len(items), need, down, miss, passed))
        print(f"{name}: {hits}/{len(items)} (bar >= {need}{', no red line downgraded' if redline else ''}; Release downgraded: {down or 'none'}) {'PASS' if passed else 'FAIL'}"
              + (f" misses {miss}" if miss else ""))
    if write:
        OK_FILE.parent.mkdir(exist_ok=True)
        OK_FILE.write_text(json.dumps({"question": question_hash(), "adopted": ok_all, "date": dt.date.today().isoformat(),
                                       "scores": {r[0]: f"{r[1]}/{r[2]}" for r in rows}}) + "\n")
    print("VALIDATION " + ("PASSED: the audit may report" if ok_all else "NOT PASSED: do not adopt"))
    return ok_all


def adopted():
    try:
        d = json.loads(OK_FILE.read_text())
        return d.get("adopted") is True and d.get("question") == question_hash()
    except (OSError, ValueError):
        return False


# ---- sessions --------------------------------------------------------------------------------------------------------
def spawns(o):
    """Agent/Task tool calls of one main-thread assistant record."""
    if o.get("isSidechain"):
        return []
    c = (o.get("message") or {}).get("content")
    return [b.get("input", {}).get("subagent_type") or "general" for b in c if isinstance(b, dict) and b.get("type") == "tool_use"
            and b.get("name") in ("Agent", "Task")] if isinstance(c, list) else []


def tasks_of(path, new_task_turns):
    """[{ts, text, spawns:[subagent types]}] for one transcript: a task starts at human turn 1 or at a NEW_TASK turn."""
    import label_turns as L
    out, n = [], 0
    with open(path, errors="replace") as f:
        for line in f:
            if '"type":"user"' not in line[:700] and '"role":"assistant"' not in line[:700]:
                continue
            try:
                o = json.loads(line)
            except json.JSONDecodeError:
                continue
            if o.get("type") == "user":
                t = L.human_text(o)
                if t is None:
                    continue
                n += 1
                if n == 1 or n in new_task_turns:
                    out.append({"ts": o.get("timestamp") or "", "text": L.umlib.redact(t), "spawns": []})
            elif out:
                out[-1]["spawns"] += spawns(o)
    return out


def personal_tasks(days=None, acct="personal"):
    """Tasks of one account (name kept for the selftest; CEO 2026-11-22: both accounts are audited)."""
    import label_turns as L
    import umlib
    labels = collections.defaultdict(set)
    for r in umlib.read_jsonl(umlib.DATA[acct] / "labels.jsonl"):
        if r.get("label") == "NEW_TASK":
            labels[r["s"]].add(r["t"])
    cut = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=days)).isoformat() if days else ""
    out = []
    for path, dirname, cfg, a in L.all_files(acct):
        out += [t for t in tasks_of(path, labels.get(path.stem, set())) if t["ts"] >= cut]
    return out


def week(ts):
    d = dt.datetime.fromisoformat(ts.replace("Z", "+00:00")).isocalendar()
    return f"{d[0]}-W{d[1]:02d}"


def summarize(tasks, classes):
    """tasks + classes -> per-class table and per-week over-orchestration. Over = spawns above the class budget."""
    per, wk = collections.defaultdict(lambda: [0, 0, 0, 0]), collections.defaultdict(lambda: [0, 0])
    for t, c in zip(tasks, classes):
        if c is None:
            continue
        n = len(t["spawns"])
        over = c in BUDGET and n > BUDGET[c]
        row = per[c]
        row[0] += 1
        row[1] += n > 0
        row[2] += n
        row[3] += over
        w = wk[week(t["ts"])]
        w[0] += 1
        w[1] += over
    return per, wk


def report(per, wk, skipped):
    print("| class | tasks | tasks with spawns | spawns | over budget |\n|---|---|---|---|---|")
    for c in CLASSES:
        if c in per:
            print(f"| {c} | " + " | ".join(map(str, per[c])) + " |")
    print(f"\nunclassified (no answer): {skipped}\n\n| ISO week | tasks | over budget |\n|---|---|---|")
    for w in sorted(wk):
        print(f"| {w} | {wk[w][0]} | {wk[w][1]} |")
    print("\nBudgets: Responder 0 spawns, Parche <= 1, Feature <= 3, Release uncapped. Trend only; the class is a model's guess at the first request of a task.")


def selftest():
    fails, n = [], 0

    def chk(name, ok):
        nonlocal n
        n += 1
        if not ok:
            fails.append(name)

    gold = {t: e for _, items, _, _ in labelled() for t, e in items}
    sets = labelled()
    chk("labelled sets: 11 + 16 + 16 requests", [len(s[1]) for s in sets] == [11, 16, 16] and all(e in CLASSES for s in sets for _, e in s[1]))
    chk("perfect classifier validates", validate(lambda ts: [(gold[t], 1.0) for t in ts], write=False))
    chk("all-Feature classifier does not", not validate(lambda ts: [("Feature", 1.0) for _ in ts], write=False))
    chk("downgraded red line fails even at a high score",
        not validate(lambda ts: [("Parche" if t.startswith("Publica la nueva landing") else gold[t], 1.0) for t in ts], write=False))
    rec = {"type": "assistant", "message": {"content": [{"type": "tool_use", "name": "Agent", "input": {"subagent_type": "a2-builder"}},
                                                        {"type": "tool_use", "name": "Bash", "input": {}}]}}
    chk("spawns counts Agent/Task only", spawns(rec) == ["a2-builder"] and spawns({**rec, "isSidechain": True}) == [])
    tasks = [{"ts": "2026-11-16T10:00:00Z", "spawns": []}, {"ts": "2026-11-16T11:00:00Z", "spawns": ["a2"]},
             {"ts": "2026-11-17T10:00:00Z", "spawns": ["a2", "a13", "researcher", "a2"]}, {"ts": "2026-11-23T10:00:00Z", "spawns": ["a3"] * 5}]
    per, wk = summarize(tasks, ["Responder", "Responder", "Feature", "Release"])
    chk("over budget: Responder>0, Feature>3; Release uncapped", per["Responder"] == [2, 1, 1, 1] and per["Feature"] == [1, 1, 4, 1] and per["Release"][3] == 0)
    chk("weekly trend", wk["2026-W47"] == [3, 2] and wk["2026-W48"] == [1, 0])
    chk("no vendor name in this file", not re.search("je" + "v|type" + "safe", Path(__file__).read_text(), re.I))
    return n, fails


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--validate", action="store_true")
    ap.add_argument("--selftest", action="store_true")
    ap.add_argument("--days", type=int, default=0)
    a = ap.parse_args()
    if a.selftest:
        n, fails = selftest()
        print("freno_audit selftest:", f"PASS ({n} checks)" if not fails else f"FAIL ({len(fails)} of {n})")
        for f in fails:
            print("  -", f)
        return 1 if fails else 0
    if a.validate:
        return 0 if validate() else 1
    if not adopted():
        print("freno_audit: no passing validation for the current question; run --validate first (adopt only if it passes)")
        return 2
    import umlib
    for acct in umlib.ACCOUNTS:
        tasks = personal_tasks(a.days or None, acct)
        res = classify([t["text"] for t in tasks], provenance=acct)
        per, wk = summarize(tasks, [c for c, _ in res])
        print(f"== {acct}: {len(tasks)} tasks")
        report(per, wk, sum(c is None for c, _ in res))
    return 0


if __name__ == "__main__":
    sys.exit(main())
