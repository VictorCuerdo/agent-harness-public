"""Deterministic transcript parser: one session file (+ its subagent files) -> cycle rows + detector observations.
Defensive by design: the transcript format is internal and drifts between Claude Code versions. Unknown record types and
missing keys are counted, never fatal. Rows keep pointers (session id, line range), counts, hashes and tool/skill names only."""
import collections
import json
import os
import re
from pathlib import Path

from core import SCHEMA, parse_ts, safe_name, sha

IGNORED = {"api-request", "api-request-blob", "api-request-shape", "last-prompt", "atis-latch", "mode", "bridge-session",
           "custom-title", "permission-mode", "agent-name", "ai-title", "queue-operation", "session-owner", "pr-link",
           "file-history-snapshot", "file-history-delta", "data-flow-records", "data-flow-incomplete", "tools-used",
           "frame-link", "relocated", "attachment", "progress", "summary"}
KNOWN = {"user", "assistant", "system", "cost-state"} | IGNORED
SKIP_PREFIX = ("<command-name>", "<command-message>", "<local-command", "This session is being continued", "[Request interrupted",
               "<task-notification", "Caveat:", "<bash-", "[Image: source")
WRITERS = {"Edit", "Write", "MultiEdit", "NotebookEdit"}
_NORM = [(re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f-]{27}"), "<id>"), (re.compile(r"0x[0-9a-f]+|\b[0-9a-f]{7,}\b"), "<h>"),
         (re.compile(r"(?:/[\w.\-@~+]+){2,}"), "<p>"), (re.compile(r"\d+"), "0"), (re.compile(r"\s+"), " ")]
_REM = re.compile(r"<system-reminder>.*?</system-reminder>", re.S)


def err_fp(text):
    """Hash of the normalized error text (ids, hashes, paths and numbers removed): the same failure maps to the same value."""
    t = (text or "")[:400].lower()
    for rx, rep in _NORM:
        t = rx.sub(rep, t)
    return "e" + sha(t.strip(), 8)


def _text(content):
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(b.get("text", "") for b in content if isinstance(b, dict) and b.get("type") == "text" and isinstance(b.get("text"), str))
    return ""


def _size(content):
    return len(_text(content)) if not isinstance(content, str) else len(content)


def is_human(o):
    """A typed human prompt: origin.kind == 'human', or (origin absent) a plain user text row."""
    if o.get("type") != "user" or o.get("isMeta") or o.get("isSidechain") or o.get("isCompactSummary"):
        return False
    if "toolUseResult" in o or "sourceToolAssistantUUID" in o:
        return False
    if o.get("turnOrigin") not in (None, "human"):
        return False
    c = (o.get("message") or {}).get("content")
    if isinstance(c, list) and any(isinstance(b, dict) and b.get("type") == "tool_result" for b in c):
        return False
    t = _REM.sub("", _text(c)).strip()
    if not t or t.startswith(SKIP_PREFIX):
        return False
    origin = o.get("origin")
    if isinstance(origin, dict) and origin.get("kind") is not None:
        return origin["kind"] == "human"
    return True


def iter_rows(path, types):
    """Yield (line_no, row|None, type). Large irrelevant records are skipped without JSON parsing and counted."""
    with open(path, "rb") as f:
        for i, line in enumerate(f, 1):
            t = None
            if line.startswith(b'{"type":"'):
                t = line[9:line.find(b'"', 9)].decode("utf8", "replace")
                if t in IGNORED:
                    types[t] += 1
                    continue
            elif b'"attachment":{' in line[:240]:
                types["attachment"] += 1
                continue
            try:
                o = json.loads(line)
            except ValueError:
                types["bad_json"] += 1
                continue
            if not isinstance(o, dict):
                types["bad_json"] += 1
                continue
            t = o.get("type")
            if not isinstance(t, str):
                types["missing_type"] += 1
                continue
            types[t] += 1
            yield i, o, t


class Fill:
    """Fill rate of the fields the parser depends on (drift detector)."""

    def __init__(self):
        self.c = collections.defaultdict(lambda: [0, 0])

    def see(self, name, ok):
        c = self.c[name]
        c[0] += bool(ok)
        c[1] += 1

    def merge(self, other):
        for k, (a, b) in other.c.items():
            self.c[k][0] += a
            self.c[k][1] += b

    def rates(self):
        return {k: round(a / b, 4) for k, (a, b) in self.c.items() if b}

    def total(self):
        return sum(b for _, b in self.c.values())


def _usage_max(msgs, mid, u):
    if not isinstance(u, dict):
        return
    cur = msgs.setdefault(mid, {"in": 0, "out": 0, "cr": 0, "cw": 0})
    for k, src in (("in", "input_tokens"), ("out", "output_tokens"), ("cr", "cache_read_input_tokens"), ("cw", "cache_creation_input_tokens")):
        v = u.get(src)
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            cur[k] = max(cur[k], int(v))


def _tokens(msgs):
    t = {"in": 0, "out": 0, "cache_read": 0, "cache_write": 0}
    for u in msgs.values():
        t["in"] += u["in"]
        t["out"] += u["out"]
        t["cache_read"] += u["cr"]
        t["cache_write"] += u["cw"]
    return t


def _skill_tokens(c):
    """{skill: [total tokens, one per invocation]}: for each Skill call, the sum of (input + cache read + cache write + output) of the
    assistant messages from the invoking message to the end of the cycle (a message id counts once, at its largest usage)."""
    ids = list(c["msgs"])
    tot = [sum(u.values()) for u in c["msgs"].values()]
    tail = [0] * (len(ids) + 1)
    for i in range(len(ids) - 1, -1, -1):
        tail[i] = tail[i + 1] + tot[i]
    pos = {m: i for i, m in enumerate(ids)}
    out = collections.defaultdict(list)
    for a in c["calls"]:
        if a.get("skill") and a.get("mid") in pos:
            out[a["skill"]].append(tail[pos[a["mid"]]])
    return dict(out)


def _skill_dir(path):
    """Directory of a SKILL.md read, symlinks resolved (the registry keys reads by the same real directory)."""
    return os.path.dirname(os.path.realpath(path))


def _read_name(d, known):
    """Registry skill name of a read directory. `known` is {real dir: name} (a plain set of names matches by directory name)."""
    if isinstance(known, dict):
        return known.get(d)
    b = os.path.basename(d)
    return b if b in known else None


def _new_cycle(idx, line, o, ts, rule):
    return {"idx": idx, "line0": line, "line1": line, "ts0": ts, "ts1": ts, "cwd": o.get("cwd"), "rule": rule, "human_turns": 1,
            "wait": 0.0, "active_ms": 0, "calls": [], "results": [], "tools": collections.Counter(), "msgs": {}, "models": set(),
            "errors": 0, "denials": 0, "api_errors": 0, "retries": 0, "compactions": 0, "compact": collections.Counter(),
            "interrupts": 0, "spawns": 0, "invoked": collections.Counter(), "attr": collections.defaultdict(set), "attr_lines": collections.defaultdict(list),
            "reads_skill": collections.Counter(), "label_seen": 0, "corrections": [], "costs": [], "versions": collections.Counter(),
            "read_n": collections.Counter(), "read_lines": collections.defaultdict(list)}


def parse_session(path, labels=None, fill=None, types=None, versions=None):
    """-> (cycles, has_attr). `labels`: {user uuid: (label, sub)} for this session. Each cycle is an internal dict."""
    labels = labels or {}
    fill = fill or Fill()
    types = types if types is not None else collections.Counter()
    versions = versions if versions is not None else collections.Counter()
    cycles, cur = [], None
    pending = {}
    prev_ts = None
    has_attr = False
    last_line = 0
    for ln, o, t in iter_rows(path, types):
        last_line = ln
        ts = parse_ts(o.get("timestamp"))
        v = o.get("version")
        if isinstance(v, str):
            versions[v] += 1
            if cur is not None:
                cur["versions"][v] += 1
        if t == "user":
            fill.see("user.timestamp", ts is not None)
            fill.see("user.sessionId", "sessionId" in o)
            fill.see("user.message", isinstance(o.get("message"), dict))
            msg = o.get("message") if isinstance(o.get("message"), dict) else {}
            content = msg.get("content")
            if not o.get("isSidechain") and cur is not None and _REM.sub("", _text(content)).strip().startswith("[Request interrupted"):
                cur["interrupts"] += 1
            if is_human(o):
                lab = labels.get(o.get("uuid"))
                if cur is None or lab is None or lab[0] == "NEW_TASK":
                    if cur:
                        cycles.append(cur)
                    cur = _new_cycle(len(cycles), ln, o, ts, "labels" if lab and lab[0] == "NEW_TASK" else "human_origin")
                    if lab:
                        cur["label_seen"] += 1
                else:
                    cur["human_turns"] += 1
                    if ts and prev_ts and ts > prev_ts:
                        cur["wait"] += (ts - prev_ts).total_seconds()
                    cur["label_seen"] += 1
                    if lab[0] == "CORRECT":
                        cur["corrections"].append(lab[1] or "none")
            elif cur is not None and isinstance(content, list):
                for b in content:
                    if not (isinstance(b, dict) and b.get("type") == "tool_result"):
                        continue
                    fill.see("tool_result.tool_use_id", "tool_use_id" in b)
                    tid = b.get("tool_use_id")
                    call = pending.pop(tid, None) if isinstance(tid, str) else None
                    err = b.get("is_error") is True and not o.get("toolDenialKind")
                    if o.get("toolDenialKind"):
                        cur["denials"] += 1
                    cur["errors"] += err
                    efp = err_fp(_text(b.get("content"))) if err else None
                    r = {"call": call, "err": err, "efp": efp, "size": _size(b.get("content")), "line": ln}
                    if call is not None:
                        call.update(err=err, efp=efp, size=r["size"], rline=ln)
                    cur["results"].append(r)
        elif t == "assistant":
            m = o.get("message") if isinstance(o.get("message"), dict) else {}
            fill.see("assistant.timestamp", ts is not None)
            fill.see("assistant.message.id", isinstance(m.get("id"), str))
            fill.see("assistant.message.model", isinstance(m.get("model"), str))
            fill.see("assistant.message.usage", isinstance(m.get("usage"), dict))
            fill.see("assistant.message.content", isinstance(m.get("content"), list))
            if cur is not None:
                mid = m.get("id") if isinstance(m.get("id"), str) else f"row{ln}"
                _usage_max(cur["msgs"], mid, m.get("usage"))
                if isinstance(m.get("model"), str):
                    cur["models"].add(m["model"])
                if o.get("isApiErrorMessage"):
                    cur["api_errors"] += 1
                a = o.get("attributionSkill")
                if isinstance(a, str) and a:
                    a = safe_name(a)
                    has_attr = True
                    cur["attr"][a].add(mid)
                    cur["attr_lines"][a].append(ln)
                for b in m.get("content") if isinstance(m.get("content"), list) else []:
                    if not (isinstance(b, dict) and b.get("type") == "tool_use"):
                        continue
                    fill.see("tool_use.name", isinstance(b.get("name"), str))
                    fill.see("tool_use.id", isinstance(b.get("id"), str))
                    name = b["name"] if isinstance(b.get("name"), str) else "?"
                    inp = b.get("input") if isinstance(b.get("input"), dict) else {}
                    cur["tools"][name] += 1
                    call = {"name": name, "ihash": sha(json.dumps(inp, sort_keys=True, default=str), 10), "line": ln, "ts": ts, "err": False,
                            "efp": None, "size": 0, "mid": mid}
                    cur["calls"].append(call)
                    if isinstance(b.get("id"), str):
                        pending[b["id"]] = call
                    if name in ("Agent", "Task"):
                        cur["spawns"] += 1
                    elif name == "Skill" and isinstance(inp.get("skill"), str):
                        sk = safe_name(inp["skill"])  # model-supplied: normalized, never a reason to abort
                        cur["invoked"][sk] += 1
                        call["skill"] = sk
                    elif name == "Read" and isinstance(inp.get("file_path"), str):
                        p = inp["file_path"]
                        call["path"] = p
                        if p.endswith("/SKILL.md"):
                            cur["reads_skill"][_skill_dir(p)] += 1
                        k = (p, inp.get("offset"), inp.get("limit"))
                        cur["read_n"][k] += 1
                        cur["read_lines"][k].append(call)
                    elif name in WRITERS:
                        p = inp.get("file_path") or inp.get("notebook_path")
                        for k in [k for k in cur["read_n"] if k[0] == p]:
                            cur["read_n"][k] = 0
                            cur["read_lines"][k] = []
        elif t == "system" and cur is not None:
            st = o.get("subtype")
            if st == "turn_duration" and isinstance(o.get("durationMs"), (int, float)):
                cur["active_ms"] += o["durationMs"]
            elif st == "compact_boundary":
                cur["compactions"] += 1
                md = o.get("compactMetadata")
                cur["compact"][(md.get("trigger") if isinstance(md, dict) else None) or "unknown"] += 1
            elif st == "api_error":
                cur["api_errors"] += 1
                cur["retries"] += 1
        elif t == "cost-state" and cur is not None:
            c = o.get("totalCostUSD")
            if isinstance(c, (int, float)):
                cur["costs"].append(float(c))
        if cur is not None and ts is not None and t in ("user", "assistant", "system"):
            cur["ts1"] = ts if cur["ts1"] is None or ts > cur["ts1"] else cur["ts1"]
            cur["line1"] = ln
        if ts is not None:
            prev_ts = ts
    if cur:
        cycles.append(cur)
    # a cycle ends where the next one starts
    for a, b in zip(cycles, cycles[1:]):
        a["line1"] = min(a["line1"], b["line0"] - 1)
    return cycles, has_attr


def scan_subagent(path, meta_path=None):
    """Light scan of one subagent transcript: first timestamp, tool counts, deduped tokens, errors, skill signals."""
    types = collections.Counter()
    r = {"ts": None, "tools": collections.Counter(), "msgs": {}, "errors": 0, "invoked": collections.Counter(),
         "attr": collections.defaultdict(set), "reads_skill": collections.Counter(), "type": "unknown"}
    try:
        meta = json.loads(Path(meta_path).read_text()) if meta_path and Path(meta_path).exists() else {}
        if isinstance(meta.get("agentType"), str):
            r["type"] = meta["agentType"]
    except (OSError, ValueError):
        pass
    for ln, o, t in iter_rows(path, types):
        ts = parse_ts(o.get("timestamp"))
        if r["ts"] is None and ts is not None:
            r["ts"] = ts
        if t == "assistant":
            m = o.get("message") if isinstance(o.get("message"), dict) else {}
            mid = m.get("id") if isinstance(m.get("id"), str) else f"row{ln}"
            _usage_max(r["msgs"], mid, m.get("usage"))
            a = o.get("attributionSkill")
            if isinstance(a, str) and a:
                r["attr"][safe_name(a)].add(mid)
            for b in m.get("content") if isinstance(m.get("content"), list) else []:
                if isinstance(b, dict) and b.get("type") == "tool_use" and isinstance(b.get("name"), str):
                    r["tools"][b["name"]] += 1
                    inp = b.get("input") if isinstance(b.get("input"), dict) else {}
                    if b["name"] == "Skill" and isinstance(inp.get("skill"), str):
                        r["invoked"][safe_name(inp["skill"])] += 1
                    if b["name"] == "Read" and isinstance(inp.get("file_path"), str) and inp["file_path"].endswith("/SKILL.md"):
                        r["reads_skill"][_skill_dir(inp["file_path"])] += 1
        elif t == "user" and isinstance((o.get("message") or {}).get("content"), list):
            r["errors"] += sum(1 for b in o["message"]["content"] if isinstance(b, dict) and b.get("type") == "tool_result"
                               and b.get("is_error") is True and not o.get("toolDenialKind"))
    return r


# ---- cycle rows ----------------------------------------------------------------------------------------------
def _iso(t):
    return t.strftime("%Y-%m-%dT%H:%M:%SZ") if t else None


def build_rows(ctx, session, cycles, subs, known_skills):
    """Internal cycles + subagent scans -> [(cycle_row, detectors_input)]. Subagents attach by first-timestamp window."""
    if not cycles:  # no human prompt (e.g. an SDK-started session): nothing to attach subagents to
        return []
    starts = [c["ts0"] for c in cycles]
    for s in subs:
        i = 0
        if s["ts"] is not None:
            i = max([k for k, t0 in enumerate(starts) if t0 is not None and t0 <= s["ts"]] or [0])
        cycles[i].setdefault("subs", []).append(s)
    out = []
    prev_cost = None
    for c in cycles:
        subs_c = c.get("subs", [])
        skills = {"invoked": collections.Counter(c["invoked"]), "attributed_turns": collections.Counter({k: len(v) for k, v in c["attr"].items()}),
                  "read": collections.Counter()}
        for d, k in c["reads_skill"].items():
            n = _read_name(d, known_skills)
            if n:
                skills["read"][n] += k
        sd = {"count": len(subs_c), "tool_calls": collections.Counter(), "tokens": {"in": 0, "out": 0, "cache_read": 0, "cache_write": 0},
              "by_type": collections.Counter(), "errors": 0}
        for s in subs_c:
            sd["tool_calls"].update(s["tools"])
            sd["by_type"][s["type"]] += 1
            sd["errors"] += s["errors"]
            for k, v in _tokens(s["msgs"]).items():
                sd["tokens"][k] += v
            skills["invoked"].update(s["invoked"])
            for k, v in s["attr"].items():
                skills["attributed_turns"][k] += len(v)
            for d, k in s["reads_skill"].items():
                n = _read_name(d, known_skills)
                if n:
                    skills["read"][n] += k
        usd = None
        if c["costs"]:
            last = c["costs"][-1]
            if prev_cost is not None and last >= prev_cost:
                usd = round(last - prev_cost, 4)
            elif prev_cost is None and c["idx"] == 0:
                usd = round(last, 4)
            prev_cost = last
        t0, t1 = c["ts0"], c["ts1"]
        wall = round((t1 - t0).total_seconds(), 1) if t0 and t1 and t1 >= t0 else None
        ph = ctx.hash(c["cwd"] if isinstance(c["cwd"], str) else "?", 16)
        row = {"schema_version": SCHEMA, "cycle_id": f"{session}:{c['idx']}", "session": session, "project_hash": ph,
               "project_label": "p-" + ph[:6], "ts_start": _iso(t0), "ts_end": _iso(t1), "wall_s": wall,
               "active_s": round(c["active_ms"] / 1000, 1) if c["active_ms"] else None, "human_wait_s": round(c["wait"], 1),
               "turns": c["human_turns"], "model_calls": len(c["msgs"]), "tool_calls": dict(c["tools"]), "errors": c["errors"],
               "api_errors": c["api_errors"], "retries": c["retries"], "denials": c["denials"], "spawns": c["spawns"],
               "subagents": sd["count"],
               "subagent_detail": {"count": sd["count"], "tool_calls": dict(sd["tool_calls"]), "tokens": sd["tokens"],
                                   "by_type": dict(sd["by_type"]), "errors": sd["errors"]},
               "tokens": _tokens(c["msgs"]), "usd_est": usd, "compactions": c["compactions"], "interruptions": c["interrupts"],
               "corrections": len(c["corrections"]) if c["label_seen"] else None,
               "skills_used": {k: dict(v) for k, v in skills.items()}, "models": sorted(c["models"]),
               "cc_version": c["versions"].most_common(1)[0][0] if c["versions"] else None, "segmentation_rule": c["rule"], "class": None,
               "evidence": {"session": session, "from": c["line0"], "to": c["line1"]}}
        st = _skill_tokens(c)
        if st:  # only cycles with a Skill call carry the field, so every other cycle keeps its revision
            row["skill_tokens"] = st
        out.append((row, c))
    return out


def with_rev(row):
    """Content revision of a cycle row (excludes nothing: the row is already free of volatile fields)."""
    r = dict(row)
    r.pop("rev", None)
    row["rev"] = sha(json.dumps(r, sort_keys=True, default=str), 10)
    return row


# ---- detectors -----------------------------------------------------------------------------------------------
def _span(a, b):
    return round((b - a).total_seconds(), 1) if a and b and b >= a else None


def _obs(code, fp, n, calls, tokens_est=None, skill=None):
    first, last = calls[0], calls[-1]
    ev = {"from": first["line"], "to": last.get("rline") or last["line"]}
    return {"code": code, "fingerprint": fp, "n": n, "span_s": _span(first["ts"], last["ts"]), "tokens_est": tokens_est, "evidence": ev,
            "skill": skill, "avoidable": "yes" if code in ("RETRY_SAME", "ERROR_LOOP", "REPEAT_READ", "OVER_ORCH") else "unknown"}


def detect(ctx, c, row, has_attr, budgets=None):
    """Deterministic observations of one cycle (no model). Returns [dict] without cycle-level fields."""
    cfg, out = ctx.cfg, []
    calls = c["calls"]
    # RETRY_SAME: identical tool name + input re-issued after an error, within `retry_window` calls
    groups = collections.defaultdict(list)
    for i, a in enumerate(calls):
        if not a["err"]:
            continue
        for b in calls[i + 1:i + 1 + cfg["retry_window"]]:
            if b["name"] == a["name"] and b["ihash"] == a["ihash"]:
                groups[f"{a['name']}|{a['efp']}"].append((a, b))
                break
    for fp, pairs in sorted(groups.items()):
        out.append(_obs("RETRY_SAME", "retry:" + fp, len(pairs), [pairs[0][0], pairs[-1][1]]))
    # ERROR_LOOP: >= N consecutive failing tool results
    run, loops = [], []
    for r in c["results"] + [{"err": False}]:
        if r["err"]:
            run.append(r)
            continue
        if len(run) >= cfg["error_loop_min"]:
            loops.append(run)
        run = []
    for run in loops:
        last = run[-1]["call"] or {"name": "?", "line": run[-1]["line"], "ts": None}
        first = run[0]["call"] or {"name": "?", "line": run[0]["line"], "ts": None}
        out.append(_obs("ERROR_LOOP", f"loop:{last['name']}|{run[-1]['efp']}", len(run), [first, dict(last, rline=run[-1]["line"])]))
    # REPEAT_READ: same file/range read >= N times without an intervening edit
    for k, n in sorted(c["read_n"].items(), key=lambda kv: str(kv[0])):
        if n >= cfg["repeat_read_min"]:
            cl = c["read_lines"][k]
            size = sum(x["size"] for x in cl[1:]) // 4
            out.append(_obs("REPEAT_READ", "read:" + ctx.hash(k[0], 10), n, [cl[0], cl[-1]], tokens_est=size))
    # OVER_ORCH: needs the Freno class of the cycle; unknown class -> spawns are recorded on the row, no verdict
    cls = row.get("class")
    if budgets and cls in budgets and row["spawns"] > budgets[cls]:
        out.append({"code": "OVER_ORCH", "fingerprint": f"orch:{cls}", "n": row["spawns"] - budgets[cls], "span_s": None, "tokens_est": None,
                    "evidence": {"from": row["evidence"]["from"], "to": row["evidence"]["to"]}, "skill": None, "avoidable": "yes"})
    ev = {"from": row["evidence"]["from"], "to": row["evidence"]["to"]}
    if c["compactions"]:
        trig = c["compact"].most_common(1)[0][0]
        out.append({"code": "COMPACT_HIT", "fingerprint": "compact:" + trig, "n": c["compactions"], "span_s": None, "tokens_est": None,
                    "evidence": ev, "skill": None, "avoidable": "unknown"})
    for sub, n in sorted(collections.Counter(c["corrections"]).items()):
        out.append({"code": "HUMAN_CORRECTION", "fingerprint": "correct:" + str(sub), "n": n, "span_s": None, "tokens_est": None,
                    "evidence": ev, "skill": None, "avoidable": "unknown"})
    if c["interrupts"]:
        out.append({"code": "INTERRUPTED", "fingerprint": "interrupt", "n": c["interrupts"], "span_s": None, "tokens_est": None,
                    "evidence": ev, "skill": None, "avoidable": "unknown"})
    # SKILL_UNUSED_LOAD: a Skill call with no later assistant row attributed to it (needs attributionSkill in the file)
    if has_attr:
        for a in calls:
            s = a.get("skill")
            if s and not a["err"] and not any(x > a["line"] for x in c["attr_lines"].get(s, ())):
                out.append(_obs("SKILL_UNUSED_LOAD", "skill:" + s, 1, [a], skill=s))
    return out
