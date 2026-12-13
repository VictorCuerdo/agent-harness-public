#!/usr/bin/env python3
"""Level 3 eval lifecycle (N2): grader-fault ledger, bands -> sets.json, draft promotion, holdout handling, critical-set report.
Stdlib only; the only model call is the advisory screen inside `promote`, and only on AC power.

  lifecycle.py sets    [--runs N] [--history PATH] [--faults PATH] [--out PATH]    classify every (case, account) -> results/sets.json
  lifecycle.py promote ID                                                          draft -> l3 when it earned it; prints what is missing otherwise
  lifecycle.py fault add   --case ID --kind false_fail|false_pass --evidence TEXT [--ts TS]
  lifecycle.py fault close --case ID --fix TEXT [--ts TS]                          closes every open fault of the case (ledger lock; unparseable lines are kept)
  lifecycle.py fault list  [--open] [--json]

Files (all under results/ except the seed; every name carries `holdout` or `seed` where the fence needs it):
  grader_faults.jsonl  {ts, case, kind, evidence, closed_ts, fix}; a case with an open fault is `suspect` in every set and never a decision case
  sets.json            {ts, runs, counts, bands: {band: [{case, account}]}, units: [...]} from `stats.py bands`
  promoted.jsonl       {ts, case, from, to, run}; `cases_l3.py` re-tiers a draft case to `l3` when its id is here
  holdout.jsonl        rows of holdout cases (whitelisted fields only: no reply text, no notes); never written to history.jsonl
  holdout-reveals.log  one line per `run.py --reveal`: when, who asked, which cases
  ../holdout.seed      one random line, the only input of the holdout assignment besides the case id (outside the fence's allow list)

Holdout assignment (`holdout_assign`) is the single implementation: `mine_cases.py` imports it from here.
Promotion (R3): a `draft` case of an `l3_*` module is promoted only with a good and a bad selftest that pass, at least one real run on
record, and the last run's verdict confirmed by `--rescore` plus the advisory screen with no suspect flag. A holdout case is never promoted.
"""
import argparse
import contextlib
import datetime as dt
import fcntl
import getpass
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import stats  # noqa: E402

RESULTS = __import__("evals_paths").RESULTS
FAULTS = RESULTS / "grader_faults.jsonl"
SETS = RESULTS / "sets.json"
PROMOTED = RESULTS / "promoted.jsonl"
HOLDOUT = RESULTS / "holdout.jsonl"
REVEALS = RESULTS / "holdout-reveals.log"
SEED_FILE = HERE / "holdout.seed"
HISTORY = RESULTS / "history.jsonl"
RUNS = RESULTS / "runs"
FALLBACK_SEED = "mined-holdout-v1"  # only when the seed file is missing; the same value mine_cases.py used before this module existed
HOLDOUT_PCT = 20
FAULT_KINDS = ("false_fail", "false_pass")
PROMOTED_TIER = "l3"
BANDS = ("saturated", "decision", "suspect", "unknown")


def _now():
    return dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _read_jsonl(path):
    rows = []
    try:
        lines = Path(path).read_text(errors="replace").splitlines()
    except OSError:
        return rows
    for line in lines:
        try:
            r = json.loads(line)
        except ValueError:
            continue
        if isinstance(r, dict):
            rows.append(r)
    return rows


def _write_atomic(path, text):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=f".{path.name}-")
    try:
        os.write(fd, text.encode())
    finally:
        os.close(fd)
    os.replace(tmp, path)


def _append(path, line):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a") as f:
        f.write(line.rstrip("\n") + "\n")


# ---------------------------------------------------------------------------------------- R4 grader fault ledger
def _text(v, what, cap=2000):
    if not isinstance(v, str) or not v.strip() or len(v) > cap:
        raise ValueError(f"{what} must be a non-empty string of at most {cap} characters")
    return v.strip()


@contextlib.contextmanager
def _locked(path):
    """Exclusive advisory lock (a sibling `.lock` file) around a read-modify-write of a ledger."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path.with_name(path.name + ".lock"), "a") as lk:
        fcntl.flock(lk, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(lk, fcntl.LOCK_UN)


def fault_add(case, kind, evidence, ts=None, path=None):
    """Append an open fault {ts, case, kind, evidence, closed_ts: None, fix: None} and return it."""
    if kind not in FAULT_KINDS:
        raise ValueError(f"kind must be one of {FAULT_KINDS}")
    row = {"ts": ts or _now(), "case": _text(case, "case", 200), "kind": kind, "evidence": _text(evidence, "evidence"),
           "closed_ts": None, "fix": None}
    with _locked(path or FAULTS):
        _append(path or FAULTS, json.dumps(row, ensure_ascii=False))
    return row


def fault_close(case, fix, ts=None, path=None):
    """Close every open fault of `case` (rewrites the ledger atomically under the ledger lock; a line that is not a JSON object is kept as it
    is); returns how many. ValueError when none is open."""
    path = Path(path or FAULTS)
    fix, ts = _text(fix, "fix"), ts or _now()
    with _locked(path):
        try:
            lines = path.read_text(errors="replace").splitlines()
        except OSError:
            lines = []
        out, n = [], 0
        for line in lines:
            try:
                r = json.loads(line)
            except ValueError:
                r = None
            if isinstance(r, dict) and r.get("case") == case and not r.get("closed_ts"):
                r["closed_ts"], r["fix"] = ts, fix
                n += 1
                line = json.dumps(r, ensure_ascii=False)
            out.append(line)
        if not n:
            raise ValueError(f"no open fault for {case!r}")
        _write_atomic(path, "".join(l + "\n" for l in out))
    return n


def fault_list(path=None, only_open=False):
    rows = _read_jsonl(path or FAULTS)
    return [r for r in rows if not r.get("closed_ts")] if only_open else rows


def open_fault_cases(path=None):
    """Set of case ids with at least one open fault (what `stats.py bands` and the experiment exclude as suspect)."""
    return {r["case"] for r in fault_list(path, True) if isinstance(r.get("case"), str)}


# ---------------------------------------------------------------------------------------- R2 sets
def sets_doc(rows, runs=stats.BAND_RUNS, faults=()):
    """The sets.json document for history `rows` (pure). `faults`: case ids with an open fault (a set), already read."""
    units = stats.bands(rows, runs, faults)
    return {"ts": _now(), "runs": runs, "counts": {b: sum(u["band"] == b for u in units) for b in BANDS},
            "bands": {b: [{"case": u["case"], "account": u["account"]} for u in units if u["band"] == b] for b in BANDS}, "units": units}


def sets(history=None, runs=stats.BAND_RUNS, faults=None, out=None, rows=None):
    """Classify every (case, account) with `stats.bands` and write results/sets.json (or `out`). Returns the document."""
    if rows is None:
        rows, _ = stats.load(history)
    doc = sets_doc(rows, runs, open_fault_cases(faults))
    _write_atomic(out or SETS, json.dumps(doc, indent=1) + "\n")
    return doc


def load_sets(path=None):
    """The sets.json document, or None when absent or unreadable."""
    try:
        d = json.loads(Path(path or SETS).read_text())
    except (OSError, ValueError):
        return None
    return d if isinstance(d, dict) and isinstance(d.get("bands"), dict) else None


# ---------------------------------------------------------------------------------------- R6 holdout
def _seed_file():
    """The holdout seed in force: the frozen judge's when one is configured (evals/judge.py, fail closed), else SEED_FILE."""
    import judge
    return SEED_FILE if judge.resolve()["source"] == "internal" else judge.seed_path()


def holdout_assign(case_id, seed=None, seed_file=None):
    """True when the case belongs to the holdout: seeded hash of the id, HOLDOUT_PCT percent. The seed is the text of `seed_file` (default
    `holdout.seed`; fallback constant only when the file is missing or empty) unless `seed` is given. The single implementation; the miner calls it."""
    if seed is None:
        try:
            seed = Path(seed_file or _seed_file()).read_text().strip() or FALLBACK_SEED
        except OSError:
            seed = FALLBACK_SEED
    return int(hashlib.sha256(f"{seed}|{case_id}".encode()).hexdigest()[:8], 16) % 100 < HOLDOUT_PCT


HOLDOUT_KEYS = ("ts", "version", "hver", "case", "tier", "account", "agent", "arm", "ablated", "ok", "cost", "secs", "turns", "models", "status",
                "subtype", "tok_in", "tok_out", "tok_cache_read", "tok_cache_write")


def holdout_row(rec, ts=None):
    """The row that may be persisted for a holdout run: whitelisted fields only. No reply text, notes, keep dir or trace detail;
    `oracle_peek` survives as a boolean."""
    row = {k: rec[k] for k in HOLDOUT_KEYS if k in rec}
    row.setdefault("ts", ts or _now())
    if rec.get("oracle_peek"):
        row["oracle_peek"] = True
    return row


def append_holdout(rows, path=None):
    for r in rows:
        _append(path or HOLDOUT, json.dumps(holdout_row(r), ensure_ascii=False))


def holdout_summary(recs):
    """{"n", "passed", "cost"} of holdout run records: the only thing a plain console or report line may show."""
    return {"n": len(recs), "passed": sum(bool(r.get("ok")) for r in recs), "cost": round(sum(r.get("cost") or 0 for r in recs), 3)}


def who_asked():
    return "executor" if os.environ.get("AUDITOR_EXECUTOR") else f"user:{getpass.getuser()}"


def reveal_log(cases, argv=None, path=None):
    """Append `ts<TAB>who<TAB>n cases<TAB>argv` to holdout-reveals.log and return the line. Called before any detail is printed."""
    line = "\t".join([_now(), who_asked(), f"{len(cases)} cases: " + ",".join(sorted(cases))[:400], " ".join(argv if argv is not None else sys.argv)[:300]])
    _append(path or REVEALS, line)
    return line


# ---------------------------------------------------------------------------------------- R5 critical report
def critical_lines(recs, k=3):
    """Report lines: per (case, account) pass^k = C(s,k)/C(n,k), their mean and the 95% bootstrap lower bound (seed 1; needs 5 units,
    else it says so). Rows of units with n < k are listed as not estimable."""
    by = {}
    for r in recs:
        by.setdefault((r["case"], r["account"]), []).append(bool(r.get("ok")))
    out = ["", f"## Critical set: pass^{k}", "", "| case | account | passes/runs | pass^k |", "|---|---|---|---|"]
    vals = []
    for key in sorted(by):
        s, n = sum(by[key]), len(by[key])
        v = stats.passk_unit(s, n, k)
        if v is not None:
            vals.append(v)
        out.append(f"| {key[0]} | {key[1]} | {s}/{n} | {'not estimable (n < k)' if v is None else f'{v:.3f}'} |")
    if not vals:
        return out + ["", f"critical pass^{k}: not estimable (no unit has n >= {k})"]
    ci = stats.boot_ci(vals, 1)
    tail = f"lower bound (95% bootstrap, seed 1) {ci[1]:.3f}" if ci else f"lower bound not estimable ({len(vals)} units < {stats.MIN_UNITS})"
    return out + ["", f"critical pass^{k}: {sum(vals) / len(vals):.3f} over {len(vals)} units; {tail}"]


# ---------------------------------------------------------------------------------------- R3 promotion
def promoted_ids(path=None):
    return {r["case"] for r in _read_jsonl(path or PROMOTED) if isinstance(r.get("case"), str) and r.get("to") == PROMOTED_TIER}


def _ac_ok():
    """AC power through the same script the rest of the harness uses (env ON_AC_CMD is the test seam)."""
    try:
        return subprocess.run(["bash", str(Path.home() / ".agents/ops/on_ac.sh")], capture_output=True).returncode == 0
    except OSError:
        return False


def _selftests_pass(case_id):
    p = subprocess.run([sys.executable, "-B", str(HERE / "run.py"), "--selftest", "--case", case_id], capture_output=True, text=True, timeout=600)
    return p.returncode == 0, (p.stdout or p.stderr)[-300:]


def _screen_default(case_id, account, keep_dir, recorded_ok):
    """Rescore the saved run and run the advisory screen on that one unit (a temp run dir that links only it)."""
    import run as RUN
    import screen as S
    case = {c["id"]: c for c in RUN.C.CASES}[case_id]
    ok, notes = RUN.grade_saved(case, keep_dir / "wd", (keep_dir / "reply.txt").read_text(errors="replace"))  # A2.32 F-I: the grader leaf, like every path
    if ok is None:  # not graded under the leaf (check kind not recorded or untrusted): no verdict to confirm, no screen call
        return {"rescored_ok": None, "not_graded": notes, "answered": False, "suspect": None}
    tmp = Path(tempfile.mkdtemp(prefix="promote-"))
    try:
        (tmp / keep_dir.name).symlink_to(keep_dir)
        out = S.screen_rows(S.rows_of_run(tmp, {(case_id, account): (ok, notes)}), queue=True)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return {"rescored_ok": ok, "answered": any(o.get("sat") is not None for o in out), "suspect": next((o["suspect"] for o in out if o.get("suspect")), None)}


def promote(case_id, *, cases=None, selftests=None, history=None, runs_dir=None, selftest_fn=None, screen_fn=None, ac_fn=None, path=None):
    """(promoted: bool, missing: [str]). Appends to promoted.jsonl only when nothing is missing. Every collaborator is a seam for tests."""
    if cases is None or selftests is None:
        import cases_l3
        cases = cases_l3.CASES if cases is None else cases
        selftests = cases_l3.SELFTESTS if selftests is None else selftests
    case = next((c for c in cases if c["id"] == case_id), None)
    if case is None:
        return False, [f"{case_id!r} is not a case of an l3_* module"]
    if case.get("tier") == "holdout":
        return False, ["holdout cases are never promoted"]
    if case.get("tier") == PROMOTED_TIER or case_id in promoted_ids(path):
        return False, [f"already promoted (tier {PROMOTED_TIER})"]
    if case.get("tier") != "draft":
        return False, [f"tier is {case.get('tier')!r}, only draft cases are promoted"]
    missing = []
    names = [t.get("name", "") for t in selftests]
    if f"{case_id} good" not in names or not any(n.startswith(f"{case_id} bad ") for n in names):
        missing.append(f"needs a good selftest ('{case_id} good') and a bad one ('{case_id} bad ...')")
    else:
        ok, tail = (selftest_fn or _selftests_pass)(case_id)
        if not ok:
            missing.append(f"selftests fail: {tail}")
    rows, _ = stats.load(history or HISTORY)
    mine = [r for r in rows if r["case"] == case_id and not r.get("ablated") and r.get("keep")]
    if not mine:
        missing.append(f"no real run on record: python3 run.py --tier draft --case {case_id}")
        return False, missing
    last = mine[-1]
    keep_dir = Path(runs_dir or RUNS) / str(last.get("ts", "")).replace(":", "") / last["keep"]
    if not keep_dir.is_dir():
        missing.append(f"the last run's directory is gone (run.py keeps the last 3 runs): rerun the case once ({keep_dir.name})")
        return False, missing
    if not (ac_fn or _ac_ok)():
        missing.append("battery power: the advisory screen is a model call and runs on AC only")
        return False, missing
    res = (screen_fn or _screen_default)(case_id, last["account"], keep_dir, bool(last["ok"]))
    if res.get("not_graded"):
        missing.append(f"not graded under the grader leaf ({res['not_graded']}): its check kind must be inspect or observe (check_kinds.py)")
        return False, missing
    if res.get("rescored_ok") != bool(last["ok"]):
        missing.append(f"--rescore gives {res.get('rescored_ok')} but the recorded verdict is {bool(last['ok'])}")
    if not res.get("answered"):
        missing.append("the screen gave no answer (no backend): the verdict is not confirmed")
    if res.get("suspect"):
        missing.append(f"the screen flags the verdict as {res['suspect']} (see the triage queue)")
    if missing:
        return False, missing
    _append(path or PROMOTED, json.dumps({"ts": _now(), "case": case_id, "from": "draft", "to": PROMOTED_TIER, "run": last["keep"]}))
    return True, []


# ---------------------------------------------------------------------------------------- CLI
def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("sets")
    s.add_argument("--runs", type=int, default=stats.BAND_RUNS)
    s.add_argument("--history")
    s.add_argument("--faults")
    s.add_argument("--out")
    pr = sub.add_parser("promote")
    pr.add_argument("id")
    f = sub.add_parser("fault")
    fs = f.add_subparsers(dest="fcmd", required=True)
    fa = fs.add_parser("add")
    fa.add_argument("--case", required=True)
    fa.add_argument("--kind", required=True, choices=FAULT_KINDS)
    fa.add_argument("--evidence", required=True)
    fa.add_argument("--ts")
    fc = fs.add_parser("close")
    fc.add_argument("--case", required=True)
    fc.add_argument("--fix", required=True)
    fc.add_argument("--ts")
    fl = fs.add_parser("list")
    fl.add_argument("--open", action="store_true")
    fl.add_argument("--json", action="store_true")
    for p in (fa, fc, fl):
        p.add_argument("--file", help="fault ledger path (default results/grader_faults.jsonl)")
    a = ap.parse_args(argv)
    try:
        if a.cmd == "sets":
            doc = sets(a.history, a.runs, a.faults, a.out)
            print("sets: " + ", ".join(f"{b}={doc['counts'][b]}" for b in BANDS) + f" -> {a.out or SETS}")
        elif a.cmd == "promote":
            ok, missing = promote(a.id)
            print(f"{a.id}: promoted to tier {PROMOTED_TIER}" if ok else f"{a.id}: not promoted. Missing:\n" + "\n".join(f"  - {m}" for m in missing))
            return 0 if ok else 1
        elif a.fcmd == "add":
            print(json.dumps(fault_add(a.case, a.kind, a.evidence, a.ts, a.file)))
        elif a.fcmd == "close":
            print(f"closed {fault_close(a.case, a.fix, a.ts, a.file)} fault(s) of {a.case}")
        else:
            rows = fault_list(a.file, a.open)
            print(json.dumps(rows, indent=1) if a.json else "\n".join(
                f"{r.get('case')}  {r.get('kind')}  {'OPEN' if not r.get('closed_ts') else 'closed ' + str(r['closed_ts'])}  {str(r.get('evidence'))[:100]}" for r in rows) or "no faults")
        return 0
    except ValueError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
