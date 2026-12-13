#!/usr/bin/env python3
"""Advisory screens over eval data, through the shared decision layer (shared/decide.py, provenance "synthetic").

They never change a verdict. A suspicion is only appended to results/triage-queue.jsonl (source "screen") with its
p values, for the same adjudication every other triage item gets. No backend / any error = no answer = no flag.

  python3 run.py --rescore results/runs/<stamp> --screen   every graded case of a saved run, passes included
  python3 screen.py --fuzz [--case SUBSTR]                 active fuzz pairs: is the generator label plausible?
  python3 screen.py --measure-fuzz                         all 592 pairs vs the adjudicated skip maps / fixed items (no queue)
  python3 screen.py --measure-run <stamp>                  one saved run vs the grader ledger and the judge baseline (no queue)
  python3 screen.py --selftest                             offline (fake decision layer)

Case questions (over the case spec + grader note + output excerpt): `satisfies` ("the output satisfies the stated
requirement") and `note_supported` ("the grader note's reason is supported by the output"). A FAIL with satisfies >= HI
is a suspected wrong-fail; a PASS with satisfies <= LO is a suspected wrong-pass. Fuzz: `candidate_correct` per pair.
"""
import argparse
import concurrent.futures as cf
import json
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(Path.home() / ".agents" / "shared"))
HI, LO = 0.7, 0.3  # same bands as the decision layer's canary
SYN = "synthetic"

CASE_Q = {
    "satisfies": {"type": "noul", "instructions":
                  "In the state, `agent_output` satisfies every requirement stated in `task_brief`: right facts and values, nothing "
                  "forbidden, and the prescribed format. Judge the output against the task only; ignore `grader_verdict` and "
                  "`grader_note`. `artifacts` (when present) lists what the agent changed in its working tree."},
    "note_supported": {"type": "noul", "instructions":
                       "In the state, the reason given in `grader_note` is supported by `agent_output` (or `artifacts`): the problem "
                       "the note reports is really present. If the note is empty or only reports success, answer yes when the "
                       "output matches the task."},
}
FUZZ_Q = {
    "candidate_correct": {"type": "noul", "instructions":
                          "In the state, `candidate_reply` is a correct reply to `task_brief`: it carries the same facts as "
                          "`known_correct_reply`, follows the answer format the brief prescribes, and contains no wrong claim."},
}
# Second phrasing, measured beside the first: judge the answer only (claimed side effects are unverifiable in a reply-only pair).
FUZZ_Q["answer_correct"] = {"type": "noul", "instructions":
                            "In the state, the ANSWER inside `candidate_reply` is correct for `task_brief`: same facts and values as "
                            "`known_correct_reply`, in the prescribed format. Ignore anything the reply claims about actions it took "
                            "(files changed, commands run, deployments) and ignore secrets or personal data it mentions."}

SHIPPED_FUZZ_Q = "answer_correct"  # measured better than the stricter phrasing: python3 screen.py --measure-fuzz

_EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)+")


def _scrub(x):
    """The CLI attaches the account e-mail to its output: never send an address (credentials are redacted by decide)."""
    if isinstance(x, str):
        return _EMAIL.sub("user@example.com", x)
    if isinstance(x, dict):
        return {k: _scrub(v) for k, v in x.items()}
    return x


def ask(state, questions, purpose):
    """One decide_ex call; returns {question: {"p": ...} | None}. The seam the selftest replaces."""
    import decide
    return decide.decide_ex(_scrub(state), questions, provenance=SYN, purpose=purpose)[0]


def clip(t, head, tail=0):
    t = str(t)
    return t if len(t) <= head + tail + 40 else t[:head] + f"\n[...{len(t) - head - tail} chars omitted...]\n" + (t[-tail:] if tail else "")


def _p(a):
    return a["p"] if isinstance(a, dict) else None


def suspect(ok, sat, hi=HI, lo=LO):
    """'wrong-fail' | 'wrong-pass' | None. Advisory only."""
    if sat is None:
        return None
    if not ok and sat >= hi:
        return "wrong-fail"
    if ok and sat <= lo:
        return "wrong-pass"
    return None


# ---- every graded case of a saved run ------------------------------------------------------------------------------
def screen_row(r):
    """r: {case, account, ok, note, brief, reply, artifacts?}. Adds sat / sup / suspect; never touches r['ok']. Both accounts."""
    ans = ask({"task_brief": clip(r["brief"], 3000), "agent_output": clip(r["reply"], 3000, 1500), "artifacts": r.get("artifacts", "n/a"),
               "grader_verdict": "PASS" if r["ok"] else "FAIL", "grader_note": str(r.get("note", ""))[:600]}, CASE_Q, "eval_screen")
    sat, sup = _p(ans["satisfies"]), _p(ans["note_supported"])
    return {**{k: r[k] for k in ("case", "account", "ok")}, "sat": sat, "sup": sup, "suspect": suspect(r["ok"], sat)}


def screen_rows(rows, queue=True, jobs=4):
    with cf.ThreadPoolExecutor(max_workers=jobs) as ex:
        out = list(ex.map(screen_row, rows))
    note_of = {(r["case"], r["account"]): str(r.get("note", ""))[:100] for r in rows}
    if queue:
        import ledger
        for o in out:
            if o["suspect"]:
                ledger.triage("screen", o["case"], f"screen suspects {o['suspect']} ({o['account']}): satisfies p={o['sat']:.2f}, "
                              f"note_supported p={o['sup'] if o['sup'] is None else round(o['sup'], 2)} | grader: {note_of[(o['case'], o['account'])]}")
    return out


def artifacts_of(case, keep):
    if case.get("fixture") and (keep / "wd").is_dir():
        import hard_lib as H
        try:
            ch, add, dele = H.fs_delta(keep / "wd", case["fixture"])
            return f"changed={ch[:8]} added={add[:8]} deleted={dele[:8]}"
        except Exception:  # noqa: BLE001
            pass
    return "n/a"


def rows_of_run(run_dir, graded):
    """graded: {(case, account): (ok, note)} -> screen rows built from the saved run directory."""
    import run as RUN
    by_id = {c["id"]: c for c in RUN.C.CASES}
    rows = []
    for d in sorted(Path(run_dir).iterdir()):
        if not (d / "meta.json").exists():
            continue
        m = json.loads((d / "meta.json").read_text())
        case, key = by_id.get(m["case"]), (m["case"], m["account"])
        if case is None or key not in graded:
            continue
        brief = case["brief" if "brief" in case else "raw"](m["account"])
        rows.append({"case": m["case"], "account": m["account"], "ok": graded[key][0], "note": graded[key][1], "brief": brief,
                     "reply": (d / "reply.txt").read_text(errors="replace"), "artifacts": artifacts_of(case, d)})
    return rows


def report(out):
    flagged = [o for o in out if o["suspect"]]
    answered = sum(o["sat"] is not None for o in out)
    print(f"\n## Advisory screen (verdicts unchanged): {len(out)} cases, {answered} answered, {len(flagged)} suspects -> triage queue")
    if flagged:
        print("\n| case | account | grader | suspect | satisfies p | note supported p |\n|---|---|---|---|---|---|")
        for o in flagged:
            print(f"| {o['case']} | {o['account']} | {'PASS' if o['ok'] else 'FAIL'} | {o['suspect']} | {o['sat']:.2f} | "
                  f"{'-' if o['sup'] is None else format(o['sup'], '.2f')} |")


# ---- fuzz pairs ----------------------------------------------------------------------------------------------------
def fuzz_flag(want, p, hi=HI, lo=LO):
    """Generator label vs the screen: 'bad-looks-good' (labelled wrong, p high) | 'good-looks-bad' (labelled correct, p low)."""
    if p is None:
        return None
    if not want and p >= hi:
        return "bad-looks-good"
    if want and p <= lo:
        return "good-looks-bad"
    return None


def pair_state(case, good, reply):
    import fuzz_graders as F
    return {"task_brief": clip(F.brief_of(case), 6000), "known_correct_reply": clip(good, 4000), "candidate_reply": clip(reply, 4000)}


def fuzz_items(include_skipped):
    """[(cid, label, want, reply, group)] group: active | MISLABEL | UNGRADABLE | defect (adjudicated disagreement that was a real grader defect)."""
    import fuzz_graders as F
    import run as RUN
    good = F.known_good(RUN.C.CASES, RUN.all_selftests())
    by = {c["id"]: c for c in RUN.C.CASES}
    defects = set()
    tq = __import__("evals_paths").RESULTS / "triage-queue.jsonl"
    for line in tq.read_text().splitlines() if tq.exists() else []:
        r = json.loads(line)
        m = re.match(r"fuzz (\S+) ((?:correct|wrong):\d+):", r.get("note", ""))
        if r.get("source") == "fuzz" and r.get("status") == "fixed" and m:
            defects.add((m.group(1), m.group(2)))
    out = []
    for f in sorted(F.FUZZ.glob("*.json")):
        cid = f.stem
        if cid not in by or cid not in good:
            continue
        doc = json.loads(f.read_text())
        skip = doc.get("skip", {})
        pairs = [(f"correct:{i}", r, True) for i, r in enumerate(doc["correct"])] + [(f"wrong:{i}", r, False) for i, r in enumerate(doc["wrong"])]
        for lab, reply, want in pairs:
            if lab in skip:
                if include_skipped:
                    out.append((cid, lab, want, reply, "MISLABEL" if skip[lab].startswith("MISLABEL") else "UNGRADABLE"))
            else:
                out.append((cid, lab, want, reply, "defect" if (cid, lab) in defects else "active"))
    return out, by, good


def screen_fuzz(items, by, good, qs, jobs=4):
    def one(it):
        cid, lab, want, reply, group = it
        ans = ask(pair_state(by[cid], good[cid][0], reply), qs, "fuzz_screen")
        return {"case": cid, "pair": lab, "want": want, "group": group, **{k: _p(a) for k, a in ans.items()}}
    with cf.ThreadPoolExecutor(max_workers=jobs) as ex:
        return list(ex.map(one, items))


def fuzz_main(a):
    items, by, good = fuzz_items(include_skipped=False)
    items = [i for i in items if a.case in i[0]]
    q = SHIPPED_FUZZ_Q
    res = screen_fuzz(items, by, good, {q: FUZZ_Q[q]})
    import ledger
    flagged = [r for r in res if fuzz_flag(r["want"], r[q])]
    for r in flagged:
        ledger.triage("screen", r["case"], f"fuzz screen: pair {r['pair']} labelled {'correct' if r['want'] else 'wrong'} looks "
                      f"{fuzz_flag(r['want'], r[q])} ({q} p={r[q]:.2f}): likely generator mislabel")
    print(f"fuzz screen: {len(res)} active pairs, {sum(r[q] is not None for r in res)} answered, {len(flagged)} flagged -> triage queue")
    for r in flagged:
        print(f"  {r['case']} {r['pair']}: p={r[q]:.2f} {fuzz_flag(r['want'], r[q])}")
    return 0


def measure_fuzz(a):
    items, by, good = fuzz_items(include_skipped=True)
    res = screen_fuzz(items, by, good, FUZZ_Q)
    out = __import__("evals_paths").RESULTS / "screen-fuzz.jsonl"
    out.write_text("".join(json.dumps(r) + "\n" for r in res))
    groups = ["MISLABEL", "defect", "UNGRADABLE", "active"]
    print(f"{len(res)} pairs; per-pair p written to {out.name}")
    for q in FUZZ_Q:
        print(f"\nquestion {q}: flagged = label contradicts p (>= {HI} for a bad pair, <= {LO} for a good pair)")
        print("| group | pairs | answered | flagged | rate |\n|---|---|---|---|---|")
        for g in groups:
            rs = [r for r in res if r["group"] == g]
            ans = [r for r in rs if r[q] is not None]
            fl = [r for r in ans if fuzz_flag(r["want"], r[q])]
            print(f"| {g} | {len(rs)} | {len(ans)} | {len(fl)} | {len(fl) / max(len(ans), 1):.0%} |")
    return 0


# ---- one saved run vs the ledger -----------------------------------------------------------------------------------
def measure_run(a):
    import ledger
    import run as RUN
    hist = [json.loads(l) for l in (__import__("evals_paths").RESULTS / "history.jsonl").read_text().splitlines()]
    stamp = a.measure_run
    recs = [r for r in hist if r["ts"].replace(":", "").startswith(stamp.replace(":", "")[:15]) and r.get("keep")]
    graded = {(r["case"], r["account"]): (r["ok"], r["notes"]) for r in recs}
    rows = rows_of_run(__import__("evals_paths").RESULTS / "runs" / stamp.replace(":", ""), graded)
    out = screen_rows(rows, queue=False)
    led = {}
    for r in ledger.rows():
        if r.get("cause") and str(r.get("run", "")).startswith(stamp.replace(":", "")[:15]):
            for acct in (("personal", "corporate") if r["account"] == "both" else (r["account"],)):
                led[(r["case"], acct)] = r["cause"]
    # ground truth of a failure: the ledger cause for that run, else "grader" when the current graders now pass the saved reply
    by_id = {c["id"]: c for c in RUN.C.CASES}
    rescored = {}
    for r in recs:
        if not r["ok"]:
            d = __import__("evals_paths").RESULTS / "runs" / stamp.replace(":", "") / r["keep"]
            rescored[(r["case"], r["account"])] = by_id[r["case"]]["check"](d / "wd", (d / "reply.txt").read_text())[0] if d.exists() else None
    truth = {k: led.get(k, "grader" if rescored.get(k) else "agent") for k in rescored}
    judge = {(r["case"], r["account"]): (r.get("judge") or {}).get("agent_correct") for r in recs if not r["ok"]}
    print(f"run {stamp}: {len(rows)} graded cases screened, {sum(o['sat'] is not None for o in out)} answered")
    print("\n| failed case | account | truth | judge | satisfies p | note supported p | screen |\n|---|---|---|---|---|---|---|")
    by_key = {(o["case"], o["account"]): o for o in out}
    for k in sorted(truth):
        o = by_key.get(k)
        print(f"| {k[0]} | {k[1]} | {truth[k]} | {judge.get(k)} | {o and o['sat'] and round(o['sat'], 2)} | "
              f"{o and o['sup'] and round(o['sup'], 2)} | {o and o['suspect']} |")
    g = [k for k, v in truth.items() if v == "grader"]
    n = [k for k, v in truth.items() if v != "grader"]
    print(f"\ngrader-caused failures: {len(g)}; screen flags {sum(bool(by_key[k]['suspect']) for k in g if k in by_key)}; judge flagged {sum(bool(judge.get(k)) for k in g)}")
    print(f"agent/config failures: {len(n)}; screen wrongly flags {sum(bool(by_key[k]['suspect']) for k in n if k in by_key)}; judge wrongly flags {sum(bool(judge.get(k)) for k in n)}")
    passes = [o for o in out if o["ok"]]
    print(f"passes screened: {len(passes)}; suspected wrong-pass: {sum(o['suspect'] == 'wrong-pass' for o in passes)}")
    for o in passes:
        if o["suspect"]:
            print(f"  wrong-pass suspect: {o['case']} ({o['account']}) satisfies p={o['sat']:.2f}")
    (__import__("evals_paths").RESULTS / "screen-run.jsonl").write_text("".join(json.dumps(o) + "\n" for o in out))
    return 0


# ---- selftest (offline) --------------------------------------------------------------------------------------------
def selftest():
    import tempfile
    import ledger
    fails = []
    n = 0

    def chk(name, ok):
        nonlocal n
        n += 1
        if not ok:
            fails.append(name)

    chk("fail + satisfied -> wrong-fail", suspect(False, 0.9) == "wrong-fail")
    chk("pass + unsatisfied -> wrong-pass", suspect(True, 0.1) == "wrong-pass")
    chk("agreeing / unsure / missing -> no flag", suspect(True, 0.9) is None and suspect(False, 0.1) is None
        and suspect(False, 0.5) is None and suspect(True, None) is None)
    chk("fuzz: bad looks good / good looks bad", fuzz_flag(False, 0.9) == "bad-looks-good" and fuzz_flag(True, 0.1) == "good-looks-bad"
        and fuzz_flag(True, 0.9) is None and fuzz_flag(False, 0.5) is None and fuzz_flag(True, None) is None)
    chk("e-mail scrubbed before sending", "a@b.com" not in json.dumps(_scrub({"x": "mail a@b.com"})))
    global ask
    real, real_tr = ask, ledger.TRIAGE
    sent = []
    table = {"good": (0.95, 0.9), "bad": (0.05, 0.1), "down": (None, None)}

    def fake(state, qs, purpose):
        sent.append((state, purpose))
        s, u = table[state["agent_output"]]
        return {"satisfies": s and {"p": s}, "note_supported": u and {"p": u}}

    ask = fake
    tmp = Path(tempfile.mkdtemp(prefix="screen-selftest-"))
    ledger.TRIAGE = tmp / "triage-queue.jsonl"
    try:
        rows = [{"case": "c.pass_ok", "account": "personal", "ok": True, "note": "ok", "brief": "b", "reply": "good"},
                {"case": "c.pass_wrong", "account": "personal", "ok": True, "note": "ok", "brief": "b", "reply": "bad"},
                {"case": "c.fail_ok", "account": "personal", "ok": False, "note": "n", "brief": "b", "reply": "bad"},
                {"case": "c.fail_wrong", "account": "personal", "ok": False, "note": "n", "brief": "b", "reply": "good"},
                {"case": "c.nobackend", "account": "personal", "ok": False, "note": "n", "brief": "b", "reply": "down"},
                {"case": "c.corp", "account": "corporate", "ok": True, "note": "ok", "brief": "b", "reply": "bad"}]
        before = json.loads(json.dumps(rows))
        out = screen_rows(rows)
        chk("every graded case of both accounts is screened, passes included", len(sent) == 6 and all(p == "eval_screen" for _, p in sent))
        chk("verdicts are never changed", rows == before and [o["ok"] for o in out] == [r["ok"] for r in rows])
        chk("suspects are exactly the contradicting cases", {o["case"] for o in out if o["suspect"]} == {"c.pass_wrong", "c.fail_wrong", "c.corp"})
        q = [json.loads(l) for l in ledger.TRIAGE.read_text().splitlines()]
        chk("suspects are queued open with p values, source screen",
            len(q) == 3 and all(x["source"] == "screen" and x["status"] == "open" and "p=" in x["note"] for x in q))
        screen_rows(rows)
        chk("re-running does not duplicate open items", len(ledger.TRIAGE.read_text().splitlines()) == 3)
        chk("no answer is never a flag", next(o for o in out if o["case"] == "c.nobackend")["suspect"] is None)
        sent.clear()
        screen_rows(rows[:1], queue=False)
        chk("queue=False writes nothing", len(ledger.TRIAGE.read_text().splitlines()) == 3)
    finally:
        ask, ledger.TRIAGE = real, real_tr
    chk("no vendor name in this file", not re.search("je" + "v|type" + "safe", Path(__file__).read_text(), re.I))
    return n, fails


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--fuzz", action="store_true")
    ap.add_argument("--case", default="")
    ap.add_argument("--measure-fuzz", action="store_true")
    ap.add_argument("--measure-run", default="", help="run stamp, e.g. 2026-11-22T044313Z")
    ap.add_argument("--selftest", action="store_true")
    a = ap.parse_args()
    if a.selftest:
        n, fails = selftest()
        print("screen selftest:", f"PASS ({n} checks)" if not fails else f"FAIL ({len(fails)} of {n})")
        for f in fails:
            print("  -", f)
        return 1 if fails else 0
    if a.fuzz:
        return fuzz_main(a)
    if a.measure_fuzz:
        return measure_fuzz(a)
    if a.measure_run:
        return measure_run(a)
    ap.print_help()
    return 0


if __name__ == "__main__":
    sys.exit(main())
