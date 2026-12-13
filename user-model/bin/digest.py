#!/usr/bin/env python3
"""Weekly one-screen digest of the user model, numbered so he can answer "1 yes, 2 no".

  digest.py [--account a]                         evaluate rules + inbox, write digests/YYYY-MM-DD.md/.json, print
  digest.py --apply "1 yes, 2 no" [--account a]   apply answers to the latest digest

Evaluation (3.4, 3.9): inbox lines update support (type correction -> for+1, contradiction -> against+1); candidate becomes
active at >=3 supporting observations over >=2 sessions with confidence >=0.7; active/candidate rules unseen for
expires_if_unseen_days fall back to candidate/retire-proposal. Pinned rules change only by his explicit answer.
Machine-proposed candidates (inbox.candidates.jsonl, rule_candidates.py) never change a rule by themselves: the digest lists them
and only a "yes" adds their support. Answers: promoted "yes" keep / "no" retire; candidate "yes" pin / "no" retire+tombstone; conflict "yes" retire / "no" keep.
"""
import argparse
import datetime as dt
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import umlib  # noqa: E402
from metrics import weekly  # noqa: E402


def load(d):
    return umlib.read_jsonl(d / "rules.jsonl")


def evaluate(d, state):
    rules = load(d)
    byid = {r["id"]: r for r in rules}
    inbox = umlib.read_jsonl(d / "inbox.jsonl")
    pend = state.setdefault("pending", {"conflicts": [], "prefs": [], "forgot": []})
    for e in inbox[state.get("inbox_n", 0):]:
        r = byid.get(e.get("rule"))
        t = e.get("type")
        if r and t == "correction":
            r["support"]["for"] += 1
            r["support"]["last_seen"] = (e.get("ts") or umlib.today())[:10]
            r["support"]["sessions"] += 1 if e.get("session") else 0
        elif r and t == "contradiction":
            r["support"]["against"] += 1
            pend["conflicts"].append(r["id"])
        elif t == "preference" and not r:
            pend["prefs"].append(e.get("said", "")[:100])
        elif t == "forget" and e.get("rule"):
            if r:
                r["status"] = "retired"
            for pf in (d / "people").glob(e["rule"] + ".*") if (d / "people").is_dir() else []:
                pf.unlink()
            umlib.append_jsonl(d / "tombstones.jsonl", [{"id": e["rule"], "ts": umlib.today(), "reason": "forget"}])
            pend["forgot"].append(e["rule"])
    state["inbox_n"] = len(inbox)
    cands = umlib.read_jsonl(d / "inbox.candidates.jsonl")  # machine-proposed pointers: queued for the digest, no rule changes here
    pend.setdefault("cands", []).extend({k: e.get(k) for k in ("s", "t", "rule", "p", "pref_p")} for e in cands[state.get("cand_n", 0):])
    state["cand_n"] = len(cands)
    promoted, stale = [], []
    for r in rules:
        s = r["support"]
        r["confidence"] = umlib.wilson(s["for"], s["against"])
        if r["status"] == "candidate" and s["for"] >= 3 and s["sessions"] >= 2 and r["confidence"] >= 0.7:
            r["status"] = "active"
            promoted.append(r["id"])
        age = (dt.date.today() - dt.date.fromisoformat(s["last_seen"])).days
        if r["status"] == "active" and age > r["expires_if_unseen_days"]:
            r["status"] = "candidate"
            stale.append(r["id"])
    umlib.write_if_changed(d / "rules.jsonl", umlib.jsonl_text(rules))
    pend["stale"] = sorted(set(pend.get("stale", [])) | set(stale))
    return rules


def make(acct):
    d = umlib.DATA[acct]
    (d / "digests").mkdir(exist_ok=True)
    sp = d / "digests" / "state.json"
    state = json.loads(sp.read_text()) if sp.exists() else {"statuses": {}, "inbox_n": 0}
    rules = evaluate(d, state)
    pend = state["pending"]
    stale, conflicts, prefs = pend.pop("stale", []), sorted(set(pend["conflicts"])), pend["prefs"]
    forgot, cands = pend["forgot"], pend.pop("cands", [])
    state["pending"] = {"conflicts": [], "prefs": [], "forgot": [], "cands": []}
    prev = state["statuses"]
    items, out = [], [f"# User model digest, {acct}, {umlib.today()}", ""]

    def add(title, ids, kind, q):
        if not ids:
            return
        out.append(f"## {title}")
        for i in ids:
            r = next(x for x in rules if x["id"] == i)
            items.append({"n": len(items) + 1, "kind": kind, "id": i})
            out.append(f"{len(items)}. {q} `{i}`: if {r['when']} -> {r['do']} (conf {r['confidence']}, +{r['support']['for']}/-{r['support']['against']})")
        out.append("")

    add("Promoted since last digest (auto: 3+ observations, 2+ sessions)", [r["id"] for r in rules if r["status"] == "active" and prev.get(r["id"]) == "candidate"], "promoted", "Keep?")
    add("Conflicts (you contradicted these)", conflicts, "conflict", "Retire?")
    add("Went stale (unseen too long, demoted)", stale, "stale", "Retire?")
    new_c = [r["id"] for r in rules if r["status"] == "candidate" and r["id"] not in prev and r["id"] not in stale]
    seen_c = [r["id"] for r in rules if r["status"] == "candidate" and r["id"] in prev and r["id"] not in stale]
    add("New candidates (not applied until you say yes)", new_c, "candidate", "Adopt?")
    by_rule, ids = {}, {r["id"] for r in rules}
    for c in cands:
        if c["rule"] in ids:
            by_rule.setdefault(c["rule"], []).append(c)
    if by_rule:
        out.append("## Machine-proposed: corrections that may restate a rule (support is added only if you say yes)")
    for rid, cs in sorted(by_rule.items()):
        r = next(x for x in rules if x["id"] == rid)
        items.append({"n": len(items) + 1, "kind": "cand_support", "id": rid, "obs": [[c["s"], c["t"]] for c in cs]})
        out.append(f"{len(items)}. Count {len(cs)} correction(s) as support for `{rid}` (if {r['when']} -> {r['do']})? turns: "
                   + ", ".join(f"{c['s'][:8]}#{c['t']} p{c['p']}" for c in cs))
    if by_rule:
        out.append("")
    newp = [c for c in cands if not c["rule"] and (c.get("pref_p") or 0) >= 0.7]
    if newp:
        out += ["## Machine-proposed: corrections that may state a new preference (no rule yet; check the turns)"] + \
               [f"- {c['s'][:8]}#{c['t']} (pref p{c['pref_p']})" for c in newp] + [""]
    retired = [r["id"] for r in rules if r["status"] == "retired" and prev.get(r["id"]) not in (None, "retired")]
    if retired:
        out += ["## Retired since last digest (info)"] + [f"- `{i}`" for i in retired] + [""]
    if forgot:
        out += ["## Forgotten at your request (info)"] + [f"- `{i}`" for i in forgot] + [""]
    if prefs:
        out += ["## New preferences you stated (no rule yet; to formalize)"] + [f"- {p}" for p in prefs] + [""]
    if seen_c:
        out += [f"## Still candidates, not re-asked: {len(seen_c)}", ""]
    wk = weekly(umlib.read_jsonl(d / "labels.jsonl"))[-4:]
    if wk:
        out += ["## Correction rate (CORRECT turns / user turns; falling = the assistant is being corrected less)"] + \
               [f"- {k}: {c}/{n} = {rate}" for k, n, c, rate in wk] + [""]
    if not items:
        out.append("Nothing needs your answer.")
    else:
        out.insert(2, "Answer like: `1 yes, 2 no`. Apply with: digest.py --apply \"1 yes, 2 no\"\n")
    txt = "\n".join(out) + "\n"
    day = umlib.today()
    umlib.write_if_changed(d / "digests" / f"{day}.md", txt)
    (d / "digests" / f"{day}.json").write_text(json.dumps({"date": day, "items": items}, indent=1) + "\n")
    state["statuses"] = {r["id"]: r["status"] for r in rules}
    sp.write_text(json.dumps(state, indent=1, sort_keys=True) + "\n")
    print(txt)


def apply(acct, answers):
    d = umlib.DATA[acct]
    files = sorted((d / "digests").glob("*.json"))
    files = [f for f in files if f.name != "state.json"]
    if not files:
        sys.exit("no digest to apply")
    items = {i["n"]: i for i in json.loads(files[-1].read_text())["items"]}
    rules = load(d)
    byid = {r["id"]: r for r in rules}
    done = []
    for n, ans in re.findall(r"(\d+)\s*[:.)-]?\s*(yes|no|si|sí|y|n)\b", answers, re.I):
        it = items.get(int(n))
        if not it:
            continue
        yes = ans.lower() in ("yes", "si", "sí", "y")
        r = byid[it["id"]]
        retire = (it["kind"] in ("promoted", "candidate") and not yes) or (it["kind"] in ("conflict", "stale") and yes)
        if retire:
            r["status"] = "retired"
            umlib.append_jsonl(d / "tombstones.jsonl", [{"id": r["id"], "ts": umlib.today(), "reason": f"digest {it['kind']} answer"}])
        elif it["kind"] == "candidate":
            r["status"], r["source"] = "pinned", "stated"
        elif it["kind"] == "cand_support" and yes:
            sup = r["support"]
            sup["for"] += len(it["obs"])
            sup["sessions"] += len({o[0] for o in it["obs"]})
            sup["last_seen"] = umlib.today()
        done.append(f"{n}:{r['id']}->{r['status']}")
    umlib.write_if_changed(d / "rules.jsonl", umlib.jsonl_text(rules))
    print(acct, "applied", done or "nothing")


def _selftest():
    import contextlib
    import io
    import tempfile
    d = Path(tempfile.mkdtemp(prefix="digest-selftest-"))
    saved, umlib.DATA = umlib.DATA, {**umlib.DATA, "personal": d}
    rule = {"id": "a.one", "scope": {"account": "both"}, "when": "w", "do": "x", "status": "pinned", "confidence": 0.5, "expires_if_unseen_days": 365,
            "support": {"for": 1, "against": 0, "sessions": 1, "last_seen": umlib.today()}}
    umlib.append_jsonl(d / "rules.jsonl", [rule])
    umlib.append_jsonl(d / "inbox.candidates.jsonl", [
        {"machine": True, "s": "sess1111", "t": 4, "rule": "a.one", "p": 0.9, "pref_p": 0.8}, {"machine": True, "s": "sess2222", "t": 9, "rule": "a.one", "p": 0.8, "pref_p": 0.2},
        {"machine": True, "s": "sess3333", "t": 2, "rule": None, "p": 0.9, "pref_p": 0.9}, {"machine": True, "s": "sess4444", "t": 1, "rule": None, "p": 0.9, "pref_p": 0.1}])
    try:
        with contextlib.redirect_stdout(io.StringIO()) as buf:
            make("personal")
        txt = buf.getvalue()
        after = umlib.read_jsonl(d / "rules.jsonl")[0]
        with contextlib.redirect_stdout(io.StringIO()):
            make("personal")  # a second run must not list the same candidates again
        again = (d / "digests" / f"{umlib.today()}.md").read_text()
        with contextlib.redirect_stdout(io.StringIO()):
            apply("personal", "1 no")
        no = umlib.read_jsonl(d / "rules.jsonl")[0]["support"]["for"]
        umlib.append_jsonl(d / "inbox.candidates.jsonl", [{"machine": True, "s": "sess5555", "t": 3, "rule": "a.one", "p": 0.9, "pref_p": 0.5}])
        with contextlib.redirect_stdout(io.StringIO()):
            make("personal")
            apply("personal", "1 yes")
        yes = umlib.read_jsonl(d / "rules.jsonl")[0]["support"]
        ok = [("candidates listed as machine-proposed with pointers", "Machine-proposed" in txt and "sess1111#4 p0.9" in txt and "Count 2 correction" in txt),
              ("a new-preference candidate is listed only at high pref p", "sess3333#2" in txt and "sess4444#1" not in txt),
              ("listing changes no rule", after["support"]["for"] == 1 and after["status"] == "pinned"),
              ("candidates are queued once", "Machine-proposed" not in again),
              ("answering no adds no support", no == 1),
              ("answering yes adds the counted support", yes["for"] == 2 and yes["sessions"] == 2)]
    finally:
        umlib.DATA = saved
    for n, g in ok:
        print(("PASS " if g else "FAIL ") + n)
    return all(g for _, g in ok)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--selftest", action="store_true")
    ap.add_argument("--account", choices=umlib.ACCOUNTS)
    ap.add_argument("--apply")
    ap.add_argument("--evaluate", action="store_true", help="only process the inbox and promotions (nightly); no digest")
    a = ap.parse_args()
    if a.selftest:
        return sys.exit(0 if _selftest() else 1)
    for acct in [a.account] if a.account else umlib.ACCOUNTS:
        if a.apply:
            apply(acct, a.apply)
        elif a.evaluate:
            d = umlib.DATA[acct]
            (d / "digests").mkdir(exist_ok=True)
            sp = d / "digests" / "state.json"
            state = json.loads(sp.read_text()) if sp.exists() else {"statuses": {}, "inbox_n": 0}
            evaluate(d, state)
            sp.write_text(json.dumps(state, indent=1, sort_keys=True) + "\n")
        else:
            make(acct)


if __name__ == "__main__":
    main()
