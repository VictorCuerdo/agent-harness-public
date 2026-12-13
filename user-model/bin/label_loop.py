#!/usr/bin/env python3
"""Self-improving turn-labelling loop (both accounts). Hindsight state, Fable adjudication pool, frozen holdout, weekly optimizer.

  label_loop.py --status
  label_loop.py --backfill N         run the nightly tier policy on N historical turns (not holdout, not pool): tier 3 fills the pool
  label_loop.py --holdout-init       200 turns (100 per account, stratified by stored label, with a successor, disjoint from the pool),
                                     labelled once by Fable with hindsight -> <personal data>/holdout.jsonl + holdout.sha256
  label_loop.py --hindsight-eval     hindsight vs no hindsight on the cached reference labels and on the holdout (aggregates only)
  label_loop.py --set-state hs|v1    default state of the nightly labeller
  label_loop.py --optimize           one cycle: Fable proposes <= 2 revisions of the label criteria, each evaluated on the holdout;
                                     adopt only on the rule below (Mondays from ops/nightly.sh)
  label_loop.py --rollback [qN]      active question set -> qN (default: its parent)
  label_loop.py --selftest

Data (never exported; transcript text lives only in the transcripts themselves and in adopted examples):
  <data>/adjudicated.jsonl   pool: pointer + Fable label (+ the classifier's and Haiku's labels), per account; the example pool
  <personal data>/holdout.jsonl, holdout.sha256   pointers + Fable-hindsight labels + state hash; never read by the optimizer
  <personal data>/qsets.json   versioned label criteria (q1 = the built-in LABEL_DEFS), active version, hindsight state, history
  <personal data>/optimizer.jsonl   one row per cycle: aggregates and decisions only
The optimizer only gets holdout_compare(): aggregate metrics, never holdout labels or text. Examples come from Fable adjudications of
the pool, never from the classifier's outputs (vendor contract: no training or distillation on them).
Adoption rule (fixed before any candidate was seen): kappa gain >= 0.02 AND paired-bootstrap 95% lower bound of the gain > 0 AND no
class recall (classes with >= 10 holdout items) drops by more than 0.05 AND < 5% of the items failed to get an answer.
"""
import argparse
import concurrent.futures as cf
import copy
import hashlib
import json
import random
import sys
import threading
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
if __name__ == "__main__":
    sys.modules.setdefault("label_loop", sys.modules[__name__])  # one instance: label_turns imports label_loop lazily
import label_turns as lt  # noqa: E402
import label_v2 as lv  # noqa: E402
import umlib  # noqa: E402

sys.path.insert(0, str(umlib.CODE.parent / "shared"))
import decide  # noqa: E402
from decide import decide_ex  # noqa: E402

FABLE = {"cap": 1.0, "spent": 0.0}  # USD per process (nightly 1, optimizer 3, holdout-init 3); tier 3 and every Fable call here
FABLE_LOCK = threading.Lock()
SEED, BOOTS, MIN_DK, MIN_CLS, MAX_DROP, MAX_DROPPED = 20261122, 2000, 0.02, 10, 0.05, 0.05
HOLDOUT_N, MIN_POOL_ERRORS = 100, 10  # per account; classifier errors (vs Fable) needed before the optimizer has anything to learn from


def fable_left():
    return FABLE["cap"] - FABLE["spent"]


# ---- stores ----------------------------------------------------------------------------------------
def _p():
    return umlib.DATA["personal"]


def load_q():
    p = _p() / "qsets.json"
    if p.exists():
        return json.loads(p.read_text())
    return {"state": "v1", "active": "q1", "versions": {"q1": {"criteria": None, "parent": None, "note": "built-in LABEL_DEFS"}}, "history": []}


def save_q(q):
    umlib.write_if_changed(_p() / "qsets.json", json.dumps(q, indent=1, ensure_ascii=False, sort_keys=True) + "\n")


def active_state():
    return load_q()["state"]


def active_criteria():
    """Criteria of the active label question version; None = the built-in LABEL_DEFS (q1)."""
    q = load_q()
    return q["versions"][q["active"]]["criteria"]


def pool_rows(acct):
    return umlib.read_jsonl(umlib.DATA[acct] / "adjudicated.jsonl")


def holdout_rows():
    return umlib.read_jsonl(_p() / "holdout.jsonl")


def pool_add(acct, rows):
    """Append Fable adjudications (pointer + labels). A holdout turn never enters the pool; a turn enters it once."""
    hold = {(r["acct"], r["s"], r["t"]) for r in holdout_rows()}
    have = {(r["s"], r["t"]) for r in pool_rows(acct)}
    new = [r for r in rows if (acct, r["s"], r["t"]) not in hold and (r["s"], r["t"]) not in have]
    umlib.append_jsonl(umlib.DATA[acct] / "adjudicated.jsonl", new)
    return len(new)


def _sha(x):
    return hashlib.sha256(json.dumps(x, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()).hexdigest()


def holdout_load():
    rows, hp = holdout_rows(), _p() / "holdout.sha256"
    if not rows or not hp.exists():
        raise SystemExit("no holdout: run label_loop.py --holdout-init")
    if _sha(rows) != hp.read_text().strip():
        raise SystemExit("holdout.jsonl does not match holdout.sha256 (modified): refusing to evaluate")
    return rows


def load_turns(keys):
    """{(acct, s, t): turn} for the wanted pointers, re-extracted from the transcripts (redacted, with successors)."""
    want, out, seen = {(a, s) for a, s, _ in keys}, {}, set()
    for path, dirname, cfg, acct in lt.all_files():
        if (acct, path.stem) in want:
            for t in lt.extract(path, dirname, cfg, acct, seen):
                if (acct, t["s"], t["t"]) in keys:
                    out[(acct, t["s"], t["t"])] = t
    return out


# ---- fable labelling -------------------------------------------------------------------------------
def fable_label(items, call_budget=0.6, jobs=3):
    """items [(acct, turn)] -> {(acct, s, t): (label, sub, rt)}; hindsight prompt, stops cleanly when the Fable cap is hit."""
    out = {}
    bs = []
    for a in umlib.ACCOUNTS:
        mine = [t for ac, t in items if ac == a]
        bs += [(a, mine[i:i + 20]) for i in range(0, len(mine), 20)]

    def work(ab):
        a, b = ab
        with FABLE_LOCK:
            left = fable_left()
            if left <= 0.01:
                return a, b, {}, "fable cap"
            r, u, e = lt.label_batch(b, lt.ADJ_MODEL, a, min(call_budget, left), hindsight=True)
            FABLE["spent"] += u
        return a, b, r, e

    with cf.ThreadPoolExecutor(max_workers=jobs) as ex:
        for a, b, r, e in ex.map(work, bs):
            for i, v in r.items():
                out[(a, b[i]["s"], b[i]["t"])] = v
            print(f"  fable batch {a}: {len(r)}/{len(b)} (spent ${FABLE['spent']:.3f}/{FABLE['cap']})" + (f" ({e[:80]})" if e else ""), flush=True)
    return out


# ---- evaluation -------------------------------------------------------------------------------------
def _predict(items, variant, criteria, jobs=4):
    """[(label, p) | None] per item through decide(): the classifier alone (no cascade)."""
    q = lv.question_set(variant, criteria)["label"]

    def one(it):
        a = decide_ex(lv.turn_state(it[1], variant), {"label": q}, provenance=it[0], purpose="label_eval")[0]["label"]
        return (a["choice"], a["p"]) if a else None

    with cf.ThreadPoolExecutor(max_workers=jobs) as ex:
        return list(ex.map(one, items))


def _metrics(rp, cats, tau):
    """rp = [(ref, (pred, p))] -> aggregates."""
    n, refn = len(rp), Counter(r for r, _ in rp)
    cov = [pr[0] == r for r, pr in rp if pr[1] >= tau]
    return {"kappa": lt.kappa([(pr[0], r) for r, pr in rp], cats), "raw": round(sum(pr[0] == r for r, pr in rp) / n, 3),
            "recall": {c: round(sum(pr[0] == c for r, pr in rp if r == c) / refn[c], 3) for c in sorted(refn)}, "ref_n": dict(sorted(refn.items())),
            "coverage": round(len(cov) / n, 3), "acc_at_tau": round(sum(cov) / len(cov), 3) if cov else None, "tau": tau}


def compare(items, a, b, tau=None, boots=BOOTS):
    """items [(acct, turn, ref_label)]; a, b = (state variant, criteria | None = active). Aggregates and the adoption verdict for
    b over a, nothing per item. Paired bootstrap over items for the kappa gain (2.5th percentile of the resampled gains)."""
    tau = lt.EXT_THRESHOLD if tau is None else tau
    pa, pb = _predict(items, *a), _predict(items, *b)
    ok = [(it[2], x, y) for it, x, y in zip(items, pa, pb) if x and y]
    n = len(ok)
    out = {"n": n, "dropped": len(items) - n}
    if n < 20:
        return {**out, "adopt": False, "why": ["fewer than 20 usable items"]}
    cats = sorted({r for r, _, _ in ok} | {x[0] for _, x, _ in ok} | {y[0] for _, _, y in ok})
    ma, mb = _metrics([(r, x) for r, x, _ in ok], cats, tau), _metrics([(r, y) for r, _, y in ok], cats, tau)
    rnd, diffs = random.Random(SEED), []
    for _ in range(boots):
        s = [ok[rnd.randrange(n)] for _ in range(n)]
        diffs.append(lt.kappa([(y[0], r) for r, _, y in s], cats) - lt.kappa([(x[0], r) for r, x, _ in s], cats))
    diffs.sort()
    lb, dk = round(diffs[int(0.025 * boots)], 3), round(mb["kappa"] - ma["kappa"], 3)
    drops = {c: round(ma["recall"][c] - mb["recall"].get(c, 0), 3) for c in ma["recall"] if ma["ref_n"][c] >= MIN_CLS}
    worst = max(drops, key=drops.get) if drops else None
    why = [m for bad, m in ((dk < MIN_DK, f"kappa gain {dk} < {MIN_DK}"), (lb <= 0, f"bootstrap lower bound {lb} <= 0"),
                            (worst and drops[worst] > MAX_DROP, f"recall of {worst} drops {drops.get(worst)} > {MAX_DROP}"),
                            (out["dropped"] > MAX_DROPPED * len(items), f"{out['dropped']} of {len(items)} items without an answer")) if bad]
    return {**out, "a": ma, "b": mb, "delta_kappa": dk, "boot_lb95": lb, "worst_recall_drop": [worst, drops.get(worst)], "adopt": not why, "why": why}


def holdout_compare(a, b):
    """The only window onto the holdout for the optimizer: aggregates + verdict. Items whose transcript text changed or vanished are skipped."""
    rows = holdout_load()
    turns = load_turns({(r["acct"], r["s"], r["t"]) for r in rows})
    items = [(r["acct"], turns[k], r["label"]) for r in rows if (k := (r["acct"], r["s"], r["t"])) in turns
             and _sha(lv.turn_state(turns[k], "hs")) == r["state_sha"]]
    return {**compare(items, a, b), "holdout_rows": len(rows)}


def ref_compare(model, a, b):
    """Same on the cached reference labels of one model (validation.jsonl: pointers + labels)."""
    refs = {(x["acct"], x["s"], x["t"]): x["label"] for x in umlib.read_jsonl(umlib.CODE / "validation.jsonl") if x["model"] == model}
    turns = load_turns(set(refs))
    return compare([(k[0], turns[k], refs[k]) for k in refs if k in turns], a, b)


# ---- holdout ----------------------------------------------------------------------------------------
def holdout_init(args):
    """Create the holdout, or complete one that a cap left short (adds only the missing turns of the short accounts, never touches
    existing rows). A full holdout is frozen: refused."""
    old = holdout_rows()
    if old:
        holdout_load()
    need = {a: args.holdout_n - sum(r["acct"] == a for r in old) for a in umlib.ACCOUNTS}
    if all(v <= 0 for v in need.values()):
        raise SystemExit("holdout exists and is complete: frozen, refusing to change it")
    FABLE["cap"] = args.max_usd
    taken = {(a, r["s"], r["t"]) for a in umlib.ACCOUNTS for r in pool_rows(a)} | {(r["acct"], r["s"], r["t"]) for r in old}
    chosen = []
    for a in umlib.ACCOUNTS:
        if need[a] <= 0:
            continue
        rows = [dict(r, acct=a) for r in umlib.read_jsonl(umlib.DATA[a] / "labels.jsonl") if (a, r["s"], r["t"]) not in taken]
        turns = load_turns({(a, r["s"], r["t"]) for r in rows})
        rows = [r for r in rows if turns.get((a, r["s"], r["t"]), {}).get("next_user")]  # hindsight needs a successor
        chosen += [(a, turns[(a, r["s"], r["t"])]) for r in lt.sample_rows(rows, need[a])]
    got = fable_label(chosen, jobs=args.jobs)
    miss = [it for it in chosen if (it[0], it[1]["s"], it[1]["t"]) not in got]
    if miss:
        got.update(fable_label(miss, jobs=args.jobs))
    rows = sorted(old + [{"acct": a, "s": t["s"], "t": t["t"], "label": got[(a, t["s"], t["t"])][0], "sub": got[(a, t["s"], t["t"])][1],
                    "rt": got[(a, t["s"], t["t"])][2], "state_sha": _sha(lv.turn_state(t, "hs"))} for a, t in chosen if (a, t["s"], t["t"]) in got],
                  key=lambda r: (r["acct"], r["s"], r["t"]))
    if len(rows) == len(old):
        raise SystemExit("no holdout labels obtained")
    umlib.write_if_changed(_p() / "holdout.jsonl", umlib.jsonl_text(rows))
    umlib.write_if_changed(_p() / "holdout.sha256", _sha(rows) + "\n")
    print(f"holdout: {len(rows)} turns ({', '.join(f'{a} {sum(r['acct'] == a for r in rows)}' for a in umlib.ACCOUNTS)}), "
          f"sha256 {_sha(rows)[:16]}, Fable spend ${FABLE['spent']:.3f}")


# ---- optimizer --------------------------------------------------------------------------------------
PROPOSE = """You improve the label question of a classifier that labels one USER turn of a coding-assistant session (any language, with the
assistant's previous message tail as context) with exactly one label. Below: the current criteria per label, how the classifier's choices
differed from a stronger adjudicator on recent turns (count of classifier label -> adjudicated label; the adjudicated label is the truth), and
numbered adjudicated examples (system-supplied; you refer to them by number and never write examples yourself).

Propose at most 2 candidate revisions that would remove these confusions. A revision may sharpen a label's "what" (one sentence, under 300
characters), add a "not_for" (under 300 characters: what the label must not be used for, naming the label to use instead), and pick up to 2
examples per confused pair "A|B" (labels A and B) by example number. Change only labels involved in the confusions. Keep the meaning of every
label; do not invent labels.

Current criteria:
{criteria}

Confusions (classifier -> adjudicated: count):
{conf}

Examples:
{examples}

Return only JSON: {{"candidates":[{{"rationale":"one sentence","criteria":{{"LABEL":{{"what":"...","not_for":"..."}}}},"examples":{{"A|B":[1,2]}}}}]}}"""


def _norm(crit):
    return {k: (dict(v) if isinstance(v, dict) else {"what": v}) for k, v in (crit or lt.LABEL_DEFS).items()}


def _example(t):
    return f'assistant: "{lt.clip(t["assistant"], 200)}" | user: "{lt.clip(t["user"], 220)}"'


def build_candidate(base, prop, pool):
    """Validated revision of the normalized criteria `base`. pool = {number: (label, example text)}. None when the proposal is unusable."""
    cand, changed = copy.deepcopy(base), False
    for lab, e in (prop.get("criteria") or {}).items():
        if lab in cand and isinstance(e, dict):
            for k in ("what", "not_for"):
                if isinstance(e.get(k), str) and e[k].strip():
                    cand[lab][k] = e[k].strip()[:300]
                    changed = True
    per_label = {}
    for pair, ids in (prop.get("examples") or {}).items():
        ab = pair.split("|")
        if len(ab) != 2 or not all(x in cand for x in ab) or not isinstance(ids, list):
            continue
        for i in ids[:2]:  # at most 2 examples per confused pair
            if isinstance(i, int) and i in pool and pool[i][0] in ab:
                per_label.setdefault(pool[i][0], []).append(pool[i][1])
    for lab, ex in per_label.items():
        cand[lab]["examples"] = list(dict.fromkeys(ex))[:4]
        changed = True
    return cand if changed and cand != base else None


def set_state(target, force=False):
    """Switch the nightly state. Hindsight (hs) is adopted only when it passes the same holdout rule as a question set."""
    q = load_q()
    if target == q["state"]:
        print(f"nightly state already {target}")
        return True
    if target == "hs" and not force:
        r = holdout_compare((q["state"], None), ("hs", None))
        if not r.get("adopt"):
            print("hindsight not adopted: " + "; ".join(r.get("why") or ["no holdout result"]))
            return False
    q["history"].append({"ts": umlib.today(), "event": "state", "from": q["state"], "to": target, "forced": bool(force)})
    q["state"] = target
    save_q(q)
    print(f"nightly state: {target}")
    return True


def optimize(args):
    FABLE["cap"] = args.max_usd
    if load_q()["state"] == "v1" and holdout_rows():
        set_state("hs")  # weekly re-check: hindsight is adopted automatically only if it wins on the holdout
    if not holdout_rows():
        print("no holdout yet: run label_loop.py --holdout-init")
        return 0
    holdout_load()  # verifies the hash up front; the rows themselves stay inside holdout_compare()
    q = load_q()
    state, base = q["state"], q["versions"][q["active"]]["criteria"]
    errs = [dict(r, acct=a) for a in umlib.ACCOUNTS for r in pool_rows(a) if r.get("ext_label") and r["ext_label"] != r["label"]]
    if len(errs) < MIN_POOL_ERRORS:
        print(f"pool holds {len(errs)} classifier errors (< {MIN_POOL_ERRORS}): nothing to learn from yet")
        return 0
    conf = Counter(f"{r['ext_label']} -> {r['label']}" for r in errs)
    # example texts from both accounts (CEO 2026-11-22: personal and corporate both feed the loop)
    mine = errs[-40:]
    turns = load_turns({(r["acct"], r["s"], r["t"]) for r in mine})
    pool = {n: (r["label"], _example(turns[(r["acct"], r["s"], r["t"])])) for n, r in enumerate(mine, 1) if (r["acct"], r["s"], r["t"]) in turns}
    prompt = PROPOSE.format(criteria=json.dumps(_norm(base), ensure_ascii=False, indent=1),
                            conf="\n".join(f"{k}: {v}" for k, v in conf.most_common(12)),
                            examples="\n".join(f'{n}. [{lab}] {ex}' for n, (lab, ex) in pool.items()))
    text, usd, err = umlib.claude_json(prompt, lt.ADJ_MODEL, "personal", budget=min(1.5, fable_left()), system="You output only the requested JSON.")
    FABLE["spent"] += usd
    log = {"ts": umlib.today(), "base": q["active"], "state": state, "pool_errors": len(errs), "proposer_usd": round(usd, 3), "candidates": [], "adopted": None}
    try:
        props = json.loads(text[text.index("{"):text.rindex("}") + 1])["candidates"][:2] if not err else []
    except (ValueError, KeyError, TypeError):
        props = []
    for pr in props:
        cand = build_candidate(_norm(base), pr, pool) if isinstance(pr, dict) else None
        if cand is None:
            log["candidates"].append({"unusable": True})
            continue
        res = holdout_compare((state, base), (state, cand))
        log["candidates"].append({"rationale": str(pr.get("rationale"))[:200], "criteria": cand, **{k: res.get(k) for k in (
            "n", "dropped", "delta_kappa", "boot_lb95", "worst_recall_drop", "adopt", "why")}, "kappa_active": res.get("a", {}).get("kappa"),
            "kappa_candidate": res.get("b", {}).get("kappa")})
    best = max((c for c in log["candidates"] if c.get("adopt")), key=lambda c: c["delta_kappa"], default=None)
    if best:
        name = f"q{len(q['versions']) + 1}"
        q["versions"][name] = {"criteria": best["criteria"], "parent": q["active"], "ts": umlib.today(),
                               "metrics": {k: best[k] for k in ("delta_kappa", "boot_lb95", "kappa_active", "kappa_candidate", "n")}}
        q["history"].append({"ts": umlib.today(), "event": "adopt", "from": q["active"], "to": name})
        q["active"], log["adopted"] = name, name
        save_q(q)
    log["fable_usd"] = round(FABLE["spent"], 3)
    umlib.append_jsonl(_p() / "optimizer.jsonl", [log])
    for i, c in enumerate(log["candidates"], 1):
        print(f"candidate {i}: " + ("unusable proposal" if c.get("unusable") else
              f"kappa {c['kappa_active']} -> {c['kappa_candidate']} (gain {c['delta_kappa']}, bootstrap lb95 {c['boot_lb95']}, worst recall drop "
              f"{c['worst_recall_drop']}, n {c['n']}): " + ("ADOPT-ELIGIBLE" if c["adopt"] else "reject: " + "; ".join(c["why"]))))
    print(f"adopted {log['adopted']}" if log["adopted"] else f"no candidate adopted; active stays {q['active']}", f"(Fable ${FABLE['spent']:.3f})")
    return 0


def rollback(to):
    q = load_q()
    to = to or q["versions"][q["active"]]["parent"]
    if to not in q["versions"]:
        raise SystemExit(f"unknown version {to!r}; have {sorted(q['versions'])}")
    q["history"].append({"ts": umlib.today(), "event": "rollback", "from": q["active"], "to": to})
    q["active"] = to
    save_q(q)
    print(f"active question set: {to}")


def backfill(n, args):
    """Run the nightly policy on n historical turns (not holdout, not pool) so tier 3 fills the pool; labels are not written."""
    FABLE["cap"] = args.max_usd
    model = "ext:" + decide._cfg("DECIDE_BACKEND")
    hold = {(r["acct"], r["s"], r["t"]) for r in holdout_rows()}
    rnd = random.Random(SEED)
    for a in umlib.ACCOUNTS:
        have = {(r["s"], r["t"]) for r in pool_rows(a)}
        rows = [r for r in umlib.read_jsonl(umlib.DATA[a] / "labels.jsonl") if (a, r["s"], r["t"]) not in hold and (r["s"], r["t"]) not in have]
        rnd.shuffle(rows)
        per, rows = n // 2, rows[:n]  # n // 2 per account; the turns without a successor are skipped, hence the spare rows
        turns = load_turns({(a, r["s"], r["t"]) for r in rows})
        ts = [turns[k] for r in rows if (k := (a, r["s"], r["t"])) in turns and turns[k].get("next_user")][:per]
        before = len(pool_rows(a))
        for i in range(0, len(ts), 20):
            lt.ext_batch(ts[i:i + 20], model, a)
        print(f"backfill {a}: {len(ts)} turns, pool +{len(pool_rows(a)) - before} (Fable ${FABLE['spent']:.3f}/{FABLE['cap']})", flush=True)


def status():
    q = load_q()
    print(json.dumps({"state": q["state"], "active": q["active"], "versions": sorted(q["versions"]),
                      "pool": {a: len(pool_rows(a)) for a in umlib.ACCOUNTS},
                      "pool_errors": {a: sum(bool(r.get("ext_label")) and r["ext_label"] != r["label"] for r in pool_rows(a)) for a in umlib.ACCOUNTS},
                      "holdout": len(holdout_rows()), "holdout_sha256": (_p() / "holdout.sha256").read_text().strip()[:16] if (_p() / "holdout.sha256").exists() else None,
                      "history": q["history"][-5:]}, indent=1))


# ---- selftest (offline: fake decide, fake labeller, fake proposer, temp data dirs) -----------------
def _selftest():
    import tempfile
    import types
    global decide_ex, load_turns
    sv = (decide_ex, load_turns, umlib.DATA, lt.label_batch, umlib.claude_json, dict(FABLE))
    tmp = Path(tempfile.mkdtemp(prefix="loop-selftest-"))
    umlib.DATA = {a: tmp / a for a in umlib.ACCOUNTS}
    ok = []
    try:
        # 1. successors from a transcript (compact JSON: extract pre-filters on it)
        tp = tmp / "sess.jsonl"
        ev = lambda kind, text: json.dumps({"type": kind, "uuid": text[:8], "origin": {"kind": "human"}, "message": {"role": kind, "content": text}} if kind == "user"  # noqa: E731
                                           else {"type": "assistant", "message": {"role": "assistant", "content": [{"type": "text", "text": text}]}}, separators=(",", ":"))
        tp.write_text("\n".join([ev("user", "first request"), ev("assistant", "reply one"), ev("user", "second request"), ev("assistant", "reply two")]) + "\n")
        ts = lt.extract(tp, "proj", "personal", "personal", set())
        ok += [("extract: successors of a turn", ts[0].get("next_assistant") == "reply one" and ts[0].get("next_user") == "second request"),
               ("extract: last turn has its reply and no next_user", ts[1].get("next_assistant") == "reply two" and "next_user" not in ts[1])]
        # 2. hindsight state and question sets
        st = lv.turn_state(ts[1], "hs")
        ok += [("hs state: successors only when they exist", set(st) == {"first_turn_of_session", "assistant_previous_message_tail", "user_turn", "assistant_next_reply_tail"}
                and lv.turn_state(ts[0], "hs")["next_user_turn"] == "second request"),
               ("v1 question set unchanged while q1 is active", lv.question_set("v1") is lt.EXT_QUESTIONS),
               ("hs question set carries the hindsight note", "hindsight" in lv.question_set("hs")["label"]["instructions"])]
        # 3. compare(): adoption rule on synthetic items; fake classifier = reference label unless the config's criteria say otherwise
        labs = ["APPROVE", "STEER", "INFO"]
        items = [("personal", {"s": "x", "t": i, "first": False, "assistant": "", "user": f"u{i}"}, labs[i % 3]) for i in range(60)]

        def fake_decide(state, qs, **kw):
            i = int(state["user_turn"][1:])
            ref, crit = labs[i % 3], qs["label"]["criteria"]
            v = crit.get("APPROVE")
            mode = v["what"] if isinstance(v, dict) else "base"
            wrong = {"base": i % 3 == 1, "same": i % 3 == 1, "better": False, "recall_drop": i % 6 == 0}[mode]
            lab = labs[(i + 1) % 3] if wrong else ref
            return ({"label": {"choice": lab, "p": 0.95, "probabilities": {lab: 0.95}}}, {"usd": 0.0, "secs": 0, "in_tokens": 1, "status": "ok", "cache_hit": False})

        decide_ex = fake_decide
        mk = lambda w: {**{l: l for l in labs}, "APPROVE": {"what": w}}  # noqa: E731
        base_c = mk("base")
        r_better = compare(items, ("v1", base_c), ("v1", mk("better")), boots=200)
        r_same = compare(items, ("v1", base_c), ("v1", mk("same")), boots=200)
        r_drop = compare(items, ("v1", base_c), ("v1", mk("recall_drop")), boots=200)
        ok += [("compare: a clearly better config is adopt-eligible", r_better["adopt"] and r_better["delta_kappa"] >= MIN_DK and r_better["boot_lb95"] > 0),
               ("compare: an equal config is rejected (gain < 0.02)", not r_same["adopt"] and any("kappa gain" in w for w in r_same["why"])),
               ("compare: a recall drop > 0.05 on a class with >= 10 items blocks adoption", not r_drop["adopt"] and r_drop["worst_recall_drop"][1] > MAX_DROP),
               ("compare: aggregates only", not any(k in json.dumps(r_better) for k in ('"user"', "u12", '"label"')))]
        # 4. holdout: frozen, hashed, disjoint from the pool, evaluated only through holdout_compare
        turns = {}
        for a in umlib.ACCOUNTS:
            rows = []
            for i in range(60):
                t = {"s": f"{a}s", "t": i, "first": False, "assistant": "", "user": f"u{i}", "next_user": "n"}
                turns[(a, t["s"], i)] = t
                rows.append({"s": t["s"], "t": i, "label": labs[i % 3]})
            umlib.append_jsonl(umlib.DATA[a] / "labels.jsonl", rows)
        load_turns = lambda keys: {k: v for k, v in turns.items() if k in keys}  # noqa: E731
        lt.label_batch = lambda b, model, acct, budget, hindsight=False: ({i: (labs[int(t["user"][1:]) % 3], None, None) for i, t in enumerate(b)}, 0.01, None)
        pool_add("personal", [{"s": "personals", "t": 0, "label": "STEER"}])
        ns = types.SimpleNamespace(max_usd=3.0, holdout_n=20, jobs=1)
        holdout_init(ns)
        hr = holdout_rows()
        ok += [("holdout: 20 per account, sorted, pointer rows with a state hash",
                len(hr) == 40 and {r["acct"] for r in hr} == {"personal", "corporate"} and all(set(r) == {"acct", "s", "t", "label", "sub", "rt", "state_sha"} for r in hr)),
               ("holdout: disjoint from the pool", ("personals", 0) not in {(r["s"], r["t"]) for r in hr}),
               ("holdout: hash file matches", (umlib.DATA["personal"] / "holdout.sha256").read_text().strip() == _sha(hr))]
        try:
            holdout_init(ns)
            again = False
        except SystemExit:
            again = True
        n_pool = pool_add(hr[0]["acct"], [{"s": hr[0]["s"], "t": hr[0]["t"], "label": "X"}])
        hc = holdout_compare(("v1", base_c), ("v1", mk("better")))
        ok += [("holdout: a second init refuses to overwrite", again), ("holdout: a holdout turn never enters the pool", n_pool == 0),
               ("holdout_compare: aggregates only, no labels or text", "n" in hc and not any(k in json.dumps(hc) for k in ('"s"', "u12", "state_sha")))]
        (umlib.DATA["personal"] / "holdout.jsonl").write_text(umlib.jsonl_text([dict(hr[0], label="CORRECT")] + hr[1:]))
        try:
            holdout_compare(("v1", base_c), ("v1", base_c))
            tamper = False
        except SystemExit:
            tamper = True
        (umlib.DATA["personal"] / "holdout.jsonl").write_text(umlib.jsonl_text(hr))
        ok += [("holdout: a modified file is refused", tamper)]
        drop = {(r["s"], r["t"]) for r in [x for x in hr if x["acct"] == "corporate"][:5]}
        short = [r for r in hr if (r["s"], r["t"]) not in drop]
        (umlib.DATA["personal"] / "holdout.jsonl").write_text(umlib.jsonl_text(short))
        (umlib.DATA["personal"] / "holdout.sha256").write_text(_sha(short) + "\n")
        holdout_init(ns)
        hr2 = holdout_rows()
        ok += [("holdout: one a cap left short is completed, existing rows untouched",
                len(hr2) == 40 and all(r in hr2 for r in short) and (umlib.DATA["personal"] / "holdout.sha256").read_text().strip() == _sha(hr2))]
        hr = hr2
        # 5. optimizer cycle: adopt a good proposal, reject a bad one; versions and rollback
        for i in range(12):
            pool_add("personal", [{"s": "personals", "t": 100 + i, "label": "STEER", "ext_label": "INFO", "ext_p": 0.5, "haiku_label": "INFO"}])
        turns.update({("personal", "personals", 100 + i): {"s": "personals", "t": 100 + i, "first": False, "assistant": "a", "user": f"u{i}"} for i in range(12)})
        prop = {"candidates": [{"rationale": "r", "criteria": {"APPROVE": {"what": "better"}}, "examples": {"STEER|INFO": [1, 2, 3]}}, {"criteria": {"nope": {"what": "x"}}}]}
        umlib.claude_json = lambda *a, **k: (json.dumps(prop), 0.2, None)
        optimize(types.SimpleNamespace(max_usd=3.0))
        q = load_q()
        lg = umlib.read_jsonl(umlib.DATA["personal"] / "optimizer.jsonl")[-1]
        ok += [("optimizer: good revision adopted as q2, bad proposal unusable", q["active"] == "q2" and lg["adopted"] == "q2" and lg["candidates"][1].get("unusable")),
               ("optimizer: at most 2 examples per pair, taken from the pool", len(q["versions"]["q2"]["criteria"]["STEER"]["examples"]) == 2
                and all("user:" in e for e in q["versions"]["q2"]["criteria"]["STEER"]["examples"])),
               ("optimizer: the nightly question set now uses q2", lv.question_set("v1")["label"]["criteria"]["APPROVE"]["what"] == "better"),
               ("optimizer: log row holds aggregates, no turn text", "u3" not in json.dumps({k: v for k, v in lg.items() if k != "candidates"}))]
        prop["candidates"] = [{"criteria": {"APPROVE": {"what": "same"}}}]
        optimize(types.SimpleNamespace(max_usd=3.0))
        ok += [("optimizer: a non-improving revision is rejected, active unchanged", load_q()["active"] == "q2" and umlib.read_jsonl(umlib.DATA["personal"] / "optimizer.jsonl")[-1]["adopted"] is None)]
        rollback(None)
        ok += [("rollback: back to q1, built-in question set again", load_q()["active"] == "q1" and lv.question_set("v1") is lt.EXT_QUESTIONS)]
        FABLE.update(cap=0.0, spent=0.0)
        got = fable_label([("personal", turns[("personal", "personals", 100)])])
        ok += [("fable cap: nothing is called once the cap is spent", got == {})]
    finally:
        decide_ex, load_turns, umlib.DATA, lt.label_batch, umlib.claude_json = sv[:5]
        FABLE.update(sv[5])
    for n, g in ok:
        print(("PASS " if g else "FAIL ") + n)
    return all(g for _, g in ok)


def main():
    ap = argparse.ArgumentParser()
    for f in ("selftest", "status", "holdout-init", "hindsight-eval", "optimize"):
        ap.add_argument("--" + f, action="store_true")
    ap.add_argument("--backfill", type=int, default=0)
    ap.add_argument("--set-state", choices=["v1", "hs"])
    ap.add_argument("--force", action="store_true", help="--set-state hs without the holdout check")
    ap.add_argument("--rollback", nargs="?", const="")
    ap.add_argument("--max-usd", type=float, default=3.0, help="Fable cap for this run")
    ap.add_argument("--holdout-n", type=int, default=HOLDOUT_N, help="turns per account")
    ap.add_argument("--jobs", type=int, default=3)
    a = ap.parse_args()
    if a.selftest:
        return 0 if _selftest() else 1
    if a.status:
        status()
    elif a.holdout_init:
        holdout_init(a)
    elif a.backfill:
        backfill(a.backfill, a)
    elif a.hindsight_eval:
        for name, res in (("reference fable (200, no hindsight in the reference)", ref_compare("fable", ("v1", None), ("hs", None))),
                          ("reference opus (cached)", ref_compare("opus", ("v1", None), ("hs", None))),
                          ("holdout (fable with hindsight)", holdout_compare(("v1", None), ("hs", None)))):
            print(f"== {name}\n" + json.dumps(res, indent=1))
    elif a.set_state:
        set_state(a.set_state, a.force)
    elif a.rollback is not None:
        rollback(a.rollback or None)
    elif a.optimize:
        return optimize(a)
    else:
        print(__doc__)
    return 0


if __name__ == "__main__":
    sys.exit(main())
