"""North-star metric, version timeline and digest of the improvement loop (named northstar.py because user-model/bin/metrics.py shadows
a metrics.py once guard.py has put that directory first on sys.path). Python stdlib only, no model call.

R1 `compute` / `report`: corrections, interruptions and retries per 100 turns from cycles.jsonl, with a seeded bootstrap 95% interval over
sessions (the clusters). Below `metrics_min_sessions` sessions or `metrics_min_turns` turns the text says `not estimable (n=...)`, never a rate.
R2 `record_version` / `version_at`: data/versions.jsonl, one row `{ts, account, version, hver}` whenever either hash changed.
R6 `digest`: the one-screen summary the card points at."""
import datetime as dt
import glob
import hashlib
import importlib.util
import json
import random
from pathlib import Path

import gates
import ingest
from core import append_rows, iso, oneline, parse_ts, percentile, read_jsonl, SCHEMA

HOME = Path.home()
FIELDS = (("corrections", "corrections"), ("interruptions", "interruptions"), ("retries", "retries"))
BYS = ("class", "version", "project")


# ---- R2: version timeline ----------------------------------------------------------------------------------------
def _acct_dir(acct, home):
    return home / (".claude" if acct == "personal" else f".config/claude-{acct}")


def _digest_files(files):
    h = hashlib.sha256()
    for f in files:
        p = Path(f).resolve()
        if p.is_file():
            h.update(f.encode())
            h.update(p.read_bytes())
    return h.hexdigest()[:10]


def _version_files(acct, home):
    d = _acct_dir(acct, home)
    return sorted(glob.glob(str(d / "agents" / "*.md"))) + [str(d / "CLAUDE.md"), str(d / "settings.json"), str(home / ".agents/shared/engineering-core.md")]


def harness_version(acct="personal", home=None):
    """Same value as `version(acct)` of evals/run.py (a test compares them on the live tree)."""
    return _digest_files(_version_files(acct, Path(home or HOME)))


def hver_local(acct="personal", home=None):
    """Extended hash: the files of `version` plus every file of every first-party skill and every seat annex. Also the text proposed for
    evals/footprint.py (README, 'Proposed shared edit'): keep the two identical."""
    home = Path(home or HOME)
    skills = sorted(str(p) for p in (home / ".agents/skills").rglob("*") if p.is_file() and "__pycache__" not in p.parts
                    and p.suffix != ".pyc" and p.name != ".DS_Store")
    return _digest_files(_version_files(acct, home) + skills + sorted(glob.glob(str(home / ".agents/seat-annex/*.md"))))


def hver(acct="personal", home=None, evals_dir=None):
    """The one seam: use `hver(acct, home)` of evals/footprint.py once it exists, else the local twin (same value on the same tree)."""
    f = Path(evals_dir or (HOME / ".agents" / "evals")) / "footprint.py"
    try:
        spec = importlib.util.spec_from_file_location("_footprint_seam", f)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        fn = getattr(mod, "hver", None)
        if callable(fn):
            return fn(acct, home)
    except Exception:  # an unreadable or older footprint.py never blocks the timeline
        pass
    return hver_local(acct, home)


def versions(ctx):
    return sorted((r for r in read_jsonl(ctx.p("versions.jsonl")) if r.get("ts")), key=lambda r: r["ts"])


def record_version(ctx, acct="personal", home=None, evals_dir=None):
    """Append {ts, account, version, hver} when either hash differs from the account's last row. Returns the new row or None."""
    v, hv = harness_version(acct, home), hver(acct, home, evals_dir)
    last = [r for r in versions(ctx) if r.get("account") == acct]
    if last and last[-1].get("version") == v and last[-1].get("hver") == hv:
        return None
    row = {"schema_version": SCHEMA, "ts": iso(ctx.now), "account": acct, "version": v, "hver": hv}
    append_rows(ctx, "versions", [row])
    return row


def version_at(rows, ts, acct="personal"):
    """The row in force at `ts` (last row with row.ts <= ts, so a cycle that starts exactly at a change belongs to the new version), or None."""
    t, cur = parse_ts(ts), None
    for r in sorted((r for r in rows if parse_ts(r.get("ts"))), key=lambda r: parse_ts(r["ts"])):  # any input order
        if r.get("account", acct) == acct and t and parse_ts(r["ts"]) <= t:
            cur = r
    return cur


# ---- R1: the metric ----------------------------------------------------------------------------------------------
def _count(v):
    """A non-negative finite number, else None (a row with a negative, NaN or infinite count is rejected, a missing or non-numeric one counts 0)."""
    if v is None or isinstance(v, bool) or not isinstance(v, (int, float)):
        return 0
    return int(v) if v == v and abs(v) != float("inf") and v >= 0 else None


def _sessions(cycles, keyf):
    """{group: {session: [turns, corrections, interruptions, retries]}}. A cycle with a negative or non-finite count is rejected whole; a
    session whose turns sum to zero is dropped (it adds nothing to a per-100-turns rate and must not count toward the minimum sample)."""
    out = {}
    for c in cycles:
        vals = [_count(c.get(k)) for k in ("turns", "corrections", "interruptions", "retries")]
        if None in vals:
            continue
        g = out.setdefault(keyf(c), {}).setdefault(c.get("session") or c.get("cycle_id"), [0, 0, 0, 0])
        for i, v in enumerate(vals):
            g[i] += v
    return {k: {s: v for s, v in d.items() if v[0] > 0} for k, d in out.items()}


def estimate(ctx, sess, label=""):
    """Rates per 100 turns with a 95% percentile bootstrap over sessions. `sess` = {session: [turns, corr, intr, retries]}."""
    rows = [v for _, v in sorted(sess.items(), key=lambda kv: str(kv[0]))]  # the draw never depends on the order the rows arrived in
    n, turns = len(rows), sum(r[0] for r in rows)
    out = {"sessions": n, "turns": turns, "estimable": n >= ctx.cfg["metrics_min_sessions"] and turns >= ctx.cfg["metrics_min_turns"]}
    if not out["estimable"]:
        return out
    sums = [sum(r[i] for r in rows) for i in range(4)]
    rng = random.Random(f"{ctx.cfg['metrics_seed']}|{label}")
    draws = [[], [], []]
    for _ in range(ctx.cfg["metrics_boot"]):
        s = rng.choices(rows, k=n)
        t = sum(r[0] for r in s)
        if t:
            for j in range(3):
                draws[j].append(100 * sum(r[j + 1] for r in s) / t)
    for j, (name, _) in enumerate(FIELDS):
        out[name] = {"count": sums[j + 1], "rate": 100 * sums[j + 1] / turns, "lo": percentile(draws[j], 2.5), "hi": percentile(draws[j], 97.5)}
    return out


def window_estimate(ctx, cycles, t0, t1, label=""):
    """`estimate` over the cycles that start in [t0, t1) (used by gates to verify a change that has no pattern baseline)."""
    rows = [c for c in cycles if t0 <= (parse_ts(c.get("ts_start")) or t1) < t1]
    return estimate(ctx, _sessions(rows, lambda c: "all").get("all", {}), label)


def _fmt(e, name):
    if not e["estimable"]:
        return f"not estimable (n={e['sessions']} sessions, {e['turns']} turns)"
    x = e[name]
    return f"{x['rate']:.1f} [{x['lo']:.1f}-{x['hi']:.1f}]"


def load_cycles(ctx):
    return [c for c in ingest.current_cycles(ctx).values() if parse_ts(c.get("ts_start"))]


def _window(ctx, cycles, weeks):
    t1 = ctx.now
    t0 = t1 - dt.timedelta(days=7 * weeks)
    return t0, t1, [c for c in cycles if t0 <= parse_ts(c["ts_start"]) <= t1]


def compute(ctx, weeks=4, by=None, cycles=None):
    """{window, by, groups: [{key, sessions, turns, estimable, corrections|interruptions|retries: {count, rate, lo, hi}}], weekly: [...]}."""
    if by not in (None,) + BYS:
        raise ValueError(f"--by must be one of {BYS}")
    cycles = load_cycles(ctx) if cycles is None else cycles
    t0, t1, win = _window(ctx, cycles, weeks)
    vrows = versions(ctx) if by == "version" else []

    def key(c):
        if by == "class":
            return c.get("class") or "unclassified"
        if by == "project":
            return c.get("project_label") or "unknown"
        if by == "version":
            r = version_at(vrows, c["ts_start"], c.get("account") or "personal")
            return (r.get("hver") or r.get("version")) if r else "unknown"
        return "all"

    groups = [dict(key=k, **estimate(ctx, s, k)) for k, s in sorted(_sessions(win, key).items())]
    weekly = []
    for w in range(weeks - 1, -1, -1):
        a, b = t1 - dt.timedelta(days=7 * (w + 1)), t1 - dt.timedelta(days=7 * w)
        rows = [c for c in win if a <= parse_ts(c["ts_start"]) < b or (w == 0 and parse_ts(c["ts_start"]) == b)]
        weekly.append(dict(start=a.date().isoformat(), **estimate(ctx, _sessions(rows, lambda c: "all").get("all", {}), f"week{w}")))
    return {"window": {"weeks": weeks, "from": iso(t0), "to": iso(t1)}, "by": by, "groups": groups, "weekly": weekly}


def report(ctx, weeks=4, by=None, as_json=False, cycles=None):
    m = compute(ctx, weeks, by, cycles)
    if as_json:
        return json.dumps(m, indent=1)
    w = m["window"]
    L = [f"metrics, last {weeks} weeks ({w['from'][:10]} .. {w['to'][:10]})" + (f", by {by}" if by else "") + "; per 100 turns, 95% bootstrap interval over sessions"]
    if not by:
        g = m["groups"][0] if m["groups"] else {"estimable": False, "sessions": 0, "turns": 0}
        for name, _ in FIELDS:
            L.append(f"  {name}: {_fmt(g, name)}" + (f"  (count {g[name]['count']}, sessions {g['sessions']}, turns {g['turns']})" if g["estimable"] else ""))
        L.append("  weekly corrections: " + " | ".join(f"{x['start'][5:]} {_fmt(x, 'corrections')}" for x in m["weekly"]))
    else:
        ok = [g for g in m["groups"] if g["estimable"]]
        for g in ok:
            L.append(f"  {str(g['key'])[:20]:20} sessions {g['sessions']:<4} turns {g['turns']:<6} corr {_fmt(g, 'corrections')}  intr {_fmt(g, 'interruptions')}  "
                     f"retry {_fmt(g, 'retries')}")
        small = sorted((g for g in m["groups"] if not g["estimable"]), key=lambda g: (-g["turns"], str(g["key"])))
        for g in small[:5]:
            L.append(f"  {str(g['key'])[:20]:20} {_fmt(g, 'corrections')}")
        if len(small) > 5:
            L.append(f"  +{len(small) - 5} more groups not estimable")
        if not m["groups"]:
            L.append("  no cycles in the window")
    return "\n".join(L)


# ---- R6: digest ----------------------------------------------------------------------------------------------------
def _days(ctx, ts):
    t = parse_ts(ts)
    return (ctx.now - t).days if t else None


def _n(x, nd=3):
    return f"{x:.{nd}f}".rstrip("0").rstrip(".") if isinstance(x, (int, float)) and not isinstance(x, bool) else "-"


def _change_line(p):
    e = p.get("experiment") or {}
    ci = e.get("ci")
    nums = (f"{oneline(e.get('verdict') or '-', 20)}, diff {_n(e.get('diff'))}, ci {'[' + _n(ci[0]) + ', ' + _n(ci[1]) + ']' if isinstance(ci, list) and len(ci) == 2 else '-'}, "
            f"spend ${_n(e.get('spend_usd'), 2)}" if e else "no experiment yet")
    return oneline(f"  {p['id']} {p['kind']} {oneline(p['target'], 28)}: {p['state']}; {nums}", 118)


def eval_changes(ctx):
    """Count of eval-layer changes from `executor.json` (`eval_changes`), or None when the file or key is absent or unreadable."""
    try:
        s = gates.read_json(ctx.p("executor.json"), {})
        v = s.get("eval_changes") if isinstance(s, dict) else None
        return len(v) if isinstance(v, list) else None
    except Exception:
        return None


def digest(ctx, cycles=None, proposals=None, budget=None):
    """The one-screen summary. The change list is never cut: every auto change in flight and every one applied in the last 7 days has a line.
    Every string shown is one line (control characters and newlines stripped)."""
    proposals = proposals if proposals is not None else gates.load_proposals(ctx)
    m = compute(ctx, 4, None, cycles)
    g = m["groups"][0] if m["groups"] else {"estimable": False, "sessions": 0, "turns": 0}
    L = [f"auditor digest {iso(ctx.now)[:10]}  autonomy={ctx.policy()['autonomy']}",
         f"north star, corrections per 100 turns (4 weeks): {_fmt(g, 'corrections')}" + (f" over {g['sessions']} sessions, {g['turns']} turns" if g["estimable"] else ""),
         "  trend by week: " + " | ".join(f"{x['start'][5:]} {'n/e' if not x['estimable'] else format(x['corrections']['rate'], '.1f')}" for x in m["weekly"]),
         f"  interruptions {_fmt(g, 'interruptions')}; retries {_fmt(g, 'retries')}"]
    t0 = ctx.now - dt.timedelta(days=7)
    autos = [p for p in proposals.values() if p.get("route") == "auto"]
    flight = sorted((p for p in autos if p["state"] in gates.AUTO_ACTIVE), key=lambda p: p["id"])
    recent = sorted((p for p in autos if p["state"] not in gates.AUTO_ACTIVE
                     and any(h.get("state") == "applied" and (parse_ts(h.get("ts")) or t0) >= t0 for h in p.get("history") or [])), key=lambda p: p["id"])
    a_, r_, x_ = gates.week_counts(ctx, proposals)
    L.append(f"auto changes: {len(flight)} in flight, {len(recent)} applied in the last 7 days (all listed)")
    L.append(f"  this week: {a_} applied, {r_} reverted, {x_} rejected by experiment")
    L += [_change_line(p) for p in flight + recent]
    ec = eval_changes(ctx)
    if ec is not None:
        L.append(f"eval-layer changes (promotions): {ec}")
    cap_exp = ctx.policy()["experiment_usd_max"]
    spent = gates.loop_spend_week(ctx, budget)
    L.append(f"spend this week: ${spent:.2f} of ${ctx.policy()['loop_usd_per_week']} (per experiment max ${cap_exp})")
    hr = gates.hit_rate(proposals)
    L.append(f"hit rate: verified {hr['verified']} / applied {hr['applied']}" + (f" = {100 * hr['rate']:.0f}%" if hr["rate"] is not None else "")
             + f"; reverted {hr['reverted']}, in verification {hr['in_flight']}"
             + (f"; {hr['unmeasured']} of the verified had too few sessions to measure (measured {100 * hr['measured_rate']:.0f}%)"
                if hr["unmeasured"] and hr["measured_rate"] is not None else ""))
    old = gates.oldest_ceo_item(ctx, proposals)
    L.append("oldest ceo item waiting: " + (oneline(f"{old['id']} {old['kind']} {str(old['target'])[:30]}, {_days(ctx, old['created'])} days") if old else "none"))
    return "\n".join(L)
