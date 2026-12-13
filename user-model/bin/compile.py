#!/usr/bin/env python3
"""Compile rules.jsonl -> card.md (<=400 tokens ~ 1,600 chars) and contexts/<slug>.md (<=600 tokens ~ 2,400 chars).

Deterministic and idempotent: files are rewritten only when their content changed, so the cached prompt prefix
(card.md is imported by CLAUDE.md) stays byte-stable between runs.

  compile.py [--account personal|corporate] [--commit]
Card = pinned then active (by confidence) rules with contexts ["*"] and projects ["*"].
Pack  = every non-retired rule listing that context (candidates tagged unconfirmed); project-<name>.md for
project-scoped rules.
"""
import argparse
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import umlib  # noqa: E402

CARD_CHARS, PACK_CHARS = 1600, 2400
ORDER = {"pinned": 0, "active": 1, "candidate": 2}
TILDE = {a: str(umlib.DATA[a]).replace(str(umlib.HOME), "~", 1) for a in umlib.ACCOUNTS}


def line(r):
    tag = " (unconfirmed)" if r["status"] == "candidate" else ""
    return f"- If {r['when']}: {r['do']} [{r['autonomy']}]{tag}"


def rank(r):
    return (ORDER[r["status"]], -r["confidence"], r["id"])


def fit(head, rules, budget, tail=""):
    body = [line(r) for r in sorted(rules, key=rank)]
    dropped = 0
    while True:
        extra = f"\n(+{dropped} lower-ranked rules omitted)" if dropped else ""
        txt = "\n".join(head + body) + extra + tail + "\n"
        if len(txt) <= budget or not body:
            return txt
        body.pop()
        dropped += 1


def slug(s):
    return re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-") or "root"


def compile_account(acct):
    d = umlib.DATA[acct]
    rules = [r for r in umlib.read_jsonl(d / "rules.jsonl")
             if r["status"] != "retired" and r["scope"]["account"] in ("both", acct)]
    t = TILDE[acct]
    head = ["# User model card (compiled; do not edit)",
            "Standing preferences of the user. What he says now overrides any rule here. Red-line actions (publish, money, "
            "production, auth, legal, store) always need his explicit OK.",
            f"When he corrects you or states a standing preference, append one JSON line to {t}/inbox.jsonl: "
            '{"ts","type":"correction|preference|contradiction","rule":"<id|null>","said":"<short paraphrase>","session":"<id>"}.',
            f"Request-type packs: {t}/contexts/<type>.md (user-model skill)."]
    card_rules = [r for r in rules if r["status"] in ("pinned", "active")
                  and "*" in r["scope"]["contexts"] and "*" in r["scope"]["projects"]]
    out = {"card.md": fit(head, card_rules, CARD_CHARS)}
    packs = {}
    for r in rules:
        for c in r["scope"]["contexts"]:
            if c != "*":
                packs.setdefault(c, []).append(r)
        for p in r["scope"]["projects"]:
            if p != "*":
                packs.setdefault("project-" + slug(Path(p).name), []).append(r)
    for name, rs in packs.items():
        title = f"# Context pack: {name} (compiled; do not edit)"
        out[f"contexts/{name}.md"] = fit([title, "Apply these on top of the card. He overrides any rule."], rs, PACK_CHARS)
    changed = [n for n, txt in sorted(out.items()) if umlib.write_if_changed(d / n, txt)]
    cdir = d / "contexts"
    for f in sorted(cdir.glob("*.md")) if cdir.is_dir() else []:
        if f"contexts/{f.name}" not in out:
            f.unlink()
            changed.append(f"-contexts/{f.name}")
    card_len = len(out["card.md"])
    biggest = max((len(v) for k, v in out.items() if k != "card.md"), default=0)
    print(f"{acct}: card {card_len} chars (~{card_len // 4} tokens, {len(card_rules)} rules), {len(out) - 1} packs "
          f"(largest {biggest} chars ~{biggest // 4} tokens), changed: {len(changed)}")
    return changed


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--account", choices=umlib.ACCOUNTS)
    ap.add_argument("--commit", action="store_true")
    a = ap.parse_args()
    for acct in [a.account] if a.account else umlib.ACCOUNTS:
        ch = compile_account(acct)
        if a.commit and ch:
            umlib.git_commit(umlib.DATA[acct], "compile: " + ", ".join(ch)[:120])


if __name__ == "__main__":
    main()
