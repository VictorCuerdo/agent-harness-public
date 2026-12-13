#!/usr/bin/env python3
"""Cycle auditor CLI. Nightly: `auditor.py run` (step of ops/nightly.sh). Sessions read only the generated inbox card; they act through
`show`, `asked`, `decide`, `applied`. Not an agent: no model decides a gate, and nothing here edits a skill, rule or agent file.

  run [--no-llm] [--backfill] [--since DATE] [--max-calls N]   status | usage | show P | asked P.. | decide P yes|no|later|reject [--note T]
  applied P [--note T] | config KEY [VALUE] | lint [--json] | selftest | pause | resume
  metrics [--weeks N] [--by class|version|project] [--json] | digest
Friction reports from agents go through papercut.py (own CLI, see its docstring).
"""
import argparse
import collections
import datetime as dt
import json
import os
import math
import signal
import subprocess
import textwrap
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import card  # noqa: E402
import gates  # noqa: E402
import ingest  # noqa: E402
import skilllint  # noqa: E402
import llm  # noqa: E402
import northstar  # noqa: E402
import papercut  # noqa: E402
import parse  # noqa: E402
import registry  # noqa: E402
import core  # noqa: E402
from core import DEFAULTS, Ctx, RunLock, iso, parse_ts, read_json, write_json, write_text, expand  # noqa: E402

HOME = Path.home()
SELF = "python3 " + str(Path(__file__).resolve()).replace(str(HOME), "~")


def class_budgets(ctx):
    """OVER_ORCH budgets: config override, else freno_audit.BUDGET (reused), else none (no verdict)."""
    if ctx.cfg.get("class_budgets"):
        return ctx.cfg["class_budgets"]
    try:
        sys.path.insert(0, str(HOME / ".agents" / "evals"))
        import freno_audit
        return dict(freno_audit.BUDGET)
    except Exception:
        return None


def on_ac():
    """Model calls only on AC power, like every scheduled harness job (ops/on_ac.sh exits 0 on AC). Missing script = assume AC."""
    f = HOME / ".agents" / "ops" / "on_ac.sh"
    return not f.exists() or subprocess.run(["/bin/bash", str(f)], capture_output=True).returncode == 0


def paused(ctx):
    f = ctx.p("PAUSED")
    return f.read_text().strip() if f.exists() else None


def resume(ctx):
    """Lift the pause. Refused under AUDITOR_EXECUTOR=1: only a person widens what the loop may do."""
    if core.executor_run():
        raise core.PolicyRefused("resume: refused under AUDITOR_EXECUTOR=1 (only a person resumes the loop)")
    ctx.p("PAUSED").unlink(missing_ok=True)


def write_card(ctx, proposals=None, queue=None):
    proposals = proposals if proposals is not None else gates.load_proposals(ctx)
    queue = queue if queue is not None else (read_json(ctx.p("queue.json"), []) or [])
    txt = card.build(ctx, proposals, queue, paused(ctx), read_json(ctx.p("health.json"), {}) or {})
    write_text(ctx.p("inbox.md"), txt)
    return txt


def notify(ctx, count):
    """One macOS notification with the count only (same mechanism as nightly.sh failures)."""
    if ctx.notify:
        return ctx.notify(count)
    try:
        subprocess.run([os.environ.get("HARNESS_OSASCRIPT", "/usr/bin/osascript"), "-e",
                        f'display notification "{count} pending" with title "auditor inbox"'], capture_output=True, timeout=10)
    except (OSError, subprocess.SubprocessError):
        pass


def parser_check(ctx, quiet=True):
    """Parse the most recent quiescent transcript and check the fields the parser depends on. Returns None or an error string."""
    ss = [s for s in ingest.sessions(ctx) if time.time() - s[1].stat().st_mtime > ctx.cfg["quiescence_s"]]
    if not ss:
        return "no transcript to check"
    fill, cycles = parse.Fill(), None
    for sid, top, _ in sorted(ss, key=lambda s: s[1].stat().st_mtime, reverse=True):
        try:
            cycles, _ = parse.parse_session(top, None, fill)
            break
        except Exception:  # an unreadable transcript is counted by ingest; the check moves on to the next most recent one
            fill = parse.Fill()
    if cycles is None:
        return "no readable transcript to check"
    if not cycles:
        return "most recent transcript yields no cycle"
    bad = {k: v for k, v in fill.rates().items() if v < ctx.cfg["fill_floor"]} if fill.total() >= ctx.cfg["fill_min_rows"] else {}
    return f"fill below floor: {bad}" if bad else None


class RunTimeout(BaseException):
    """Not an Exception on purpose: the per-session and model-layer `except Exception` blocks must never absorb the run deadline."""


def _arm(seconds):
    """Bound the wall time of `run` (config max_run_s). The alarm raises inside the run; main() records it and releases the lock."""
    if not seconds or seconds <= 0 or not hasattr(signal, "SIGALRM"):
        return

    def fire(signum, frame):
        raise RunTimeout(f"run exceeded max_run_s={seconds}")

    signal.signal(signal.SIGALRM, fire)
    signal.alarm(max(1, math.ceil(seconds)))


def _disarm():
    if hasattr(signal, "SIGALRM"):
        signal.alarm(0)


def run_once(ctx, no_llm=False, backfill=False, since=None, max_calls=None):
    """The whole nightly pass. Returns a summary dict. Raises on a bug; main() records that as a HEALTH item.
    Order matters for a deadline (RunTimeout, the last resort): the deterministic ingest numbers are checkpointed to health.json BEFORE the
    model layer; every label is persisted as it completes (observations, then its llm_runs row); the model layer is time-boxed below max_run_s
    (llm.time_left) so the gates, proposals and card normally always run. A RunTimeout that still fires leaves: cycles/observations/watermark
    as ingest wrote them (ingest appends only at its very end, so a deadline inside ingest leaves them untouched and the next run redoes it),
    the checkpointed health numbers, every label finished so far, and last_status=failed with the card regenerated by main()."""
    t0 = time.time()
    ctx.run_start = time.monotonic()
    core.BAD_LINES.clear()
    if paused(ctx):
        write_card(ctx)
        return {"paused": True}
    health = read_json(ctx.p("health.json"), {}) or {}
    battery = not no_llm and not on_ac()
    no_llm = no_llm or battery
    try:
        northstar.record_version(ctx)  # R2: the version timeline; a failure is recorded, never blocks the night
        version_error = None
    except Exception as e:
        version_error = type(e).__name__
    reg, events, removed = registry.refresh(ctx)
    known = {os.path.dirname(s["realpath"]): s["name"] for s in reg["skills"].values() if s["kind"] != "external" and s.get("realpath")}
    st = ingest.run(ctx, known, backfill=backfill, since=since, budgets=class_budgets(ctx))
    try:
        st["papercuts"] = papercut.ingest(ctx)  # agent-filed friction reports: observations carry no text; bad lines land in health
    except Exception as e:  # a bad report file never blocks the nightly pass; the failure is recorded in health.json and shown by `status`
        st["papercuts"] = {"new": 0, "bad": 0, "error": type(e).__name__}
    reg = registry.add_externals(ctx, reg, st["used_names"])
    cycles = list(ingest.current_cycles(ctx).values())
    obs = ingest.current_obs(ctx, {c["cycle_id"]: c for c in cycles})
    # checkpoint: the deterministic numbers of this run (fill/unknown-type figures persist until a run has enough rows to replace them)
    health.update(versions_seen=sorted(set(health.get("versions_seen", [])) | set(st["versions"])),
                  sessions_parsed=st["sessions_parsed"], selftest_failed=parser_check(ctx),
                  ingest_failed_sessions=st["sessions_failed"],
                  lint_fail_skills=sum(1 for e in reg["skills"].values() if e.get("lint_fail")),
                  papercuts_new=st["papercuts"]["new"], papercut_ingest_error=st["papercuts"].get("error"),
                  lint_error=getattr(ctx, "lint_error", None), version_error=version_error,
                  ingest_failed_runs=(health.get("ingest_failed_runs", 0) + 1) if st["sessions_failed"] else 0,
                  journal_bad_lines={k: v for k, v in sorted(core.BAD_LINES.items()) if v})
    if st["fill_rows"] >= ctx.cfg["fill_min_rows"]:
        health.update(fill=st["fill"], fill_rows=st["fill_rows"], rows_total=st["rows_total"],
                      unknown_types={k: v for k, v in st["types"].items() if k not in parse.KNOWN})
    write_json(ctx.p("health.json"), health)
    lab = {"calls": 0, "usd": 0.0, "stopped": ("battery" if battery else "no-llm") if no_llm else None}
    llm_error = None
    if not no_llm:
        try:
            lab = llm.run_labeller(ctx, cycles, obs, reg, max_calls)
            obs = ingest.current_obs(ctx, {c["cycle_id"]: c for c in cycles})
        except Exception as e:  # the model layer is optional: a failure here never blocks the deterministic gates
            llm_error = f"labeller {type(e).__name__}: {e}"[:160]
    pend = llm.pending(ctx, cycles, obs)
    lab = dict(lab, pending=pend["j1"] + pend["j2"])
    stalled = health.get("label_backlog_stalled_runs", 0)
    if lab["stopped"] not in ("no-llm", "battery"):  # only runs that were allowed to call the model say anything about the backlog
        prev = health.get("label_pending")
        stalled = stalled + 1 if (prev is not None and lab["pending"] > 0 and lab["pending"] >= prev) else 0
    kap, unlocked, n_both = llm.update_kappa(ctx, cycles)
    health.update(kappa=kap, unlocked=unlocked, double_labelled=n_both, last_run=iso(ctx.now), last_status="ok", last_error=None,
                  consecutive_failures=0, label_stopped=lab["stopped"], label_pending=lab["pending"], label_pending_j2=pend["j2"],
                  label_backlog_stalled_runs=stalled, journal_bad_lines={k: v for k, v in sorted(core.BAD_LINES.items()) if v})
    write_json(ctx.p("health.json"), health)
    before = {p["id"] for p in card.eligible(ctx, gates.load_proposals(ctx))}
    new, queue, watch = gates.sync(ctx, reg, cycles, obs, health, removed)
    if not no_llm:
        try:
            llm.run_drafter(ctx, max_calls=None if max_calls is None else max(0, max_calls - lab["calls"]))
        except Exception as e:
            llm_error = f"drafter {type(e).__name__}: {e}"[:160]
        health["llm_error"] = llm_error
        health["draft_stopped"] = getattr(ctx, "draft_stopped", None)
    proposals = gates.load_proposals(ctx)
    health["duration_s"] = round(time.time() - t0, 1)
    write_json(ctx.p("health.json"), health)
    write_card(ctx, proposals, queue)
    added = [p for p in card.eligible(ctx, proposals) if p["id"] not in before]
    if added:
        notify(ctx, len(added))
    return {"stats": st, "events": len(events), "new_proposals": [p["id"] for p in new], "queue": len(queue), "watch": len(watch),
            "labeller": lab, "notified": len(added)}


# ---- reporting ------------------------------------------------------------------------------------------------------
def status(ctx):
    cycles = ingest.current_cycles(ctx)
    obs = ingest.current_obs(ctx, cycles)
    reg = read_json(ctx.p("registry.json"), {"skills": {}}) or {"skills": {}}
    health = read_json(ctx.p("health.json"), {}) or {}
    props = gates.load_proposals(ctx)
    ts = sorted(c["ts_start"] for c in cycles.values() if c.get("ts_start"))
    by = collections.Counter((o["code"] + ("*" if o["source"] == "llm" else "")) for o in obs)
    reg_c = collections.Counter(f"{s['kind']}/{s['state']}" for s in reg["skills"].values())
    b = llm.Budget()
    L = [f"auditor status{' [PAUSED ' + paused(ctx) + ']' if paused(ctx) else ''}  last run {health.get('last_run', 'never')} ({health.get('last_status', '-')})",
         f"cycles audited {len(cycles)}, {ts[0][:10] if ts else '-'} .. {ts[-1][:10] if ts else '-'}, sessions {len({c['session'] for c in cycles.values()})}",
         "observations: " + (", ".join(f"{k} {v}" for k, v in sorted(by.items())) or "none") + "  (* = labeller)",
         f"labeller: double-labelled {health.get('double_labelled', 0)}, unlocked {health.get('unlocked') or 'none (shadow)'}"]
    for code, k in sorted((health.get("kappa") or {}).items()):
        L.append(f"  kappa {code}: {k['kappa']} (n={k['n']}, pos {k['pos1']}/{k['pos2']})")
    L.append("registry: " + (", ".join(f"{k} {v}" for k, v in sorted(reg_c.items())) or "empty") + f"; caps skills {ctx.cfg.get('skill_cap')} bytes {ctx.cfg.get('desc_bytes_cap')}")
    opn = [p for p in props.values() if p["state"] in gates.OPEN]
    L.append(f"proposals: open {len(opn)} (" + ", ".join(f"{p['id']} {p['kind']} {p['state']}" for p in opn[:5]) + f"), total {len(props)}, queue {len(read_json(ctx.p('queue.json'), []) or [])}, watch {len(read_json(ctx.p('watch.json'), []) or [])}")
    pc = papercut.observations(ctx)
    pc30 = [o for o in pc if (parse_ts(o["ts"]) or ctx.now) >= ctx.now - dt.timedelta(days=ctx.cfg["papercut_days"])]
    L.append(f"papercuts: {len(pc)} filed, {len(pc30)} in {ctx.cfg['papercut_days']} d across {len({(o['kind'], o['target']) for o in pc30})} targets"
             f"; open " + (", ".join(p["id"] for p in props.values() if p["kind"] == "PAPERCUT" and p["state"] in gates.OPEN) or "none"))
    if health.get("label_pending") or health.get("label_stopped") == "time" or health.get("draft_stopped") == "time":
        L.append(f"model layer: last run stopped {health.get('label_stopped') or 'normally'}"
                 + (", drafter stopped on time" if health.get("draft_stopped") == "time" else "")
                 + f"; {health.get('label_pending', 0)} cycles unlabelled (judge 2: {health.get('label_pending_j2', 0)}), "
                 f"backlog not shrinking for {health.get('label_backlog_stalled_runs', 0)} runs")
    errs = [f"{k} {health[h]}" for k, h in (("papercut ingest failed:", "papercut_ingest_error"), ("skill lint failed:", "lint_error"),
                                             ("version timeline failed:", "version_error")) if health.get(h)]
    if errs:
        L.append("degraded: " + "; ".join(errs))
    L.append(f"spend today: label ${b.spent('auditor-label'):.3f} / draft ${b.spent('auditor-draft'):.3f} (cap {ctx.cfg['labeller_usd_per_day']}/{ctx.cfg['drafter_usd_per_call']})")
    held = [c for c in gates.retire_filter(ctx, gates.retire_candidates(ctx, gates.skill_usage(ctx, list(cycles.values()), reg)), list(cycles.values()), props)
            if c["refs"]]
    if held:
        L.append(f"idle but referenced (not proposed): {len(held)} ({', '.join(c['name'] + ' ' + _refs_txt(c['refs']) for c in held[:4])}{', ...' if len(held) > 4 else ''})")
    al = [p for p in props.values() if p["kind"] == "HEALTH" and p["state"] in gates.OPEN]
    L.append("health: " + ("; ".join(f"{p['target']}" for p in al) if al else "ok") + (f"; last_error {health['last_error']}" if health.get("last_error") else "")
             + (f"; selftest {health['selftest_failed']}" if health.get("selftest_failed") else "")
             + (f"; llm_error {health['llm_error']}" if health.get("llm_error") else "")
             + (f"; unreadable transcripts {health['ingest_failed_sessions']} ({health.get('ingest_failed_runs')} runs)" if health.get("ingest_failed_sessions") else "")
             + (f"; unparseable journal lines {health['journal_bad_lines']}" if health.get("journal_bad_lines") else ""))
    L.append(f"versions seen {len(health.get('versions_seen', []))}, unknown record types {sum((health.get('unknown_types') or {}).values())}, fill min "
             f"{min((health.get('fill') or {'-': 0}).values())}")
    return "\n".join(L[:25])


def _refs_txt(refs):
    return ", ".join(f"{k} {v}" for k, v in sorted(refs.items())) or "-"


def usage_report(ctx):
    cycles = list(ingest.current_cycles(ctx).values())
    reg = read_json(ctx.p("registry.json"), None)
    if not reg:
        return "no registry yet: run `auditor.py run` first"
    u = gates.skill_usage(ctx, cycles, reg)
    rows = sorted(u.values(), key=lambda x: (-(x["invocations"] + x["attributed_turns"] + x["reads"]), x["name"]))
    L = [f"{'skill':34} {'kind':11} {'st':6} inv  turns reads sess days last_use   age  bytes elig used ktok/inv refs"]
    for x in rows:
        L.append(f"{x['name'][:34]:34} {x['kind'][:11]:11} {x['state'][:6]:6} {x['invocations']:<4} {x['attributed_turns']:<5} {x['reads']:<5} {x['sessions']:<4} {x['days']:<4} "
                 f"{(x['last_use'] or '-')[:10]:10} {x['age_days']:<4} {x['desc_bytes']:<5} {x['eligible_cycles']:<4} {'yes' if x['used'] else 'NO':<4} "
                 f"{'-' if x['ktok_inv'] is None else x['ktok_inv']!s:<8} "
                 f"{','.join(f'{k}:{v}' for k, v in sorted(x['refs'].items())) or '-'}")
    act = [x for x in rows if x["kind"] == "first_party" and x["state"] == "active"]
    L.append(f"first-party active {len(act)}: used {sum(x['used'] for x in act)}, zero by all three signals {sum(not x['used'] for x in act)}; "
             f"cycles {len(cycles)}")
    return "\n".join(L)


def show(ctx, p):
    n = p.get("numbers") or {}
    L = [f"{p['id']} {p['kind']} target={p['target']} state={p['state']} created={p['created'][:10]}"]
    if "lo" in n:
        L.append(f"numbers: k={n['k']} N={n['n']} sessions={n['sessions']} days={n['days']} projects={n['projects']} rate={card.pct(n['p'])}% "
                 f"Wilson95=[{card.pct(n['lo'])}, {card.pct(n['hi'])}]%")
        c = ctx.cfg
        L.append(f"gates: G1 >= {c['g1_sessions']} sessions, >= {c['g1_days']} days, >= {c['g1_projects']} projects; G2 rate floor: the Wilson 95% lower bound "
                 f"must be >= rate_floor {c['rate_floor']} ({card.pct(c['rate_floor'])}%), so a rare pattern is never proposed however often it repeats in absolute terms")
        L.append(f"waste: {n['minutes_wasted']['value']} min ({n['minutes_wasted']['basis']}), {n['tokens_wasted']['value']} tokens ({n['tokens_wasted']['basis']})"
                 if "minutes_wasted" in n else "waste: not measured")
    elif p["kind"] == "PAPERCUT":
        L.append(f"numbers: {n.get('reports')} reports from {n.get('sessions')} sessions on {n.get('days')} days within {n.get('window_days')} d")
        reps = papercut.reports_for(ctx, n.get("fps") or [])  # the only place the report texts are shown
        for r in reps:
            L.append(f"report {str(r.get('ts'))[:10]} seat={r.get('seat') or '-'} fp={r.get('fp')}")
            for k in ("tried", "expected", "got", "fix"):
                if r.get(k):
                    L.append(f"  {k}: {str(r[k])[:200]}")
        if not reps:
            L.append("reports: not found in papercuts.jsonl (file moved or trimmed)")
    elif p["kind"] == "RETIRE":
        L.append(f"numbers: {n['count']} skills idle >= {n['idle_days_min']} d with >= {n['eligible_cycles_min']} eligible cycles; "
                 f"{n['desc_bytes']} B of descriptions (~{(n.get('tokens_wasted') or {}).get('value')} tokens, estimated)")
        rows = n.get("skills", [])
        group = {"park (unreferenced)": [], "review (referenced)": [], "no reference data (older proposal)": []}
        for s in rows:
            if s.get("refs") is None:
                group["no reference data (older proposal)"].append(f"{s['name']} ({s['desc_bytes']} B)")
            elif s["refs"]:
                group["review (referenced)"].append(f"{s['name']} ({_refs_txt(s['refs'])})")
            else:
                group["park (unreferenced)"].append(f"{s['name']} ({s['desc_bytes']} B)")
        for label, items in group.items():
            if items:
                L += textwrap.wrap(f"{label} {len(items)}: " + ", ".join(items), 118, subsequent_indent="    ", break_on_hyphens=False)
    else:
        L.append("numbers: " + json.dumps({k: v for k, v in n.items() if k != "project_hashes"})[:400])
    if p.get("metric"):
        L.append("metric: " + json.dumps(p["metric"])[:300])
    for e in (p.get("evidence") or [])[:5]:
        f = llm.locate(ctx, e["session"], e.get("agent"))
        L.append(f"evidence: {f.name if f else e['session']} lines {e['from']}-{e['to']}")
    d = p.get("draft")
    if d:
        ch = d["change"] if isinstance(d["change"], str) else json.dumps(d["change"])
        L.append(f"draft rung={d['rung']} target_file={d['target_file']}")
        L += ["  " + x for x in ch.splitlines()[:14]]
        L.append(f"  expected: {d['expected_effect'][:160]}")
        L.append(f"  rollback: {d['rollback'][:160]}")
    elif p["needs_draft"]:
        L.append("draft: pending (next night, or numbers only)" + (f" [{p['note']}]" if p.get("note") else ""))
    L.append("ladder: " + ("lower rungs rejected because: " + d["why_lower_rungs"][:240] if d and d.get("why_lower_rungs") else
                           "delete_or_simplify > rule_line > script_or_hook_or_test > patch_existing_skill > new_skill (lowest that solves it)"))
    if d and d["rung"] == "new_skill":
        L.append(f"regression before adoption (do not run in the auditor): python3 ~/.agents/evals/run.py --ablate skill:{d['change']['name']} --case <SUBSTR> --repeat 3")
    L += ["follow-up:", f"  {SELF} asked {p['id']}", f"  {SELF} decide {p['id']} yes|no|later|reject --note \"...\"",
          f"  {SELF} applied {p['id']}   (after the change is made: freezes the baseline, starts verification)"]
    return "\n".join(L[:60])


def pid(ctx, s):
    s = str(s).strip().upper()
    s = s if s.startswith("P-") else f"P-{int(s):04d}"
    p = gates.load_proposals(ctx).get(s)
    if not p:
        raise gates.StateError(f"no proposal {s}")
    return p


def selftest(ctx):
    here = Path(__file__).resolve().parent
    r = subprocess.run([sys.executable, "-m", "unittest", "discover", "-s", str(here / "tests")], capture_output=True, text=True)
    print("\n".join((r.stderr or r.stdout).strip().splitlines()[-6:]))
    err = None if r.returncode == 0 else "unit tests failed"
    if not err:
        err = parser_check(ctx)
        print("parser check on the most recent transcript: " + (err or "ok"))
    h = read_json(ctx.p("health.json"), {}) or {}
    h["selftest_failed"] = err
    write_json(ctx.p("health.json"), h)
    write_card(ctx)
    return 1 if err else 0


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sp = ap.add_subparsers(dest="cmd", required=True)
    r = sp.add_parser("run")
    r.add_argument("--no-llm", action="store_true")
    r.add_argument("--backfill", action="store_true")
    r.add_argument("--since")
    r.add_argument("--max-calls", type=int)
    for c in ("status", "usage", "selftest", "pause", "resume", "digest"):
        sp.add_parser(c)
    m = sp.add_parser("metrics")
    m.add_argument("--weeks", type=int, default=4)
    m.add_argument("--by", choices=list(northstar.BYS))
    m.add_argument("--json", action="store_true")
    sp.add_parser("show").add_argument("id")
    sp.add_parser("asked").add_argument("ids", nargs="+")
    d = sp.add_parser("decide")
    d.add_argument("id")
    d.add_argument("decision", choices=["yes", "no", "later", "reject"])
    d.add_argument("--note")
    a = sp.add_parser("applied")
    a.add_argument("id")
    a.add_argument("--note")
    sp.add_parser("lint").add_argument("--json", action="store_true")
    c = sp.add_parser("config")
    c.add_argument("key")
    c.add_argument("value", nargs="?")
    args = ap.parse_args(argv)
    ctx = Ctx()
    try:
        if args.cmd == "run":
            since = parse_ts(args.since) if args.since else None
            lock = RunLock(ctx)
            if not lock.__enter__():
                print("another run holds the lock: nothing to do")
                return 0
            try:
                _arm(ctx.cfg["max_run_s"])
                s = run_once(ctx, args.no_llm, args.backfill, since, args.max_calls)
                _disarm()
            except (Exception, RunTimeout) as e:  # never leave the owner without a signal: record, regenerate the card, exit non-zero
                _disarm()
                h = read_json(ctx.p("health.json"), {}) or {}
                h.update(last_status="failed", last_error=f"{type(e).__name__}: {e}"[:160], last_run=iso(ctx.now),
                         consecutive_failures=h.get("consecutive_failures", 0) + 1)
                write_json(ctx.p("health.json"), h)
                write_card(ctx)
                raise
            finally:
                _disarm()
                lock.__exit__()  # released on every exit path, including a timeout, so a hang cannot hold the nightly
            st = s.get("stats") or {}
            print(f"run ok: sessions parsed {st.get('sessions_parsed')}/{st.get('sessions_seen')} (fresh skipped {st.get('sessions_skipped_fresh')}), "
                  f"new cycles {st.get('cycles_new')}, new obs {st.get('obs_new')}, cycles total {st.get('cycles_total')}, registry events {s.get('events')}, "
                  f"new proposals {s.get('new_proposals')}, queue {s.get('queue')}, labeller {s.get('labeller')}") if not s.get("paused") else print("paused")
        elif args.cmd == "status":
            print(status(ctx))
        elif args.cmd == "usage":
            print(usage_report(ctx))
        elif args.cmd == "lint":
            txt, code = skilllint.report(skilllint.lint_entries(registry.discover_skills(ctx)), args.json)
            print(txt)
            return code
        elif args.cmd == "show":
            print(show(ctx, pid(ctx, args.id)))
        elif args.cmd == "asked":
            for i in args.ids:
                gates.asked(ctx, pid(ctx, i))
            write_card(ctx)
        elif args.cmd == "decide":
            gates.decide(ctx, pid(ctx, args.id), args.decision, "main" if args.decision == "reject" else "owner", args.note)
            write_card(ctx)
        elif args.cmd == "applied":
            cycles = list(ingest.current_cycles(ctx).values())
            elig = gates.eligible_obs(ctx, ingest.current_obs(ctx), read_json(ctx.p("health.json"), {}) or {})
            gates.mark_applied(ctx, pid(ctx, args.id), elig, cycles, args.note)
            write_card(ctx)
        elif args.cmd == "config":
            if args.key not in DEFAULTS:
                raise gates.StateError(f"unknown key {args.key}")
            if args.value is not None:
                try:
                    val = json.loads(args.value)
                except ValueError:
                    val = args.value
                ctx.set_cfg(args.key, val)
            print(json.dumps(ctx.cfg[args.key]))
        elif args.cmd == "metrics":
            print(northstar.report(ctx, max(1, args.weeks), args.by, args.json))
        elif args.cmd == "digest":
            print(northstar.digest(ctx))
        elif args.cmd == "selftest":
            return selftest(ctx)
        elif args.cmd == "pause":
            write_text(ctx.p("PAUSED"), iso(ctx.now) + "\n")
            write_card(ctx)
        elif args.cmd == "resume":
            resume(ctx)
            write_card(ctx)
    except (gates.StateError, core.PolicyRefused) as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
