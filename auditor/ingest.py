"""Incremental, idempotent ingest: transcripts -> cycles.jsonl, observations.jsonl, watermark.json, health inputs.
A session whose files changed is re-parsed whole (ponytail: resume from the byte offset if runtime ever matters); a cycle row
is appended only when its content revision is new, so a re-run adds nothing. Cycles that disappear on re-segmentation get a tombstone."""
import collections
import fnmatch
import glob
import os
from pathlib import Path

import parse
from core import SCHEMA, append_rows, expand, iso, parse_ts, percentile, read_json, read_jsonl, sha, write_json


def sessions(ctx):
    """[(session_id, top_path, [subagent jsonl paths])] for transcripts under the configured root, exclusions applied."""
    root = expand(ctx.cfg["transcript_root"])
    out = []
    if not root.is_dir():
        return out
    for d in sorted(root.iterdir()):
        if not d.is_dir() or any(fnmatch.fnmatch(d.name, g) for g in ctx.cfg["exclude_dir_globs"]):
            continue
        for f in sorted(d.glob("*.jsonl")):
            subs = sorted(glob.glob(str(f.with_suffix("") / "subagents" / "agent-*.jsonl")))
            out.append((f.stem, f, [Path(s) for s in subs]))
    return out


def labels_by_session(ctx):
    out = collections.defaultdict(dict)
    for r in read_jsonl(expand(ctx.cfg["labels_path"])):
        if isinstance(r, dict) and r.get("s") and r.get("u"):
            out[r["s"]][r["u"]] = (r.get("label"), r.get("sub"))
    return out


def _sig(top, subs, nlabels):
    st = top.stat()
    sub = [(p.name, p.stat().st_size, int(p.stat().st_mtime)) for p in subs]
    return {"mtime": int(st.st_mtime), "size": st.st_size, "offset": st.st_size, "labels": nlabels, "subs": sha(repr(sub), 10)}


def current_cycles(ctx):
    """{cycle_id: latest row} excluding tombstoned cycles."""
    cur = {}
    for r in read_jsonl(ctx.p("cycles.jsonl")):
        if r.get("cycle_id"):
            cur[r["cycle_id"]] = r
    return {k: v for k, v in cur.items() if v.get("rev") != "gone"}


def current_obs(ctx, cycles=None):
    """Observations whose cycle revision is the cycle's current one, deduplicated by obs_id."""
    cycles = cycles if cycles is not None else current_cycles(ctx)
    seen, out = set(), []
    for o in read_jsonl(ctx.p("observations.jsonl")):
        c = cycles.get(o.get("cycle_id"))
        if c and c.get("rev") == o.get("rev") and o.get("obs_id") not in seen:
            seen.add(o["obs_id"])
            out.append(o)
    return out


def _obs_rows(ctx, row, dets):
    out = []
    for d in dets:
        r = {"schema_version": SCHEMA, "obs_id": sha(f"{row['cycle_id']}|{row['rev']}|{d['code']}|{d['fingerprint']}", 14),
             "cycle_id": row["cycle_id"], "session": row["session"], "rev": row["rev"], "ts": row["ts_start"],
             "project_hash": row["project_hash"], "source": "detector", "judge": 0, "labeller": None, "shadow": False,
             "novel_hash": None}
        r.update(d)
        out.append(r)
    return out


def long_cycle_obs(ctx, new_rows, all_rows):
    """LONG_CYCLE: active time or tool calls above the project's own p90 over the trailing window. Informational."""
    cfg, out = ctx.cfg, []
    by_proj = collections.defaultdict(list)
    for r in all_rows:
        by_proj[r["project_hash"]].append(r)
    for row in new_rows:
        t0 = parse_ts(row["ts_start"])
        if not t0:
            continue
        prior = [r for r in by_proj[row["project_hash"]] if r["cycle_id"] != row["cycle_id"] and parse_ts(r["ts_start"])
                 and 0 <= (t0 - parse_ts(r["ts_start"])).days <= cfg["long_cycle_days"] and parse_ts(r["ts_start"]) <= t0]
        if len(prior) < cfg["long_cycle_min_n"]:
            continue
        act = [r["active_s"] for r in prior if r["active_s"] is not None]
        tc = [sum(r["tool_calls"].values()) for r in prior]
        pa, pt = percentile(act, cfg["long_cycle_pct"]), percentile(tc, cfg["long_cycle_pct"])
        hit_a = row["active_s"] is not None and pa is not None and row["active_s"] > pa
        hit_t = pt is not None and sum(row["tool_calls"].values()) > pt
        if hit_a or hit_t:
            out.append({"code": "LONG_CYCLE", "fingerprint": "long:" + ("active" if hit_a else "calls"), "n": 1, "span_s": row["active_s"],
                        "tokens_est": None, "evidence": {"from": row["evidence"]["from"], "to": row["evidence"]["to"]}, "skill": None,
                        "avoidable": "unknown", "_row": row})
    return out


def run(ctx, known_skills, backfill=False, since=None, budgets=None):
    """Ingest every changed, quiescent session. Returns a stats dict (also feeds health.json)."""
    cfg = ctx.cfg
    wm = read_json(ctx.p("watermark.json"), {}) or {}
    labels = labels_by_session(ctx)
    prev_cycles = current_cycles(ctx)
    prev_by_session = collections.defaultdict(set)
    for cid, r in prev_cycles.items():
        prev_by_session[r["session"]].add(cid)
    latest = {}
    for r in read_jsonl(ctx.p("cycles.jsonl")):
        latest[r.get("cycle_id")] = r.get("rev")
    have_obs = {o.get("obs_id") for o in read_jsonl(ctx.p("observations.jsonl"))}
    fill, types, versions = parse.Fill(), collections.Counter(), collections.Counter()
    st = {"sessions_seen": 0, "sessions_parsed": 0, "sessions_skipped_fresh": 0, "cycles_new": 0, "cycles_total": 0, "obs_new": 0,
          "used_names": {}, "has_attr_sessions": 0, "tombstones": 0, "sessions_failed": 0}
    now_ts = ctx.now.timestamp()
    since_ts = since.timestamp() if since else None
    new_rows, cycle_rows_buf, obs_buf = [], [], []
    for sid, top, subs in sessions(ctx):
        st["sessions_seen"] += 1
        try:
            mt = max([top.stat().st_mtime] + [p.stat().st_mtime for p in subs])
        except OSError:
            continue
        if now_ts - mt < cfg["quiescence_s"]:
            st["sessions_skipped_fresh"] += 1
            continue
        try:
            sig = _sig(top, subs, len(labels.get(sid, {})))
        except OSError:
            st["sessions_failed"] += 1
            continue
        old = wm.get(sid)
        if old == sig:
            continue
        if old is None and not backfill and now_ts - mt > cfg["new_file_max_age_days"] * 86400:
            continue
        if since_ts and mt < since_ts:
            continue
        # One unreadable or malformed transcript never stops the others: it is counted, left without a watermark (so it is retried
        # next run) and the loop moves on. Everything is built in locals first, so a failure leaves no partial rows behind.
        try:
            cycles, has_attr = parse.parse_session(top, labels.get(sid), fill, types, versions)
            subscans = [parse.scan_subagent(p, p.with_suffix(".meta.json")) for p in subs]
            pairs = parse.build_rows(ctx, sid, cycles, subscans, known_skills)
            built = []
            for row, c in pairs:
                row = parse.with_rev(row)
                built.append((row, parse.detect(ctx, c, row, has_attr, budgets)))
        except Exception:
            st["sessions_failed"] += 1
            continue
        st["sessions_parsed"] += 1
        st["has_attr_sessions"] += has_attr
        ids = set()
        for row, dets in built:
            ids.add(row["cycle_id"])
            fresh = latest.get(row["cycle_id"]) != row["rev"]
            if fresh:
                cycle_rows_buf.append(row)
                new_rows.append(row)
            # observations are regenerated for every parsed cycle revision and deduplicated by obs_id, so a crash that lost them
            # (cycle row written, observations not) is repaired by the next run without duplicating the ones that exist
            for o in _obs_rows(ctx, row, dets):
                if o["obs_id"] not in have_obs:
                    obs_buf.append(o)
                    have_obs.add(o["obs_id"])
            for name in row["skills_used"]["invoked"]:
                st["used_names"].setdefault(name, row["ts_start"])
            for k in ("attributed_turns", "read"):
                for name in row["skills_used"][k]:
                    st["used_names"].setdefault(name, row["ts_start"])
        for cid in prev_by_session.get(sid, set()) - ids:
            cycle_rows_buf.append({"schema_version": SCHEMA, "cycle_id": cid, "session": sid, "rev": "gone"})
            st["tombstones"] += 1
        wm[sid] = sig
    # LONG_CYCLE needs the whole population of each project
    allrows = {r["cycle_id"]: r for r in prev_cycles.values()}
    allrows.update({r["cycle_id"]: r for r in cycle_rows_buf if r.get("rev") != "gone"})
    for d in long_cycle_obs(ctx, new_rows, list(allrows.values())):
        row = d.pop("_row")
        for o in _obs_rows(ctx, row, [d]):
            if o["obs_id"] not in have_obs:
                obs_buf.append(o)
                have_obs.add(o["obs_id"])
    # Observations first: they only count once their cycle row (same rev) exists, so a crash between the two appends leaves
    # harmless orphans, and the re-run (the watermark is written last) appends the cycle rows and skips the existing observations.
    append_rows(ctx, "observations", obs_buf)
    append_rows(ctx, "cycles", cycle_rows_buf)
    write_json(ctx.p("watermark.json"), wm)
    st.update(cycles_new=len(new_rows), obs_new=len(obs_buf), rows_total=types.total(), types=dict(types),
              versions=dict(versions), fill=fill.rates(), fill_rows=fill.total())
    st["cycles_total"] = len(current_cycles(ctx))
    return st
