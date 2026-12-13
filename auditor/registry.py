"""Self-updating registry of skills and agent definitions. Rediscovered from the roots in config on every run and diffed
against the previous snapshot; nothing about the portfolio (names, counts, owners) is known to the code."""
import datetime as dt
import glob
import hashlib
import math
import os
import re
from pathlib import Path

import guard
from core import SCHEMA, append_rows, expand, iso, read_json, safe_name, write_json

_FM = re.compile(r"\A---\s*\n(.*?)\n---\s*\n?(.*)\Z", re.S)


def parse_frontmatter(text):
    """(fields, body). Minimal YAML subset: `key: value`, quoted values, folded/literal blocks and indented continuations."""
    m = _FM.match(text)
    if not m:
        return {}, text
    fields, key = {}, None
    for line in m.group(1).splitlines():
        if line[:1] in (" ", "\t") and key:
            fields[key] = (fields[key] + " " + line.strip()).strip()
            continue
        k, sep, v = line.partition(":")
        if not sep:
            continue
        key, v = k.strip(), v.strip()
        fields[key] = "" if v in (">", "|", ">-", "|-") else v.strip("\"'")
    return fields, m.group(2)


def _truthy(v):
    return str(v).strip().lower() in ("true", "yes", "1")


def _birth(p):
    st = os.stat(p)
    t = getattr(st, "st_birthtime", None)
    return (t, "birthtime") if t else (st.st_mtime, "mtime")


def read_skill(d, path_kind, state, kind, now):
    f = Path(d) / "SKILL.md"
    try:
        raw = f.read_bytes()
        fm, body = parse_frontmatter(raw.decode("utf8", "replace"))
        born, basis = _birth(f.resolve())
    except OSError:
        return None
    name = safe_name(fm.get("name") or Path(d).name)  # disk text is data: odd names are normalized, never refused
    desc = fm.get("description", "")
    return {"name": name, "kind": kind, "state": state, "description_chars": len(desc),
            "desc_bytes": len((name + desc).encode()), "body_lines": body.count("\n") + (1 if body and not body.endswith("\n") else 0),
            "hash": hashlib.sha256(raw).hexdigest()[:16], "body_hash": hashlib.sha256(body.strip().encode()).hexdigest()[:16],
            "disable_model_invocation": _truthy(fm.get("disable-model-invocation", "false")),
            "realpath": str(f.resolve()), "birth": iso(dt.datetime.fromtimestamp(born, dt.timezone.utc)),
            "birth_basis": basis}


def walk_skills(root, third_party_dirs, depth=4):
    """Yield (skill dir, under_third_party_dir). Follows symlinks, stops descending at a SKILL.md, cycle-safe."""
    root = expand(root)
    seen = set()

    def rec(d, level, third):
        try:
            rp = d.resolve()
        except OSError:
            return
        if rp in seen or level > depth:
            return
        seen.add(rp)
        if (d / "SKILL.md").is_file():
            yield d, third
            return
        try:
            kids = sorted(k for k in d.iterdir() if k.is_dir() and not k.name.startswith("."))  # .trash etc. are never loaded
        except OSError:
            return
        for k in kids:
            yield from rec(k, level + 1, third or k.name in third_party_dirs or d.name in third_party_dirs)

    if root.is_dir():
        yield from rec(root, 0, False)


def recent_cwds(ctx, days):
    """Distinct cwd values in top-level transcripts touched in the last `days` days that still exist (read from the first rows)."""
    root = expand(ctx.cfg["transcript_root"])
    cut = ctx.now.timestamp() - days * 86400
    out = set()
    import fnmatch
    for d in sorted(root.glob("*")) if root.is_dir() else []:
        if any(fnmatch.fnmatch(d.name, g) for g in ctx.cfg["exclude_dir_globs"]):
            continue
        for f in d.glob("*.jsonl"):
            if f.stat().st_mtime < cut:
                continue
            try:
                with open(f, "rb") as fh:
                    for i, line in enumerate(fh):
                        if i > 60:
                            break
                        m = re.search(rb'"cwd":"([^"]+)"', line)
                        if m:
                            out.add(m.group(1).decode("utf8", "replace"))
                            break
            except OSError:
                pass
    return sorted(c for c in out if Path(c).is_dir())


def discover_skills(ctx):
    """{key: entry} for every skill under the configured roots plus <cwd>/.claude/skills of recent working directories."""
    cfg, found, real = ctx.cfg, {}, {}
    roots = [(r["path"], r.get("state", "active"), r.get("kind", "first_party"), bool(r.get("skip_third_party"))) for r in cfg["skill_roots"]]
    for c in recent_cwds(ctx, cfg["project_skill_days"]):
        roots.append((str(Path(c) / ".claude" / "skills"), "active", "project", False))
    for path, state, kind, skip_third in roots:
        for d, third in walk_skills(path, cfg["third_party_dirs"]):
            if third and skip_third:  # e.g. another account's synced copies of third-party skills
                continue
            rp = d.resolve()
            if rp in real:
                continue
            e = read_skill(d, None, state, "third_party" if third and kind == "first_party" else kind, ctx.now)
            if not e:
                continue
            key = e["name"]
            if key in found:
                if state == "parked":  # the same name is already known: a parked copy adds nothing
                    continue
                if found[key]["state"] != "parked":
                    key = f"{key}@{hashlib.sha256(str(rp).encode()).hexdigest()[:6]}"
            real[rp] = key
            e["key"] = key
            found[key] = e
    return found


def compute_refs(ctx, skills):
    """For every active first-party skill: {label: number of files containing its name as a whole token} (counts only; a file
    never counts for its own skill). Sets entry["refs"]. File paths stay on this side: nothing here is written anywhere."""
    if not any(e.get("kind") == "first_party" and e.get("state") == "active" for e in skills.values()):
        return
    files, seen = [], set()
    for r in ctx.cfg["reference_roots"]:
        if r["glob"] == "@active-skills":
            paths = [e["realpath"] for e in skills.values() if e.get("state") == "active" and e.get("realpath")]
        else:
            paths = [os.path.realpath(f) for f in sorted(glob.glob(str(expand(r["glob"]))))]
        for p in paths:
            if (r["label"], p) not in seen:
                seen.add((r["label"], p))
                files.append((r["label"], p))
    texts = {}
    for _, p in files:
        if p not in texts:
            try:
                texts[p] = Path(p).read_text(errors="replace")
            except OSError:
                texts[p] = ""
    for e in skills.values():
        if e.get("kind") != "first_party" or e.get("state") != "active":
            continue
        tok = re.compile(r"(?<![A-Za-z0-9_-])" + re.escape(e["name"]) + r"(?![A-Za-z0-9_-])")
        refs = {}
        for label, p in files:
            if p != e.get("realpath") and e["name"] in texts[p] and tok.search(texts[p]):
                refs[label] = refs.get(label, 0) + 1
        e["refs"] = refs


def discover_agents(ctx):
    out = {}
    for r in ctx.cfg["agent_roots"]:
        for f in sorted(expand(r).glob("*.md")):
            try:
                raw = f.read_bytes()
            except OSError:
                continue
            fm, _ = parse_frontmatter(raw.decode("utf8", "replace"))
            name = safe_name(fm.get("name") or f.stem)
            out[name] = {"name": name, "kind": "agent", "state": "active", "model": safe_name(fm["model"]) if fm.get("model") else "",
                         "hash": hashlib.sha256(raw).hexdigest()[:16]}
    return out


def _ev(ctx, event, entity, e, **kw):
    r = {"schema_version": SCHEMA, "ts": iso(ctx.now), "event": event, "entity": entity, "key": e.get("key", e["name"]),
         "name": e["name"], "kind": e["kind"], "state": e["state"], "hash": e.get("hash"), "desc_chars": e.get("description_chars")}
    r.update(kw)
    return r


def diff(ctx, prev, new, entity, first_run):
    """-> (merged entries with first_seen, events). Rename = same body hash under a new key; parked/unparked = state change."""
    now = iso(ctx.now)
    events, merged = [], {}
    gone = {k: v for k, v in prev.items() if k not in new}
    # project skills whose working directory just aged out of the window are kept while the file still exists
    for k, v in list(gone.items()):
        if v.get("kind") == "project" and v.get("realpath") and Path(v["realpath"]).exists():
            new[k] = dict(v)
            del gone[k]
    added = [k for k in new if k not in prev]
    for k in added:
        for gk, g in list(gone.items()):
            if g.get("body_hash") and g.get("body_hash") == new[k].get("body_hash") and entity == "skill":
                events.append(_ev(ctx, "renamed", entity, new[k], old_name=g["name"], old_hash=g.get("hash")))
                new[k]["first_seen"], new[k]["first_seen_basis"] = g["first_seen"], g.get("first_seen_basis", "observed")
                del gone[gk]
                break
    for k, e in new.items():
        p = prev.get(k)
        e = dict(e)
        if p is None:
            if "first_seen" not in e:
                if first_run and e.get("birth"):
                    e["first_seen"], e["first_seen_basis"] = e["birth"], e.get("birth_basis", "mtime")
                else:
                    e["first_seen"], e["first_seen_basis"] = now, "observed"
                events.append(_ev(ctx, "added", entity, e))
        else:
            e["first_seen"], e["first_seen_basis"] = p["first_seen"], p.get("first_seen_basis", "observed")
            if p.get("state") != e["state"]:
                events.append(_ev(ctx, "parked" if e["state"] == "parked" else "unparked", entity, e, old_hash=p.get("hash")))
            if p.get("hash") != e.get("hash"):
                events.append(_ev(ctx, "changed", entity, e, old_hash=p.get("hash")))
        e["last_seen"] = now
        merged[k] = e
    for g in gone.values():
        events.append(_ev(ctx, "removed", entity, g))
    return merged, events


def refresh(ctx):
    """Run first on every `run`. Returns (registry dict, events, removed skill names). Appends registry_events.jsonl."""
    old = read_json(ctx.p("registry.json"), {"skills": {}, "agents": {}}) or {}
    first_run = not old.get("skills")
    prev_s = {k: v for k, v in (old.get("skills") or {}).items() if v.get("kind") != "external"}
    ext = {k: v for k, v in (old.get("skills") or {}).items() if v.get("kind") == "external"}
    found = discover_skills(ctx)
    compute_refs(ctx, found)
    skills, ev_s = diff(ctx, prev_s, found, "skill", first_run)
    agents, ev_a = diff(ctx, old.get("agents") or {}, discover_agents(ctx), "agent", not old.get("agents"))
    for k in list(ext):  # a name that became a real skill is no longer external
        if k in skills or ext[k]["name"] in {s["name"] for s in skills.values()}:
            del ext[k]
    ctx.lint_error = None
    try:
        import skilllint  # imported here: lint itself uses parse_frontmatter from this module
        skilllint.annotate(skills)  # per-skill lint_fail / lint_warn counts; a lint bug never stops a refresh
    except Exception as e:  # visible, not silent: run_once records it in health.json (lint_error) and `status` shows it
        ctx.lint_error = type(e).__name__
    reg = {"schema_version": SCHEMA, "generated": iso(ctx.now), "skills": {**skills, **ext}, "agents": agents}
    # Event emission is idempotent: validate everything first, persist the snapshot, and only then append the events. A failure
    # can lose events of one night, but it can never leave a snapshot that makes the next run emit the same events again.
    for e in ev_s + ev_a:
        guard.check("registry_events", e)
    write_json(ctx.p("registry.json"), reg, kind="registry")
    append_rows(ctx, "registry_events", ev_s + ev_a)
    removed = [e["name"] for e in ev_s if e["event"] == "removed"]
    set_caps(ctx, skills)
    return reg, ev_s + ev_a, removed


def standing(skills):
    """(count of active first-party skills, name+description bytes of those the model can invoke)."""
    act = [s for s in skills.values() if s["kind"] == "first_party" and s["state"] == "active"]
    return len(act), sum(s["desc_bytes"] for s in act if not s.get("disable_model_invocation"))


def set_caps(ctx, skills):
    """First run: skill_cap = measured count, desc_bytes_cap = measured total + margin. Never overwritten afterwards."""
    n, b = standing(skills)
    changed = False
    if ctx.cfg.get("skill_cap") is None and n:
        ctx.cfg["skill_cap"], changed = n, True
    if ctx.cfg.get("desc_bytes_cap") is None and b:
        ctx.cfg["desc_bytes_cap"], changed = math.ceil(b * (1 + ctx.cfg["desc_bytes_margin_pct"] / 100)), True
    if changed:
        ctx.save_cfg()


def add_externals(ctx, reg, used_names):
    """Skill names seen in transcripts but absent from the registry become kind=external (counted, never proposed for retirement)."""
    known = {s["name"] for s in reg["skills"].values() if s["kind"] != "external"}
    changed = False
    for name, first in used_names.items():
        if name in known:
            continue
        cur = reg["skills"].get(name)
        if not cur:
            reg["skills"][name] = {"name": name, "key": name, "kind": "external", "state": "active", "first_seen": first,
                                   "first_seen_basis": "observed", "last_seen": iso(ctx.now)}
            changed = True
    if changed:
        write_json(ctx.p("registry.json"), reg, kind="registry")
    return reg
