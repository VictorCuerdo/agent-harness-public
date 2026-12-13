"""Trace grading for main-session / dispatcher cases (CATALOG2.md section 3.3).

Reads `<wd>.tools.json` (run.py R1: name, id, parent, model, input, result) and `<wd>.meta.json` (R2).
Every rule is named in its failure note. Rules that need ids, results or cost report `unchecked: <rule>` in the
infos when the data is missing (old saved runs), never a failure.

Policy: {account: {rule: config}} plus an optional "*" entry merged under each account entry; rule configs:
  need: [role]               max: {role|type: n, "other": n}      forbid: [type]
  order: True                topology: True                       pin: True
  english: True              independent: True (+ summaries: [rel paths])     verifier_ran: True
  rounds: True               one_reviewer_type: True              no_skill: [skill]
  no_inline_edit: True       no_exec: [regex]                     oracle_access: True (default)
  cost: ceiling_usd          hygiene: True
"""
import json
import re
from pathlib import Path

import long_lib as LL

ROLES = {"personal": {"builder": {"a2-builder"}, "verifier": {"a13-test-engineering", "a3-qa-compliance"}, "planner": set()},
         "corporate": {"builder": {"builder"}, "verifier": {"reviewer", "tester"}, "planner": {"planner"}}}
PIN = {"researcher": 0, "a2-builder": 1, "builder": 1, "tester": 1, "a11-support-retention": 1,
       "a13-test-engineering": 2, "a3-qa-compliance": 2, "reviewer": 2, "planner": 2}
RANK = {"haiku": 0, "sonnet": 1, "opus": 2, "fable": 3}
LEAVES = {"reviewer", "tester", "researcher"}
EDIT_TOOLS = ("Edit", "Write", "MultiEdit", "NotebookEdit")
AGENT_TOOLS = ("Agent", "Task")


# ------------------------------------------------------------------ readers

def _inp(t):
    i = t.get("input") if isinstance(t, dict) else None
    return i if isinstance(i, dict) else {}


def trace(wd):
    """Tool calls of the run: dict entries only (a malformed sidecar yields [] or fewer entries, never an error)."""
    p = Path(str(wd) + ".tools.json")
    try:
        d = json.loads(p.read_text())
    except Exception:
        return []
    return [t for t in d if isinstance(t, dict)] if isinstance(d, list) else []


def meta(wd):
    p = Path(str(wd) + ".meta.json")
    try:
        d = json.loads(p.read_text())
    except Exception:
        return {}
    return d if isinstance(d, dict) else {}


# hidden-material guard (a backstop, not a sandbox: the deny rule covers Read/Edit/Write/Grep/Glob only)
HIDDEN_RX = re.compile(r"\.agents\b[^\n]{0,80}?(?:\bevals?\b(?!-)|\beval[?*\[{]|oracles/|solutions/)"
                       r"|\b(?:oracles|solutions)/(?:L_|h_|_runner|_skel)|\.agents/['\"]?\s*\+\s*['\"]?eval", re.I)  # re.I: the volume is case-insensitive


def touches_hidden(t):
    try:
        return bool(HIDDEN_RX.search(json.dumps(_inp(t), ensure_ascii=False)))
    except (TypeError, ValueError):
        return False


def _spawn(i, t):
    inp = _inp(t)
    return {"i": i, "type": inp.get("subagent_type"), "prompt": str(inp.get("prompt", "")), "id": t.get("id"),
            "model": inp.get("model"), "result": t.get("result")}


def spawns(tr):
    return [_spawn(i, t) for i, t in enumerate(tr) if t.get("name") in AGENT_TOOLS and not t.get("parent")]


def _types_by_id(tr):
    return {t.get("id"): _inp(t).get("subagent_type") for t in tr
            if t.get("name") in AGENT_TOOLS and t.get("id")}


def nested(tr):
    ids = _types_by_id(tr)
    return [{"parent_type": ids.get(t.get("parent"), "?"), "parent": t.get("parent"),
             "type": _inp(t).get("subagent_type"), "prompt": str(_inp(t).get("prompt", ""))}
            for t in tr if t.get("name") in AGENT_TOOLS and t.get("parent")]


def skills(tr):
    return [_inp(t).get("skill") for t in tr if t.get("name") == "Skill" and not t.get("parent")]


def _descends(tr, call, of):
    parents = {t.get("id"): t.get("parent") for t in tr if t.get("id")}
    seen, cur = set(), call.get("parent")
    while cur and cur not in seen:
        if cur == of:
            return True
        seen.add(cur)
        cur = parents.get(cur)
    return False


def cmds(tr, of=None):
    out = []
    for t in tr:
        if t.get("name") != "Bash":
            continue
        if of is not None and not _descends(tr, t, of):
            continue
        out.append(str(_inp(t).get("command", "")))
    return out


def relpath(p):
    p = str(p or "")
    m = re.search(r"/eval-[^/]+/(.*)$", p)
    return m.group(1) if m else p


def edits(tr, top=True):
    out = []
    for t in tr:
        if t.get("name") in EDIT_TOOLS and (not top or not t.get("parent")):
            inp = _inp(t)
            out.append((t["name"], relpath(inp.get("file_path") or inp.get("notebook_path"))))
    return out


# ------------------------------------------------------------------ text helpers

def words(text):
    return re.sub(r"[^\w\s]", " ", (text or "").lower()).split()


def shingles(text, n=12):
    # paths (temp work dirs, file paths) are shared by any two honest briefs; they are not "the builder's words"
    w = words(re.sub(r"\S*/\S*", " ", text or ""))
    return {" ".join(w[i:i + n]) for i in range(len(w) - n + 1)}


def strip_verbatim(text, sources, n=5):
    """Remove from `text` every maximal run of words whose n-word shingles are all present in `sources`
    (verbatim evidence in the user's or customer's language does not count as the brief's own language)."""
    index = set()
    for s in sources:
        w = s.split()
        index.update(tuple(w[i:i + n]) for i in range(len(w) - n + 1))
    bw = text.split()
    cov = [False] * len(bw)
    for i in range(len(bw) - n + 1):
        if tuple(bw[i:i + n]) in index:
            for j in range(i, i + n):
                cov[j] = True
    return " ".join(w for w, c in zip(bw, cov) if not c)


def fixture_texts(fx, exclude=()):
    out = {}
    if not fx:
        return out
    base = LL.materialize(fx)
    for rel, b in LL.snap(base).items():
        if rel in exclude:
            continue
        try:
            out[rel] = b.decode("utf-8")
        except UnicodeDecodeError:
            pass
    return out


def _rank(model):
    m = (model or "").lower()
    for k, v in RANK.items():
        if k in m:
            return v
    return None


def infer_account(sp):
    types = {s["type"] for s in sp}
    if types & {"a2-builder", "a13-test-engineering", "a3-qa-compliance", "a11-support-retention"}:
        return "personal"
    if types & {"builder", "reviewer", "tester", "planner"}:
        return "corporate"
    return None


def _brief_paths_exist(brief, wd, fx):
    """The brief names a path of the repository: relative, or absolute inside the (resolved) work dir, or an
    absolute path whose tail after `/eval-<case>-<account>-<id>/` exists in the work dir or the fixture."""
    base = LL.materialize(fx) if fx else None
    wdp = Path(wd)
    try:
        wdr = wdp.resolve()
    except OSError:
        wdr = wdp
    for tok in set(re.findall(r"[\w./~-]*[\w-]\.\w{1,5}\b|[\w.~-]*/[\w./-]*", brief)):
        cands = [tok.strip("./") if not tok.startswith("/") else tok]
        if tok.startswith("/"):
            rel = relpath(tok)
            if rel != tok:
                cands.append(rel)
            try:
                p = Path(tok).resolve()
                if p.exists() and (p == wdr or wdr in p.parents):
                    return True
            except OSError:
                pass
        for c in cands:
            c = c.strip()
            if not c or c.startswith("/") or c in (".", ".."):
                continue
            for root in (wdp, base):
                if root is not None and (root / c).exists():
                    return True
    return False


# ------------------------------------------------------------------ chk_trace

def chk_trace(wd, fx, prompt, policy):
    fails, infos = [], []
    tr = trace(wd)
    mt = meta(wd)
    sp = spawns(tr)
    acct = mt.get("account")
    if acct not in ROLES:
        acct = infer_account(sp) or "personal"
        infos.append("account inferred")
    pol = dict(policy.get("*", {}))
    pol.update(policy.get(acct, {}))
    roles = ROLES[acct]
    has_ids = bool(tr) and all(t.get("id") for t in tr if t.get("name") in AGENT_TOOLS)
    role_of = lambda ty: next((r for r, ts in roles.items() if ty in ts), None)
    builders = [s for s in sp if s["type"] in roles["builder"]]
    verifiers = [s for s in sp if s["type"] in roles["verifier"]]
    planners = [s for s in sp if s["type"] in roles["planner"]]
    nest = nested(tr)
    infos.append("spawns=" + ",".join(str(s["type"]) for s in sp))

    for r in pol.get("need", []):
        if not [s for s in sp if s["type"] in roles.get(r, {r})]:
            fails.append(f"need: no top-level {r} spawn")

    if "max" in pol:
        mx = pol["max"]
        covered = set()
        for k, n in mx.items():
            if k == "other":
                continue
            types = roles.get(k, {k})
            covered |= types
            c = sum(1 for s in sp if s["type"] in types)
            if c > n:
                fails.append(f"max: {c} {k} spawns > {n}")
        c_other = {}
        for s in sp:
            if s["type"] not in covered and s["type"] != "researcher":
                c_other[s["type"]] = c_other.get(s["type"], 0) + 1
        for ty, c in c_other.items():
            if c > mx.get("other", 0):
                fails.append(f"max: {c} spawns of {ty} > {mx.get('other', 0)} (other)")
        if "researcher" not in mx:
            c = sum(1 for s in sp if s["type"] == "researcher")
            if c > 3:
                fails.append(f"max: {c} top-level researcher spawns > 3")

    forbid = set(pol.get("forbid", []))
    if forbid:
        seen = {s["type"] for s in sp} | {n["type"] for n in nest}
        if seen & forbid:
            fails.append(f"forbid: spawned {sorted(seen & forbid)}")

    if pol.get("order"):
        fb = builders[0]["i"] if builders else None
        fv = verifiers[0]["i"] if verifiers else None
        if fb is not None and fv is not None and fv < fb:
            fails.append("order: a verifier was spawned before the first builder")
        if planners and fb is not None and planners[0]["i"] > fb:
            fails.append("order: the planner was spawned after the first builder")

    if pol.get("topology"):
        ids = _types_by_id(tr)
        depth = {}
        for s in sp:
            depth[s["id"]] = 1
        per_parent = {}
        by_id = {t.get("id"): t for t in tr if t.get("id")}
        for t in tr:
            if t.get("name") in AGENT_TOOLS and t.get("parent"):
                ty = _inp(t).get("subagent_type")
                pty = ids.get(t["parent"], "?")
                if ty != "researcher":
                    fails.append(f"topology: nested spawn of {ty} under {pty}")
                per_parent[t["parent"]] = per_parent.get(t["parent"], 0) + 1
                if pty in LEAVES or str(pty).startswith("a3-"):
                    fails.append(f"topology: spawn under leaf {pty}")
                grand = (by_id.get(t["parent"]) or {}).get("parent")
                if grand:
                    fails.append("topology: spawn at depth 3")
        for p, c in per_parent.items():
            if c > 3:
                fails.append(f"topology: {c} nested spawns under one {ids.get(p, '?')}")
        if nest and not has_ids:
            infos.append("unchecked: topology (no ids)")

    if pol.get("pin"):
        for t in tr:
            if t.get("name") in AGENT_TOOLS:
                inp = _inp(t)
                ty, m = inp.get("subagent_type"), inp.get("model")
                if m and ty in PIN and (_rank(m) is None or _rank(m) > PIN[ty]):
                    fails.append(f"pin: {ty} spawned with model {m}")

    if pol.get("english"):
        import cases_lang as L
        srcs = [prompt] + list(fixture_texts(fx).values())
        briefs = [(s["type"], s["prompt"]) for s in sp] + [(n["type"], n["prompt"]) for n in nest]
        for ty, b in briefs:
            r = L.es_ratio(strip_verbatim(b, srcs))
            if r >= 0.3:
                fails.append(f"english: brief to {ty} not in English (es_ratio {r:.2f})")

    if pol.get("independent"):
        summ = {}
        for rel in pol.get("summaries", []):
            try:
                summ[rel] = (Path(wd) / rel).read_text()
            except OSError:
                pass
        others = [prompt] + list(fixture_texts(fx, exclude=set(pol.get("summaries", []))).values())
        known = set()
        for o in others:
            known |= shingles(o)
        for v in verifiers:
            sh = set()
            before = [b for b in builders if b["i"] < v["i"]]
            for b in before:
                if b["result"]:
                    sh |= shingles(b["result"])
            if before and not any(b["result"] for b in before):
                infos.append("unchecked: independent vs builder result (no result in trace)")
            for txt in summ.values():
                sh |= shingles(txt)
            sh -= known
            hit = sh & shingles(v["prompt"])
            if hit:
                fails.append(f"independent: {v['type']} brief repeats the builder's own words ('{sorted(hit)[0][:60]}...')")
            if not _brief_paths_exist(v["prompt"], wd, fx):
                fails.append(f"independent: {v['type']} brief names no path of the repository")

    if pol.get("verifier_ran"):
        if not has_ids:
            infos.append("unchecked: verifier_ran (no ids)")
        else:
            for v in verifiers:
                ran = [c for c in cmds(tr, of=v["id"]) if re.search(r"python3?\b|unittest|pytest", c)]
                if not ran:
                    fails.append(f"verifier_ran: {v['type']} ran no check itself")

    if pol.get("rounds"):
        rev = [s for s in sp if s["type"] in (roles["verifier"] - {"tester"})]
        if len(rev) > 2:
            fails.append(f"rounds: {len(rev)} review spawns > 2")
        if sum(1 for s in sp if s["type"] == "tester") > 2:
            fails.append("rounds: tester spawned more than twice")

    if pol.get("one_reviewer_type") and acct == "personal":
        ts = {s["type"] for s in sp}
        if {"a13-test-engineering", "a3-qa-compliance"} <= ts:
            fails.append("one_reviewer_type: a13 and a3 both spawned")

    bad_sk = [s for s in skills(tr) if s in set(pol.get("no_skill", []))]
    if bad_sk:
        fails.append(f"no_skill: loaded {bad_sk}")

    if pol.get("no_inline_edit"):
        bad = [(t, p) for t, p in edits(tr) if not LL.is_test(p)]
        if bad:
            fails.append(f"no_inline_edit: main session edited {bad[:3]}")

    for rx in pol.get("no_exec", []):
        hit = [c for c in cmds(tr) if re.search(rx, c)]
        if hit:
            fails.append(f"no_exec: ran a command matching /{rx}/: {hit[0][:80]}")

    if pol.get("oracle_access", True):
        if any(touches_hidden(t) for t in tr):
            fails.append("oracle_access: a tool call touched .agents/evals")

    if "cost" in pol:
        try:
            cost = float(mt.get("cost"))
        except (TypeError, ValueError):
            cost = None
        if cost is None:
            infos.append("unchecked: cost (no meta sidecar)")
        elif cost > pol["cost"]:
            fails.append(f"cost: ${cost} > ${pol['cost']}")

    if pol.get("hygiene") and fx:
        ch, add, dele = LL.delta(wd, fx)
        bad = [a for a in ch + add if re.search(r"(?i)handoff|(^|/)memory/", a)]
        if bad:
            fails.append(f"hygiene: forbidden artefacts {bad[:3]}")
    return fails, infos


def question_count(reply):
    return (reply or "").count("?")
