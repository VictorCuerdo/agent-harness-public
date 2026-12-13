"""Usage counter, gates and proposal lifecycle. Every number is computed here by script; no model decides a gate.
Proposals are P-NNNN.json files (ids never reused); states: pending -> accepted -> applied -> verified | verify_failed,
or rejected | superseded | resolved. Thresholds come from config.
Level 3: a proposal with a materialised diff gets a `route` (`auto` inside the fence, else `ceo`). The `auto` route adds the states
experiment, rejected_experiment and reverted and a validated state machine (AUTO_EDGES); the `ceo` route is unchanged."""
import collections
import contextlib
import datetime as dt
import fcntl
import json
import os
import re
import unicodedata
from pathlib import Path

import fence
import papercut
import registry
import core
from core import SCHEMA, append_rows, clean_text, iso, parse_ts, percentile, read_json, read_jsonl, safe_name, sha, wilson, write_json

OPEN = {"pending", "accepted"}
LABEL_CODES = ("SKILL_MISS", "SKILL_MISFIRE", "CTX_REPEAT", "SPEC_AMBIGUITY", "EXCESS_VERIFY")
COUNTING_KINDS = {"PATTERN", "UPDATE", "RETIRE", "OVER_CAP", "VERIFY_FAIL", "PAPERCUT"}  # count toward max_open; HEALTH is exempt


class StateError(ValueError):
    pass


# ---- state + proposal files -------------------------------------------------------------------------------------
def state(ctx):
    s = read_json(ctx.p("state.json"), {}) or {}
    if "started" not in s:
        s.update(started=iso(ctx.now), next_id=s.get("next_id", 1))
        write_json(ctx.p("state.json"), s)
    return s


def save_state(ctx, s):
    write_json(ctx.p("state.json"), s)


def load_proposals(ctx):
    d = ctx.p("proposals")
    d.mkdir(exist_ok=True)
    out = {}
    for f in sorted(d.glob("P-*.json")):
        p = read_json(f)
        if isinstance(p, dict) and p.get("id"):
            out[p["id"]] = p
    return out


def save_proposal(ctx, p):
    p["updated"] = iso(ctx.now)
    ctx.p("proposals").mkdir(exist_ok=True)
    write_json(ctx.p("proposals") / f"{p['id']}.json", p, kind="proposal")


def new_proposal(ctx, kind, target, numbers, evidence=(), metric=None, code=None, fingerprint=None, rec="", skills=None):
    st = state(ctx)
    nid = max([st["next_id"]] + [int(i[2:]) + 1 for i in load_proposals(ctx)])
    st["next_id"] = nid + 1
    save_state(ctx, st)
    p = {"schema_version": SCHEMA, "id": f"P-{nid:04d}", "kind": kind, "target": target, "code": code, "fingerprint": fingerprint,
         "state": "pending", "created": iso(ctx.now), "updated": iso(ctx.now), "rec": rec, "numbers": numbers,
         "evidence": list(evidence)[:5], "metric": metric, "draft": None, "needs_draft": kind in ("PATTERN", "UPDATE"),
         "asked_ts": None, "snooze_until": None, "decided_ts": None, "applied_ts": None, "baseline": None, "verification": None,
         "history": [{"ts": iso(ctx.now), "state": "pending", "note": "created"}], "skills": skills, "note": None}
    save_proposal(ctx, p)
    return p


_MARK = object()  # passed only by mark_applied: `applied` on the auto route is reachable through nothing else


def transition(ctx, p, new, note=None, by="auditor", *, diff_sha256=None, _via=None):
    """Move a proposal. On the auto route the move is validated (actor, edge, limits, stored verdict) and written under a cross-process lock."""
    if p.get("route") == "auto":
        with _auto_lock(ctx):
            disk = read_json(ctx.p("proposals") / f"{p['id']}.json")
            if isinstance(disk, dict) and disk.get("state") != p["state"]:
                raise StateError(f"{p['id']}: stale copy (disk says {disk.get('state')}, copy says {p['state']})")
            _check_auto(ctx, p, new, by, diff_sha256, _via)
            _write_state(ctx, p, new, note, by)
    else:
        _write_state(ctx, p, new, note, by)
    if new in ("rejected_experiment", "reverted"):
        hyp_record(ctx, p, new, note)


def _write_state(ctx, p, new, note, by):
    p["state"] = new
    seq = 1 + max([0] + [int(h.get("seq") or 0) for q in load_proposals(ctx).values() if q.get("id") != p["id"] for h in q.get("history") or []]
                  + [int(h.get("seq") or 0) for h in p["history"]])  # F23: the order the transitions were written in, across proposals (a second has only one resolution)
    p["history"].append({"ts": iso(ctx.now), "state": new, "note": clean_text(note or "", 200), "by": by, "seq": seq})
    save_proposal(ctx, p)


# ---- usage counter ------------------------------------------------------------------------------------------------
def _d(ts):
    return parse_ts(ts)


def _latest(xs):
    xs = [x for x in xs if x]
    return max(xs) if xs else None


def corpus_start(cycles):
    ts = [t for t in (_d(c["ts_start"]) for c in cycles) if t]
    return min(ts) if ts else None


_CMD = re.compile(r"<command-name>/?([\w:.-]+)</command-name>")


def external_usage(ctx):
    """{name: {invocations, reads, sessions, days, last_use}} from `usage_only_roots` (e.g. the other account's transcripts): Skill calls,
    SKILL.md reads and typed /commands. Only skill names and dates are kept; nothing else from those transcripts is stored or labelled."""
    out = {}
    for root in ctx.cfg.get("usage_only_roots") or []:
        r = Path(os.path.expanduser(root))
        if not r.is_dir():
            continue
        for f in sorted(r.glob("*/*.jsonl")) + sorted(r.glob("*/*/subagents/*.jsonl")):
            sid = f.parent.parent.name if f.parent.name == "subagents" else f.stem
            try:
                fh = open(f, encoding="utf-8", errors="replace")
            except OSError:
                continue
            with fh:
                for line in fh:
                    if '"Skill"' not in line and "SKILL.md" not in line and "<command-name>" not in line:
                        continue
                    try:
                        o = json.loads(line)
                    except ValueError:
                        continue
                    if not isinstance(o, dict):
                        continue
                    m = o.get("message") if isinstance(o.get("message"), dict) else {}
                    c, hits = m.get("content"), []
                    if o.get("type") == "assistant" and isinstance(c, list):
                        for b in c:
                            if not (isinstance(b, dict) and b.get("type") == "tool_use"):
                                continue
                            inp = b.get("input") if isinstance(b.get("input"), dict) else {}
                            if b.get("name") == "Skill" and isinstance(inp.get("skill"), str):
                                hits.append((safe_name(inp["skill"]), "invocations"))
                            elif b.get("name") == "Read" and str(inp.get("file_path", "")).endswith("/SKILL.md"):
                                hits.append((safe_name(Path(inp["file_path"]).parent.name), "reads"))
                    elif o.get("type") == "user":
                        txt = c if isinstance(c, str) else " ".join(b["text"] for b in c if isinstance(b, dict) and isinstance(b.get("text"), str)) \
                            if isinstance(c, list) else ""
                        hits += [(safe_name(n), "invocations") for n in _CMD.findall(txt)]
                    t = parse_ts(o.get("timestamp"))
                    for n, k in hits:
                        u = out.setdefault(n, {"invocations": 0, "reads": 0, "sessions": set(), "days": set(), "last_use": None})
                        u[k] += 1
                        u["sessions"].add(sid)
                        if t:
                            u["days"].add(t.date().isoformat())
                            u["last_use"] = max(u["last_use"], t) if u["last_use"] else t
    return out


def skill_usage(ctx, cycles, reg):
    """{name: stats} for every registry skill. Used = ANY of: Skill tool call, attributed assistant turns, SKILL.md read by path."""
    use, cost = {}, {}
    for c in cycles:
        t = _d(c["ts_start"])
        su = c.get("skills_used") or {}
        for n, xs in (c.get("skill_tokens") or {}).items():
            cost.setdefault(n, []).extend(x for x in xs if isinstance(x, (int, float)))
        names = set(su.get("invoked", {})) | set(su.get("attributed_turns", {})) | set(su.get("read", {}))
        for n in names:
            u = use.setdefault(n, {"invocations": 0, "attributed_turns": 0, "reads": 0, "sessions": set(), "days": set(), "last_use": None, "cycles": []})
            u["invocations"] += su.get("invoked", {}).get(n, 0)
            u["attributed_turns"] += su.get("attributed_turns", {}).get(n, 0)
            u["reads"] += su.get("read", {}).get(n, 0)
            u["sessions"].add(c["session"])
            if t:
                u["days"].add(t.date().isoformat())
                u["last_use"] = max(u["last_use"], t) if u["last_use"] else t
                u["cycles"].append(t)
    for n, x in external_usage(ctx).items():
        u = use.setdefault(n, {"invocations": 0, "attributed_turns": 0, "reads": 0, "sessions": set(), "days": set(), "last_use": None, "cycles": []})
        u["invocations"] += x["invocations"]
        u["reads"] += x["reads"]
        u["sessions"] |= x["sessions"]
        u["days"] |= x["days"]
        if x["last_use"]:
            u["last_use"] = max(u["last_use"], x["last_use"]) if u["last_use"] else x["last_use"]
    c0 = corpus_start(cycles)
    times = sorted(t for t in (_d(c["ts_start"]) for c in cycles) if t)
    out = {}
    for key, s in reg["skills"].items():
        name = s["name"]
        u = use.get(name, {"invocations": 0, "attributed_turns": 0, "reads": 0, "sessions": set(), "days": set(), "last_use": None})
        fs = _d(s.get("first_seen")) or ctx.now
        obs_start = max(fs, c0) if c0 else fs
        out[key] = {"name": name, "kind": s["kind"], "state": s["state"], "invocations": u["invocations"],
                    "attributed_turns": u["attributed_turns"], "reads": u["reads"], "sessions": len(u["sessions"]), "days": len(u["days"]),
                    "last_use": iso(u["last_use"]) if u["last_use"] else None, "age_days": (ctx.now - fs).days,
                    "desc_bytes": s.get("desc_bytes", 0), "obs_start": obs_start, "last_use_dt": u["last_use"],
                    "eligible_cycles": sum(1 for t in times if t >= obs_start), "used": bool(u["invocations"] or u["attributed_turns"] or u["reads"]),
                    "dmi": bool(s.get("disable_model_invocation")), "refs": s.get("refs") or {},
                    # median tokens from the invoking message to the end of the cycle, per Skill call (advisory); None = not measured
                    "ktok_inv": round(percentile(cost[name], 50) / 1000, 1) if cost.get(name) else None}
    return out


# ---- observations eligible for gates --------------------------------------------------------------------------
def eligible_obs(ctx, obs, health):
    """Detector rows of counting codes, plus labeller rows only for auto-unlocked codes with a second judge agreeing."""
    cfg = ctx.cfg
    codes = set(cfg["pattern_codes"]) | set(cfg["update_codes"]) | set(LABEL_CODES)
    unlocked = set((health or {}).get("unlocked", []))
    j2 = {(o["cycle_id"], o["code"]) for o in obs if o["source"] == "llm" and o["judge"] == 2}
    out = []
    for o in obs:
        if o["code"] not in codes:
            continue
        if o["source"] == "detector":
            out.append(o)
        elif o["judge"] == 1 and o["code"] in unlocked and (o["cycle_id"], o["code"]) in j2:
            out.append(o)
    return out


def _group_stats(ctx, rows, all_cycles, now, window_days):
    t0 = now - dt.timedelta(days=window_days)
    rows = [o for o in rows if (_d(o["ts"]) or now) >= t0]
    if not rows:
        return None
    cyc = {o["cycle_id"] for o in rows}
    projects = {o["project_hash"] for o in rows}
    k = len(cyc)
    n = sum(1 for c in all_cycles if c["project_hash"] in projects and (_d(c["ts_start"]) or now) >= t0)
    p, lo, hi = wilson(k, max(n, k))
    ev, seen = [], set()
    for o in sorted(rows, key=lambda o: o["ts"], reverse=True):
        if o["session"] not in seen:
            seen.add(o["session"])
            ev.append({"session": o["session"], "from": o["evidence"]["from"], "to": o["evidence"]["to"]})
    spans = [o["span_s"] for o in rows if o.get("span_s")]
    toks = [o["tokens_est"] for o in rows if o.get("tokens_est")]
    return {"k": k, "n": max(n, k), "sessions": len({o["session"] for o in rows}),
            "days": len({(o["ts"] or "")[:10] for o in rows}), "projects": len(projects), "project_hashes": sorted(projects),
            "p": round(p, 4), "lo": round(lo, 4), "hi": round(hi, 4), "evidence": ev[:5],
            "minutes_wasted": {"value": round(sum(spans) / 60, 1), "basis": "measured"},
            "tokens_wasted": {"value": int(sum(toks)), "basis": "estimated"}}


def g1(cfg, s):
    return s["sessions"] >= cfg["g1_sessions"] and s["days"] >= cfg["g1_days"] and s["projects"] >= cfg["g1_projects"]


def g2(cfg, s):
    return s["lo"] >= cfg["rate_floor"]


def pattern_candidates(ctx, elig, all_cycles):
    """-> (candidates passing G1+G2 ordered by Wilson lower bound, watch entries). PATTERN by (code, fingerprint); UPDATE by skill."""
    cfg, now = ctx.cfg, ctx.now
    upd = set(cfg["update_codes"])
    pat, ups = collections.defaultdict(list), collections.defaultdict(list)
    for o in elig:
        if o["code"] in upd and o.get("skill"):
            ups[o["skill"]].append(o)
        elif o["code"] not in upd:
            pat[(o["code"], o["fingerprint"])].append(o)
    cands, watch = [], []
    for (code, fp), rows in pat.items():
        s = _group_stats(ctx, rows, all_cycles, now, cfg["window_days"])
        if not s:
            continue
        item = dict(s, kind="PATTERN", target=fp, code=code, fingerprint=fp)
        if g1(cfg, s) and g2(cfg, s):
            cands.append(item)
        elif s["sessions"] == cfg["watch_sessions"]:
            watch.append(item)
    for skill, rows in ups.items():
        s = _group_stats(ctx, rows, all_cycles, now, cfg["window_days"])
        if not s:
            continue
        item = dict(s, kind="UPDATE", target=skill, code="+".join(sorted({o["code"] for o in rows})), fingerprint="skill:" + skill)
        if g1(cfg, s) and g2(cfg, s):
            cands.append(item)
        elif s["sessions"] == cfg["watch_sessions"]:
            watch.append(item)
    cands.sort(key=lambda x: (-x["lo"], x["target"]))
    watch.sort(key=lambda x: (-x["sessions"], x["target"]))
    return cands, watch[:cfg["watch_max"]]


def retire_candidates(ctx, usage):
    """Active first-party skills idle >= retire_days with >= retire_min_cycles eligible cycles since idle start. dmi skills excluded."""
    cfg, out = ctx.cfg, []
    for key, u in usage.items():
        if u["kind"] != "first_party" or u["state"] != "active" or u["dmi"]:
            continue
        idle0 = max(u["obs_start"], u["last_use_dt"]) if u["last_use_dt"] else u["obs_start"]
        days = (ctx.now - idle0).days
        if days < cfg["retire_days"]:
            continue
        # eligible = cycles since the idle start; usage['eligible_cycles'] counts since obs_start, so recompute from the times
        out.append({"name": u["name"], "idle_days": days, "idle0": idle0, "desc_bytes": u["desc_bytes"], "last_use": u["last_use"],
                    "refs": u.get("refs") or {}})
    return out


def retire_filter(ctx, cands, cycles, proposals):
    cfg = ctx.cfg
    times = sorted(t for t in (_d(c["ts_start"]) for c in cycles) if t)
    rejected = {n: p for p in proposals.values() if p["kind"] == "RETIRE" and p["state"] == "rejected" for n in (p.get("skills") or [])}
    out = []
    for c in cands:
        c["eligible"] = sum(1 for t in times if t >= c["idle0"])
        if c["eligible"] < cfg["retire_min_cycles"]:
            continue
        rp = rejected.get(c["name"])
        if rp and (_d(rp["decided_ts"]) or ctx.now) > ctx.now - dt.timedelta(days=cfg["reject_days"]):
            continue
        out.append(c)
    out.sort(key=lambda c: (-c["desc_bytes"], c["name"]))
    return out


def over_cap(ctx, reg, usage):
    """OVER_CAP numbers when the live registry exceeds skill_cap or desc_bytes_cap, else None."""
    cfg = ctx.cfg
    n, b = registry.standing(reg["skills"])
    if (cfg.get("skill_cap") is None or n <= cfg["skill_cap"]) and (cfg.get("desc_bytes_cap") is None or b <= cfg["desc_bytes_cap"]):
        return None
    cand = [u for u in usage.values() if u["kind"] == "first_party" and u["state"] == "active"]
    cand.sort(key=lambda u: (u["invocations"] + u["attributed_turns"] + u["reads"], -u["desc_bytes"], u["name"]))
    return {"count": n, "skill_cap": cfg.get("skill_cap"), "desc_bytes": b, "desc_bytes_cap": cfg.get("desc_bytes_cap"),
            "lowest_use": [{"name": u["name"], "uses": u["invocations"] + u["attributed_turns"] + u["reads"], "desc_bytes": u["desc_bytes"]}
                           for u in cand[:5]]}


# ---- papercuts ------------------------------------------------------------------------------------------------
def papercut_candidates(ctx, obs, proposals):
    """[{kind, target, reports, sessions, days, fps}] per (kind, target) within `papercut_days` that reach `papercut_reports` reports
    from `papercut_sessions` sessions. Reports without a session id count as one anonymous session. After a PAPERCUT proposal was
    applied only newer reports count, so a papercut that comes back can open again."""
    cfg, now = ctx.cfg, ctx.now
    t0 = now - dt.timedelta(days=cfg["papercut_days"])
    applied = {}
    for p in proposals.values():
        if p["kind"] == "PAPERCUT" and p.get("applied_ts") and _d(p["applied_ts"]):
            applied[p["target"]] = max(applied.get(p["target"]) or _d(p["applied_ts"]), _d(p["applied_ts"]))
    groups = collections.defaultdict(list)
    for o in obs:
        t = _d(o.get("ts"))
        since = applied.get(f"{o.get('kind')}:{o.get('target')}")
        if t and t >= t0 and (since is None or t > since) and o.get("kind") and o.get("target"):
            groups[(o["kind"], o["target"])].append((t, o))
    out = []
    for (kind, target), rows in groups.items():
        sessions = {o["session"] for _, o in rows if o.get("session")} | ({"-"} if any(not o.get("session") for _, o in rows) else set())
        if len(rows) >= cfg["papercut_reports"] and len(sessions) >= cfg["papercut_sessions"]:
            fps = []
            for _, o in sorted(rows, key=lambda x: x[0], reverse=True):
                if o["fp"] not in fps:
                    fps.append(o["fp"])
            out.append({"kind": kind, "target": target, "reports": len(rows), "sessions": len(sessions),
                        "days": len({t.date() for t, _ in rows}), "fps": fps[:10]})
    out.sort(key=lambda c: (-c["reports"], c["kind"], c["target"]))
    return out


# ---- health items ------------------------------------------------------------------------------------------------
def executor_halt(ctx):
    """{code, text} when `executor.json` holds a halt, else None. Read defensively: a missing, unreadable or malformed file is no halt."""
    try:
        s = read_json(ctx.p("executor.json"), {})
        h = s.get("halt") if isinstance(s, dict) else None
        if not isinstance(h, dict) or not h.get("code"):
            return None
        code = re.sub(r"[^A-Za-z0-9_.-]", "_", str(h["code"]))[:40] or "unknown"
        return {"code": code, "text": core.oneline(clean_text(str(h.get("text") or "no text"), 200))}
    except Exception:
        return None


def health_items(ctx, health, st):
    """[(target, text, numbers)] from the numbers recorded this run (fill rates, unknown types, failures, selftest, idle auditor)."""
    cfg, out = ctx.cfg, []
    if health.get("fill_rows", 0) >= cfg["fill_min_rows"]:
        for field, rate in sorted((health.get("fill") or {}).items()):
            if rate < cfg["fill_floor"]:
                out.append((f"fill:{field}", f"parser field {field} filled {100 * rate:.0f}% < floor {100 * cfg['fill_floor']:.0f}% (format drift?)",
                            {"field": field, "rate": rate, "floor": cfg["fill_floor"], "versions": sorted(health.get("versions_seen") or health.get("versions") or [])[-3:]}))
    tot = health.get("rows_total", 0)
    unk = sum(v for k, v in (health.get("unknown_types") or {}).items())
    if tot >= cfg["fill_min_rows"] and unk / tot > cfg["unknown_type_frac"]:
        out.append(("unknown_types", f"{unk}/{tot} rows have unknown record types", {"unknown": unk, "rows": tot}))
    if health.get("ingest_failed_runs", 0) >= cfg["ingest_fail_persist"]:
        out.append(("ingest_failed", f"{health.get('ingest_failed_sessions')} transcript(s) unreadable for {health['ingest_failed_runs']} runs in a row",
                    {"sessions": health.get("ingest_failed_sessions"), "runs": health["ingest_failed_runs"]}))
    # one item per condition: a fill-rate drift seen only by the selftest is reported here, unless the fill figures already raised it
    if str(health.get("selftest_failed") or "").startswith("fill below floor") and not any(t.startswith("fill:") for t, _, _ in out):
        out.append(("fill:selftest", "parser fields below the fill floor in the latest transcript (format drift?)",
                    {"versions": sorted(health.get("versions_seen") or [])[-3:]}))
    if health.get("label_backlog_stalled_runs", 0) >= cfg["label_stall_runs"]:
        out.append(("label_backlog", f"labeller backlog has not shrunk for {health['label_backlog_stalled_runs']} runs ({health.get('label_pending')} cycles unlabelled)",
                    {"runs": health["label_backlog_stalled_runs"], "pending": health.get("label_pending") or 0}))
    hs = hyp_status(ctx)
    if not hs["ok"]:
        out.append(("hypotheses_ledger", f"hypothesis ledger has {hs['bad']} unreadable row(s) or cannot be read: every auto accept is blocked until it is repaired",
                    {"bad": hs["bad"]}))
    halt = executor_halt(ctx)
    if halt:
        out.append((f"executor:{halt['code']}", f"executor halted: {halt['text']} (executor.py status, then executor.py clear-halt)", {"code": halt["code"]}))
    if health.get("lint_fail_skills", 0) > 0:
        out.append(("lint_fail", f"{health['lint_fail_skills']} first-party skill(s) fail lint (auditor.py lint)", {"skills": health["lint_fail_skills"]}))
    ref = _latest([_d(p.get("applied_ts")) for p in load_proposals(ctx).values()]) or _d(st.get("started")) or ctx.now
    if (ctx.now - ref).days >= cfg["no_applied_pause_days"]:
        out.append(("no_applied", f"no proposal applied in {(ctx.now - ref).days} days: consider `auditor.py pause`",
                    {"days": (ctx.now - ref).days}))
    return out


# ---- verification ---------------------------------------------------------------------------------------------
def rate_for(ctx, elig, cycles, spec, projects, t0, t1):
    """(k, n): cycles in [t0, t1) of `projects` having an eligible observation matching spec, over cycles of those projects."""
    pj = set(projects)
    codes = set(spec.get("codes") or [])
    hit = set()
    for o in elig:
        t = _d(o["ts"])
        if o["project_hash"] not in pj or not t or not (t0 <= t < t1):
            continue
        if codes and o["code"] not in codes:
            continue
        if spec.get("fingerprint") and o["fingerprint"] != spec["fingerprint"]:
            continue
        hit.add(o["cycle_id"])
    n = sum(1 for c in cycles if c["project_hash"] in pj and (_d(c["ts_start"]) and t0 <= _d(c["ts_start"]) < t1))
    return len(hit), max(n, len(hit))


def _spec(p):
    if p["kind"] == "UPDATE":
        return {"codes": p["code"].split("+"), "fingerprint": None, "skill": p["target"]}
    return {"codes": [p["code"]], "fingerprint": p["fingerprint"]}


def _spec_rate(ctx, elig, cycles, p, projects, t0, t1):
    spec = _spec(p)
    if spec.get("skill"):
        elig = [o for o in elig if o.get("skill") == spec["skill"]]
    return rate_for(ctx, elig, cycles, spec, projects, t0, t1)


def mark_applied(ctx, p, elig, cycles, note=None, diff_sha256=None):
    """Freeze the pre-change baseline (trailing window before now) and start the verification clock. On the auto route this is the only way to
    reach `applied`: it needs the proposal in `experiment`, the executor as the actor, room under the weekly limit, autonomy `fence`, no pause,
    and a stored verdict (inside) whose diff_sha256 equals `diff_sha256`."""
    auto = p.get("route") == "auto"
    if auto:
        _refresh(ctx, p)
    if p["state"] != ("experiment" if auto else "accepted"):
        raise StateError(f"{p['id']} is {p['state']}: only an {'admitted experiment' if auto else 'accepted proposal'} can be applied")
    keep = {k: p.get(k) for k in ("baseline", "applied_ts", "note")}
    if p["kind"] in ("PATTERN", "UPDATE"):
        projects = (p["numbers"] or {}).get("project_hashes") or []
        t1 = ctx.now
        k, n = _spec_rate(ctx, elig, cycles, p, projects, t1 - dt.timedelta(days=ctx.cfg["window_days"]), t1)
        pr, lo, hi = wilson(k, n)
        p["baseline"] = {"k": k, "n": n, "p": round(pr, 4), "lo": round(lo, 4), "hi": round(hi, 4), "projects": projects,
                         "window_days": ctx.cfg["window_days"], "frozen": iso(t1)}
    p["applied_ts"] = iso(ctx.now)
    note = clean_text(note, ctx.cfg["free_text_max"]) if note else note
    if note:
        p["note"] = note
    try:
        transition(ctx, p, "applied", note or "applied", by="executor" if auto else "main", diff_sha256=diff_sha256, _via=_MARK)
    except StateError:
        p.update(keep)  # refused: the copy in memory goes back to what is on disk
        raise


def _verify_by_north_star(ctx, p, cycles, t0, days):
    """An auto change with no pattern baseline (SEAT, ABLATE, PAPERCUT, any future kind): after `verify_days`, the corrections rate of the period since
    the apply against the same length before it. Both estimable and the after interval entirely above the before interval -> verify_failed (a revert
    request, never a card question); otherwise verified (`not_worse`, or `experiment_judged` when either side is not estimable). Frees the in-flight slot."""
    if days < ctx.cfg["verify_days"]:
        return
    import northstar  # northstar imports gates
    span = ctx.now - t0
    before = northstar.window_estimate(ctx, cycles, t0 - span, t0, f"{p['id']}|before")
    after = northstar.window_estimate(ctx, cycles, t0, ctx.now + dt.timedelta(seconds=1), f"{p['id']}|after")

    def brief(e):
        out = {"sessions": e["sessions"], "turns": e["turns"], "estimable": e["estimable"]}
        if e["estimable"]:
            out.update({k: round(e["corrections"][k], 3) for k in ("rate", "lo", "hi")})
        return out
    both = before["estimable"] and after["estimable"]
    worse = both and after["corrections"]["lo"] > before["corrections"]["hi"]
    result = "worse" if worse else "not_worse" if both else "experiment_judged"
    p["verification"] = {"result": result, "days": days, "before": brief(before), "after": brief(after), "ts": iso(ctx.now)}
    if worse:
        transition(ctx, p, "verify_failed", "north-star corrections rate rose after the change: revert requested from the executor")
    else:
        transition(ctx, p, "verified", "north-star corrections rate not worse" if both else "too few sessions to compare: the experiment is the judgement")


def verify_all(ctx, proposals, elig, cycles, queue=None):
    """After min(verify_days, verify_cycles) post-apply AND at least verify_min_cycles eligible post-apply cycles: verified if the
    interval fell without overlap, else a VERIFY_FAIL proposal. Below the minimum sample no verdict is made: the window extends
    and the proposal stays `applied`. VERIFY_FAIL counts toward max_open: over the cap the failure is queued and retried nightly."""
    cfg, made = ctx.cfg, []
    queue = queue if queue is not None else []
    for p in list(proposals.values()):
        if p["state"] != "applied" or not p.get("applied_ts"):
            continue
        t0 = _d(p["applied_ts"])
        days = (ctx.now - t0).days
        if p["kind"] == "RETIRE":
            asked = {}
            for c in cycles:
                t = _d(c["ts_start"])
                if t and t > t0:
                    su = c.get("skills_used") or {}
                    for n in p.get("skills") or []:
                        for sig in ("invoked", "read"):
                            if su.get(sig, {}).get(n):
                                asked[n] = asked.get(n, 0) + su[sig][n]
            if asked and p.get("route") == "auto":  # the CEO is never asked about an auto change: verify_failed is the revert request
                p["verification"] = {"result": "requested_after_retire", "requests": asked, "ts": iso(ctx.now)}
                transition(ctx, p, "verify_failed", "retired skill requested again: revert requested from the executor")
            elif asked:
                if _open_count(load_proposals(ctx)) >= cfg["max_open"]:
                    queue.append({"kind": "VERIFY_FAIL", "target": p["id"], "lo": 1.0})
                    continue
                p["verification"] = {"result": "requested_after_retire", "requests": asked, "ts": iso(ctx.now)}
                transition(ctx, p, "verify_failed", "retired skill requested again")
                made.append(new_proposal(ctx, "VERIFY_FAIL", p["id"], {"of": p["id"], "requests": asked, "reason": "retired skill requested after retirement"},
                                         rec="unpark or revise", metric={"verifies": p["id"]}))
            elif days >= cfg["verify_days"] and sum(1 for c in cycles if (_d(c["ts_start"]) or t0) > t0) >= cfg["verify_min_cycles"]:
                p["verification"] = {"result": "no_requests", "days": days, "ts": iso(ctx.now)}
                transition(ctx, p, "verified", "no request for the retired skills")
            continue
        if p["kind"] not in ("PATTERN", "UPDATE") or not p.get("baseline"):
            if p.get("route") == "auto":
                _verify_by_north_star(ctx, p, cycles, t0, days)
            continue
        projects = p["baseline"]["projects"]
        k2, n2 = _spec_rate(ctx, elig, cycles, p, projects, t0, ctx.now + dt.timedelta(seconds=1))
        if (days < cfg["verify_days"] and n2 < cfg["verify_cycles"]) or n2 < cfg["verify_min_cycles"]:
            continue
        p2, lo2, hi2 = wilson(k2, n2)
        b = p["baseline"]
        overlap = lo2 <= b["hi"] and b["lo"] <= hi2
        res = {"before": {"k": b["k"], "n": b["n"], "lo": b["lo"], "hi": b["hi"]},
               "after": {"k": k2, "n": n2, "lo": round(lo2, 4), "hi": round(hi2, 4)}, "overlap": overlap, "ts": iso(ctx.now)}
        p["verification"] = res
        if not overlap and p2 < b["p"]:
            transition(ctx, p, "verified", "rate fell with non-overlapping intervals")
        elif p.get("route") == "auto":  # state verify_failed on the auto route IS the revert request (revert_requests); the CEO is not asked
            transition(ctx, p, "verify_failed", "no measured effect: revert requested from the executor")
        elif _open_count(load_proposals(ctx)) >= cfg["max_open"]:
            queue.append({"kind": "VERIFY_FAIL", "target": p["id"], "lo": 1.0})
            p.pop("verification", None)
        else:
            transition(ctx, p, "verify_failed", "no measured effect")
            made.append(new_proposal(ctx, "VERIFY_FAIL", p["id"], {"of": p["id"], **res}, rec="revert or retire",
                                     metric={"verifies": p["id"]}, code=p["code"], fingerprint=p["fingerprint"]))
    return made


# ---- the proposal engine ---------------------------------------------------------------------------------------
def _open_count(proposals):
    return sum(1 for p in proposals.values() if p["state"] in OPEN and p["kind"] in COUNTING_KINDS and p.get("route") != "auto")


def _rejected_block(ctx, proposals, kind, target, k):
    for p in proposals.values():
        if p["kind"] == kind and p["target"] == target and p["state"] == "rejected":
            if (_d(p["decided_ts"]) or ctx.now) > ctx.now - dt.timedelta(days=ctx.cfg["reject_days"]) and k < 2 * (p["numbers"] or {}).get("k", 0):
                return True
    return False


def _numbers(c):
    keys = ("k", "n", "sessions", "days", "projects", "project_hashes", "p", "lo", "hi", "minutes_wasted", "tokens_wasted")
    return {k: c[k] for k in keys}


def sync(ctx, reg, cycles, obs, health, removed):
    """Create/close proposals under the limits. Returns (new proposals, queue, watch). Idempotent for an unchanged journal."""
    cfg, st = ctx.cfg, state(ctx)
    enforce_autonomy(ctx)
    hyp_reconcile(ctx)
    proposals = load_proposals(ctx)
    new = []
    # skills removed since the last run: close what targeted them, keep the history
    for name in removed:
        for p in proposals.values():
            if p["state"] not in OPEN:
                continue
            if p["kind"] == "UPDATE" and p["target"] == name:
                transition(ctx, p, "superseded", f"skill {name} removed")
            elif p["kind"] == "RETIRE" and name in (p.get("skills") or []):
                p["skills"] = [s for s in p["skills"] if s != name]
                if p["skills"]:
                    save_proposal(ctx, p)
                else:
                    transition(ctx, p, "superseded", "all targeted skills removed")
    elig = eligible_obs(ctx, obs, health)
    usage = skill_usage(ctx, cycles, reg)
    queue = []
    new += verify_all(ctx, proposals, elig, cycles, queue)
    proposals = load_proposals(ctx)
    # HEALTH: exempt from limits, one per target, auto-resolved when the condition clears
    items = health_items(ctx, health, st)
    live = {t for t, _, _ in items}
    for p in proposals.values():
        if p["kind"] == "HEALTH" and p["state"] in OPEN and p["target"] not in live:
            transition(ctx, p, "resolved", "condition cleared")
    have = {p["target"] for p in proposals.values() if p["kind"] == "HEALTH" and (p["state"] in OPEN or (_d(p.get("decided_ts")) or ctx.now - dt.timedelta(days=999)) > ctx.now - dt.timedelta(days=cfg["snooze_days"]))}
    for t, text, nums in items:
        if t not in have:
            new.append(new_proposal(ctx, "HEALTH", t, dict(nums, text=text), rec="check parser" if t.startswith(("fill", "unknown")) else "check", code=t))
    proposals = load_proposals(ctx)
    # OVER_CAP
    oc = over_cap(ctx, reg, usage)
    ocp = [p for p in proposals.values() if p["kind"] == "OVER_CAP" and p["state"] in OPEN]
    if oc is None:
        for p in ocp:
            transition(ctx, p, "resolved", "back under the caps")
    elif not ocp and _open_count(proposals) < cfg["max_open"]:
        new.append(new_proposal(ctx, "OVER_CAP", "portfolio", oc, rec="park lowest-use", metric={"caps": ["skill_cap", "desc_bytes_cap"]}))
        proposals = load_proposals(ctx)
    # RETIRE (one batched proposal per run)
    rc = retire_filter(ctx, retire_candidates(ctx, usage), cycles, proposals)
    # idle but referenced (an eval case, an agent file or another skill names it): never recommended for parking. A batch with
    # nothing unreferenced opens no proposal; those skills are listed by `status` and `usage`.
    park = [c for c in rc if not c["refs"]]
    if park:
        if any(p["kind"] == "RETIRE" and p["state"] in OPEN for p in proposals.values()):
            pass
        elif _open_count(proposals) < cfg["max_open"]:
            md = min(c["idle_days"] for c in rc)
            mc = min(c["eligible"] for c in rc)
            new.append(new_proposal(ctx, "RETIRE", "retire-batch",
                                    {"count": len(rc), "unreferenced": len(park), "referenced": len(rc) - len(park), "idle_days_min": md,
                                     "eligible_cycles_min": mc, "desc_bytes": sum(c["desc_bytes"] for c in rc),
                                     "tokens_wasted": {"value": sum(c["desc_bytes"] for c in park) // 4, "basis": "estimated"},
                                     "skills": [{"name": c["name"], "desc_bytes": c["desc_bytes"], "idle_days": c["idle_days"], "eligible": c["eligible"],
                                                 "refs": c["refs"]} for c in rc]},
                                    rec="park-unreferenced", metric={"verifies": "skill names requested after retirement", "expected": "0"},
                                    skills=[c["name"] for c in park]))
            proposals = load_proposals(ctx)
        else:
            queue.append({"kind": "RETIRE", "target": f"{len(park)} skills", "lo": 1.0})
    # PATTERN / UPDATE
    cands, watch = pattern_candidates(ctx, elig, cycles)
    live_keys = {(p["kind"], p["target"]) for p in proposals.values() if p["state"] in OPEN | {"applied", "experiment", "verify_failed"}}
    last = _latest([_d(p["created"]) for p in proposals.values() if p["kind"] in ("PATTERN", "UPDATE")])
    for c in cands:
        if (c["kind"], c["target"]) in live_keys or _rejected_block(ctx, proposals, c["kind"], c["target"], c["k"]):
            continue
        gap_ok = last is None or (ctx.now - last).days >= cfg["pattern_gap_days"]
        open_pat = sum(1 for p in proposals.values() if p["kind"] == "PATTERN" and p["state"] in OPEN)
        if gap_ok and _open_count(proposals) < cfg["max_open"] and not (c["kind"] == "PATTERN" and open_pat >= cfg["max_open_pattern"]):
            metric = {"code": c["code"], "fingerprint": c["fingerprint"], "definition": "cycles with the observation / eligible cycles in the same projects",
                      "baseline_window_days": cfg["window_days"], "expected": "rate falls with a non-overlapping Wilson 95% interval within "
                      f"min({cfg['verify_days']} days, {cfg['verify_cycles']} eligible cycles) after apply"}
            p = new_proposal(ctx, c["kind"], c["target"], _numbers(c), evidence=c["evidence"], metric=metric, code=c["code"],
                             fingerprint=c["fingerprint"], rec="draft pending")
            new.append(p)
            proposals[p["id"]] = p
            last = ctx.now
        else:
            queue.append({"kind": c["kind"], "target": c["target"], "lo": c["lo"]})
    # PAPERCUT: reports filed by agents themselves (papercut.py), grouped by (kind, target); same limits as every counting kind
    for c in papercut_candidates(ctx, papercut.observations(ctx), proposals):
        tgt = f"{c['kind']}:{c['target']}"
        if any(p["kind"] == "PAPERCUT" and p["target"] == tgt and p["state"] in OPEN for p in proposals.values()) \
                or _rejected_block(ctx, proposals, "PAPERCUT", tgt, c["reports"]):
            continue
        if _open_count(proposals) < cfg["max_open"]:
            p = new_proposal(ctx, "PAPERCUT", tgt, {"k": c["reports"], "reports": c["reports"], "sessions": c["sessions"], "days": c["days"],
                                                    "window_days": cfg["papercut_days"], "fps": c["fps"]},
                             metric={"verifies": "no new reports of this (kind, target) after the change", "expected": "0"},
                             code="PAPERCUT", fingerprint=tgt, rec="triage friction")
            new.append(p)
            proposals[p["id"]] = p
        else:
            queue.append({"kind": "PAPERCUT", "target": tgt, "lo": 1.0})
    write_json(ctx.p("queue.json"), queue)
    write_json(ctx.p("watch.json"), [{k: w[k] for k in ("kind", "target", "code", "sessions", "days", "projects", "k", "n")} for w in watch])
    return new, queue, watch


# ---- decisions ---------------------------------------------------------------------------------------------------
def decide(ctx, p, decision, by, note=None):
    """yes -> accepted; no|reject -> rejected; later -> snooze. Appends decisions.jsonl. Only pending proposals can be decided."""
    if core.executor_run():
        raise core.PolicyRefused("decide: refused under AUDITOR_EXECUTOR=1 (only a person decides)")
    if decision not in ("yes", "no", "later", "reject"):
        raise StateError("decision must be yes|no|later|reject")
    if p["state"] != "pending":
        raise StateError(f"{p['id']} is {p['state']}, not pending")
    if decision == "yes" and p.get("route") == "auto":
        raise StateError(f"{p['id']} is on the auto route (accepted by policy); reroute it to the ceo first")
    p["decided_ts"] = iso(ctx.now)
    note = clean_text(note, ctx.cfg["free_text_max"]) if note else note  # owner/main text: redacted and capped like model text
    if decision == "yes" and p["kind"] == "HEALTH":
        transition(ctx, p, "resolved", note or "acknowledged", by=by)
    elif decision == "yes":
        transition(ctx, p, "accepted", note, by=by)
    elif decision == "later":
        p["snooze_until"] = iso(ctx.now + dt.timedelta(days=ctx.cfg["snooze_days"]))
        p["history"].append({"ts": iso(ctx.now), "state": "pending", "note": "snoozed", "by": by})
        save_proposal(ctx, p)
    else:
        p["note"] = note or None
        transition(ctx, p, "rejected", note, by=by)
        if p.get("draft"):
            hyp_record(ctx, p, "rejected", note)
    append_rows(ctx, "decisions", [{"schema_version": SCHEMA, "ts": iso(ctx.now), "proposal": p["id"], "decision": decision, "by": by,
                                    "note": note or "", "state_after": p["state"]}])
    return p


def asked(ctx, p):
    if p["state"] != "pending":
        raise StateError(f"{p['id']} is {p['state']}, not pending")
    p["asked_ts"] = iso(ctx.now)
    save_proposal(ctx, p)


# ---- level 3: route, auto lifecycle, experiment record ------------------------------------------------------------------------
# Auto route: pending -(policy)-> accepted -(executor)-> experiment -(executor, via mark_applied)-> applied -(auditor)-> verified | verify_failed
# -(executor)-> reverted; experiment -(executor)-> rejected_experiment, or back to accepted when a step failed. The ceo route is the original flow
# and is never validated here. Every move on the auto route runs under a cross-process lock (data/.auto.lock) and re-reads disk first.
AUTO_EDGES = {("pending", "accepted"): "policy", ("accepted", "experiment"): "executor", ("experiment", "applied"): "executor",
              ("experiment", "rejected_experiment"): "executor", ("experiment", "accepted"): "executor", ("applied", "verified"): "auditor",
              ("applied", "verify_failed"): "auditor", ("verify_failed", "reverted"): "executor",
              ("accepted", "pending"): "executor"}  # A2.29: an experiment that cannot be afforded: open again, holding no in-flight slot
BOUND_EDGES = {("pending", "accepted"), ("accepted", "experiment"), ("experiment", "applied")}  # need a stored verdict bound to the diff in hand
SPEND_EDGES = {("accepted", "experiment"), ("experiment", "applied")}  # an executor edge that starts spend or changes the live tree
AUTO_ACTIVE = {"accepted", "experiment", "applied", "verify_failed"}  # a change in flight: its live effect is not yet attributable or undone
AUTO_END = {"verified", "reverted", "rejected_experiment", "rejected", "superseded", "resolved"}
AUTO_CLOSE = {"pending", "accepted", "experiment"}
_LOCK_DEPTH = {}


@contextlib.contextmanager
def _auto_lock(ctx):
    """Exclusive, cross-process, re-entrant (per process) lock on data/.auto.lock: a limit is checked and the move written as one step."""
    key = str(ctx.data)
    if _LOCK_DEPTH.get(key):
        _LOCK_DEPTH[key] += 1
        try:
            yield
        finally:
            _LOCK_DEPTH[key] -= 1
        return
    fd = os.open(ctx.p(".auto.lock"), os.O_RDWR | os.O_CREAT, 0o644)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        _LOCK_DEPTH[key] = 1
        yield
    finally:
        _LOCK_DEPTH[key] = 0
        os.close(fd)


def _refresh(ctx, p):
    """Re-read an auto-route proposal from disk into `p`: a stale in-memory copy must never outlive a reroute or another process's move."""
    d = read_json(ctx.p("proposals") / f"{p['id']}.json")
    if isinstance(d, dict):
        p.clear()
        p.update(d)


def auto_capacity(ctx, proposals=None, exclude=None):
    """{in_flight, applies_week, max_in_flight, max_applies, autonomy, paused, can_accept, can_apply, reason, reason_apply}. Limits come from the
    policy keys as they are on disk now; proposals are read from disk unless given."""
    proposals = load_proposals(ctx) if proposals is None else proposals
    pol, t0 = ctx.policy(), ctx.now - dt.timedelta(days=7)
    autos = [p for p in proposals.values() if p.get("route") == "auto" and p["id"] != exclude]
    inf = sum(1 for p in autos if p["state"] in AUTO_ACTIVE)
    applies = sum(1 for p in autos for h in p.get("history") or [] if h.get("state") == "applied" and (parse_ts(h.get("ts")) or t0) >= t0)
    paused, on = ctx.p("PAUSED").exists(), pol["autonomy"] == "fence"
    reason = ("paused" if paused else "autonomy is propose" if not on else
              f"{inf} change(s) in flight (max {pol['auto_max_in_flight']})" if inf >= pol["auto_max_in_flight"] else None)
    ra = ("paused" if paused else "autonomy is propose" if not on else
          f"{applies} applies in 7 days (max {pol['auto_max_applies_per_week']})" if applies >= pol["auto_max_applies_per_week"] else None)
    return {"in_flight": inf, "applies_week": applies, "max_in_flight": pol["auto_max_in_flight"], "max_applies": pol["auto_max_applies_per_week"],
            "autonomy": pol["autonomy"], "paused": paused, "can_accept": reason is None, "can_apply": ra is None, "reason": reason, "reason_apply": ra}


def verdict_problem(p, diff_sha256):
    """None when the proposal carries a stored fence verdict with inside = true whose diff_sha256 equals `diff_sha256`, else the reason."""
    v = p.get("fence")
    if not isinstance(v, dict) or v.get("inside") is not True:
        return "no stored fence verdict saying inside"
    if not diff_sha256 or v.get("diff_sha256") != diff_sha256:
        return "the diff in hand is not the one the stored verdict was made for"
    return None


def _check_auto(ctx, p, new, by, diff_sha256=None, via=None):
    old = p["state"]
    need = AUTO_EDGES.get((old, new))
    if need is None:
        if (old, new) == ("pending", "rejected") or (new in ("superseded", "resolved") and old in AUTO_CLOSE and by == "auditor"):
            return
        raise StateError(f"{p['id']}: {old} -> {new} is not a legal move on the auto route")
    if by != need:
        raise StateError(f"{p['id']}: {old} -> {new} must be made by {need}, not {by}")
    if new == "applied" and via is not _MARK:
        raise StateError(f"{p['id']}: applied is reachable only through mark_applied")
    if (old, new) in BOUND_EDGES:
        why = verdict_problem(p, diff_sha256)
        if why:
            raise StateError(f"{p['id']}: {old} -> {new} refused: {why}")
    if (old, new) in SPEND_EDGES or (old, new) in (("pending", "accepted"),):
        cap = auto_capacity(ctx, exclude=p["id"])
        if (old, new) in SPEND_EDGES and (cap["paused"] or cap["autonomy"] != "fence"):
            raise StateError(f"{p['id']}: {old} -> {new} refused: {'paused' if cap['paused'] else 'autonomy is propose'}")
        why = cap["reason"] if new == "accepted" else cap["reason_apply"] if new == "applied" else None
        if why:
            raise StateError(f"{p['id']}: {old} -> {new} refused: {why}")


def auto_transition(ctx, p, new, note=None, by="executor", diff_sha256=None):
    """Move an auto-route proposal. Re-reads it first, refuses when it is no longer on the auto route, and validates actor, edge, limits and,
    for pending -> accepted and accepted -> experiment, the stored verdict against `diff_sha256`. `applied` is refused here: use mark_applied."""
    with _auto_lock(ctx):
        _refresh(ctx, p)
        if p.get("route") != "auto":
            raise StateError(f"{p['id']} is not on the auto route")
        transition(ctx, p, new, note, by=by, diff_sha256=diff_sha256)
    return p


def auto_accept(ctx, p, diff_sha256=None):
    """The policy step pending -> accepted. (True, None), or (False, reason) when the proposal is not a pending auto one, the limits say no
    (autonomy, pause, in flight), its stored verdict is not inside or not for `diff_sha256`, or its change is in the hypothesis ledger (an
    unreadable ledger blocks everything). Never raises for a limit."""
    with _auto_lock(ctx):
        _refresh(ctx, p)
        if p.get("route") != "auto" or p["state"] != "pending":
            return False, "not a pending auto proposal"
        why = verdict_problem(p, diff_sha256) or auto_capacity(ctx, exclude=p["id"])["reason"] or ("in the hypothesis ledger" if hyp_blocked(ctx, p) else None)
        if why:
            return False, why
        transition(ctx, p, "accepted", "accepted by policy", by="policy", diff_sha256=diff_sha256)
    return True, None


def reroute_ceo(ctx, p, note=None):
    """Hand a not-yet-applied auto proposal to the CEO: route ceo, state pending, so the card asks as for any other item."""
    with _auto_lock(ctx):
        if p.get("route") == "auto":
            _refresh(ctx, p)
        if p.get("route") != "auto":
            return p
        if p["state"] not in AUTO_CLOSE:
            raise StateError(f"{p['id']} is {p['state']}: only pending, accepted or experiment can be rerouted")
        was = p["state"]
        p["route"], p["asked_ts"], p["snooze_until"] = "ceo", None, None
        if was == "pending":
            p["history"].append({"ts": iso(ctx.now), "state": "pending", "note": clean_text(note or "rerouted to the ceo", 200), "by": "policy"})
            save_proposal(ctx, p)
        else:
            _write_state(ctx, p, "pending", note or "rerouted to the ceo", "policy")
    return p


def enforce_autonomy(ctx, proposals=None):
    """autonomy != fence: every not-yet-applied auto proposal goes to the CEO at once. Returns the rerouted ids. Called by sync()."""
    if ctx.policy()["autonomy"] == "fence":
        return []
    proposals = load_proposals(ctx) if proposals is None else proposals
    out = []
    for p in proposals.values():
        if p.get("route") == "auto" and p["state"] in AUTO_CLOSE:
            reroute_ceo(ctx, p, "autonomy is propose")
            out.append(p["id"])
    return out


def route_proposal(ctx, p, diff_text, repo_root, home=None):
    """R5/A1.8: check the materialised diff with the fence and set `route` (`auto` when inside, autonomy is `fence` and the proposal was never
    asked on the card, else `ceo`). Only a pending proposal. Stores the verdict in p['fence'] with the diff's sha256 and the files' `before`
    digests. Returns the fence.check result plus 'route'."""
    if p["state"] != "pending":
        raise StateError(f"{p['id']} is {p['state']}: only a pending proposal is routed")
    with _auto_lock(ctx):
        res = fence.check(diff_text, repo_root, home=home)
        asked = bool(p.get("asked_ts"))
        p["route"] = "auto" if res["inside"] and ctx.policy()["autonomy"] == "fence" and not asked else "ceo"
        reasons = list(res["reasons"][:12]) + (["already asked on the card: stays on the ceo route"] if asked else [])
        p["fence"] = {"inside": res["inside"], "reasons": reasons, "paths": res["paths"][:20], "lines_changed": res["lines_changed"],
                      "checked": iso(ctx.now), "diff_sha256": res["diff_sha256"], "before": res["before"]}
        save_proposal(ctx, p)
    return dict(res, route=p["route"])


def revert_requests(ctx, proposals=None):
    """Auto-route proposals the executor must revert: state verify_failed (the CEO is never asked for these)."""
    proposals = load_proposals(ctx) if proposals is None else proposals
    return sorted((p for p in proposals.values() if p.get("route") == "auto" and p["state"] == "verify_failed"), key=lambda p: p["id"])


def _num(x):
    return round(float(x), 6) if isinstance(x, (int, float)) and not isinstance(x, bool) and x == x and abs(x) != float("inf") else None


def record_experiment(ctx, p, result, result_file=None):
    """Keep the numbers of an experiment result (N2 `experiment.py` shape) on the proposal, for the digest and the hypothesis ledger. Any id
    shape is accepted (a credential-looking one is stored as a short hashed token); text is one clean line; numbers are finite or None."""
    ps = result.get("pass") or {}
    ci = ps.get("ci")
    p["experiment"] = {"id": safe_name(str(result.get("id") or ""))[:64], "verdict": clean_text(str(result.get("verdict") or ""), 60) or None,
                       "decision": clean_text(str(result.get("decision") or ""), 60) or None, "diff": _num(ps.get("diff")),
                       "ci": [_num(x) for x in ci[:2]] if isinstance(ci, (list, tuple)) else None, "p": _num(ps.get("p")),
                       "pairs": int(result["pairs"]) if isinstance(result.get("pairs"), int) and not isinstance(result.get("pairs"), bool) else None,
                       "spend_usd": _num(result.get("spend_usd")),
                       "holdout_regressed": bool((result.get("holdout") or {}).get("regressed")) if (result.get("holdout") or {}).get("regressed") is not None else None,
                       "critical_regressed": bool((result.get("critical") or {}).get("regressed")) if (result.get("critical") or {}).get("regressed") is not None else None,
                       "footprint_delta_bytes": _num(result.get("footprint_delta_bytes")),
                       "reasons": [clean_text(x, 200) for x in (result.get("reasons") or [])[:6]],
                       "file": clean_text(str(result_file), 160) if result_file else None}
    save_proposal(ctx, p)
    return p


def reverse_record(ctx, p, applied):
    """Keep what fence.apply returned for the revert: the files' `after` digests, the reverse diff and its sha256 (data/reverse/<id>.diff)."""
    d = ctx.p("reverse")
    d.mkdir(exist_ok=True)
    core.write_text(d / f"{p['id']}.diff", applied["reverse"])
    p["applied_fence"] = {"after": applied["after"], "reverse_sha256": applied["reverse_sha256"], "written": applied["written"]}
    save_proposal(ctx, p)


def revert_inputs(ctx, p):
    """(reverse diff text, expect_after, reverse_sha256) for fence.revert, from what reverse_record kept; StateError when it is missing."""
    af = p.get("applied_fence")
    f = ctx.p("reverse") / f"{p['id']}.diff"
    if not isinstance(af, dict) or not f.exists():
        raise StateError(f"{p['id']}: no recorded reverse diff")
    return f.read_text(), af["after"], af["reverse_sha256"]


# ---- digest figures ----------------------------------------------------------------------------------------------------
def week_counts(ctx, proposals):
    """(applied, reverted, rejected_experiment) transitions of auto-route proposals in the last 7 days, read from their own history."""
    t0 = ctx.now - dt.timedelta(days=7)
    out = {"applied": 0, "reverted": 0, "rejected_experiment": 0}
    for p in proposals.values():
        if p.get("route") == "auto":
            for h in p.get("history") or []:
                if h.get("state") in out and (parse_ts(h.get("ts")) or t0) >= t0:
                    out[h["state"]] += 1
    return out["applied"], out["reverted"], out["rejected_experiment"]


def hit_rate(proposals):
    """verified / applied over auto-route proposals ever applied (rate None until one was applied).
    `unmeasured`: verified ones whose verification is `experiment_judged` (too few sessions on either side to compare); they free the slot but
    are not evidence that the change held up in real work, so `measured_rate` counts only the verified ones that were measured."""
    autos = [p for p in proposals.values() if p.get("route") == "auto"]
    applied = [p for p in autos if any(h.get("state") == "applied" for h in p.get("history") or [])]
    ver = [p for p in applied if p["state"] == "verified"]
    unmeasured = sum(1 for p in ver if (p.get("verification") or {}).get("result") == "experiment_judged")
    measured = len(ver) - unmeasured
    return {"applied": len(applied), "verified": len(ver), "reverted": sum(1 for p in applied if p["state"] == "reverted"),
            "in_flight": sum(1 for p in applied if p["state"] == "applied"), "rate": len(ver) / len(applied) if applied else None,
            "unmeasured": unmeasured, "measured_rate": measured / len(applied) if applied else None}


def oldest_ceo_item(ctx, proposals):
    """The oldest ceo-route proposal still waiting for the CEO (pending, or accepted but not yet applied), or None."""
    w = [p for p in proposals.values() if p.get("route") != "auto" and p["state"] in OPEN]
    return min(w, key=lambda p: (p["created"], p["id"])) if w else None


def loop_spend_week(ctx, budget=None):
    """USD spent in the last 7 days on ledger rows whose purpose starts with one of config `loop_purposes` (decide.py ledger, read only)."""
    try:
        import llm
        rows = (budget or ctx.budget or llm.Budget()).ledger_rows()
    except Exception:
        return 0.0
    t0, pre = ctx.now - dt.timedelta(days=7), tuple(ctx.cfg["loop_purposes"])
    return round(sum(r.get("usd", 0) for r in rows if str(r.get("purpose", "")).startswith(pre) and (parse_ts(r.get("ts")) or t0) >= t0), 4)


# ---- R7 hypothesis ledger (data/hypotheses.jsonl) ------------------------------------------------------------------------
def _norm(change):
    """A change reduced to its words: case, spacing, punctuation and dash variants do not make it a different change."""
    if isinstance(change, dict):
        change = json.dumps(change, sort_keys=True)
    s = unicodedata.normalize("NFKC", str(change)).casefold()
    return " ".join(re.sub(r"[\W_]+", " ", s).split())


def _norm_path(x):
    x = str(x or "").strip()
    home = str(core.HOME)
    return "~" + x[len(home):] if x.startswith(home + "/") else x


def fingerprint_of(p):
    """16 hex of target file + rung + normalised change when the proposal has a draft, else of kind + target + fingerprint."""
    d = p.get("draft")
    if d:
        return sha(f"{_norm_path(d.get('target_file'))}|{d.get('rung', '')}|{_norm(d.get('change', ''))}", 16)
    return sha(f"{p['kind']}|{p['target']}|{p.get('fingerprint') or ''}", 16)


def evidence_count(p):
    k = (p.get("numbers") or {}).get("k")
    return int(k) if isinstance(k, (int, float)) and not isinstance(k, bool) else len(p.get("evidence") or [])


def hyp_status(ctx):
    """{"rows": valid rows, "bad": unreadable or malformed rows, "ok"}: a torn, truncated or tampered row makes the ledger not ok."""
    f = ctx.p("hypotheses.jsonl")
    rows, bad = [], 0
    if f.exists():
        try:
            lines = f.read_text(errors="strict").split("\n")
        except (OSError, UnicodeDecodeError):
            return {"rows": [], "bad": 1, "ok": False}
        for ln in lines:
            if not ln.strip():
                continue
            try:
                r = json.loads(ln)
            except ValueError:
                bad += 1
                continue
            ec = r.get("evidence_count") if isinstance(r, dict) else None
            if not isinstance(r, dict) or not parse_ts(r.get("ts")) or not isinstance(ec, int) or isinstance(ec, bool) or ec < 0 \
                    or not isinstance(r.get("fingerprint"), str):
                bad += 1
                continue
            rows.append(r)
    return {"rows": rows, "bad": bad, "ok": bad == 0}


def hyp_rows(ctx):
    return hyp_status(ctx)["rows"]


def _last_note(p, state):
    return next((h.get("note") for h in reversed(p.get("history") or []) if h.get("state") == state and h.get("note")), None)


def hyp_record(ctx, p, state, reason=None):
    """One row per rejected or reverted change; idempotent per (proposal, state). Called by transition() and decide(); returns True when written."""
    if any(r.get("proposal") == p["id"] and r.get("state") == state for r in hyp_rows(ctx)):
        return False
    d, e = p.get("draft") or {}, p.get("experiment") or {}
    nums = {"k": evidence_count(p)}
    for k_, v in (("exp_diff", e.get("diff")), ("exp_spend_usd", e.get("spend_usd")), ("exp_pairs", e.get("pairs")), ("exp_verdict", e.get("verdict"))):
        if isinstance(v, (int, float, str)) and not isinstance(v, bool):
            nums[k_] = v
    append_rows(ctx, "hypotheses", [{"schema_version": SCHEMA, "ts": iso(ctx.now), "proposal": p["id"], "state": state, "fingerprint": fingerprint_of(p),
                                     "candidate": f"{p['kind']}:{p['target']}", "target_file": clean_text(d.get("target_file") or "", 160) or None,
                                     "rung": d.get("rung"), "reason": clean_text(reason or "", 300), "numbers": nums, "evidence_count": evidence_count(p)}])
    return True


def hyp_reconcile(ctx, proposals=None):
    """A crash can land between a state write and its ledger row. Write the missing row for every rejected_experiment or reverted auto proposal
    and every rejected proposal that has a draft. Returns the ids repaired. Called by sync()."""
    proposals = load_proposals(ctx) if proposals is None else proposals
    out = []
    for p in proposals.values():
        st = p["state"]
        if (p.get("route") == "auto" and st in ("rejected_experiment", "reverted")) or (st == "rejected" and p.get("draft")):
            if hyp_record(ctx, p, st, _last_note(p, st) or "reconciled"):
                out.append(p["id"])
    return out


def hyp_blocked(ctx, p=None, candidate=None, fingerprint=None, evidence=None):
    """True when the change (a proposal: matched by the fingerprint of its change only; or an explicit candidate key / fingerprint) is in the
    ledger from the last `reject_days` days and its supporting evidence has not at least doubled since that row. An unreadable or truncated
    ledger blocks everything (fail closed)."""
    st = hyp_status(ctx)
    if not st["ok"]:
        return True
    if p is not None:
        fingerprint, evidence = fingerprint_of(p), evidence_count(p)
    t0 = ctx.now - dt.timedelta(days=ctx.cfg["reject_days"])
    hits = [r for r in st["rows"] if parse_ts(r["ts"]) >= t0 and ((fingerprint and r.get("fingerprint") == fingerprint)
                                                                 or (candidate and r.get("candidate") == candidate))]
    if not hits:
        return False
    old = max(enumerate(hits), key=lambda x: (parse_ts(x[1]["ts"]), x[0]))[1]["evidence_count"]  # the latest row wins
    return not (evidence is not None and evidence > old and evidence >= 2 * max(old, 1))
