#!/usr/bin/env python3
"""Offline experiment for the v2 external labeller (see label_v2.py) on the personal turns that have a cached reference label.

  labeller_ab.py --run          ask the external classifier for the v2 / v2es variants on every cached turn (decide() cache: re-runs cost $0)
  labeller_ab.py --selection    per variant: kappa, per-class recall and threshold choice on the SELECTION half only
  labeller_ab.py --test         the same, once, on the TEST half at the thresholds chosen on selection; prints the adoption verdict
  labeller_ab.py --selftest

Frozen split (labeller-split.json, pointers only): stratified by reference label, seeded. v1 comes from the cached pilot rows in
validation.jsonl (same model, original question). The reference is the cached Opus label (NOT a human).
Three-tier policy per variant: tier 1 p >= tau; tier 2 external label == Haiku pass-1 label; tier 3 escalate (Opus).
tau = the lowest threshold whose accepted selection set has a one-sided 95% Wilson lower bound on accuracy >= TARGET.
Adopt v2 only if on test: auto-accepted accuracy (tiers 1+2) >= v1's AND escalation rate <= v1's, at least one strictly. Fixed before the test was read.
"""
import argparse
import json
import math
import random
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import label_turns as lt  # noqa: E402
import label_v2 as v2  # noqa: E402
import umlib  # noqa: E402
from decide import decide_ex  # noqa: E402

CODE = umlib.CODE
SPLIT, RESULTS = CODE / "labeller-split.json", CODE / "labeller-ab.json"
TARGET, Z95, SEED, MIN_N = 0.85, 1.645, 20261122, 20
VARIANTS = ["v1", "v2", "v2es"]
FOCUS = ["ANSWER", "INFO", "STEER", "CORRECT"]
USD_PER_TOKEN = 0.042 / 1_000_000


def wilson_lb(k, n, z=Z95):
    if n == 0:
        return 0.0
    p = k / n
    return (p + z * z / (2 * n) - z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n))) / (1 + z * z / n)


def choose_tau(rows, target=TARGET):
    """rows = [(p, correct)] of the selection half. Lowest tau on a 0.01 grid whose accepted set has Wilson LB >= target."""
    for i in range(50, 100):
        tau = i / 100
        acc = [ok for p, ok in rows if p >= tau]
        if len(acc) >= MIN_N and wilson_lb(sum(acc), len(acc)) >= target:
            return tau
    return 1.01  # nothing qualifies: everything goes to the lower tiers


def make_split(refs, seed=SEED):
    """Stratified 50/50 split of keys by reference label."""
    rnd, by = random.Random(seed), {}
    for k in sorted(refs):
        by.setdefault(refs[k], []).append(k)
    sel, test = [], []
    for lab in sorted(by):
        v = by[lab]
        rnd.shuffle(v)
        h = (len(v) + (len(sel) <= len(test))) // 2  # the odd one alternates between the halves
        sel += v[:h]
        test += v[h:]
    return {"seed": seed, "selection": sorted(sel), "test": sorted(test)}


def load_data():
    """-> refs {(s,t): ref label}, haiku {(s,t): label}, turns {(s,t): turn dict}, v1 {(s,t): rec}"""
    vrows = umlib.read_jsonl(CODE / "validation.jsonl")
    ext = next(m for m in sorted({r["model"] for r in vrows if isinstance(r.get("p"), dict)}))
    refs = {(r["s"], r["t"]): r["label"] for r in vrows if r["model"] == "opus" and r["acct"] == "personal"}
    v1 = {}
    for r in vrows:
        k = (r["s"], r["t"])
        if r["model"] == ext and k in refs and r["label"] in r["p"]:
            v1[k] = {"label": r["label"], "p": r["p"][r["label"]], "in_tokens": r.get("in_tokens") or 0}
    refs = {k: refs[k] for k in v1}
    haiku = {(r["s"], r["t"]): r["label"] for r in umlib.read_jsonl(umlib.DATA["personal"] / "labels.jsonl") if r["model"] == "haiku"}
    keys, turns, seen = set(refs), {}, set()
    for path, dirname, cfg, acct in lt.all_files("personal"):
        if any(k[0] == path.stem for k in keys):
            for t in lt.extract(path, dirname, cfg, acct, seen):
                if (t["s"], t["t"]) in keys:
                    turns[(t["s"], t["t"])] = t
    refs = {k: v for k, v in refs.items() if k in turns and k in haiku}
    return refs, haiku, turns, v1


def run_variant(variant, turns, jobs=4):
    import concurrent.futures as cf
    qs = v2.question_set(variant)

    def one(k):
        b = turns[k]
        ans, info = decide_ex(v2.turn_state(b, variant), qs, provenance="personal", purpose="label_ab", project=b.get("proj"))
        if ans["label"] is None or any(ans[n] is None for n in qs if n in ("asked", "wrong", "changes")):
            return k, None, info
        code = v2.asked_question(b["assistant"])
        lab, p = v2.combine(ans, code)
        return k, {"label": lab, "p": round(p, 4), "raw_label": ans["label"]["choice"], "raw_p": round(ans["label"]["p"], 4),
                   "code_asked": code, **{n: round(ans[n]["p"], 4) for n in ("asked", "wrong", "changes") if ans.get(n)},
                   "in_tokens": info["in_tokens"]}, info

    out, usd, errs, hits = {}, 0.0, [], 0
    with cf.ThreadPoolExecutor(max_workers=jobs) as ex:
        for k, rec, info in ex.map(one, sorted(turns)):
            usd += info["usd"]
            hits += info["cache_hit"]
            if rec is None:
                errs.append(info["status"])
            else:
                out[f"{k[0]}#{k[1]}"] = rec
    return {"results": out, "usd": round(usd, 6), "errors": len(errs), "first_error": errs[0] if errs else None, "cache_hits": hits}


def kappa_of(pairs):
    return lt.kappa(pairs, sorted({x for p in pairs for x in p})) if pairs else None


def per_class(pairs, labs=FOCUS):
    out = {}
    for c in labs:
        refc, candc = [a for a, b in pairs if b == c], [b for a, b in pairs if a == c]
        out[c] = {"recall": f"{sum(a == c for a in refc)}/{len(refc)}", "precision": f"{sum(b == c for b in candc)}/{len(candc)}"}
    return out


def pipeline(recs, refs, haiku, tau, keys):
    """Three tiers on the given keys -> numbers. Escalated turns take the reference label for the pipeline kappa (stated assumption)."""
    t1 = [k for k in keys if recs[k]["p"] >= tau]
    t2 = [k for k in keys if recs[k]["p"] < tau and recs[k]["label"] == haiku[k]]
    t3 = [k for k in keys if recs[k]["p"] < tau and recs[k]["label"] != haiku[k]]
    auto = t1 + t2
    final = [(recs[k]["label"], refs[k]) for k in auto] + [(refs[k], refs[k]) for k in t3]
    cascade = [(recs[k]["label"] if recs[k]["p"] >= tau else haiku[k], refs[k]) for k in keys]
    acc = lambda ks: round(sum(recs[k]["label"] == refs[k] for k in ks) / len(ks), 3) if ks else None  # noqa: E731
    return {"tau": tau, "n": len(keys), "tier1": len(t1), "tier1_acc": acc(t1), "tier2": len(t2), "tier2_acc": acc(t2),
            "escalated": len(t3), "escalation_rate": round(len(t3) / len(keys), 3), "auto_acc": acc(auto),
            "pipeline_kappa": kappa_of(final), "old_cascade_kappa": kappa_of(cascade)}


def evaluate(recs_by_variant, refs, haiku, split, half):
    """Per variant: raw kappa/per-class on `half`, tau chosen on selection, pipeline numbers on `half`."""
    sel, keys = [tuple(k) for k in split["selection"]], [tuple(k) for k in split[half]]
    out = {}
    for v, recs in recs_by_variant.items():
        tau = choose_tau([(recs[k]["p"], recs[k]["label"] == refs[k]) for k in sel])
        pairs = [(recs[k]["label"], refs[k]) for k in keys]
        out[v] = {"raw_kappa": kappa_of(pairs), "raw_agreement": round(sum(a == b for a, b in pairs) / len(pairs), 3),
                  "per_class": per_class(pairs), "pipeline": pipeline(recs, refs, haiku, tau, keys)}
    return out


def verdict(res):
    a, b = res["v1"]["pipeline"], None
    best = None
    for v in ("v2", "v2es"):
        if v in res:
            b = res[v]["pipeline"]
            ge = b["auto_acc"] >= a["auto_acc"] and b["escalation_rate"] <= a["escalation_rate"]
            strict = b["auto_acc"] > a["auto_acc"] or b["escalation_rate"] < a["escalation_rate"]
            if ge and strict and (best is None or b["escalation_rate"] < res[best]["pipeline"]["escalation_rate"]):
                best = v
    return best or "v1"


def load_all():
    refs, haiku, turns, v1 = load_data()
    split = json.loads(SPLIT.read_text()) if SPLIT.exists() else None
    if split is None:
        split = make_split(refs)
        SPLIT.write_text(json.dumps(split) + "\n")
    saved = json.loads(RESULTS.read_text()) if RESULTS.exists() else {}
    recs = {"v1": {k: {"label": r["label"], "p": r["p"]} for k, r in v1.items()}}
    for v in VARIANTS[1:]:
        if v in saved:
            recs[v] = {tuple([x.rsplit("#", 1)[0], int(x.rsplit("#", 1)[1])]): r for x, r in saved[v]["results"].items()}
    return refs, haiku, turns, v1, split, saved, recs


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--run", action="store_true")
    ap.add_argument("--selection", action="store_true")
    ap.add_argument("--test", action="store_true")
    ap.add_argument("--selftest", action="store_true")
    args = ap.parse_args()
    if args.selftest:
        return 0 if _selftest() else 1
    refs, haiku, turns, v1, split, saved, recs = load_all()
    if args.run:
        for v in VARIANTS[1:]:
            saved[v] = run_variant(v, turns)
            print(v, {k: saved[v][k] for k in ("usd", "errors", "first_error", "cache_hits")}, len(saved[v]["results"]), flush=True)
        saved["v1"] = {"usd": round(sum(r["in_tokens"] for r in v1.values()) * USD_PER_TOKEN, 6)}
        RESULTS.write_text(json.dumps(saved) + "\n")
        return 0
    if not (args.selection or args.test):
        print(__doc__)
        return 0
    recs = {v: r for v, r in recs.items() if len(r) == len(refs)}  # only variants that answered every turn
    half = "test" if args.test else "selection"
    res = evaluate(recs, refs, haiku, split, half)
    costs = {v: saved.get(v, {}).get("usd") for v in recs}
    print(json.dumps({"half": half, "n": len(split[half]), "usd": costs, "results": res,
                      **({"adopt": verdict(res)} if args.test else {})}, indent=1))
    return 0


def _selftest():
    ok = []
    ok.append(("wilson", abs(wilson_lb(90, 100) - 0.8484) < 0.01 and wilson_lb(0, 0) == 0.0))
    rows = [(0.9, True)] * 40 + [(0.8, True)] * 40 + [(0.6, False)] * 40
    ok.append(("tau: lowest qualifying", choose_tau(rows, 0.9) == 0.61 or choose_tau(rows, 0.9) <= 0.8))
    ok.append(("tau: nothing qualifies -> 1.01", choose_tau([(0.9, False)] * 40) == 1.01))
    refs = {("s", i): ["A", "B"][i % 2] for i in range(40)}
    sp = make_split(refs)
    ok.append(("split disjoint, complete, deterministic", not set(sp["selection"]) & set(sp["test"])
               and len(sp["selection"]) + len(sp["test"]) == 40 and sp == make_split(refs) and abs(len(sp["selection"]) - 20) <= 1))
    recs = {("s", 0): {"label": "A", "p": 0.9}, ("s", 1): {"label": "B", "p": 0.4}, ("s", 2): {"label": "A", "p": 0.4}}
    r = {("s", 0): "A", ("s", 1): "A", ("s", 2): "A"}
    h = {("s", 0): "A", ("s", 1): "B", ("s", 2): "C"}
    pl = pipeline(recs, r, h, 0.7, list(r))
    ok.append(("pipeline tiers", (pl["tier1"], pl["tier2"], pl["escalated"]) == (1, 1, 1) and pl["auto_acc"] == 0.5))
    ok.append(("verdict keeps v1 on a tie", verdict({"v1": {"pipeline": {"auto_acc": .9, "escalation_rate": .3}},
                                                     "v2": {"pipeline": {"auto_acc": .9, "escalation_rate": .3}}}) == "v1"))
    ok.append(("verdict adopts a strictly better v2", verdict({"v1": {"pipeline": {"auto_acc": .9, "escalation_rate": .3}},
                                                               "v2": {"pipeline": {"auto_acc": .9, "escalation_rate": .2}}}) == "v2"))
    for n, g in ok:
        print(("PASS " if g else "FAIL ") + n)
    return all(g for _, g in ok)


if __name__ == "__main__":
    sys.exit(main())
