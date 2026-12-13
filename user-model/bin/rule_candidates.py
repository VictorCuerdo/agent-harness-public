#!/usr/bin/env python3
"""Corrections -> rule candidates (personal and corporate accounts). Machine-proposed, never auto-promoted.

  rule_candidates.py             for each personal CORRECT turn not yet processed: ask the external classifier which active rule
                                 the correction restates (or none_new_rule) and whether it states a lasting preference; append a
                                 pointer row to <data>/inbox.candidates.jsonl. digest.py reads it and asks the owner in the weekly digest.
  rule_candidates.py --measure   same questions on the CORRECT turns vs a reference answer from Opus (lean CLI, cached in candidates-ref.jsonl)
  rule_candidates.py --selftest

Rows hold pointers and numbers only (session, turn, rule id | null, p of the choice, p of the preference question).
Rule texts (when/do of active rules, scope personal or both) leave the machine through decide(), which also refuses corporate data.
"""
import argparse
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import label_turns as lt  # noqa: E402
import umlib  # noqa: E402
from decide import decide_ex  # noqa: E402

NONE = "none_new_rule"
PREF_P = 0.7  # the digest lists a new-preference candidate at or above this p
OUT = "inbox.candidates.jsonl"


def active_rules(d, acct="personal"):
    return [r for r in umlib.read_jsonl(d / "rules.jsonl") if r["status"] in ("active", "pinned") and r["scope"]["account"] in (acct, "both")]


def questions(rules):
    crit = {r["id"]: f"when {r['when']}: {r['do']}" for r in rules}
    crit[NONE] = "the correction is not covered by any listed rule: a one-off complaint or a preference not yet written down"
    return {"rule": {"type": "choice", "criteria": crit, "instructions":
                     "The state is a turn where the user corrects the assistant, plus the tail of the assistant's previous message. "
                     "Which listed standing rule does the correction restate or enforce? Choose none_new_rule if no rule fits."},
            "pref": {"type": "noul", "instructions": "The user's turn states a preference that should hold beyond the current task."}}


def state_of(b):
    return {"assistant_previous_message_tail": b["assistant"], "user_turn": b["user"]}


def turns_for(keys, acct="personal"):
    """{(s,t): turn dict} re-extracted from the personal transcripts (text is never stored in the output rows)."""
    keys, out, seen = set(keys), {}, set()
    for path, dirname, cfg, a in lt.all_files(acct):
        if any(k[0] == path.stem for k in keys):
            for t in lt.extract(path, dirname, cfg, a, seen):
                if (t["s"], t["t"]) in keys:
                    out[(t["s"], t["t"])] = t
    return out


def ask(turn, qs, acct="personal"):
    """-> (rule id | None, p of the choice, p of pref) or None when the classifier did not answer (a failure is never a 'no')."""
    ans, _ = decide_ex(state_of(turn), qs, provenance=acct, purpose="rule_candidates", project=turn.get("proj"))
    if ans["rule"] is None or ans["pref"] is None or ans["rule"]["choice"] not in qs["rule"]["criteria"]:
        return None
    c = ans["rule"]["choice"]
    return (None if c == NONE else c), round(ans["rule"]["p"], 3), round(ans["pref"]["p"], 3)


def run(d=None, acct="personal"):
    d = d or umlib.DATA[acct]
    rules = active_rules(d, acct)
    done = {(r["s"], r["t"]) for r in umlib.read_jsonl(d / OUT)}
    todo = [(r["s"], r["t"]) for r in umlib.read_jsonl(d / "labels.jsonl") if r["label"] == "CORRECT" and (r["s"], r["t"]) not in done]
    if not todo or not rules:
        print(f"candidates {acct}: nothing to do ({len(todo)} new CORRECT turns, {len(rules)} rules)")
        return 0
    qs, turns, rows = questions(rules), turns_for(todo, acct), []
    for k in todo:
        a = ask(turns[k], qs, acct) if k in turns else None
        if a:
            rows.append({"ts": umlib.today(), "machine": True, "s": k[0], "t": k[1], "rule": a[0], "p": a[1], "pref_p": a[2]})
    umlib.append_jsonl(d / OUT, rows)
    print(f"candidates {acct}: {len(rows)}/{len(todo)} written, {sum(1 for r in rows if r['rule'])} with a rule id")
    return 0


# ---- measurement vs Opus ----------------------------------------------------------------------------
REF = "candidates-ref.jsonl"


def ref_answers(d, keys, turns, rules, budget=1.0):
    """Opus reference (lean CLI), cached by pointer. -> {(s,t): {"rule": id|None, "pref": bool}}"""
    cache = {(r["s"], r["t"]): r for r in umlib.read_jsonl(d / REF)}
    todo = [k for k in keys if k not in cache and k in turns]
    ids = [r["id"] for r in rules]
    for i in range(0, len(todo), 12):
        chunk = todo[i:i + 12]
        items = [{"i": j, "assistant": turns[k]["assistant"], "user": turns[k]["user"]} for j, k in enumerate(chunk)]
        prompt = ("Each item is a turn where the user corrects a coding assistant (tail of the assistant's previous message, then the user's turn).\n"
                  "Standing rules:\n" + "\n".join(f"{r['id']}: when {r['when']}: {r['do']}" for r in rules) +
                  f"\n\nFor each item give \"rule\": the id of the one listed rule the correction restates or enforces, or \"{NONE}\" if none fits; "
                  "and \"pref\": true if the turn states a preference that should hold beyond the current task.\n"
                  f"Items:\n{json.dumps(items, ensure_ascii=False)}\n\nReturn only a JSON array: [{{\"i\":0,\"rule\":\"...\",\"pref\":false}}, ...]")
        text, usd, err = umlib.claude_json(prompt, "opus", "personal", budget=budget, system="You are a precise annotator. You output only a JSON array.")
        m = re.search(r"\[.*\]", text, re.S)
        try:
            arr = json.loads(m.group(0)) if m else []
        except json.JSONDecodeError:
            arr = []
        new = []
        for x in arr:
            if isinstance(x, dict) and isinstance(x.get("i"), int) and 0 <= x["i"] < len(chunk) and (x.get("rule") in ids or x.get("rule") == NONE):
                new.append({"s": chunk[x["i"]][0], "t": chunk[x["i"]][1], "rule": None if x["rule"] == NONE else x["rule"], "pref": bool(x.get("pref"))})
        umlib.append_jsonl(d / REF, new)
        cache.update({(r["s"], r["t"]): r for r in new})
        print(f"  opus chunk {i // 12}: {len(new)}/{len(chunk)} ${usd:.3f}" + (f" ({err})" if err else ""), flush=True)
    return cache


def measure(d=None):
    d = d or umlib.DATA["personal"]
    rules = active_rules(d)
    final = {(r["s"], r["t"]) for r in umlib.read_jsonl(d / "labels.jsonl") if r["label"] == "CORRECT"}
    opus = {(r["s"], r["t"]) for r in umlib.read_jsonl(umlib.CODE / "validation.jsonl")
            if r["acct"] == "personal" and r["model"] == "opus" and r["label"] == "CORRECT"}
    keys = sorted(final | opus)
    turns = turns_for(keys)
    keys = [k for k in keys if k in turns]
    qs, ref = questions(rules), ref_answers(d, keys, turns, rules)
    rows = []
    for k in keys:
        a, r = ask(turns[k], qs), ref.get(k)
        if a and r:
            rows.append((k, a, r))
    out = {"turns": {"final_CORRECT": len(final), "opus_CORRECT": len(opus), "union": len(keys), "answered_by_both": len(rows)}, "rules": len(rules)}
    for tag, th in (("all", 0.0), ("p>=0.8", 0.8)):
        sub = [(k, a, r) for k, a, r in rows if a[1] >= th]
        prop = [x for x in sub if x[1][0]]  # the classifier proposes a rule id
        out[tag] = {"n": len(sub), "rule_id_agreement": f"{sum(a[0] == r['rule'] for _, a, r in sub)}/{len(sub)}",
                    "proposed_rule": len(prop), "false_support": f"{sum(a[0] != r['rule'] for _, a, r in prop)}/{len(prop)}",
                    "false_support_ref_none": f"{sum(r['rule'] is None for _, a, r in prop)}/{len(prop)}",
                    "ref_rule": sum(r["rule"] is not None for _, _, r in sub),
                    "found_ref_rule": f"{sum(a[0] == r['rule'] for _, a, r in sub if r['rule'])}/{sum(r['rule'] is not None for _, _, r in sub)}",
                    "pref_agreement": f"{sum((a[2] >= 0.5) == r['pref'] for _, a, r in sub)}/{len(sub)}"}
    print(json.dumps(out, indent=1))
    return 0


# ---- selftest --------------------------------------------------------------------------------------------
def _selftest():
    import tempfile
    global decide_ex, turns_for
    d = Path(tempfile.mkdtemp(prefix="cand-selftest-"))
    rule = lambda i, st, acct="both": {"id": i, "scope": {"account": acct}, "when": f"w-{i}", "do": f"d-{i}", "status": st}  # noqa: E731
    umlib.append_jsonl(d / "rules.jsonl", [rule("a.one", "pinned"), rule("b.two", "active"), rule("c.cand", "candidate"), rule("d.corp", "pinned", "corporate")])
    umlib.append_jsonl(d / "labels.jsonl", [{"s": "S", "t": 1, "label": "CORRECT"}, {"s": "S", "t": 2, "label": "APPROVE"}, {"s": "S", "t": 3, "label": "CORRECT"},
                                            {"s": "S", "t": 4, "label": "CORRECT"}])
    sent = []

    def fake(state, qs, **kw):
        sent.append((state, qs))
        u = state["user_turn"]
        if u == "fail":
            return {"rule": None, "pref": None}, {}
        return {"rule": {"choice": "a.one" if u == "hit" else NONE, "p": 0.9}, "pref": {"p": 0.8}}, {}

    old = (decide_ex, turns_for)
    decide_ex = fake
    turns_for = lambda keys, acct="personal": {k: {"assistant": "A?", "user": {1: "hit", 3: "fail", 4: "other"}[k[1]], "proj": "p"} for k in keys}  # noqa: E731
    try:
        run(d)
        rows = umlib.read_jsonl(d / OUT)
        qs = sent[0][1]
        n = len(sent)
        run(d)
        ok = [("options = active personal-scope rules + none_new_rule", sorted(qs["rule"]["criteria"]) == ["a.one", "b.two", NONE]),
              ("rule text is the description", qs["rule"]["criteria"]["a.one"] == "when w-a.one: d-a.one"),
              ("pointer rows for answered CORRECT turns only (a failure is not a 'no')", [(r["t"], r["rule"], r["p"], r["pref_p"]) for r in rows] == [(1, "a.one", 0.9, 0.8), (4, None, 0.9, 0.8)]),
              ("rows are machine-marked and hold no text", all(r["machine"] and set(r) == {"ts", "machine", "s", "t", "rule", "p", "pref_p"} for r in rows)),
              ("processed turns are not asked again (the failed one is retried)", len(sent) == n + 1)]
    finally:
        decide_ex, turns_for = old
    for name, g in ok:
        print(("PASS " if g else "FAIL ") + name)
    return all(g for _, g in ok)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--measure", action="store_true")
    ap.add_argument("--selftest", action="store_true")
    a = ap.parse_args()
    if a.selftest:
        return 0 if _selftest() else 1
    return measure() if a.measure else max(run(acct=x) for x in umlib.ACCOUNTS)


if __name__ == "__main__":
    sys.exit(main())
