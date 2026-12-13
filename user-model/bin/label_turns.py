#!/usr/bin/env python3
"""Pass-1 labeller (review 3.7): label every typed user turn of the retained transcripts.

  label_turns.py                       incremental run over both config dirs (watermark per file)
  label_turns.py --max-calls 1         dry run of one batch (real call, real labels, counted in the cap)
  label_turns.py --validate 200        stratified sample re-labelled with --ref-model; writes validation.json
  label_turns.py --show-prompt         print the first batch prompt (no call)
  label_turns.py --selftest            offline check of the three-tier policy (fake classifier, no network)
  label_turns.py --ext-variant v2      use the experimental question set (label_v2.py); default = the active state in qsets.json
                                       ("v1", or "hs" = hindsight: next assistant reply + next user turn; label_loop.py owns the loop)

Routing: a transcript is labelled ONLY through the config dir of the account accounts.json classifies its project
to (corporate projects under ~/.claude/projects go through ~/.config/claude-corporate). Labels hold pointers
(sessionId#turn) and categories, never text. Credentials are redacted before any text leaves the machine.
"""
import argparse
import concurrent.futures as cf
import json
import random
import re
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import umlib  # noqa: E402

sys.path.insert(0, str(umlib.CODE.parent / "shared"))
from decide import decide_ex  # noqa: E402  (the outgoing gate, cache, budget and breaker live in decide.py)

LABELS = ["NEW_TASK", "APPROVE", "APPROVE_PARTIAL", "REJECT", "CORRECT", "ANSWER", "STATUS_CHECK", "STEER", "INFO"]
SUBS = ["wrong_content", "wrong_format", "wrong_scope", "missed_standing_rule", "too_long", "not_verified", "unnecessary_question"]
RTS = ["investigate", "idea-and-execute", "ops-change", "build-code", "comms-draft", "research-question", "record-keeping", "config-setup", "other"]
SKIP_PREFIX = ("<command-name>", "<command-message>", "<local-command", "This session is being continued", "[Request interrupted",
               "<task-notification", "Caveat:", "<bash-", "[Image: source")

SYSTEM = "You are a precise annotator. You output only a JSON array, no prose, no code fences."
PROMPT = """Label each USER turn from coding-assistant sessions. For each item you get the tail of the assistant's previous message
("assistant", may be empty) and the user's turn ("user", may be truncated, any language). Choose exactly one label:

NEW_TASK  starts a new work item unrelated to the previous thread (the first turn of a session usually is). Also set "rt".
APPROVE   accepts what the assistant proposed or did and lets it proceed (ok, yes, do it, option B, go ahead, thanks + continue).
APPROVE_PARTIAL  accepts some items and rejects or changes others (e.g. "1 yes, 2 no", "A but not B").
REJECT    declines a proposal or result without giving a different direction.
CORRECT   says the assistant's output or behaviour was wrong or not what he wanted. Also set "sub":
          wrong_content | wrong_format | wrong_scope | missed_standing_rule | too_long | not_verified | unnecessary_question
          (unnecessary_question = the assistant asked something that was already in the sources or obvious).
ANSWER    supplies information the assistant explicitly asked for, without approving or correcting.
STATUS_CHECK  asks how it is going, whether it is done, or for an update.
STEER     adds a requirement, changes priority or direction inside the same task without saying the previous output was wrong.
INFO      gives context, pasted material or an FYI without asking for anything new.

"rt" (only for NEW_TASK): investigate | idea-and-execute | ops-change | build-code | comms-draft | research-question | record-keeping | config-setup | other
If a turn both corrects and starts new work, prefer CORRECT. If unsure between APPROVE and ANSWER, choose APPROVE only when he
clearly lets the assistant proceed.

Items:
{items}

Return a JSON array with one object per item, in order: [{{"i":0,"label":"APPROVE","sub":null,"rt":null}}, ...]"""

# ---- external classifier backend (--model ext:<name>) ------------------------------------------
# Requests go through shared/decide.py (gate, cache, budget, breaker); the backend is DECIDE_BACKEND and its adapter lives
# in ~/.agents/adapters/<name>.py (local only, never exported). Needed here: MODEL_ID, PERSONAL_ONLY.
# A PERSONAL_ONLY adapter never receives corporate turns; failed items fall back to Haiku when labelling.
LABEL_DEFS = {
    "NEW_TASK": "starts a new work item unrelated to the previous thread (the first turn of a session usually is)",
    "APPROVE": "accepts what the assistant proposed or did and lets it proceed (ok, yes, do it, option B, go ahead, thanks + continue)",
    "APPROVE_PARTIAL": "accepts some items and rejects or changes others (e.g. '1 yes, 2 no', 'A but not B')",
    "REJECT": "declines a proposal or result without giving a different direction",
    "CORRECT": "says the assistant's output or behaviour was wrong or not what the user wanted",
    "ANSWER": "supplies information the assistant explicitly asked for, without approving or correcting",
    "STATUS_CHECK": "asks how it is going, whether it is done, or for an update",
    "STEER": "adds a requirement, changes priority or direction inside the same task without saying the previous output was wrong",
    "INFO": "gives context, pasted material or an FYI without asking for anything new",
}
SUB_DEFS = {
    "wrong_content": "the content or result was factually or technically wrong",
    "wrong_format": "the content was fine but the form, language or layout was wrong",
    "wrong_scope": "the assistant did too much, too little or the wrong part of the task",
    "missed_standing_rule": "the assistant broke a standing rule or preference the user had already given",
    "too_long": "the answer was too long or verbose",
    "not_verified": "the assistant claimed something without checking or testing it",
    "unnecessary_question": "the assistant asked something that was already in the sources or obvious",
}
RT_DEFS = {
    "investigate": "investigate an incident, report, thread or email", "idea-and-execute": "an idea to design and carry out",
    "ops-change": "change infrastructure, servers, network or operations", "build-code": "write or change code",
    "comms-draft": "draft a message to another person", "research-question": "research a question or compare options",
    "record-keeping": "record, log or update notes and memory", "config-setup": "configure tools, settings or accounts",
    "other": "none of the above",
}
EXT_QUESTIONS = {
    "label": {"type": "choice", "criteria": LABEL_DEFS, "instructions":
              "The state is one USER turn from a coding-assistant session (any language) plus the tail of the assistant's "
              "previous message. Classify what the user's turn does. If it both corrects and starts new work, choose CORRECT. "
              "Choose APPROVE over ANSWER only when the user clearly lets the assistant proceed."},
    "sub": {"type": "choice", "criteria": SUB_DEFS, "instructions":
            "Assume the user's turn says the assistant's previous output or behaviour was wrong. Which kind of error is it?"},
    "rt": {"type": "choice", "criteria": RT_DEFS, "instructions":
           "Assume the user's turn starts a new work item. What kind of request is it?"},
}
ADAPTERS = umlib.CODE.parent / "adapters"
_EXT = {}


def ext_adapter(model):
    if model in _EXT:
        return _EXT[model]
    import importlib.util
    name = model.split(":", 1)[1]
    spec = importlib.util.spec_from_file_location(f"adapter_{name}", ADAPTERS / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    _EXT[model] = _EXT[mod.MODEL_ID] = mod
    return mod


def turn_state(b):  # v1 state; label_v2.turn_state adds the code-computed field for v2
    return {"first_turn_of_session": b["first"], "assistant_previous_message_tail": b["assistant"], "user_turn": b["user"]}


# Three tiers (labeller_ab.py, 2026-11-22). Tier 1: p of the chosen label >= EXT_THRESHOLD -> accept. Tier 2: below it, accept
# when the external label equals Haiku's. Tier 3: they disagree -> ADJ_MODEL (Fable, hindsight items; lean claude_json) and a
# pointer + label row in <data>/adjudicated.jsonl (the example pool of label_loop.py). 0.92 = the lowest threshold whose accepted selection half (n=201) has a one-sided 95% Wilson lower bound
# >= 0.85 on agreement with the cached Opus labels. the state "v1" = the original single choice; "v2"/"v2es" (label_v2.py)
# lost to it on the test half (kappa 0.60/0.56 vs 0.69, more escalations) and stay off.
EXT_THRESHOLD = 0.92
ADJ_MODEL = "fable"
HS_IDLE_S = 6 * 3600  # hindsight state: a turn without a successor waits until its session file has been idle this long


def ext_batch(batch, model, acct, budget=0.5, fallback=True, threshold=None, variant=None):
    """Label each turn through decide(). Returns (res, usd, err, meta).
    fallback=True (labelling): corporate batches go to Haiku untouched; below the threshold the three-tier policy applies.
    fallback=False (validation): the adapter is measured pure, nothing is rerouted."""
    import label_v2  # lazy: label_v2 imports this module
    ad = ext_adapter(model)
    if getattr(ad, "PERSONAL_ONLY", True) and acct != "personal":
        if not fallback:
            return {}, 0.0, "external backend: personal account only", {}
        r, u, e = label_batch(batch, "haiku", acct, budget)  # never leaves the machine via the adapter
        return r, u, e, {i: {"by": "haiku"} for i in r}
    import label_loop as ll  # lazy: label_loop imports this module
    thr = EXT_THRESHOLD if threshold is None else threshold
    var = variant or ll.active_state()
    qs = label_v2.question_set(var)
    res, meta, usd, errs, low = {}, {}, 0.0, [], {}
    for i in range(len(batch)):
        ans, info = decide_ex(label_v2.turn_state(batch[i], var), qs, provenance=acct, purpose="label_turns", project=batch[i].get("proj"))
        usd += info["usd"]
        a = ans["label"]
        lab, pc = label_v2.combine(ans, label_v2.asked_question(batch[i]["assistant"])) if a else (None, 0.0)
        if lab not in LABELS:
            errs.append(info["status"] if a is None else f"bad label {lab!r}")
            continue
        if fallback and pc < thr:
            low[i] = {"ext_label": lab, "ext_p": round(pc, 3)}
            continue
        sub = (ans["sub"] or {}).get("choice") if lab == "CORRECT" else None
        rt = (ans["rt"] or {}).get("choice") if lab == "NEW_TASK" else None
        res[i] = (lab, sub if sub in SUBS else None, (rt if rt in RTS else "other") if lab == "NEW_TASK" else None)
        meta[i] = {"secs": info["secs"], "in_tokens": info["in_tokens"], "pc": round(pc, 3), "p": a["probabilities"], "by": ad.MODEL_ID, "tier": 1}
    err = f"ext errors {len(errs)}: {errs[0]}" if errs else None
    if fallback and len(res) < len(batch):
        todo = [i for i in range(len(batch)) if i not in res]
        r2, u2, e2 = label_batch([batch[i] for i in todo], "haiku", acct, budget)
        usd += u2
        esc = []
        for j, v in r2.items():
            i = todo[j]
            res[i] = v
            meta[i] = dict(low.get(i, {}), by="haiku")
            if i in low and v[0] == low[i]["ext_label"]:
                meta[i]["tier"] = 2
            elif i in low:
                esc.append(i)
        if esc:  # tier 3: the external classifier and Haiku disagree -> Fable with hindsight; cap hit or failure = left unlabelled, retried next run
            with ll.FABLE_LOCK:
                left = ll.fable_left()
                r3, u3, e3 = label_batch([batch[i] for i in esc], ADJ_MODEL, acct, min(budget, left), hindsight=True) if left > 0.01 else ({}, 0.0, "fable cap")
                ll.FABLE["spent"] += u3
            usd += u3
            rows = []
            for j, i in enumerate(esc):
                if j in r3:
                    rows.append({"ts": umlib.today(), "acct": acct, "s": batch[i]["s"], "t": batch[i]["t"], "label": r3[j][0], "sub": r3[j][1],
                                 "model": ADJ_MODEL, "hs": bool(batch[i].get("next_user") or batch[i].get("next_assistant")),
                                 "ext_label": low[i]["ext_label"], "ext_p": low[i]["ext_p"], "haiku_label": res[i][0]})
                    res[i] = r3[j]
                    meta[i] = dict(low[i], by=ADJ_MODEL, tier=3)
                else:
                    del res[i]
            ll.pool_add(acct, rows)
            e2 = (e2 or "") + (f" {ADJ_MODEL} {e3}" if e3 else "")
        err = (err or "") + f"; haiku cascade {len(r2)}/{len(todo)} ({len(low)} below p {thr}, {len(esc)} to {ADJ_MODEL})" + (f" ({e2})" if e2 else "")
    return res, usd, err, meta


# ---- extraction ------------------------------------------------------------------------------
def human_text(o):
    """Text of a typed human turn, or None."""
    if o.get("type") != "user" or o.get("isMeta") or o.get("isSidechain"):
        return None
    if (o.get("origin") or {}).get("kind") != "human" or o.get("turnOrigin") not in (None, "human"):
        return None
    m = (o.get("message") or {}).get("content")
    if isinstance(m, list):
        if any(x.get("type") == "tool_result" for x in m):
            return None
        m = "\n".join(x.get("text", "") for x in m if x.get("type") == "text")
    if not isinstance(m, str):
        return None
    t = m.strip()
    t = re.sub(r"<system-reminder>.*?</system-reminder>", "", t, flags=re.S).strip()
    if not t or t.startswith(SKIP_PREFIX):
        return None
    return t


def assistant_text(o):
    c = (o.get("message") or {}).get("content")
    if isinstance(c, list):
        return "\n".join(x.get("text", "") for x in c if x.get("type") == "text").strip()
    return c.strip() if isinstance(c, str) else ""


def clip(t, head, tail=0):
    if len(t) <= head + tail + 40:
        return t
    return t[:head] + f" [...{len(t) - head - tail} chars omitted...] " + (t[-tail:] if tail else "")


def extract(path, dirname, cfg, acct, seen):
    """Turn records of one transcript, in order. `seen` dedupes uuids across files. Each turn also gets its successors when they
    exist: next_assistant (tail of the assistant's reply to it) and next_user (the next typed turn): hindsight state."""
    turns, prev_asst, n, last = [], "", 0, None
    with open(path, errors="replace") as f:
        for line in f:
            head = line[:700]
            if '"type":"user"' in head:
                if '"tool_result"' in line[:3000]:
                    continue
            elif '"role":"assistant"' in head:
                try:
                    o = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if not o.get("isSidechain"):
                    t = assistant_text(o)
                    if t:
                        prev_asst = t
                continue
            else:
                continue
            try:
                o = json.loads(line)
            except json.JSONDecodeError:
                continue
            txt = human_text(o)
            if txt is None:
                continue
            n += 1  # ordinal counts every human turn of the file, so pointers stay stable across runs
            if last is not None:
                if prev_asst:
                    last["next_assistant"] = umlib.redact(clip(prev_asst[-500:], 500))
                last["next_user"] = umlib.redact(clip(txt, 300, 100))
            u = o.get("uuid")
            if u in seen:
                prev_asst, last = "", None
                continue
            seen.add(u)
            turns.append({"s": Path(path).stem, "t": n, "u": u, "ts": o.get("timestamp"),
                          "proj": dirname, "acct": acct, "cfg": cfg, "len": len(txt),
                          "first": n == 1, "assistant": umlib.redact(clip(prev_asst[-700:], 700)), "user": umlib.redact(clip(txt, 520, 160))})
            prev_asst, last = "", turns[-1]
    if last is not None and prev_asst:
        last["next_assistant"] = umlib.redact(clip(prev_asst[-500:], 500))
    return turns


def all_files(account=None):
    out = []
    for cfg, d, dirname, acct in umlib.project_dirs():
        if account and acct != account:
            continue
        out += [(f, dirname, cfg, acct) for f in sorted(d.glob("*.jsonl"))]
    return out


# ---- labelling -------------------------------------------------------------------------------
HS_NOTE = ('Items may also carry "assistant_next" (the tail of the assistant\'s reply to the user turn) and "user_next" (the user\'s following '
           'turn). They are hindsight: use them only as evidence of what the user turn meant, and label the user turn itself.\n\n')


def render(batch, hindsight=False):
    items = [{"i": i, "first_turn_of_session": b["first"], "assistant": b["assistant"], "user": b["user"],
              **({k: b[f] for k, f in (("assistant_next", "next_assistant"), ("user_next", "next_user")) if b.get(f)} if hindsight else {})}
             for i, b in enumerate(batch)]
    return (PROMPT.replace("Items:\n", HS_NOTE + "Items:\n") if hindsight else PROMPT).format(items=json.dumps(items, ensure_ascii=False, indent=0))


def parse(text, n):
    m = re.search(r"\[.*\]", text, re.S)
    if not m:
        return {}
    try:
        arr = json.loads(m.group(0))
    except json.JSONDecodeError:
        return {}
    out = {}
    for x in arr:
        if isinstance(x, dict) and isinstance(x.get("i"), int) and 0 <= x["i"] < n and x.get("label") in LABELS:
            sub = x.get("sub") if x.get("label") == "CORRECT" and x.get("sub") in SUBS else None
            rt = x.get("rt") if x.get("label") == "NEW_TASK" and x.get("rt") in RTS else ("other" if x.get("label") == "NEW_TASK" else None)
            out[x["i"]] = (x["label"], sub, rt)
    return out


def label_batch(batch, model, acct, budget, hindsight=False):
    if model.startswith("ext:") or model in _EXT:
        r, u, e, _ = ext_batch(batch, model, acct, budget)
        return r, u, e
    res, usd, err = {}, 0.0, None
    for _ in range(2):  # one retry for items the model skipped
        todo = [i for i in range(len(batch)) if i not in res]
        if not todo:
            break
        sub = [batch[i] for i in todo]
        text, u, err = umlib.claude_json(render(sub, hindsight), model, acct, budget=budget, system=SYSTEM)
        usd += u
        for j, v in parse(text, len(sub)).items():
            res[todo[j]] = v
        if err and "budget" in err.lower():
            break
    return res, usd, err


def run_labelling(args):
    labels_by_acct = {a: umlib.read_jsonl(umlib.DATA[a] / "labels.jsonl") for a in umlib.ACCOUNTS}
    done = {a: {(r["s"], r["t"]) for r in rows} for a, rows in labels_by_acct.items()}
    wm = {a: (json.loads((umlib.DATA[a] / "watermark.json").read_text()) if (umlib.DATA[a] / "watermark.json").exists() else {})
          for a in umlib.ACCOUNTS}
    seen = {r["u"] for rows in labels_by_acct.values() for r in rows if r.get("u")}
    pending = {a: [] for a in umlib.ACCOUNTS}
    stat, deferred = {}, set()
    import label_loop as ll
    ll.FABLE["cap"] = args.fable_usd
    hs = args.model.startswith("ext:") and (args.ext_variant or ll.active_state()) == "hs"
    for path, dirname, cfg, acct in all_files(args.account):
        key = str(path)
        mt = path.stat().st_mtime
        if wm[acct].get(key, {}).get("mtime") == mt:
            continue
        turns = [t for t in extract(path, dirname, cfg, acct, seen) if (t["s"], t["t"]) not in done[acct]]
        if hs and time.time() - mt < HS_IDLE_S:  # hindsight: wait for the successor turn (a session idle for 6 h is finished)
            keep = [t for t in turns if t.get("next_user")]
            if len(keep) < len(turns):
                deferred.add(key)
            turns = keep
        pending[acct] += turns
        stat[key] = (acct, mt)
    total = sum(len(v) for v in pending.values())
    print(f"pending turns: " + ", ".join(f"{a}={len(v)}" for a, v in pending.items()), flush=True)
    if args.show_prompt:
        first = next((v for v in pending.values() if v), [])[:args.batch]
        print(render(first))
        return
    batches = [(a, pending[a][i:i + args.batch]) for a in umlib.ACCOUNTS for i in range(0, len(pending[a]), args.batch)]
    if args.max_calls:
        batches = batches[:args.max_calls]
    complete = len(batches) == sum((len(v) + args.batch - 1) // args.batch for v in pending.values())
    spent, written, bad_batches = 0.0, {a: 0 for a in umlib.ACCOUNTS}, 0
    cap_hit = False
    run_spent = [0.0]

    def work(ab):
        a, b = ab
        if (args.cap and umlib.spend_total() >= args.cap) or run_spent[0] >= args.max_usd:
            return a, b, None, 0.0, "cap", {}
        if args.model.startswith("ext:"):
            r, u, e, m = ext_batch(b, args.model, a, args.call_budget, threshold=args.ext_threshold, variant=args.ext_variant)
        else:
            (r, u, e), m = label_batch(b, args.model, a, args.call_budget), {}
        run_spent[0] += u
        return a, b, r, u, e, m

    with cf.ThreadPoolExecutor(max_workers=args.jobs) as ex:
        for a, b, res, usd, err, meta in ex.map(work, batches):
            if err == "cap":
                cap_hit = True
                continue
            spent += usd
            rows = []
            for i, t in enumerate(b):
                if i in res:
                    lab, sub, rt = res[i]
                    rows.append({"s": t["s"], "t": t["t"], "u": t["u"], "ts": t["ts"], "proj": t["proj"], "label": lab,
                                 "sub": sub, "rt": rt, "len": t["len"], "first": t["first"],
                                 "model": meta.get(i, {}).get("by", args.model),
                                 **{k: meta[i][k] for k in ("pc", "ext_label", "ext_p", "tier") if k in meta.get(i, {})}})
            if len(rows) < len(b):
                bad_batches += 1
            umlib.append_jsonl(umlib.DATA[a] / "labels.jsonl", rows)
            written[a] += len(rows)
            print(f"  batch {a}: {len(rows)}/{len(b)} labelled, ${usd:.4f}, total ledger ${umlib.spend_total():.3f}"
                  + (f" ({err[:80]})" if err else ""), flush=True)
    # watermark only when every pending turn of every file got a label
    if complete and not cap_hit and bad_batches == 0:
        for key, (acct, mt) in stat.items():
            if key not in deferred:
                wm[acct][key] = {"mtime": mt}
        for a in umlib.ACCOUNTS:
            umlib.write_if_changed(umlib.DATA[a] / "watermark.json", json.dumps(wm[a], indent=1, sort_keys=True) + "\n")
    if deferred:
        print(f"deferred: {len(deferred)} file(s) hold turns awaiting a successor", flush=True)
    print(f"labelled {written}, spent ${spent:.4f}, ledger ${umlib.spend_total():.3f}" + (" (CAP REACHED)" if cap_hit else ""))


# ---- validation ------------------------------------------------------------------------------
def kappa(pairs, cats):
    n = len(pairs)
    po = sum(a == b for a, b in pairs) / n
    pe = sum((sum(a == c for a, _ in pairs) / n) * (sum(b == c for _, b in pairs) / n) for c in cats)
    return round((po - pe) / (1 - pe), 3) if pe < 1 else 1.0


def sample_rows(rows, n):
    """Stratified sample of label rows: seeded shuffle per pass-1 label, then round-robin over the labels (rare ones covered)."""
    rnd = random.Random(20261121)
    by = {}
    for r in rows:
        by.setdefault(r["label"], []).append(r)
    for v in by.values():
        rnd.shuffle(v)
    sample = []
    while len(sample) < min(n, len(rows)):
        progressed = False
        for lab in sorted(by):
            if by[lab] and len(sample) < n:
                sample.append(by[lab].pop())
                progressed = True
        if not progressed:
            break
    return sample


def run_validation(args):
    rows = []
    for a in umlib.ACCOUNTS:
        rows += [dict(r, acct=a) for r in umlib.read_jsonl(umlib.DATA[a] / "labels.jsonl")]
    if args.cand_model.startswith("ext:"):
        ad = ext_adapter(args.cand_model)
        args.cand_model = ad.MODEL_ID  # cache key: the pinned model version
        if getattr(ad, "PERSONAL_ONLY", True) and args.account != "personal":
            print("external candidate: validation restricted to the personal account", flush=True)
            args.account = "personal"
    if args.account:
        rows = [r for r in rows if r["acct"] == args.account]
    # reference labels are cached (pointers + labels only) so a candidate labeller can be compared without re-paying
    vp = umlib.CODE / "validation.jsonl"
    cache = {(x["acct"], x["s"], x["t"], x["model"]): (x["label"], x.get("sub"), x.get("rt")) for x in umlib.read_jsonl(vp)}
    pool = [r for r in rows if (r["acct"], r["s"], r["t"], args.ref_model) in cache] if args.cached_only else rows
    sample, order = sample_rows(pool, args.validate), sorted({r["label"] for r in rows})
    keys = {(r["acct"], r["s"], r["t"]) for r in sample}
    ctx = {}
    seen = set()
    for path, dirname, cfg, acct in all_files():
        if (acct, path.stem) not in {(k[0], k[1]) for k in keys}:
            continue
        for t in extract(path, dirname, cfg, acct, seen):
            if (acct, t["s"], t["t"]) in keys:
                ctx[(acct, t["s"], t["t"])] = t
    items = [(r, ctx[(r["acct"], r["s"], r["t"])]) for r in sample if (r["acct"], r["s"], r["t"]) in ctx]
    batches = [(a, [it for it in items if it[0]["acct"] == a][i:i + args.batch])
               for a in umlib.ACCOUNTS for i in range(0, len([it for it in items if it[0]["acct"] == a]), args.batch)]

    def label_with(model):
        todo = [it for it in items if (it[0]["acct"], it[0]["s"], it[0]["t"], model) not in cache]
        bs = [(a, [it for it in todo if it[0]["acct"] == a][i:i + args.batch]) for a in umlib.ACCOUNTS
              for i in range(0, len([it for it in todo if it[0]["acct"] == a]), args.batch)]

        def work(ab):
            a, b = ab
            if model in _EXT:  # no fallback here: the candidate is measured pure
                r, u, e, m = ext_batch([t for _, t in b], model, a, args.call_budget, fallback=False)
            else:
                (r, u, e), m = label_batch([t for _, t in b], model, a, args.call_budget), {}
            return a, b, r, u, e, m

        tot, new = 0.0, []
        with cf.ThreadPoolExecutor(max_workers=args.jobs) as ex:
            for a, b, res, usd, err, meta in ex.map(work, bs):
                tot += usd
                for i, (r, _) in enumerate(b):
                    if i in res:
                        cache[(r["acct"], r["s"], r["t"], model)] = res[i]
                        new.append({"acct": r["acct"], "s": r["s"], "t": r["t"], "model": model, "label": res[i][0],
                                    "sub": res[i][1], "rt": res[i][2], **meta.get(i, {})})
                print(f"  {model} batch {a}: {len(res)}/{len(b)} ${usd:.6f}" + (f" ({err[:120]})" if err else ""), flush=True)
        umlib.append_jsonl(vp, new)
        return tot

    spent = label_with(args.ref_model)
    first = args.cand_model or rows[0]["model"]
    if args.cand_model:
        spent += label_with(args.cand_model)
    pairs, sub_pairs, miss = [], [], 0
    for r, _ in items:
        k = (r["acct"], r["s"], r["t"])
        ref = cache.get(k + (args.ref_model,))
        cand = cache.get(k + (args.cand_model,)) if args.cand_model else (r["label"], r.get("sub"), r.get("rt"))
        if not ref or not cand:
            miss += 1
            continue
        pairs.append((cand[0], ref[0]))
        if cand[0] == "CORRECT" and ref[0] == "CORRECT":
            sub_pairs.append((cand[1], ref[1]))
    conf = {}
    for a_, b_ in pairs:
        conf.setdefault(a_, {}).setdefault(b_, 0)
        conf[a_][b_] += 1
    cats = sorted({x for p in pairs for x in p})
    raw = round(sum(a == b for a, b in pairs) / len(pairs), 3)
    # population-weighted raw agreement: weight each stratum (by pass-1 label) by its share of the whole corpus
    pop = {k: len(v) for k, v in {l: [r for r in rows if r["label"] == l] for l in order}.items()}
    tot = sum(pop.values())
    w = 0.0
    for lab in order:
        ps = [p for p in pairs if p[0] == lab]
        if ps:
            w += (pop[lab] / tot) * (sum(a == b for a, b in ps) / len(ps))
    out = {"n": len(pairs), "missing": miss, "ref_model": args.ref_model, "labeller_model": first,
           "raw_agreement": raw, "cohen_kappa": kappa(pairs, cats), "population_weighted_agreement": round(w, 3),
           "per_label_pass1_precision_vs_ref": {l: round(sum(b == l for a, b in pairs if a == l) / max(1, sum(a == l for a, _ in pairs)), 2) for l in order},
           "correct_subtype_agreement": round(sum(a == b for a, b in sub_pairs) / len(sub_pairs), 3) if sub_pairs else None,
           "spent_usd": round(spent, 3), "confusion_labeller_to_ref": conf,
           "note": "reference is a stronger model, NOT a human; the 200-turn human validation is still pending"}
    if args.cand_model:
        out["baselines_same_items"] = baselines(items, cache, args)
        if args.cand_model in _EXT:
            out["ext_selective"] = selective(items, cache, args, vp)
    name = f"validation-{args.cand_model}.json" if args.cand_model else "validation.json"
    (umlib.CODE / name).write_text(json.dumps(out, indent=1) + "\n")
    print(json.dumps(out, indent=1))


def _agree(pairs):
    cats = sorted({x for p in pairs for x in p})
    return {"n": len(pairs), "kappa": kappa(pairs, cats) if pairs else None,
            "raw": round(sum(a == b for a, b in pairs) / len(pairs), 3) if pairs else None}


def baselines(items, cache, args):
    """Other labellers scored against the same reference on exactly the same items."""
    out = {"pass1_stored": _agree([(r["label"], cache[(r["acct"], r["s"], r["t"], args.ref_model)][0]) for r, _ in items
                                   if (r["acct"], r["s"], r["t"], args.ref_model) in cache])}
    for m in sorted({k[3] for k in cache} - {args.ref_model, args.cand_model}):
        ps = [(cache[(r["acct"], r["s"], r["t"], m)][0], cache[(r["acct"], r["s"], r["t"], args.ref_model)][0]) for r, _ in items
              if (r["acct"], r["s"], r["t"], m) in cache and (r["acct"], r["s"], r["t"], args.ref_model) in cache]
        if ps:
            out[m] = _agree(ps)
    return out


def selective(items, cache, args, vp):
    """Calibration of an external labeller's probability of its chosen label and an external -> pass-1 (Haiku) cascade at
    several thresholds on that probability (the vendor's `confidence` is a spread statistic, not P(correct))."""
    conf = {(x["acct"], x["s"], x["t"]): x["p"][x["label"]] for x in umlib.read_jsonl(vp)
            if x["model"] == args.cand_model and isinstance(x.get("p"), dict) and x["label"] in x["p"]}
    rows = []
    for r, _ in items:
        k = (r["acct"], r["s"], r["t"])
        if k in conf and k + (args.ref_model,) in cache and k + (args.cand_model,) in cache:
            rows.append((float(conf[k]), cache[k + (args.cand_model,)][0], r["label"], cache[k + (args.ref_model,)][0]))
    if not rows:
        return None
    bins = {}
    for c, j, _, ref in rows:
        b = min(9, int(c * 10))
        bins.setdefault(b, []).append((c, j == ref))
    ece = sum(len(v) / len(rows) * abs(sum(c for c, _ in v) / len(v) - sum(ok for _, ok in v) / len(v)) for v in bins.values())
    table = []
    for tau in (0.0, 0.5, 0.6, EXT_THRESHOLD, 0.8, 0.9, 0.95, 0.99, 1.0):
        cov = [x for x in rows if x[0] >= tau]
        casc = [(j if c >= tau else h, ref) for c, j, h, ref in rows]
        table.append({"tau": tau, "coverage": round(len(cov) / len(rows), 3),
                      "acc_on_covered": round(sum(j == ref for _, j, _, ref in cov) / len(cov), 3) if cov else None,
                      "cascade_to_pass1": _agree(casc)})
    return {"n": len(rows), "ece_10bin": round(ece, 3),
            "conf_hist": {f"{b / 10:.1f}": len(v) for b, v in sorted(bins.items())}, "thresholds": table}


def _selftest():
    import tempfile
    import types
    global decide_ex, label_batch
    saved = (decide_ex, label_batch, umlib.DATA, _EXT.copy())
    umlib.DATA = {a: Path(tempfile.mkdtemp(prefix="label-selftest-")) for a in umlib.ACCOUNTS}
    _EXT["ext:fake"] = types.SimpleNamespace(MODEL_ID="fake-1", PERSONAL_ONLY=True)
    sent, hz = [], []

    def fake_decide(state, qs, **kw):
        sent.append(state)
        u = state["user_turn"]
        if u == "fail":
            return {n: None for n in qs}, {"usd": 0.0, "secs": 0.0, "in_tokens": 1, "status": "err", "cache_hit": False}
        lab, p = {"sure": ("APPROVE", 0.97), "agree": ("STEER", 0.6), "differ": ("STEER", 0.6)}[u]
        pr = {l: (1 - p) / 8 for l in LABELS}
        pr[lab] = p
        return ({"label": {"choice": lab, "p": p, "probabilities": pr}, "sub": {"choice": "wrong_scope"}, "rt": {"choice": "build-code"}},
                {"usd": 0.0, "secs": 0.0, "in_tokens": 1, "status": "ok", "cache_hit": False})

    def fake_labels(batch, model, acct, budget, hindsight=False):
        hz.append((model, [b["user"] for b in batch], hindsight))
        pick = {"haiku": {"agree": "STEER", "differ": "APPROVE", "fail": "INFO"}, "fable": {"differ": "CORRECT"}}[model]
        return {i: (pick[b["user"]], None, None) for i, b in enumerate(batch) if b["user"] in pick}, 0.0, None

    decide_ex, label_batch = fake_decide, fake_labels
    mk = lambda u: {"s": "sess", "t": len(u), "first": False, "assistant": "Which one?", "user": u, "proj": "p"}  # noqa: E731
    batch = [mk(u) for u in ("sure", "agree", "differ", "fail")]
    try:
        res, _, _, meta = ext_batch(batch, "ext:fake", "personal", threshold=0.92)
        esc = umlib.read_jsonl(umlib.DATA["personal"] / "adjudicated.jsonl")
        n_sent = len(sent)
        r_c, _, _, m_c = ext_batch(batch, "ext:fake", "corporate")
        n_corp = len(sent)
        import label_loop as ll
        ll.FABLE.update(cap=0.0, spent=0.0)  # cap spent: the disagreeing turn is left unlabelled (retried next run), not labelled by Haiku
        r_cap, _, _, _ = ext_batch([mk("differ")], "ext:fake", "personal")
        ll.FABLE.update(cap=1.0, spent=0.0)
        ok = [("tier 1: p >= threshold accepted as is", res[0][0] == "APPROVE" and meta[0]["tier"] == 1),
              ("tier 2: below threshold, external == Haiku", res[1][0] == "STEER" and meta[1]["tier"] == 2 and meta[1]["by"] == "haiku"),
              ("tier 3: disagreement goes to Fable", res[2][0] == "CORRECT" and meta[2]["tier"] == 3 and meta[2]["by"] == "fable"),
              ("only the disagreeing turn is sent to Fable, with hindsight", [h for h in hz if h[0] == "fable"][:1] == [("fable", ["differ"], True)]),
              ("failed external call falls back to Haiku, not escalated", res[3][0] == "INFO" and "tier" not in meta[3]),
              ("pool row is a pointer + the three labels",
               len(esc) == 1 and esc[0]["s"] == "sess" and (esc[0]["ext_label"], esc[0]["haiku_label"], esc[0]["label"]) == ("STEER", "APPROVE", "CORRECT")
               and "user" not in esc[0]),
              ("Fable cap spent: no call, the disagreeing turn stays unlabelled", 0 not in r_cap and not any(h[0] == "fable" for h in hz[-2:])),
              ("corporate batch never reaches the classifier", n_corp == n_sent and all(v == "haiku" for v in [m["by"] for m in m_c.values()]))]
    finally:
        decide_ex, label_batch, umlib.DATA = saved[:3]
        _EXT.clear()
        _EXT.update(saved[3])
    import label_v2
    ok += [("asked_question: trailing ? incl. quotes/markup", label_v2.asked_question("ok?") and label_v2.asked_question("Which one? **") and label_v2.asked_question("sure?)\n")
            and not label_v2.asked_question("Done. Tell me which") and not label_v2.asked_question(""))]
    a = {"choice": "STEER", "p": 0.9, "probabilities": {"STEER": 0.9, "INFO": 0.1}}
    ok += [("v2 combine: STEER vetoed when nothing changes the work", label_v2.combine({"label": a, "changes": {"p": 0.2}})[0] == "INFO"),
           ("v2 combine: ANSWER with no ask becomes INFO", label_v2.combine({"label": {"choice": "ANSWER", "p": 0.8, "probabilities": {"ANSWER": 0.8, "INFO": 0.2}}, "asked": {"p": 0.1}})[0] == "INFO"),
           ("v2 combine: v1 answers pass through", label_v2.combine({"label": a}) == ("STEER", 0.9))]
    for n, g in ok:
        print(("PASS " if g else "FAIL ") + n)
    return all(g for _, g in ok)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--selftest", action="store_true")
    ap.add_argument("--account", choices=umlib.ACCOUNTS, help="only transcripts classified to this account")
    ap.add_argument("--model", default="haiku", help="haiku | sonnet | opus | ext:<adapter> (both accounts unless the adapter is PERSONAL_ONLY)")
    ap.add_argument("--ext-threshold", type=float, default=None, help="ext cascade: below this probability of the chosen label use haiku (default EXT_THRESHOLD)")
    ap.add_argument("--ext-variant", default=None, choices=["v1", "v2", "v2es", "hs"], help="ext state/question set (default: the active state)")
    ap.add_argument("--fable-usd", type=float, default=1.0, help="cap on Fable adjudication spend in this run (tier 3)")
    ap.add_argument("--batch", type=int, default=20)
    ap.add_argument("--jobs", type=int, default=3)
    ap.add_argument("--cap", type=float, default=0, help="stop when the all-time spend ledger reaches this many USD (0 = off)")
    ap.add_argument("--max-usd", type=float, default=3.0, help="stop after spending this many USD in this run")
    ap.add_argument("--call-budget", type=float, default=0.6, help="--max-budget-usd per call")
    ap.add_argument("--max-calls", type=int, default=0)
    ap.add_argument("--show-prompt", action="store_true")
    ap.add_argument("--validate", type=int, default=0)
    ap.add_argument("--ref-model", default="opus")
    ap.add_argument("--cand-model", default="", help="validate this labeller model instead of the stored labels")
    ap.add_argument("--cached-only", action="store_true", help="sample only turns the reference model already labelled (no new calls: re-score from cache at $0)")
    args = ap.parse_args()
    if args.selftest:
        return 0 if _selftest() else 1
    if args.validate:
        return run_validation(args)
    return run_labelling(args)


if __name__ == "__main__":
    sys.exit(main())
