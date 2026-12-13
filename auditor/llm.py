"""The two optional model calls: a shadow labeller (judgement codes) and a drafter (one proposal draft per night).
Both go through the headless pattern of user-model/bin/umlib.py and the budget ledger of shared/decide.py; nothing here applies a change.
Prompt text is redacted with the decide.py redactor and never stored: journals get codes, line ranges and counts only."""
import collections
import datetime as dt
import fnmatch
import hashlib
import json
import sys
import time
from pathlib import Path

import gates
from core import DEFAULTS, SCHEMA, append_rows, clean_text, dirty, expand, iso, kappa, parse_ts, read_json, read_jsonl, safe_name, sha, write_json

sys.path.insert(0, str(Path.home() / ".agents" / "shared"))
sys.path.insert(0, str(Path.home() / ".agents" / "user-model" / "bin"))

PROMPT_VERSION = "l1"
RUNGS = ("delete_or_simplify", "rule_line", "script_or_hook_or_test", "patch_existing_skill", "new_skill")
LABEL_CODES = gates.LABEL_CODES


def _decide():
    try:
        import decide
        return decide
    except Exception:
        return None


def redact(text):
    d = _decide()
    return d._redact(text) if d else __import__("umlib").redact(text)


class Budget:
    """Spend gate on top of decide.py's ledger (reused, not forked): kill switch, global daily cap, per-purpose daily cap."""

    def __init__(self):
        self.d = _decide()

    def ledger_rows(self):
        if not self.d:
            return []
        try:
            return [json.loads(l) for l in self.d._ledger_file().read_text().splitlines() if l.strip()]
        except OSError:
            return []

    def spent(self, purpose):
        return sum(r.get("usd", 0) for r in self.ledger_rows() if str(r.get("purpose", "")).startswith(purpose))

    def calls(self, purpose):
        return sum(1 for r in self.ledger_rows() if str(r.get("purpose", "")).startswith(purpose) and r.get("status") == "ok")

    def allow(self, purpose, cap):
        """(ok, remaining_usd, reason)."""
        if not self.d:
            return False, 0.0, "decide.py unavailable"
        if (self.d.DIR / "STOP").exists():
            return False, 0.0, "kill switch"
        day = self.d._day_spent()
        if day >= self.d.DAILY_USD:
            return False, 0.0, "daily budget"
        rem = min(cap - self.spent(purpose), self.d.DAILY_USD - day)
        return rem > 0.0005, max(rem, 0.0), "purpose budget" if rem <= 0.0005 else ""

    def record(self, purpose, model, usd, status, secs):
        if not self.d:
            return
        row = {"ts": iso(dt.datetime.now(dt.timezone.utc)), "purpose": purpose, "provenance": "personal", "model": model, "in_tokens": 0,
               "usd": round(usd, 5), "secs": round(secs, 2), "cache_hit": False, "status": status}
        self.d.DIR.mkdir(parents=True, exist_ok=True, mode=0o700)
        with open(self.d._ledger_file(), "a") as f:
            f.write(json.dumps(row) + "\n")


CALL_TIMEOUT_S = 240


def _num(v, default):
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else float(default)


def time_left(ctx, layer):
    """Seconds the model layer `layer` ("label" or "draft") may still use, or None when the run has no clock (ctx.run_start unset: direct
    callers and tests). The run deadline is max_run_s (an unset or non-positive value budgets as the default). Both layers end `reserve`
    seconds before it so the deterministic tail (health, gates, proposals, card) always fits; the labeller also ends at llm_share_pct of
    max_run_s, so the drafter keeps its turn after a backlog."""
    t0 = getattr(ctx, "run_start", None)
    if t0 is None:
        return None
    total = _num(ctx.cfg.get("max_run_s"), DEFAULTS["max_run_s"])
    if total <= 0:
        total = float(DEFAULTS["max_run_s"])
    end = total - min(max(_num(ctx.cfg.get("llm_reserve_s"), DEFAULTS["llm_reserve_s"]), 0.0), 0.4 * total)
    if layer == "label":
        end = min(end, total * min(max(_num(ctx.cfg.get("llm_share_pct"), DEFAULTS["llm_share_pct"]), 0.0), 100.0) / 100)
    return t0 + end - time.monotonic()


def call_window(ctx, layer):
    """(may start a call, timeout seconds for it). A call is not started when less than llm_min_call_s is left; otherwise it gets
    min(CALL_TIMEOUT_S, time left), so a call in flight cannot cross the reserve either."""
    left = time_left(ctx, layer)
    if left is None:
        return True, CALL_TIMEOUT_S
    total = _num(ctx.cfg.get("max_run_s"), DEFAULTS["max_run_s"])
    floor = min(max(_num(ctx.cfg.get("llm_min_call_s"), DEFAULTS["llm_min_call_s"]), 0.0), 0.1 * (total if total > 0 else DEFAULTS["max_run_s"]))
    t = min(CALL_TIMEOUT_S, left)
    return (t >= max(floor, 0.001)), max(t, 0.0)


def call_model(ctx, prompt, model, purpose, cap):
    """(text, usd, error). One headless call; refused before the call when a budget is exhausted or the model layer is out of time
    (error "time": a normal stop, nothing was spent)."""
    ok, timeout = call_window(ctx, "label" if purpose.startswith("auditor-label") else "draft")
    if not ok:
        return "", 0.0, "time"
    b = ctx.budget or Budget()
    ok, rem, why = b.allow(purpose, cap)
    if not ok:
        return "", 0.0, "budget: " + why
    import umlib
    t0 = time.monotonic()
    per_call = min(ctx.cfg["call_budget_usd"], rem) if purpose.startswith("auditor-label") else min(cap, rem)
    try:
        text, usd, err = umlib.claude_json(prompt, model, "personal", budget=round(per_call, 4), timeout=timeout)
    except OSError as e:  # claude binary missing or not executable: the model layer is optional, never fatal
        text, usd, err = "", 0.0, f"cannot run claude: {type(e).__name__}"
    b.record(purpose, model, usd, "ok" if not err else "error", time.monotonic() - t0)
    return text, usd, err


def parse_json(text):
    """Strict-ish: the outermost {...} of the reply must parse. Returns dict or None."""
    try:
        a, z = text.index("{"), text.rindex("}")
        v = json.loads(text[a:z + 1])
        return v if isinstance(v, dict) else None
    except ValueError:
        return None


# ---- transcript access (pointers -> text, in memory only) ------------------------------------------------------
def locate(ctx, session, agent=None):
    root = expand(ctx.cfg["transcript_root"])
    for d in sorted(root.glob("*")) if root.is_dir() else []:
        if any(fnmatch.fnmatch(d.name, g) for g in ctx.cfg["exclude_dir_globs"]):
            continue
        f = d / f"{session}.jsonl"
        if f.exists():
            return f if not agent else d / session / "subagents" / f"agent-{agent}.jsonl"
    return None


def read_range(path, a, b):
    out = []
    with open(path, errors="replace") as f:
        for i, line in enumerate(f, 1):
            if i < a:
                continue
            if i > b:
                break
            try:
                out.append((i, json.loads(line)))
            except ValueError:
                pass
    return out


def cycle_digest(ctx, row):
    """(first prompt text, steps) of one cycle from its line range. Steps: 'L<line> <tool> ok|ERR <chars> +<s>s'."""
    p = locate(ctx, row["session"])
    if not p:
        return None, []
    ev = row["evidence"]
    steps, idx, prompt, t0 = [], {}, None, parse_ts(row["ts_start"])
    import parse
    for ln, o in read_range(p, ev["from"], ev["to"]):
        t = o.get("type")
        if t == "user":
            c = (o.get("message") or {}).get("content")
            if prompt is None and parse.is_human(o):
                prompt = parse._REM.sub("", parse._text(c)).strip()
            elif isinstance(c, list):
                for b in c:
                    if isinstance(b, dict) and b.get("type") == "tool_result" and b.get("tool_use_id") in idx:
                        s = steps[idx[b["tool_use_id"]]]
                        s["err"] = b.get("is_error") is True
                        s["size"] = parse._size(b.get("content"))
        elif t == "assistant":
            ts = parse_ts(o.get("timestamp"))
            for b in (o.get("message") or {}).get("content") or []:
                if isinstance(b, dict) and b.get("type") == "tool_use":
                    idx[b.get("id")] = len(steps)
                    steps.append({"ln": ln, "name": b.get("name", "?"), "err": False, "size": 0,
                                  "dt": int((ts - t0).total_seconds()) if ts and t0 else 0})
    return prompt, steps


def _fmt_steps(steps, cap=120):
    ls = [f"L{s['ln']} {s['name']} {'ERR' if s['err'] else 'ok'} {s['size']}c +{s['dt']}s" for s in steps]
    return "\n".join(ls if len(ls) <= cap else ls[:cap // 2] + [f"... {len(ls) - cap} steps omitted ..."] + ls[-cap // 2:])


LABEL_PROMPT = """You audit one coding-assistant work cycle for process inefficiency. Use ONLY the digest below.
Codes (use a code only when the digest gives evidence lines):
SKILL_MISS: an existing registered skill covered the procedure but was not loaded.
SKILL_MISFIRE: a skill was loaded that did not help or added needless procedure.
CTX_REPEAT: context the owner had to explain again.
SPEC_AMBIGUITY: an unclear initial request that caused rework.
EXCESS_VERIFY: verification beyond what the task needed.
Reply with ONLY JSON: {{"labels":[{{"code":"<CODE>","skill":"<registered skill name or null>","avoidable":"yes|no|unknown","from":<line>,"to":<line>}}]}}
An empty list is a valid answer. Every label needs from/to lines taken from the digest (L numbers); labels without them are discarded.
Owner prompt (redacted, first 600 chars): {prompt}
Skills loaded in this cycle: {loaded}
Registered skills (name: description):
{skills}
Digest (ordered tool calls):
{steps}
"""


def _descs(reg):
    """Descriptions are read live from the skill files, never stored."""
    import registry
    out = {}
    for s in reg["skills"].values():
        rp = s.get("realpath")
        if rp and s["state"] == "active" and s["kind"] in ("first_party", "project"):
            try:
                fm, _ = registry.parse_frontmatter(Path(rp).read_text(errors="replace"))
                out[s["name"]] = fm.get("description", "")[:200]
            except OSError:
                pass
    return out


def label_cycle(ctx, row, reg, model, judge, descs):
    """-> (codes list for llm_runs, obs rows, usd, error). Evidence outside the cycle's lines or unknown skills are dropped."""
    prompt, steps = cycle_digest(ctx, row)
    if prompt is None and not steps:
        return None, [], 0.0, "transcript not found"
    loaded = ",".join(sorted(row["skills_used"].get("invoked", {}))) or "none"
    text = LABEL_PROMPT.format(prompt=redact((prompt or "")[:600]).replace("\n", " "), loaded=loaded,
                               skills="\n".join(f"{n}: {d}" for n, d in sorted(descs.items())), steps=_fmt_steps(steps))
    out, usd, err = call_model(ctx, text, model, "auditor-label", ctx.cfg["labeller_usd_per_day"])
    if err:
        return None, [], usd, err
    j = parse_json(out)
    if j is None or not isinstance(j.get("labels"), list):
        return None, [], usd, "unparseable reply"
    lo, hi = row["evidence"]["from"], row["evidence"]["to"]
    names = {s["name"] for s in reg["skills"].values() if s["kind"] in ("first_party", "project")}
    health = read_json(ctx.p("health.json"), {}) or {}
    unlocked = set(health.get("unlocked", []))
    codes, rows = set(), []
    for lab in j["labels"]:
        if not isinstance(lab, dict):
            continue
        a, z = lab.get("from"), lab.get("to")
        if not (isinstance(a, int) and isinstance(z, int) and lo <= a <= z <= hi):
            continue  # no evidence inside the cycle: dropped
        code, skill = lab.get("code"), lab.get("skill")
        code = code if isinstance(code, str) else str(code)  # model output is data: any shape is handled, none aborts
        skill = safe_name(skill) if isinstance(skill, str) else None
        if code in LABEL_CODES:
            if code in ("SKILL_MISS", "SKILL_MISFIRE"):
                if skill not in names:
                    continue
                fp = "skill:" + skill
            else:
                skill, fp = None, code
            shown, novel = code, None
        else:
            skill, fp, shown, novel = None, "novel", "novel", sha(str(code), 10)
        if shown != "novel":
            codes.add(shown)
        av = lab.get("avoidable") if lab.get("avoidable") in ("yes", "no", "unknown") else "unknown"
        rows.append({"schema_version": SCHEMA, "obs_id": sha(f"{row['cycle_id']}|{row['rev']}|{shown}|{fp}|j{judge}", 14),
                     "cycle_id": row["cycle_id"], "session": row["session"], "rev": row["rev"], "ts": row["ts_start"],
                     "project_hash": row["project_hash"], "code": shown, "fingerprint": fp, "avoidable": av, "source": "llm",
                     "judge": judge, "labeller": {"model": model, "prompt_version": PROMPT_VERSION},
                     "shadow": shown == "novel" or shown not in unlocked, "n": 1, "span_s": None, "tokens_est": None,
                     "evidence": {"from": a, "to": z}, "skill": skill, "novel_hash": novel})
    return sorted(codes), rows, usd, None


def _pick(seed, key, pct):
    return int(hashlib.sha256(f"{seed}|{key}".encode()).hexdigest()[:8], 16) % 100 < pct


def select(ctx, cycles, obs, runs, judge):
    """Judge 1: detector-flagged cycles first, then a seeded sample of the rest. Judge 2: judge-1 positives plus a seeded share of negatives."""
    cfg = ctx.cfg
    cut = ctx.now - dt.timedelta(days=cfg["label_max_age_days"])
    cur = {r["cycle_id"]: r for r in cycles}
    done = {(r["cycle_id"], r["rev"], r["judge"]) for r in runs if r.get("status") == "ok"}
    recent = [r for r in cycles if (parse_ts(r["ts_start"]) or cut) >= cut]
    recent.sort(key=lambda r: r["ts_start"], reverse=True)
    if judge == 1:
        flagged = {o["cycle_id"] for o in obs if o["source"] == "detector"}
        todo = [r for r in recent if (r["cycle_id"], r["rev"], 1) not in done]
        a = [r for r in todo if r["cycle_id"] in flagged]
        b = [r for r in todo if r["cycle_id"] not in flagged and _pick(cfg["label_seed"], r["cycle_id"], cfg["label_sample_pct"])]
        return a + b
    j1 = {r["cycle_id"]: r for r in runs if r.get("status") == "ok" and r["judge"] == 1 and cur.get(r["cycle_id"], {}).get("rev") == r["rev"]}
    out = []
    for cid, r in j1.items():
        if (cid, r["rev"], 2) in done:
            continue
        if r.get("codes") or _pick(cfg["label_seed"], "j2|" + cid, cfg["second_pass_neg_pct"]):
            out.append(cur[cid])
    out.sort(key=lambda r: r["ts_start"], reverse=True)
    return out


def update_kappa(ctx, cycles):
    """Cohen's kappa per code over cycles labelled by both judges; unlock a code at kappa >= kappa_min over >= kappa_min_n cycles."""
    cfg = ctx.cfg
    cur = {r["cycle_id"]: r["rev"] for r in cycles}
    j = {1: {}, 2: {}}
    for r in read_jsonl(ctx.p("llm_runs.jsonl")):
        if r.get("status") == "ok" and r.get("judge") in (1, 2) and cur.get(r["cycle_id"]) == r["rev"]:
            j[r["judge"]][r["cycle_id"]] = set(r.get("codes") or [])
    both = sorted(set(j[1]) & set(j[2]))
    stats, unlocked = {}, []
    for code in LABEL_CODES:
        a, b = [code in j[1][c] for c in both], [code in j[2][c] for c in both]
        k = kappa(a, b)
        stats[code] = {"kappa": None if k is None else round(k, 3), "n": len(both), "pos1": sum(a), "pos2": sum(b)}
        if k is not None and len(both) >= cfg["kappa_min_n"] and k >= cfg["kappa_min"]:
            unlocked.append(code)
    return stats, unlocked, len(both)


def pending(ctx, cycles, obs):
    """Cycles the labeller would still pick: {"j1": first-judge backlog, "j2": second-judge backlog}. Labels persist per cycle as they complete,
    so this shrinks across runs when the model layer stops early."""
    runs = read_jsonl(ctx.p("llm_runs.jsonl"))
    return {"j1": len(select(ctx, cycles, obs, runs, 1)), "j2": len(select(ctx, cycles, obs, runs, 2))}


def run_labeller(ctx, cycles, obs, reg, max_calls=None):
    """Judge-1 then judge-2 passes under the daily cap. Returns {calls, usd, errors, labelled}. Skips silently when budget is out."""
    st = {"calls": 0, "usd": 0.0, "errors": 0, "labelled": 0, "stopped": None}
    descs = _descs(reg)
    for judge, model in ((1, ctx.cfg["label_model"]), (2, ctx.cfg["label_model2"])):
        runs = read_jsonl(ctx.p("llm_runs.jsonl"))
        for row in select(ctx, cycles, obs, runs, judge):
            if max_calls is not None and st["calls"] >= max_calls:
                st["stopped"] = "max_calls"
                return st
            if not call_window(ctx, "label")[0]:  # out of model-layer time: a normal stop, the unlabelled cycles stay pending for the next run
                st["stopped"] = "time"
                return st
            codes, rows, usd, err = label_cycle(ctx, row, reg, model, judge, descs)
            st["usd"] += usd
            if err and err.startswith("budget"):
                st["stopped"] = err
                return st
            if err == "time" or (err == "timeout" and not call_window(ctx, "label")[0]):  # refused, or cut short by the time box: no row, stays pending
                st["stopped"] = "time"
                return st
            st["calls"] += 1
            run = {"schema_version": SCHEMA, "ts": iso(ctx.now), "cycle_id": row["cycle_id"], "rev": row["rev"], "judge": judge, "model": model,
                   "prompt_version": PROMPT_VERSION, "codes": codes or [], "usd": round(usd, 5), "status": "ok" if not err else "error"}
            if err:
                append_rows(ctx, "llm_runs", [run])
                st["errors"] += 1
                continue
            # observations first, the llm_runs row (the "done" marker select() reads) last: a deadline between the two leaves a cycle that is
            # simply labelled again next run (obs_id is deterministic, current_obs dedupes), never one marked done without its labels
            append_rows(ctx, "observations", rows)
            append_rows(ctx, "llm_runs", [run])
            st["labelled"] += 1
    return st


# ---- drafter -------------------------------------------------------------------------------------------------
DRAFT_PROMPT = """You draft ONE minimal fix for a recurring inefficiency in a coding-assistant harness. A script measured it; you do not re-judge it.
Numbers: {numbers}
Pre-registered metric: {metric}
Redacted excerpts at the evidence pointers (tool names, errors, sizes; owner text redacted):
{excerpts}
Climb this ladder and STOP at the lowest rung that solves it: delete_or_simplify, rule_line, script_or_hook_or_test, patch_existing_skill, new_skill.
Reply with ONLY JSON: {{"rung":"<one rung>","why_lower_rungs":"why each lower rung does not solve it (empty only for delete_or_simplify)",
"target_file":"<path of the file to change or create>","change":<the exact text to add or replace, at most 25 lines; for new_skill an object
{{"name":..., "description": at most 200 chars with trigger phrases first, "body": at most 120 lines}}>,"expected_effect":"...","rollback":"..."}}
"""


def excerpts(ctx, evidence, cap=6000):
    out, total = [], 0
    for e in evidence[:5]:
        p = locate(ctx, e["session"], e.get("agent"))
        if not p:
            continue
        lines = []
        for ln, o in read_range(p, e["from"], min(e["to"], e["from"] + 14)):
            c = (o.get("message") or {}).get("content")
            if o.get("type") == "assistant" and isinstance(c, list):
                for b in c:
                    if isinstance(b, dict) and b.get("type") == "tool_use":
                        lines.append(f"L{ln} call {b.get('name')} {json.dumps(b.get('input'), default=str)[:200]}")
            elif o.get("type") == "user" and isinstance(c, list):
                for b in c:
                    if isinstance(b, dict) and b.get("type") == "tool_result":
                        lines.append(f"L{ln} result {'ERR' if b.get('is_error') else 'ok'} {str(b.get('content'))[:200]}")
            elif o.get("type") == "user":
                lines.append(f"L{ln} owner {str(c)[:200]}")
        txt = redact("\n".join(lines))
        total += len(txt)
        if total > cap:
            break
        out.append(f"-- pointer L{e['from']}-{e['to']}\n{txt}")
    return "\n".join(out) or "(no excerpt available)"


def validate_draft(d, cfg=None):
    """Returns the cleaned draft or None (the proposal then stays needs_draft). Enforces the rung list, the 25-line / 2000-char
    limit on `change` (new_skill: 200-char description, 120-line body), required fields, and rejects any email address or credential
    pattern. Every free-text field is passed through the shared redactor and capped (300 chars; `change` as above)."""
    cfg = {**DEFAULTS, **(cfg or {})}
    cap = cfg["free_text_max"]
    if not isinstance(d, dict) or d.get("rung") not in RUNGS:
        return None
    for k in ("target_file", "expected_effect", "rollback"):
        if not isinstance(d.get(k), str) or not d[k].strip():
            return None
    ch = d.get("change")
    if d["rung"] == "new_skill":
        if not (isinstance(ch, dict) and all(isinstance(ch.get(k), str) and ch[k].strip() for k in ("name", "description", "body"))):
            return None
        if len(ch["description"]) > 200 or ch["body"].count("\n") + 1 > 120 or len(ch["body"]) > 6000:
            return None
    else:
        if not isinstance(ch, str) or not ch.strip() or ch.count("\n") + 1 > cfg["draft_change_max_lines"] or len(ch) > cfg["draft_change_max_chars"]:
            return None
    if d["rung"] != "delete_or_simplify" and not (isinstance(d.get("why_lower_rungs"), str) and d["why_lower_rungs"].strip()):
        return None
    texts = [d[k] for k in ("target_file", "expected_effect", "rollback")] + [d.get("why_lower_rungs") or ""]
    texts += list(ch.values()) if isinstance(ch, dict) else [ch]
    if any(dirty(t) for t in texts):
        return None
    out = {k: clean_text(d[k], cap) for k in ("target_file", "expected_effect", "rollback")}
    out["why_lower_rungs"] = clean_text(d.get("why_lower_rungs") or "", cap)
    out["rung"] = d["rung"]
    if isinstance(ch, dict):
        out["change"] = {"name": safe_name(ch["name"]), "description": clean_text(ch["description"], 200),
                         "body": _redact_keep_lines(ch["body"])}
    else:
        out["change"] = _redact_keep_lines(ch)
    return out


def _redact_keep_lines(text):
    """Redact line by line so the line structure of a code/text change survives (clean_text would join the lines)."""
    return "\n".join(clean_text(line, 400) if line.strip() else "" for line in text.split("\n"))


def run_drafter(ctx, max_calls=None):
    """At most `drafter_calls_per_night` calls per day (ledger-based). The proposal stays needs_draft on any failure."""
    cfg, b = ctx.cfg, (ctx.budget or Budget())
    todo = sorted((p for p in gates.load_proposals(ctx).values() if p["needs_draft"] and p["state"] == "pending"), key=lambda p: p["created"])
    made = 0
    ctx.draft_stopped = None
    for p in todo:
        if b.calls("auditor-draft") + made >= cfg["drafter_calls_per_night"] or (max_calls is not None and made >= max_calls):
            break
        if not call_window(ctx, "draft")[0]:
            ctx.draft_stopped = "time"
            break
        prompt = DRAFT_PROMPT.format(numbers=json.dumps({k: v for k, v in (p["numbers"] or {}).items() if k != "project_hashes"}),
                                     metric=json.dumps(p["metric"]), excerpts=excerpts(ctx, p["evidence"]))
        text, usd, err = call_model(ctx, prompt, cfg["draft_model"], "auditor-draft", cfg["drafter_usd_per_call"])
        if err == "time" or (err == "timeout" and not call_window(ctx, "draft")[0]):  # out of time: the proposal stays needs_draft, no note
            ctx.draft_stopped = "time"
            break
        made += 1
        d = validate_draft(parse_json(text)) if not err else None
        if not d:
            p["note"] = clean_text("draft failed: " + (err or "invalid reply"), 120)
            gates.save_proposal(ctx, p)
            continue
        d.update(model=cfg["draft_model"], ts=iso(ctx.now))
        p["draft"], p["needs_draft"], p["rec"], p["note"] = d, False, d["rung"], None
        p["history"].append({"ts": iso(ctx.now), "state": p["state"], "note": "draft attached"})
        gates.save_proposal(ctx, p)
    return made
