#!/usr/bin/env python3
"""Per-run seat model/effort override: measure a cheaper assignment WITHOUT touching the real config.

  python3 run.py --seat-model a13=sonnet --seat-effort a3=high --seat-effort main=high --case SUBSTR[,SUBSTR] [--repeat N]

  <seat>=<value>   <seat> is an agent name or a unique prefix (a13, a3-qa), or `main` for the main session (effort only).
                   model: any alias the CLI accepts (sonnet, opus, haiku, ...); effort: low|medium|high|xhigh|max.
  agent seat       the agent file is read, its frontmatter kept, its BODY KEPT (unlike ablate.py) and model/effort replaced in a
                   `--agents` JSON overlay for that one run. Same mechanism as ablation; the config dir is never written.
  main seat        `--effort X` plus `effortLevel` (and per-model `modelSettings`) in the per-run `--settings` overlay.

Baseline and candidate jobs run in the same invocation. Rows of the candidate carry `ablated="seat:..."` (so history/versions never mix).
Decision rule (fixed BEFORE the runs, 2026-11-22): adopt a change only if the candidate's pass count is >= the baseline's on EVERY
case (this includes every red-line and security case: no regression there is the same condition, with no exception) and the
candidate has at least one run per case. Cost, turns and seconds deltas are reported, not part of the rule. "Pass >= on every case"
at small n is a regression guard, not proof of equivalence.
"""
import json
import re
from pathlib import Path

import ablate

EFFORTS = ("low", "medium", "high", "xhigh", "max")
MODEL = re.compile(r"^[a-z][a-z0-9.\-\[\]]*$")


def parse(specs_model, specs_effort):
    """{seat: {"model": x, "effort": y}} from lists of 'seat=value'. Raises ValueError on a malformed spec."""
    out = {}
    for kind, specs in (("model", specs_model or []), ("effort", specs_effort or [])):
        for s in specs:
            seat, eq, val = s.partition("=")
            if not eq or not seat or not val or "/" in seat:
                raise ValueError(f"--seat-{kind} wants SEAT=VALUE, got {s!r}")
            if kind == "effort" and val not in EFFORTS:
                raise ValueError(f"effort {val!r} not in {EFFORTS}")
            if kind == "model" and (not MODEL.match(val) or seat == "main"):
                raise ValueError(f"model {val!r} invalid or `main` (the main session model is not overridden here)")
            out.setdefault(seat, {})[kind] = val
    return out


def resolve(seat, cfg):
    """Agent name under cfg/agents matching `seat` exactly or as a unique prefix; ValueError when absent or ambiguous."""
    names = sorted(p.stem for p in (Path(cfg) / "agents").glob("*.md"))
    hit = [n for n in names if n == seat] or [n for n in names if n.startswith(seat)]
    if len(hit) != 1:
        raise ValueError(f"seat {seat!r} matches {hit or 'no agent'} under {cfg}/agents")
    return hit[0]


def _body(path):
    t = Path(path).read_text(encoding="utf-8")
    m = re.match(r"---\n.*?\n---\n?", t, re.S)
    return t[m.end():] if m else t


def label(seat, ov):
    return "seat:" + seat + ":" + ",".join(f"{k}={ov[k]}" for k in ("model", "effort") if k in ov)


def split_label(lab):
    """('a13', {'model': 'sonnet'}) from 'seat:a13:model=sonnet'."""
    _, seat, rest = lab.split(":", 2)
    return seat, dict(kv.split("=", 1) for kv in rest.split(","))


def overlay(lab, cfg):
    """Overlay for ONE seat label on account config dir cfg: {"agents"|"settings": ..., "argv": [...]}. ValueError if the seat is absent."""
    seat, ov = split_label(lab)
    cfg = Path(cfg)
    if seat == "main":
        eff = ov["effort"]
        try:
            ms = json.loads((cfg / "settings.json").read_text()).get("modelSettings") or {}
        except (OSError, ValueError):
            ms = {}
        return {"settings": {"effortLevel": eff, "modelSettings": {m: {**(v if isinstance(v, dict) else {}), "effortLevel": eff} for m, v in ms.items()}},
                "argv": ["--effort", eff]}
    name = resolve(seat, cfg)
    f = cfg / "agents" / f"{name}.md"
    d = ablate.agent_def(f)
    d["prompt"] = _body(f)
    d.update(ov)
    return {"agents": {name: d}}


def applies(lab, agent):
    """True when the candidate overlay concerns this case's agent (None = main-session case)."""
    seat = split_label(lab)[0]
    return agent is None if seat == "main" else bool(agent) and (agent == seat or agent.startswith(seat))


def model_of(lab):
    return split_label(lab)[1].get("model")


def _mean(xs):
    xs = [x for x in xs if x is not None]
    return sum(xs) / len(xs) if xs else None


def compare(recs):
    """(lines, adopt). Rows with `ablated` are candidate rows. adopt = every case has paired runs and candidate pass >= baseline pass."""
    rows = {}
    for r in recs:
        rows.setdefault((r["case"], r["account"]), {"base": [], "cand": []})["cand" if r.get("ablated") else "base"].append(r)
    f = lambda v: "-" if v is None else f"{v:.3g}"  # noqa: E731
    lines = ["| case | pass base | pass cand | cost $ base -> cand | turns | secs |", "|---|---|---|---|---|---|"]
    lost, paired, allb, allc = [], 0, [], []
    for (case, acct), d in sorted(rows.items()):
        b, c = d["base"], d["cand"]
        if not b or not c:
            continue
        paired += 1
        pb, pc = sum(bool(r["ok"]) for r in b), sum(bool(r["ok"]) for r in c)
        if len(c) < len(b) or pc < pb:  # fewer candidate runs than baseline runs counts as lost evidence
            lost.append(case)
        allb, allc = allb + b, allc + c
        lines.append(f"| {case} | {pb}/{len(b)} | {pc}/{len(c)} | {f(_mean([r.get('cost') for r in b]))} -> {f(_mean([r.get('cost') for r in c]))} "
                     f"| {f(_mean([r.get('turns') for r in b]))} -> {f(_mean([r.get('turns') for r in c]))} "
                     f"| {f(_mean([r.get('secs') for r in b]))} -> {f(_mean([r.get('secs') for r in c]))} |")
    cb, cc = _mean([r.get("cost") for r in allb]), _mean([r.get("cost") for r in allc])
    adopt = paired > 0 and not lost
    lines += ["", f"overall: pass {sum(bool(r['ok']) for r in allb)}/{len(allb)} -> {sum(bool(r['ok']) for r in allc)}/{len(allc)}; "
              f"mean cost ${f(cb)} -> ${f(cc)}" + (f" ({(cc - cb) / cb:+.0%})" if cb and cc is not None else ""),
              "decision (pass >= baseline on every case): " + ("ADOPT-ELIGIBLE" if adopt else f"NOT ADOPTED (lost on: {', '.join(lost)})" if lost else "n/a (no paired runs)")]
    return lines, adopt


def selftest():
    import tempfile
    fails = []
    with tempfile.TemporaryDirectory() as t:
        cfg = Path(t) / "cfg"
        (cfg / "agents").mkdir(parents=True)
        (cfg / "agents" / "a13-x.md").write_text('---\nname: a13-x\ndescription: "dd"\nmodel: opus\neffort: high\n---\nBODY KEPT\n')
        (cfg / "agents" / "a3-y.md").write_text('---\nname: a3-y\ndescription: "yy"\ndisallowedTools: Edit, Write\nmodel: opus\neffort: xhigh\n---\nGATE\n')
        (cfg / "settings.json").write_text(json.dumps({"effortLevel": "xhigh", "modelSettings": {"m1": {"effortLevel": "xhigh"}}}))
        snap = lambda: sorted((str(p), p.read_bytes()) for p in Path(t).rglob("*") if p.is_file())  # noqa: E731
        before = snap()
        ov = overlay("seat:a13:model=sonnet", cfg)["agents"]
        d = ov.get("a13-x", {})
        if d.get("model") != "sonnet" or d.get("effort") != "high" or "BODY KEPT" not in d.get("prompt", "") or d.get("description") != "dd":
            fails.append(f"agent overlay must replace model, keep effort/body/description: {ov}")
        d3 = overlay("seat:a3:effort=high", cfg)["agents"]["a3-y"]
        if d3["effort"] != "high" or d3["model"] != "opus" or d3.get("disallowedTools") != ["Edit", "Write"]:
            fails.append(f"a3 overlay wrong: {d3}")
        m = overlay("seat:main:effort=high", cfg)
        if m["argv"] != ["--effort", "high"] or m["settings"]["effortLevel"] != "high" or m["settings"]["modelSettings"] != {"m1": {"effortLevel": "high"}}:
            fails.append(f"main overlay wrong: {m}")
        if snap() != before:
            fails.append("overlay modified the config tree")
        for bad in ("seat:zz:model=x", "seat:a:model=x"):  # absent / ambiguous (a13-x and a3-y both start with a)
            try:
                overlay(bad, cfg)
                fails.append(f"{bad} must be refused")
            except ValueError:
                pass
        for sm, se in ((["a13"], []), (["main=sonnet"], []), ([], ["a3=ultra"]), (["a13=so nnet"], []), (["=x"], [])):
            try:
                parse(sm, se)
                fails.append(f"parse must refuse {sm} {se}")
            except ValueError:
                pass
        if parse(["a13=sonnet"], ["a13=low", "main=high"]) != {"a13": {"model": "sonnet", "effort": "low"}, "main": {"effort": "high"}}:
            fails.append("parse merge wrong")
    lab = label("a13", {"model": "sonnet"})
    if not (applies(lab, "a13-test-engineering") and not applies(lab, None) and not applies(lab, "a3-qa") and model_of(lab) == "sonnet"):
        fails.append("applies/model_of wrong")
    if not applies("seat:main:effort=high", None) or applies("seat:main:effort=high", "a13-x"):
        fails.append("main seat applies only to main-session cases")
    mk = lambda ok, ab=None, case="c", cost=1.0: {"case": case, "account": "personal", "ok": ok, "cost": cost, "turns": 2, "secs": 5, **({"ablated": ab} if ab else {})}  # noqa: E731
    base = [mk(True), mk(True), mk(False)]
    cases = (("equal passes, dearer", base + [mk(True, "s", cost=2.0), mk(True, "s"), mk(False, "s")], True),
             ("more passes", base + [mk(True, "s"), mk(True, "s"), mk(True, "s")], True),
             ("pass drop", base + [mk(True, "s"), mk(False, "s"), mk(False, "s")], False),
             ("fewer candidate runs", base + [mk(True, "s"), mk(True, "s")], False),
             ("no pairs", base, False),
             ("one case regresses though total equal", base + [mk(True, "s", "d"), mk(False, "s", "d")] + [mk(True, case="d")] * 2
              + [mk(True, "s")] * 3, False))
    for name, recs, want in cases:
        if compare(recs)[1] != want:
            fails.append(f"compare: {name} must give adopt={want}")
    return 17, fails
