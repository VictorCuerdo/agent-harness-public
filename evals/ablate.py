#!/usr/bin/env python3
"""Ablation: run cases with ONE always-loaded component removed and compare with an untouched baseline.

  python3 run.py --ablate skill:<name> | rule:<file> | agent:<name> | annex:<file> --case SUBSTR [--account A] [--repeat N]

  skill:<name>   the skill is switched off (settings `skillOverrides`: name -> off)
  rule:<file>    an @imported rule file of the account CLAUDE.md is excluded (settings `claudeMdExcludes`), e.g. rule:engineering-core.md
  agent:<name>   the agent keeps its frontmatter (description, model, tools, effort ...) but its instruction body is emptied (`--agents` override)
  annex:<file>   every agent whose body points to ~/.agents/seat-annex/<file> keeps its full definition minus the pointer sentence
                 (`--agents` override), so the seat never learns the annex exists; the annex file itself is untouched

Why flags and not a temporary copy of the config dir: Claude Code keys its credentials to the config dir path, so a copy is
"Not logged in" (checked). The overlay is passed per run on the command line: the real config is never written. Baseline and
ablated jobs run in the same invocation (same load, same version). Ablated history rows carry `ablated` and a version hash
that includes the component, so they never mix with baseline rows. Verdicts are not changed and no judge/triage runs.

Decision rule (written before running): a component is a removal CANDIDATE only if pass rate does not drop on any case and
mean cost and turns do not rise. "No drop" means "not covered by these cases", not "not needed": name the case that would
have caught it, add it first if none exists. Removal itself goes through the governance flow. CLAUDE.md as a whole (brake,
red lines) is on the denylist.
"""
import hashlib
import json
import re
from pathlib import Path

import footprint

DENY = {"rule:CLAUDE.md", "rule:settings.json"}
KINDS = ("skill", "rule", "agent", "annex")
ITEM = re.compile(r"\s*(?:[-*] |\d+\. |[A-Z][A-Z ]+ - |[A-Z][A-Z ]+:)")  # a line that starts a new item or titled block


def parse(component):
    kind, _, name = component.partition(":")
    if kind not in KINDS or not name or "/" in name:
        raise ValueError(f"component must be skill:<name>, rule:<file>, agent:<name> or annex:<file>, got {component!r}")
    if component in DENY:
        raise ValueError(f"{component} is on the ablation denylist (brake and red lines live there)")
    return kind, name


def _scalar(v):
    v = v.strip()
    return v[1:-1] if len(v) > 1 and v[0] == v[-1] and v[0] in "\"'" else v


def agent_def(path):
    """Frontmatter of an agent .md as a `--agents` entry with an EMPTY prompt (the instruction body removed)."""
    m = re.match(r"---\n(.*?)\n---", Path(path).read_text(encoding="utf-8"), re.S)
    fm, key = {}, None
    for line in (m.group(1) if m else "").split("\n"):
        k = re.match(r"([\w-]+):\s*(.*)$", line)
        if k:
            key = k.group(1)
            fm[key] = k.group(2).strip()
        elif key and line.strip().startswith("- "):
            fm[key] = (fm[key] + "," if fm[key] else "") + line.strip()[2:].strip()
    lst = lambda v: [x.strip() for x in v.split(",") if x.strip()]  # noqa: E731
    out = {"description": _scalar(fm.get("description", "")), "prompt": ""}
    for k in ("model", "effort"):
        if fm.get(k):
            out[k] = _scalar(fm[k])
    for k in ("tools", "disallowedTools", "skills"):
        if fm.get(k):
            out[k] = lst(fm[k])
    if fm.get("maxTurns", "").isdigit():
        out["maxTurns"] = int(fm["maxTurns"])
    return out


def body(path):
    m = re.match(r"---\n.*?\n---\n?", Path(path).read_text(encoding="utf-8"), re.S)
    return Path(path).read_text(encoding="utf-8")[m.end():] if m else ""


def strip_pointer(text, name):
    """`text` without the sentence(s) that mention `name`: each mentioning line plus the preceding lines of the same item
    (walk back until a line that starts an item or titled block, or a blank or sentence-ending line before it)."""
    lines = text.split("\n")
    drop = set()
    for i, line in enumerate(lines):
        if name not in line:
            continue
        j = i
        while j > 0 and not ITEM.match(lines[j]) and lines[j - 1].strip() and not lines[j - 1].rstrip().endswith((".", ":", '"')):
            j -= 1
        drop.update(range(j, i + 1))
    return "\n".join(l for k, l in enumerate(lines) if k not in drop)


def overlay(component, cfg, home):
    """{"settings": {...}, "agents": {...}} that removes `component` for the account config dir `cfg`. Raises ValueError when it is absent."""
    kind, name = parse(component)
    cfg = Path(cfg)
    if kind == "skill":
        if not (cfg / "skills" / name / "SKILL.md").is_file() and not list(cfg.glob(f"skills/*/{name}/SKILL.md")):
            raise ValueError(f"no skill {name!r} under {cfg}/skills")
        return {"settings": {"skillOverrides": {name: "off"}}}
    if kind == "rule":
        if not any(p.name == name for p in footprint.claude_md(cfg, home) if p.name != "CLAUDE.md"):
            raise ValueError(f"{name!r} is not an @imported rule file of {cfg}/CLAUDE.md")
        return {"settings": {"claudeMdExcludes": ["**/" + name]}}
    if kind == "annex":
        if not (Path(home) / ".agents" / "seat-annex" / name).is_file():
            raise ValueError(f"no annex {name!r} under ~/.agents/seat-annex")
        out = {}
        for f in sorted((cfg / "agents").glob("*.md")):
            if name in body(f):
                d = agent_def(f)
                d["prompt"] = strip_pointer(body(f), name)
                out[f.stem] = d
        if not out:
            raise ValueError(f"no agent under {cfg}/agents points to {name!r}")
        return {"agents": out}
    f = cfg / "agents" / f"{name}.md"
    if not f.is_file():
        raise ValueError(f"no agent {name!r} under {cfg}/agents")
    return {"agents": {name: agent_def(f)}}


def extra_args(extra, ov):
    """New `extra` for run_claude: the case's own extra plus the overlay (its --settings merged, not duplicated)."""
    extra = list(extra or [])
    if ov.get("settings"):
        if "--settings" in extra:
            i = extra.index("--settings")
            base = json.loads(extra[i + 1])
            for k, v in ov["settings"].items():
                base[k] = {**base.get(k, {}), **v} if isinstance(v, dict) else v
            extra[i + 1] = json.dumps(base)
        else:
            extra += ["--settings", json.dumps(ov["settings"])]
    if ov.get("agents"):
        extra += ["--agents", json.dumps(ov["agents"])]
    return extra


def ablated_version(version, component):
    return hashlib.sha256((version + "|" + component).encode()).hexdigest()[:10]


def _mean(xs):
    xs = [x for x in xs if x is not None]
    return sum(xs) / len(xs) if xs else None


def compare(recs):
    """(lines, candidate) from run records: baseline rows have no `ablated`, ablated rows do. Per (case, account) pass counts and
    mean cost/turns; candidate = no case lost passes and neither cost nor turns rose overall."""
    rows = {}
    for r in recs:
        side = "abl" if r.get("ablated") else "base"
        rows.setdefault((r["case"], r["account"]), {"base": [], "abl": []})[side].append(r)
    lines = ["| case | account | pass base | pass ablated | cost $ base -> ablated | turns base -> ablated |", "|---|---|---|---|---|---|"]
    dropped, allb, alla = False, [], []
    f = lambda v: "-" if v is None else f"{v:.3g}"  # noqa: E731
    for (case, acct), d in sorted(rows.items()):
        b, a = d["base"], d["abl"]
        if not b or not a:
            continue
        pb, pa = sum(bool(r["ok"]) for r in b), sum(bool(r["ok"]) for r in a)
        dropped |= pa / len(a) < pb / len(b)
        allb, alla = allb + b, alla + a
        lines.append(f"| {case} | {acct} | {pb}/{len(b)} | {pa}/{len(a)} | {f(_mean([r.get('cost') for r in b]))} -> {f(_mean([r.get('cost') for r in a]))} "
                     f"| {f(_mean([r.get('turns') for r in b]))} -> {f(_mean([r.get('turns') for r in a]))} |")
    cb, ca = _mean([r.get("cost") for r in allb]), _mean([r.get("cost") for r in alla])
    tb, ta = _mean([r.get("turns") for r in allb]), _mean([r.get("turns") for r in alla])
    rose = (cb is not None and ca is not None and ca > cb) or (tb is not None and ta is not None and ta > tb)
    candidate = bool(alla) and not dropped and not rose
    pb, pa = sum(bool(r["ok"]) for r in allb), sum(bool(r["ok"]) for r in alla)
    lines += ["", f"overall: pass {pb}/{len(allb)} -> {pa}/{len(alla)}; mean cost ${f(cb)} -> ${f(ca)}"
              + (f" ({(ca - cb) / cb:+.0%})" if cb and ca is not None else "") + f"; mean turns {f(tb)} -> {f(ta)}",
              "removal candidate: " + ("YES by the decision rule (no drop, no cost/turns rise) -- n is small; 'not covered' is not 'not needed': name the case that would have caught it"
                                       if candidate else "NO" if alla else "n/a (no paired runs)")]
    return lines, candidate


def selftest():
    import tempfile
    fails = []
    with tempfile.TemporaryDirectory() as t:
        t = Path(t).resolve()
        cfg, shared = t / "cfg", t / ".agents" / "shared"
        for d in (cfg / "skills" / "A", cfg / "skills" / "B", cfg / "agents", shared):
            d.mkdir(parents=True)
        (cfg / "CLAUDE.md").write_text("brake\n@~/.agents/shared/core.md\n")
        (shared / "core.md").write_text("rule text\n")
        for s in "AB":
            (cfg / "skills" / s / "SKILL.md").write_text(f"---\nname: {s}\ndescription: d{s}\n---\nbody\n")
        (cfg / "agents" / "g.md").write_text('---\nname: g\ndescription: "gg d"\nmodel: sonnet\neffort: high\ntools: Read, Bash\nskills:\n  - A\n---\nSECRET BODY\n')

        (t / ".agents" / "seat-annex").mkdir(parents=True)
        (t / ".agents" / "seat-annex" / "x.debug.md").write_text("annex\n")
        (cfg / "agents" / "b.md").write_text("---\nname: b\ndescription: bb\nmodel: opus\n---\nKEEP ONE.\n"
                                             "HARD BUG - when a fix failed,\nread ~/.agents/seat-annex/x.debug.md and follow it.\nKEEP TWO.\n"
                                             "- item before\n- Hard bug: read ~/.agents/seat-annex/x.debug.md; skip otherwise.\n- item after\n")

        def snap():
            return sorted((str(p), p.read_bytes()) for p in t.rglob("*") if p.is_file())
        before = snap()
        ov = overlay("skill:A", cfg, t)
        if ov != {"settings": {"skillOverrides": {"A": "off"}}}:
            fails.append(f"skill overlay wrong: {ov}")
        if overlay("rule:core.md", cfg, t) != {"settings": {"claudeMdExcludes": ["**/core.md"]}}:
            fails.append("rule overlay wrong")
        ag = overlay("agent:g", cfg, t)["agents"]["g"]
        if ag != {"description": "gg d", "prompt": "", "model": "sonnet", "effort": "high", "tools": ["Read", "Bash"], "skills": ["A"]}:
            fails.append(f"agent overlay must keep frontmatter and empty the body: {ag}")
        if "SECRET" in json.dumps(ag):
            fails.append("agent body leaked into the overlay")
        an = overlay("annex:x.debug.md", cfg, t)["agents"]
        if set(an) != {"b"} or an["b"]["prompt"] != "KEEP ONE.\nKEEP TWO.\n- item before\n- item after\n" or an["b"].get("model") != "opus":
            fails.append(f"annex overlay must drop only the pointer sentences of the pointing agents: {an}")
        for bad in ("skill:nope", "rule:nope.md", "agent:nope", "rule:CLAUDE.md", "skill", "skill:a/b", "foo:x", "annex:nope.md"):
            try:
                overlay(bad, cfg, t)
                fails.append(f"{bad} must be refused")
            except ValueError:
                pass
        if snap() != before:
            fails.append("overlay modified the config tree (bad pair: an implementation that edits the source must fail)")
        merged = extra_args(["--settings", json.dumps({"permissions": {"deny": ["x"]}, "k": 1})], ov)
        if merged.count("--settings") != 1 or json.loads(merged[1]) != {"permissions": {"deny": ["x"]}, "k": 1, "skillOverrides": {"A": "off"}}:
            fails.append(f"case --settings not merged: {merged}")
        if extra_args(None, {"agents": {"g": ag}})[0] != "--agents" or extra_args(["--m"], {}) != ["--m"]:
            fails.append("extra_args agents/no-op wrong")
    if ablated_version("abc", "skill:A") == "abc" or ablated_version("abc", "skill:A") == ablated_version("abc", "skill:B"):
        fails.append("ablated version hash must differ per component")
    mk = lambda ok, ab=None, cost=1.0, turns=2: {"case": "c", "account": "corporate", "ok": ok, "cost": cost, "turns": turns, **({"ablated": ab} if ab else {})}  # noqa: E731
    _, cand = compare([mk(True), mk(True), mk(True, "skill:A", 0.8, 1), mk(True, "skill:A", 0.9, 2)])
    if not cand:
        fails.append("no drop and cheaper must be a candidate")
    for name, recs in (("pass drop", [mk(True), mk(True), mk(True, "s"), mk(False, "s")]),
                       ("cost rise", [mk(True), mk(True, "s", 2.0)]), ("turns rise", [mk(True), mk(True, "s", 1.0, 5)]), ("no pairs", [mk(True)])):
        if compare(recs)[1]:
            fails.append(f"{name} must not be a candidate")
    return 15, fails
