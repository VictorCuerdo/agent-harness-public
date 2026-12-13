#!/usr/bin/env python3
"""Seed rules.jsonl for each account (idempotent: existing ids are never overwritten, tombstones are honoured).

  seed.py            seed both accounts
  seed.py --dry-run  print counts only

Sources: every `type: feedback` memory under both config dirs' projects/*/memory (stated -> pinned, mapped by the
seed file) and the candidate rules in the seed file (-> candidate). Evidence is pointers only. With no seed file
this tool seeds nothing; rules then come from digest.py and the labeller.
Memory files classified corporate are written ONLY to the corporate data dir.
"""
import argparse
import json
import os
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import umlib  # noqa: E402

SEEDS = Path(os.environ.get("UM_SEEDS", umlib.hcfg.data_home() / "user-model-seeds.json"))


def _seed_tables():
    """Seed tables are DATA (a person's own stated preferences), never code. Format: user-model/seeds.example.json.
    S: feedback-memory stem -> [id, account|null=by project, "*"|"project", contexts, when, do, autonomy, kind]
    C: [id, scope account, contexts, when, do, autonomy, kind, source, status, evidence]"""
    try:
        d = json.loads(SEEDS.read_text())
    except (OSError, ValueError):
        return {}, []
    return d.get("memory", {}), d.get("candidates", [])


S, C = _seed_tables()


def read_fm(path):
    t = path.read_text(errors="replace")
    m = re.match(r"---\n(.*?)\n---", t, re.S)
    return m.group(1) if m else ""


def rule(id_, acct, projects, contexts, when, do, autonomy, kind, source, status, evidence, last_seen, sessions=1):
    f = 1 if source == "stated" else 0
    return {"id": id_, "scope": {"account": acct, "contexts": contexts, "projects": projects}, "when": when, "do": do,
            "autonomy": autonomy, "kind": kind, "source": source,
            "support": {"for": f, "against": 0, "sessions": sessions if f else 0, "last_seen": last_seen},
            "confidence": umlib.wilson(f, 0), "status": status, "evidence": evidence, "expires_if_unseen_days": 120}


def memory_rules():
    """Yield (target_account_or_both, rule) for every feedback memory."""
    pats = "|".join(umlib.accounts_cfg()["memory_file_patterns"])
    for cfg_acct, d, dirname, proj_acct in umlib.project_dirs():
        for f in sorted((d / "memory").glob("*.md")) if (d / "memory").is_dir() else []:
            fm = read_fm(f)
            if not re.search(r"^\s*type:\s*feedback", fm, re.M):
                continue
            if f.stem not in S:
                print(f"UNMAPPED feedback memory (skipped): {dirname}/{f.name}", file=sys.stderr)
                continue
            id_, acct, sc, ctx, when, do, aut, kind = S[f.stem]
            target = acct or proj_acct
            if target == "personal" and re.search(pats, f.stem, re.I):
                target = "corporate"
            origin = re.search(r"originSessionId:\s*(\S+)", fm)
            mod = re.search(r"modified:\s*(\d{4}-\d{2}-\d{2})", fm)
            ev = [f"memory:{dirname}/{f.name}"] + ([f"{origin.group(1)}#memory"] if origin else [])
            projects = ["*"] if sc == "*" else [umlib.project_path(dirname)]
            yield target, rule(id_, "both" if target == "both" else target, projects, ctx, when, do, aut, kind,
                               "stated", "pinned", ev, mod.group(1) if mod else umlib.today())


def merge(rows):
    """Same id from several memory files: union projects and evidence."""
    out = {}
    for r in rows:
        if r["id"] in out:
            o = out[r["id"]]
            o["scope"]["projects"] = sorted(set(o["scope"]["projects"]) | set(r["scope"]["projects"]))
            o["evidence"] = sorted(set(o["evidence"]) | set(r["evidence"]))
        else:
            out[r["id"]] = r
    return list(out.values())


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()
    per = {x: [] for x in umlib.ACCOUNTS}
    for target, r in memory_rules():
        for x in (umlib.ACCOUNTS if target == "both" else (target,)):
            per[x].append(r)
    for x in umlib.ACCOUNTS:
        per[x] = merge(per[x])
        have = {r["id"] for r in per[x]}
        for c in C:
            if c[1] in ("both", x) and c[0] not in have:
                id_, acct, ctx, when, do, aut, kind, src, st, ev = c
                per[x].append(rule(id_, acct, ["*"], ctx, when, do, aut, kind, src, st, ev, umlib.today()))
        d = umlib.DATA[x]
        existing = umlib.read_jsonl(d / "rules.jsonl")
        ids = {r["id"] for r in existing}
        tomb = {r.get("id") for r in umlib.read_jsonl(d / "tombstones.jsonl")}
        new = [r for r in per[x] if r["id"] not in ids and r["id"] not in tomb]
        pinned = sum(r["status"] == "pinned" for r in existing + new)
        print(f"{x}: {len(existing)} existing, +{len(new)} new ({pinned} pinned, {len(existing) + len(new) - pinned} other)")
        if not a.dry_run and new:
            d.mkdir(parents=True, exist_ok=True)
            umlib.write_if_changed(d / "rules.jsonl", umlib.jsonl_text(existing + new))


if __name__ == "__main__":
    main()
