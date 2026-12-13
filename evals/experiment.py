#!/usr/bin/env python3
"""Level 3 experiment API (N2 R7): a paired eval of ONE harness change on a per-run overlay, with a decision rule fixed in code.

  experiment.py run   --spec SPEC.json --out RESULT.json [--history PATH] [--sets PATH]
  experiment.py rules                                  print the decision rules
  experiment.py probe --component KIND:NAME [--component ...] [--account A] [--model M] [--usd-max N]
                                                       the real-run proof of the `patch` overlay (see below); spends up to N (at most 0.50) per component

`run` replaces --out with a placeholder result (decision reject, verdict inconclusive, reason "run did not complete") BEFORE anything else; only a completed run
overwrites it. Exit codes of `run`: 0 result written (admit or reject), 2 invalid spec, unsupported component or unproven overlay, 3 not started because of battery
power (--out holds the placeholder, the caller may retry later). A runner failure after the start is a result: inconclusive, reject, the cause in `reasons`.

SPEC (JSON object; unknown keys are refused)
  id           string [A-Za-z0-9._-]{1,64}
  kind         "edit" | "delete" | "seat" | "ablate"
  overlay      kind ablate: {"ablate": "skill:<n>|rule:<file>|agent:<n>|annex:<file>"}   (or the string "ablate:skill:<n>")
               kind seat:   {"seat": "a13", "model": "sonnet"} and/or "effort": "high"   (or the string "seat:a13=sonnet")
               kind edit|delete: {"patch": {"component": "skill:<n>|annex:<file>|agent:<n>|rule:<file>", "text": "<new text>"}}
                            or   {"patch": {"component": ..., "file": "/path/to/new text"}}. `text` replaces the whole component
                            (skill: the SKILL.md including frontmatter; annex and rule: the file; agent: the instruction body, no frontmatter).
                            A diff must be applied by the caller; `delete` is a patch whose text is shorter.
  target_cases list of exact case ids (never a holdout case); an edit needs it (empty -> reject) and every target must be a promoted case (a draft -> reject)
  usd_max      number > 0: hard ceiling for every model call of the experiment (baseline, candidate, holdout, critical)
  run_usd      optional number > 0: the budget ceiling of each run (default the case's budget, else 3.0 = run.py's --budget); a pair starts only when spend plus two runs at that
               ceiling (and the reserve for the holdout and critical runs) fits usd_max
  seed         int (default 1): bootstrap and sampling seed
  accounts     optional list, default every account the overlay applies to (an annex: the accounts with an agent that points at it)
  delta        optional (default 0.10): effect size handed to `stats.py plan` for the repeat count
  repeats      optional int: overrides the plan

PROCEDURE. Units are (case, account). Chosen: target_cases plus the decision set of results/sets.json (computed from history when the file is absent), never a
`suspect` unit, a case with an open grader fault, a holdout case (even when a sets file lists one) or a draft case in the decision set. Repeats come from
`stats.py plan` over the chosen units (3 when it is not estimable, at most 10; for an edit on few cases raised so the target pairs reach 12). Units are added
(targets first, then the decision set in seeded order) only while 2 x repeats x estimated cost fits usd_max after reserving the holdout and critical runs; too few
units => `inconclusive`, and the reason says whether the supply of eligible units or the budget was the limit. Baseline and candidate run back to back, round by round;
a spend ceiling reached before the planned rounds finish stops cleanly with `inconclusive`. A run cost that is missing, non-numeric, non-finite or negative is booked at
the run's budget ceiling and noted. Then the holdout set and the critical set (the guard sets) run on both arms, each unit GUARD_REPEATS (3) times whatever the target's repeats and judged pass^3 (A2.12); critical units in the main set also run in the guard phase. For an `agent:` or `annex:` patch the guard sets are the cases that reach the patched seat (their own agent for the account, or a saved trace that shows the spawn); a critical case whose saved traced runs (at least 3) never spawned it is recorded `not reachable by this patch` with that evidence, and no evidence means reachable. The guard cost is computed before the first session: if it does not fit usd_max the result is decision `unaffordable` (A2.29: nothing ran, spend 0, the numbers in `unaffordable`; never `reject`, so the change is not judged) and `experiment.py precheck --spec F` prints the same numbers without starting anything. Rollback: the previous rule repeated the guard sets with the target's repeats and judged the sum of passes (git history of experiment.py; the README names it).
Experiments never start on battery power (~/.agents/ops/on_ac.sh; env ON_AC_CMD is the test seam).

RESULT (JSON; keys beyond the required ones are marked extra)
  id, verdict "better"|"worse"|"inconclusive", decision "admit"|"reject", reasons [str], rule (the rule text applied), spend_usd, pairs
  (completed baseline/candidate run pairs), footprint_delta_bytes,
  pass {a, b, diff, ci [lo, hi]|null, p|null}   a, b = pass rates of the paired units' runs; diff = mean of unit differences; ci = 95%
                                                 seeded bootstrap over units (null below 5 units and on the paired-run path); p = exact McNemar
  cost {a, b, diff, ci}, tokens {a, b, diff, ci}  per-run means over paired units; ci as above
  holdout {n, passed, baseline_passed, regressed, cases, vacuous}   candidate runs, candidate passes, baseline passes; regressed = passed < baseline_passed;
                                                 vacuous = fewer than 5 holdout cases
  critical {regressed}                              true when any critical unit passed less often on the candidate
  caveats [str]                                     what the overlay changes besides the text
  extra: kind, overlay (label), units (paired units of the verdict), cases {main, holdout (a count), critical, excluded}, repeats, repeats_source,
         rows (path of the rows file; holdout rows go to <id>.holdout-rows.jsonl beside it, whitelisted fields only); an edit also has analysis, and on the
         paired-run path claim (limited to the target cases), target_pairs and strata (discordant counts per case)
Verdict rule = stats.compare's: `better`/`worse` only when the exact test has p < 0.05 or the CI excludes 0; fewer than 5 paired units, an incomplete run, or a
runner error => `inconclusive`. An edit on fewer than EDIT_BOOT_MIN_CASES (16) target cases is judged on the paired run (exact McNemar over the pairs, at least
12 pairs); from there on, by the cluster bootstrap over cases.

DECISION RULES (fixed in code, printed in every result; boundary values are tested). "Not worse" means BOTH: the verdict is not `worse` AND the CI lower bound on the
pass-rate difference is above -0.05. Guards for every kind: holdout and critical did not regress; the critical set is not empty; spend did not exceed usd_max; with
fewer than 5 holdout cases the holdout is vacuous and an admit then needs at least 10 non-target paired units in the not-worse guard. Anything missing or non-finite rejects.
  edit              admit only when the target verdict is `better`, the other chosen cases are not worse, and the component grew by at most 300 bytes
  delete, ablate    admit when not worse and the component did not grow
  seat              admit when not worse and mean cost fell
  every kind        fewer than 5 paired units, or a spend ceiling reached before the planned rounds => inconclusive => reject
footprint_delta_bytes = bytes(new component text) - bytes(original), the component itself (a conservative superset of footprint.py's
always-loaded measure); `ablate` = minus the component's bytes; `seat` = 0.

THE `patch` OVERLAY. Per run, on the command line only; the real config dirs and the harness source are never written, and the case's working
tree is untouched (all overlay files live in a scratch dir under $TMPDIR, outside the working tree). BOTH arms use the same channel: the baseline gets the
original text through the identity overlay, the candidate the new text, so the arms differ only by the patched text.
  agent:<name>   `--agents` entry with the new body and EVERY frontmatter key of the original; a key the channel cannot express (omitClaudeMd, permissionMode, ...)
                 or a value it would drop => Unsupported
  annex:<file>   the text is a scratch file; every agent whose body points at ~/.agents/seat-annex/<file> gets its pointer rewritten (`--agents`, same frontmatter rule)
  skill:<name>   the original is switched off (`skillOverrides`), a one-skill plugin (`--plugin-dir`) carries the SKILL.md; the model sees `ovl:<name>` in both arms and the
                 recorded trace of both arms maps it back to `<name>` before grading; a skill directory above 5 MB is Unsupported
  rule:<file>    the original is excluded (`claudeMdExcludes`) and the text is appended to the system prompt (`--append-system-prompt`) in both arms; CAVEAT: the channel
                 differs from imported memory. RULE_CHANNEL="memory" stays off (it needs its own proof kind `rule-memory`)
A kind that cannot be patched cleanly raises `Unsupported` (a ValueError subclass): nothing is faked. `rule:CLAUDE.md` and `rule:settings.json` are refused.

PROOFS. A patch experiment refuses to run ("unproven overlay: run experiment.py probe") unless results/overlay-proofs.jsonl has, as its latest row for the kind, a proven
row for the installed Claude CLI version and the current PROBE_DESIGN. `probe` appends one row per component: both arms through the overlay channel with a marker on the first
content line, the cheapest model, the least tools the kind needs (agent, rule: none; skill: the Skill tool; annex: Read, through the seat that points at it), cost cap 0.50 per
component, harness digest and working tree checked.
"""
import argparse
import hashlib
import json
import math
import os
import random
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import ablate  # noqa: E402
import footprint  # noqa: E402
import lifecycle  # noqa: E402
import seat_override as SO  # noqa: E402
import stats  # noqa: E402

KINDS = ("edit", "delete", "seat", "ablate")
SPEC_KEYS = {"id", "kind", "overlay", "target_cases", "usd_max", "run_usd", "seed", "accounts", "delta", "repeats"}
ID_RE = re.compile(r"[A-Za-z0-9._-]{1,64}")  # used with fullmatch: `$` would accept a trailing newline
BASE_ERR_MAX = 0.2   # share of baseline runs that may end in a runner error before the experiment is inconclusive
LIVE_MIN_UNITS = 5   # units that must pass at least once without the change for a not-worse claim (delete, ablate, seat)


def _pos_number(v):
    """True for a finite number > 0 (bool and ints too large for a float are not)."""
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return False
    try:
        return math.isfinite(v) and v > 0
    except OverflowError:
        return False
NOT_WORSE = -0.05          # CI lower bound on the pass-rate difference must be above this
EDIT_GROWTH_MAX = 300      # bytes
MAX_REPEATS = 10
DEFAULT_REPEATS = 3
DEFAULT_RUN_USD = 0.5      # cost guess for a case with no history
MAX_PATCH_BYTES = 200_000
MAX_SKILL_BYTES = 5_000_000   # a skill directory above this is never copied into a scratch plugin
RUN_CEIL_DEFAULT = 3.0        # per-run budget ceiling when neither the case nor the spec (`run_usd`) names one: run.py's --budget default
HOLDOUT_MIN_CASES = 5         # fewer holdout cases than this and the holdout guard is vacuous
VACUOUS_MIN_NONTARGET = 10    # ... which then needs this many non-target paired units in the not-worse guard
GUARD_REPEATS = 3             # A2.12: the holdout and critical guard sets run this many times on each arm whatever the target's repeat count, each unit judged pass^3
GUARD_EVIDENCE_MIN_RUNS = 3   # A2.12: saved runs of a case that must all lack a spawn of the patched seat before the case is recorded "not reachable by this patch"
PAIRS_MIN = 12                # the paired-run test of an edit on few cases needs at least this many pairs
EDIT_BOOT_MIN_CASES = 16      # target cases from which the edit verdict uses the cluster bootstrap over cases; below it the paired-run test (see README: measured rates)
PROBE_DESIGN = 2              # bumped whenever the probe's method changes: an older proof no longer counts
PROBE_USD_MAX = 0.50          # cost cap per probed component
PROOFS = lifecycle.RESULTS / "overlay-proofs.jsonl"
AGENT_KEYS = {"name", "description", "model", "effort", "tools", "disallowedTools", "skills", "maxTurns"}  # frontmatter keys the --agents channel expresses
PLUGIN_NS = "ovl"
RULE_CHANNEL = "system_prompt"  # "system_prompt": --append-system-prompt (delivery certain, channel differs from the original); "memory": scratch CLAUDE.md through
                                # --add-dir + env (same channel as the original, delivery NOT proven on a real run: switch only after `probe` shows the marker)

_NW = f"not `worse` (the verdict is not `worse` AND the CI lower bound on the pass-rate difference is above {NOT_WORSE})"
_GUARDS = (f"holdout and critical did not regress (each guard unit runs {GUARD_REPEATS} times per arm, whatever the target's repeats, and is judged pass^{GUARD_REPEATS}; for an "
           f"`agent:` or `annex:` patch the guard units are the cases that reach the patched seat), the critical set is not empty, spend did not exceed usd_max; with fewer than {HOLDOUT_MIN_CASES} holdout "
           f"cases the holdout check is vacuous and an admit then also needs at least {VACUOUS_MIN_NONTARGET} paired units the caller did not name in the not-worse guard; "
           f"more than {BASE_ERR_MAX:.0%} of the baseline runs ending in a runner error makes the run inconclusive; delete, ablate and seat also need at least "
           f"{LIVE_MIN_UNITS} units that pass without the change (a drop could not be seen otherwise); a cost the CLI did not report is booked at the run's ceiling")
_TOO_FEW = "fewer than 5 paired units or an unfinished run is inconclusive and rejected"
RULES = {
    "edit": f"edit: admit only when target_cases is non-empty and every target is a promoted case, the verdict on the target cases is `better` (with fewer than "
            f"{EDIT_BOOT_MIN_CASES} target cases the unit is the paired run: exact McNemar over the pairs, at least {PAIRS_MIN} pairs, the claim limited to those "
            f"cases; with {EDIT_BOOT_MIN_CASES} or more, the cluster bootstrap over cases), the other chosen cases are {_NW}, the component grew "
            f"by at most {EDIT_GROWTH_MAX} bytes, {_GUARDS}; {_TOO_FEW}",
    "delete": f"delete: admit when {_NW}, {_GUARDS}, and the component did not grow; {_TOO_FEW}",
    "ablate": f"ablate: admit when {_NW}, {_GUARDS}, and the component did not grow; {_TOO_FEW}",
    "seat": f"seat: admit when {_NW}, mean cost fell, {_GUARDS}; {_TOO_FEW}",
}


class Unsupported(ValueError):
    """The component kind cannot be patched cleanly with supported flags."""


class OnBattery(RuntimeError):
    """The experiment must not start (or continue) on battery power."""


# =============================================================================================== the patch overlay
def _first_line(text):
    """First content line: after the frontmatter block, not blank, not an HTML comment (the probe puts its marker there and asks for it)."""
    m = re.match(r"---\n.*?\n---\n", text, re.S)
    for line in text[m.end():].splitlines() if m else text.splitlines():
        if line.strip() and not line.startswith(("---", "<!--")):
            return line
    return ""


def component_original(component, cfg, home):
    """(kind, name, original text) of the component on the account config dir `cfg`; ValueError when it is absent or denied."""
    kind, name = ablate.parse(component)
    cfg, home = Path(cfg), Path(home)
    if kind == "skill":
        f = cfg / "skills" / name / "SKILL.md"
        if not f.is_file():
            raise ValueError(f"no skill {name!r} under {cfg}/skills")
        return kind, name, f.read_text(encoding="utf-8")
    if kind == "agent":
        f = cfg / "agents" / f"{name}.md"
        if not f.is_file():
            raise ValueError(f"no agent {name!r} under {cfg}/agents")
        return kind, name, ablate.body(f)
    if kind == "annex":
        f = home / ".agents" / "seat-annex" / name
        if not f.is_file():
            raise ValueError(f"no annex {name!r} under ~/.agents/seat-annex")
        return kind, name, f.read_text(encoding="utf-8")
    hit = [p for p in footprint.claude_md(cfg, home) if p.name == name and p.name != "CLAUDE.md"]
    if not hit:
        raise ValueError(f"{name!r} is not an @imported rule file of {cfg}/CLAUDE.md")
    return kind, name, hit[0].read_text(encoding="utf-8")


def _agent_entry(f, prompt):
    """`--agents` entry for the agent file `f` with `prompt` as its body and EVERY frontmatter key of the file carried over. A key the --agents
    channel cannot express (e.g. `omitClaudeMd`), or a value it would drop, makes the component Unsupported: nothing is dropped silently."""
    m = re.match(r"---\n(.*?)\n---", Path(f).read_text(encoding="utf-8"), re.S)
    keys = set(re.findall(r"(?m)^([\w-]+):", m.group(1))) if m else set()
    odd = [l for l in (m.group(1).splitlines() if m else []) if l.strip() and not l.lstrip().startswith("#") and not re.match(r"[\w-]+:", l)
           and not re.match(r"\s+(?:- |\S)", l) or re.match(r"\s+[\w\"'-]+\s*:", l) or re.match(r"[\"'][^\n]*:|[\w-]+\s+:", l)]
    if odd:
        raise Unsupported(f"agent {Path(f).stem}: frontmatter line(s) this reader cannot account for: {[l[:40] for l in odd[:3]]}")
    bad = keys - AGENT_KEYS
    if bad:
        raise Unsupported(f"agent {Path(f).stem} has frontmatter key(s) {sorted(bad)} that the --agents channel cannot express")
    d = ablate.agent_def(f)
    lost = sorted(k for k in keys - {"name"} if k not in d)
    if lost:
        raise Unsupported(f"agent {Path(f).stem}: frontmatter key(s) {lost} have a value the --agents channel cannot carry")
    d["prompt"] = prompt
    return d


def annex_agents(cfg, name):
    """Agent files of the account config dir whose body mentions the annex `name`."""
    return [f for f in sorted((Path(cfg) / "agents").glob("*.md")) if name in ablate.body(f)]


def patch_overlay(component, text, cfg, home, workdir):
    """Overlay that makes a run see `text` INSTEAD of the original `component`: {"settings", "agents", "argv", "delta_bytes", "label", "caveats"}.
    Only reads the harness; writes only under `workdir`. ValueError when the component is absent/denied/the text is unusable, Unsupported when
    the kind cannot be patched cleanly."""
    if not isinstance(text, str) or not text.strip() or len(text.encode()) > MAX_PATCH_BYTES:
        raise ValueError(f"patch text must be a non-empty string of at most {MAX_PATCH_BYTES} bytes")
    kind, name, original = component_original(component, cfg, home)
    cfg, home, workdir = Path(cfg), Path(home), Path(workdir)
    delta = len(text.encode()) - len(original.encode())
    label = f"patch:{component}:{hashlib.sha256(text.encode()).hexdigest()[:8]}"
    out = {"settings": {}, "agents": {}, "argv": [], "delta_bytes": delta, "label": label, "caveats": []}
    if kind == "agent":
        out["agents"] = {name: _agent_entry(cfg / "agents" / f"{name}.md", text)}
    elif kind == "annex":
        dest = workdir / "annex" / name
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(text, encoding="utf-8")
        for f in annex_agents(cfg, name):
            body = ablate.body(f)
            new = body
            for pointer in (f"~/.agents/seat-annex/{name}", f"{home}/.agents/seat-annex/{name}"):
                new = new.replace(pointer, str(dest))
            if f"seat-annex/{name}" in new or new == body:
                raise Unsupported(f"agent {f.stem} mentions {name} in a form the pointer rewrite does not cover")
            out["agents"][f.stem] = _agent_entry(f, new)
        if not out["agents"]:
            raise Unsupported(f"no agent definition under {cfg}/agents points to annex {name}: nothing to redirect")
        out["caveats"].append("only agent bodies are redirected; a pointer in CLAUDE.md or a skill would still read the original")
    elif kind == "skill":
        if not text.startswith("---") or not re.search(r"(?m)^name:\s*\S", text.split("\n---", 1)[0]):
            raise ValueError("a skill patch must keep its frontmatter (name and description)")
        src = (cfg / "skills" / name).resolve()
        if sum(p.stat().st_size for p in src.rglob("*") if p.is_file()) > MAX_SKILL_BYTES:
            raise Unsupported(f"skill {name} is larger than 5 MB: not copied into a scratch plugin")
        plug = workdir / "skillpatch"
        (plug / ".claude-plugin").mkdir(parents=True, exist_ok=True)
        (plug / ".claude-plugin" / "plugin.json").write_text(json.dumps({"name": PLUGIN_NS, "version": "0.0.0", "description": "eval overlay"}))
        shutil.copytree(src, plug / "skills" / name, dirs_exist_ok=True)  # copies, not links: a run can never write through to the harness source
        (plug / "skills" / name / "SKILL.md").write_text(text, encoding="utf-8")
        out["settings"] = {"skillOverrides": {name: "off"}}
        out["argv"] = ["--plugin-dir", str(plug)]
        out["rename"] = {f"{PLUGIN_NS}:{name}": name}  # the recorded trace of every arm is mapped back before grading (see Runner)
        out["caveats"].append(f"the skill is listed as {PLUGIN_NS}:{name} to the model (both arms); the recorded trace maps it back to {name} before grading")
    else:  # rule
        out["settings"] = {"claudeMdExcludes": ["**/" + name]}
        if RULE_CHANNEL == "memory":
            d = workdir / "rule"
            d.mkdir(parents=True, exist_ok=True)
            (d / "CLAUDE.md").write_text(text, encoding="utf-8")
            out["settings"]["env"] = {"CLAUDE_CODE_ADDITIONAL_DIRECTORIES_CLAUDE_MD": "1"}
            out["argv"] = ["--add-dir", str(d)]
        else:
            out["argv"] = ["--append-system-prompt", text]
            out["caveats"].append("the patched rule is delivered in the system prompt, not as imported memory: the channel differs from the original")
    return out


def merge_overlays(*ovs):
    """One overlay from several: settings merged key by key (dicts merged, lists joined), agents merged, argv concatenated."""
    out = {"settings": {}, "agents": {}, "argv": []}
    for ov in ovs:
        for k, v in (ov.get("settings") or {}).items():
            cur = out["settings"].get(k)
            out["settings"][k] = {**cur, **v} if isinstance(v, dict) and isinstance(cur, dict) else (cur + v if isinstance(v, list) and isinstance(cur, list) else v)
        out["agents"].update(ov.get("agents") or {})
        out["argv"] += list(ov.get("argv") or [])
    return {k: v for k, v in out.items() if v}


def overlay_args(extra, ov):
    """New `extra` for run_claude: the case's own extra plus the overlay (settings merged, --agents, then the overlay's own flags)."""
    return ablate.extra_args(extra, ov) + list(ov.get("argv") or [])


# =============================================================================================== spec
def parse_overlay(kind, overlay):
    """Normalized overlay: {"type": "ablate", "component"} | {"type": "seat", "label", "seat"} | {"type": "patch", "component", "text"}."""
    if kind not in KINDS:
        raise ValueError(f"kind must be one of {KINDS}")
    if isinstance(overlay, str):
        if overlay.startswith("ablate:"):
            overlay = {"ablate": overlay[len("ablate:"):]}
        elif overlay.startswith("seat:") and "=" in overlay:
            seat, _, val = overlay[len("seat:"):].partition("=")
            overlay = {"seat": seat, ("effort" if val in SO.EFFORTS else "model"): val}
        else:
            raise ValueError(f"overlay string must be 'ablate:<component>' or 'seat:<seat>=<value>', got {overlay!r}")
    if not isinstance(overlay, dict):
        raise ValueError("overlay must be an object")
    if kind == "ablate":
        if set(overlay) != {"ablate"}:
            raise ValueError('kind ablate needs overlay {"ablate": "<component>"}')
        ablate.parse(overlay["ablate"])
        return {"type": "ablate", "component": overlay["ablate"]}
    if kind == "seat":
        if "seat" not in overlay or not set(overlay) <= {"seat", "model", "effort"} or not ({"model", "effort"} & set(overlay)):
            raise ValueError('kind seat needs overlay {"seat": "<seat>", "model": "<alias>"} and/or "effort"')
        specs = SO.parse([f"{overlay['seat']}={overlay['model']}"] if "model" in overlay else [], [f"{overlay['seat']}={overlay['effort']}"] if "effort" in overlay else [])
        (seat, ov), = specs.items()
        return {"type": "seat", "seat": seat, "label": SO.label(seat, ov)}
    p = overlay.get("patch")
    if set(overlay) != {"patch"} or not isinstance(p, dict) or not set(p) <= {"component", "text", "file"} or ("text" in p) == ("file" in p) or "component" not in p:
        raise ValueError('kind edit|delete needs overlay {"patch": {"component": "...", "text": "..."}} (or "file")')
    ablate.parse(p["component"])
    if "file" in p:
        try:
            text = Path(p["file"]).read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as e:
            raise ValueError(f"patch file unreadable: {type(e).__name__}")
    else:
        text = p["text"]
    if not isinstance(text, str) or not text.strip() or len(text.encode()) > MAX_PATCH_BYTES:
        raise ValueError(f"patch text must be a non-empty string of at most {MAX_PATCH_BYTES} bytes")
    return {"type": "patch", "component": p["component"], "text": text}


def validate_spec(spec):
    if not isinstance(spec, dict):
        raise ValueError("spec must be a JSON object")
    extra = set(spec) - SPEC_KEYS
    if extra:
        raise ValueError(f"unknown spec keys: {sorted(extra)}")
    if not isinstance(spec.get("id"), str) or not ID_RE.fullmatch(spec["id"]):
        raise ValueError("id must match [A-Za-z0-9._-]{1,64}")
    u = spec.get("usd_max")
    if not _pos_number(u):
        raise ValueError("usd_max must be a number > 0")
    ru = spec.get("run_usd")
    if ru is not None and not _pos_number(ru):
        raise ValueError("run_usd must be a number > 0")
    seed = spec.get("seed", 1)
    if isinstance(seed, bool) or not isinstance(seed, int):
        raise ValueError("seed must be an integer")
    tc = spec.get("target_cases", [])
    if not isinstance(tc, list) or not all(isinstance(x, str) and x for x in tc):
        raise ValueError("target_cases must be a list of case ids")
    ac = spec.get("accounts")
    if ac is not None and (not isinstance(ac, list) or not ac or not all(isinstance(x, str) for x in ac)):
        raise ValueError("accounts must be a non-empty list")
    delta = spec.get("delta", 0.10)
    if isinstance(delta, bool) or not isinstance(delta, (int, float)) or not 0 < delta < 1:
        raise ValueError("delta must be in (0, 1)")
    rep = spec.get("repeats")
    if rep is not None and (isinstance(rep, bool) or not isinstance(rep, int) or not 1 <= rep <= MAX_REPEATS):
        raise ValueError(f"repeats must be an integer in 1..{MAX_REPEATS}")
    return {"id": spec["id"], "kind": spec.get("kind"), "overlay": parse_overlay(spec.get("kind"), spec.get("overlay")), "target_cases": tc,
            "usd_max": float(u), "run_usd": None if ru is None else float(ru), "seed": seed, "accounts": ac, "delta": float(delta), "repeats": rep}


# =============================================================================================== statistics and decision
def _mean(xs):
    return sum(xs) / len(xs) if xs else None


def _metric_block(base, cand, getter, seed):
    ua, ub = stats.units(base, getter), stats.units(cand, getter)
    d, _, _, both = stats.paired(ua, ub)
    if not both:
        return {"a": None, "b": None, "diff": None, "ci": None}
    a = _mean([sum(ua[k]) / len(ua[k]) for k in both])
    b = _mean([sum(ub[k]) / len(ub[k]) for k in both])
    ci = stats.boot_ci(d, seed)
    return {"a": round(a, 6), "b": round(b, 6), "diff": round(b - a, 6), "ci": [round(ci[1], 6), round(ci[2], 6)] if ci else None}


def analyse(base, cand, seed=1):
    """Paired analysis of run rows (dicts with case, account, ok, cost, tok_*): {"verdict", "units", "pass", "cost", "tokens"}.
    Same rule as stats.compare: better/worse only when the exact test has p < 0.05 (one run per unit and arm) or the bootstrap CI excludes 0."""
    ua, ub = stats.units(base), stats.units(cand)
    d, _, _, both = stats.paired(ua, ub)
    out = {"units": len(both), "verdict": "inconclusive", "pass": {"a": None, "b": None, "diff": None, "ci": None, "p": None},
           "cost": _metric_block(base, cand, lambda r: stats.metric(r, "cost"), seed), "tokens": _metric_block(base, cand, lambda r: stats.metric(r, "tokens"), seed)}
    if not both:
        return out
    a = sum(sum(ua[k]) for k in both) / sum(len(ua[k]) for k in both)
    b = sum(sum(ub[k]) for k in both) / sum(len(ub[k]) for k in both)
    ci = stats.boot_ci(d, seed)
    single = all(len(ua[k]) == 1 and len(ub[k]) == 1 for k in both)
    p = None
    if single:
        bb = sum(1 for k in both if ua[k][0] == 0 and ub[k][0] == 1)
        cc = sum(1 for k in both if ua[k][0] == 1 and ub[k][0] == 0)
        p = stats.mcnemar_p(bb, cc)
    if len(both) >= stats.MIN_UNITS:
        if single:
            out["verdict"] = ("better" if bb > cc else "worse") if p < stats.ALPHA else "inconclusive"
        elif ci:
            out["verdict"] = "better" if ci[1] > 0 else "worse" if ci[2] < 0 else "inconclusive"
    out["pass"] = {"a": round(a, 6), "b": round(b, 6), "diff": round(ci[0] if ci else b - a, 6), "ci": [round(ci[1], 6), round(ci[2], 6)] if ci else None,
                   "p": None if p is None else round(p, 6)}
    return out


def by_case(rows):
    """The rows with the account folded away: the unit of the cluster bootstrap of an edit is the case."""
    return [dict(r, account="*") for r in rows]


def analyse_pairs(base, cand):
    """Edit verdict on FEW cases: the unit is the paired run (run k of a case's baseline arm with run k of its candidate arm; `base[i]` and
    `cand[i]` of a unit are the same round), stratified by case (pairs are matched within a case, and the per-case counts are reported); exact
    McNemar over all pairs. `better`/`worse` only with at least PAIRS_MIN pairs and p < 0.05. The claim is limited to the cases of the rows."""
    ub, uc, pairs = {}, {}, []
    for r in base:
        ub.setdefault((r["case"], r["account"]), []).append(bool(r["ok"]))
    for r in cand:
        uc.setdefault((r["case"], r["account"]), []).append(bool(r["ok"]))
    strata = {}
    for k in sorted(set(ub) & set(uc)):
        for x, y in zip(ub[k], uc[k]):
            pairs.append((x, y))
            c = strata.setdefault(k[0], [0, 0])  # [baseline fail -> candidate pass, baseline pass -> candidate fail]
            c[0] += (not x) and y
            c[1] += x and (not y)
    n = len(pairs)
    b = sum(1 for x, y in pairs if not x and y)
    c = sum(1 for x, y in pairs if x and not y)
    p = stats.mcnemar_p(b, c)
    cost = _metric_block(base, cand, lambda r: stats.metric(r, "cost"), 1)
    tok = _metric_block(base, cand, lambda r: stats.metric(r, "tokens"), 1)
    out = {"units": len({k[0] for k in set(ub) & set(uc)}), "pairs": n, "verdict": "inconclusive", "cost": {**cost, "ci": None}, "tokens": {**tok, "ci": None},
           "discordant": [b, c], "strata": strata, "pass": {"a": None, "b": None, "diff": None, "ci": None, "p": None}}
    if not n:
        return out
    a_, b_ = sum(x for x, _ in pairs) / n, sum(y for _, y in pairs) / n
    out["pass"] = {"a": round(a_, 6), "b": round(b_, 6), "diff": round(b_ - a_, 6), "ci": None, "p": round(p, 6)}
    if n >= PAIRS_MIN and p < stats.ALPHA and b != c:
        out["verdict"] = "better" if b > c else "worse"
    return out


def regressed(base, cand):
    """True when any unit passed less often on the candidate than on the baseline (units present on both arms)."""
    ua, ub = stats.units(base), stats.units(cand)
    return any(sum(ub[k]) < sum(ua[k]) for k in set(ua) & set(ub))


def _finite(x):
    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)


def others_got_worse(an):
    """Edit guard on the non-target chosen cases: `worse`, or a CI lower bound at or below the not-worse margin. Not estimable (fewer than 5 units) is not worse."""
    ci = an["pass"]["ci"]
    return an["verdict"] == "worse" or (ci is not None and not ci[0] > NOT_WORSE)


def decide(kind, verdict, ci_lo, cost_a, cost_b, holdout_regressed, critical_regressed, footprint_delta, complete=True, others_worse=False, *,
           critical_n=0, holdout_vacuous=False, nontarget_units=0, spend=0.0, usd_max=None, live_units=None):
    """(decision, reasons, rule). Pure: the decision rules of the spec and nothing else; anything missing or non-finite rejects.
    `ci_lo`: lower bound of the 95% CI on the pass-rate difference (None when not estimable); `verdict`: the target verdict; `others_worse`: the
    guard on the non-target chosen cases (already "not not_worse"); `critical_n`: critical units evaluated; `holdout_vacuous`: fewer than
    HOLDOUT_MIN_CASES holdout cases; `nontarget_units`: paired units of the not-worse guard that are not targets; `spend`/`usd_max`: the ceiling;
    `live_units`: units that passed at least once WITHOUT the change (None: not measured by the caller); a not-worse claim needs room to see a drop."""
    if kind not in RULES:
        raise ValueError(f"unknown kind {kind!r}")
    bad = []
    if not complete:
        bad.append("inconclusive: the run did not finish its planned units and rounds (spend ceiling, runner error or too few paired units)")
    if verdict not in ("better", "worse", "inconclusive"):
        bad.append(f"verdict {verdict!r} is not one of better|worse|inconclusive")
    for name, v in (("CI lower bound", ci_lo), ("mean cost without the change", cost_a), ("mean cost with the change", cost_b)):
        if v is not None and not _finite(v):
            bad.append(f"{name} is not a finite number ({v!r})")
    if not _finite(footprint_delta):
        bad.append(f"footprint delta is not a finite number ({footprint_delta!r})")
    if not _finite(spend) or (usd_max is not None and not _finite(usd_max)):
        bad.append(f"spend or usd_max is not a finite number ({spend!r}, {usd_max!r})")
    elif usd_max is not None and spend > usd_max + 1e-9:
        bad.append(f"spend {spend:.4f} exceeds usd_max {usd_max}")
    if kind == "edit":
        if verdict != "better":
            bad.append(f"target verdict is {verdict}, an edit needs `better`")
        if others_worse:
            bad.append("the other chosen cases got worse, or their change is not shown to be above the not-worse margin")
        if _finite(footprint_delta) and footprint_delta > EDIT_GROWTH_MAX:
            bad.append(f"the component grew by {footprint_delta} bytes (limit {EDIT_GROWTH_MAX})")
    else:
        if verdict == "worse":
            bad.append("verdict is `worse`: a significant drop is never admitted")
        if ci_lo is None:
            bad.append("pass-rate interval not estimable (fewer than 5 paired units)")
        elif _finite(ci_lo) and not ci_lo > NOT_WORSE:
            bad.append(f"CI lower bound {ci_lo:+.3f} is not above {NOT_WORSE}: the change may be worse")
        if live_units is not None and not (isinstance(live_units, int) and not isinstance(live_units, bool) and live_units >= LIVE_MIN_UNITS):
            bad.append(f"only {live_units!r} unit(s) pass without the change (need {LIVE_MIN_UNITS}): a drop could not be seen")
        if kind in ("delete", "ablate") and _finite(footprint_delta) and footprint_delta > 0:
            bad.append(f"the component grew by {footprint_delta} bytes (a {kind} must not grow it)")
        if kind == "seat" and not (_finite(cost_a) and _finite(cost_b) and cost_b < cost_a):
            bad.append("mean cost did not fall")
    if holdout_regressed:
        bad.append("holdout regressed")
    if critical_regressed:
        bad.append("critical set regressed")
    if not critical_n:
        bad.append("no critical cases: the critical guard would be vacuous")
    if holdout_vacuous and nontarget_units < VACUOUS_MIN_NONTARGET:
        bad.append(f"holdout is vacuous (fewer than {HOLDOUT_MIN_CASES} cases) and only {nontarget_units} non-target paired units are in the not-worse guard "
                   f"(need {VACUOUS_MIN_NONTARGET})")
    return ("reject" if bad else "admit"), (bad or ["every condition of the rule holds"]), RULES[kind]


# =============================================================================================== the experiment
def _ac_ok():
    return lifecycle._ac_ok()


def _est_costs(rows):
    by, allc = {}, []
    for r in rows:
        c = stats.num(r.get("cost"))
        if c is not None and c >= 0 and not r.get("ablated"):
            by.setdefault(r["case"], []).append(c)
            allc.append(c)
    g = _mean(allc) or DEFAULT_RUN_USD
    return lambda case: _mean(by.get(case, [])) or g


def run_ceiling(case, run_usd=None):
    """The per-run budget ceiling (USD): the case's own budget, lowered by the spec's `run_usd`; run.py's --budget default when the case has none."""
    c = case.get("budget", RUN_CEIL_DEFAULT)
    c = c if _finite(c) and c > 0 else RUN_CEIL_DEFAULT
    return min(c, run_usd) if run_usd else c


def book_cost(raw, ceiling):
    """(USD to book, noted). A cost that is missing, non-numeric, non-finite or negative is booked at the run's budget ceiling."""
    v = stats.num(raw)
    return (v, False) if v is not None and v >= 0 else (ceiling, True)


def rename_names(obj, rename):
    """`obj` (a recorded trace) with every string in `rename` replaced by its target, recursively (used to map the overlay skill name back)."""
    if isinstance(obj, str):
        for old, new in rename.items():
            obj = obj.replace(old, new)
        return obj
    if isinstance(obj, list):
        return [rename_names(x, rename) for x in obj]
    if isinstance(obj, dict):
        return {k: rename_names(v, rename) for k, v in obj.items()}
    return obj


class Runner:
    """The real runner: one baseline or candidate run through run.run_one. `__call__(job) -> record`; job = {case: dict, account, arm: base|cand,
    overlay: parsed, budget: the run's budget ceiling in USD}. A `patch` experiment runs BOTH arms through the same overlay channel: the baseline
    gets the original text (identity overlay), the candidate the new text, so the arms differ only by the patched text. Overlay files live under
    `workdir` (scratch, outside every working tree). `caveats` lists what the overlay changes besides the text."""

    def __init__(self, parsed, accounts, workdir, runs_dir, sandbox=None):
        import run
        self.run, self.parsed = run, parsed
        self.patch, self.ident, self.caveats = {}, {}, []
        self.sandbox = run.sandbox_wanted(sandbox)  # A2.1: every session of this experiment is a leaf under the write-deny sandbox when the executor asks
        if self.sandbox:
            try:
                ok = run._sandbox_mod().available()
            except Exception:  # noqa: BLE001 - no module is no sandbox
                ok = False
            if not ok:
                raise run.SandboxError("sandbox requested but sandbox-exec is unavailable: no run starts")
            os.environ["EVAL_SANDBOX"] = "1"  # run_one reaches run_claude without a parameter: the environment is the channel
        run.RUN_DIR = Path(runs_dir)
        run.RUN_DIR.mkdir(parents=True, exist_ok=True)
        if parsed["type"] == "patch":
            for a in accounts:
                cfg = run.ACCOUNTS[a]["dir"]
                _, _, original = component_original(parsed["component"], cfg, run.HOME)
                self.patch[a] = patch_overlay(parsed["component"], parsed["text"], cfg, run.HOME, Path(workdir) / a / "cand")
                self.ident[a] = patch_overlay(parsed["component"], original, cfg, run.HOME, Path(workdir) / a / "base")
                self.ident[a]["label"] = f"patch:{parsed['component']}:identity"
                self.caveats += [c for c in self.patch[a]["caveats"] if c not in self.caveats]
            if self.patch:
                self.caveats.append("the baseline arm runs the original text through the same overlay channel (identity overlay): the arms differ only by the patched text")

    def _run_one(self, case, acct, args, ablate, rename=None):
        run = self.run
        if not rename:
            return run.run_one(case, acct, args, ablate)
        original = run.run_claude

        def mapped(*a, **k):  # the trace is recorded and graded under the original skill name
            out = original(*a, **k)
            return dict(out, tools=rename_names(out["tools"], rename)) if isinstance(out, dict) and out.get("tools") else out
        run.run_claude = mapped
        try:
            return run.run_one(case, acct, args, ablate)
        finally:
            run.run_claude = original

    def __call__(self, job):
        run, p, acct = self.run, self.parsed, job["account"]
        case = dict(job["case"], budget=max(job["budget"], 0.01))
        args = argparse.Namespace(timeout=900, budget=case["budget"])
        if p["type"] == "patch":
            ov = (self.ident if job["arm"] == "base" else self.patch)[acct]
            rec = self._run_one(dict(case, extra=overlay_args(case.get("extra"), ov)), acct, args, None, ov.get("rename"))
            rec["ablated"] = ov["label"]  # an overlay row never counts as a baseline row of the history
        elif job["arm"] == "base":
            rec = run.run_one(case, acct, args, None)
        else:
            rec = run.run_one(case, acct, args, p["component"] if p["type"] == "ablate" else p["label"])
        if rec.get("keep") and rec.get("ok"):  # a passing run directory is not worth its disk; a failing one stays for diagnosis
            shutil.rmtree(Path(run.RUN_DIR) / rec["keep"], ignore_errors=True)
        return rec


def load_cases():
    import run
    return run.C.CASES


def _accounts_for(parsed):
    """Accounts (of run.ACCOUNTS) on which the overlay exists, like run.py's skipping of an absent component."""
    import run
    out = []
    for a, d in run.ACCOUNTS.items():
        try:
            if parsed["type"] == "ablate":
                ablate.overlay(parsed["component"], d["dir"], run.HOME)
            elif parsed["type"] == "seat":
                SO.overlay(parsed["label"], d["dir"])
            else:
                kind, name, _ = component_original(parsed["component"], d["dir"], run.HOME)
                if kind == "annex" and not annex_agents(d["dir"], name):  # the annex file is in the shared home, but this account has no seat that points to it
                    continue
        except ValueError:
            continue
        out.append(a)
    return out


RENDER_RX = re.compile(r"probe\.py")  # the design probe: it starts a browser to render the page under review


def needs_render(case):
    """True when the case's grader needs a rendered page: the case says so (`needs_render`), else its prompt tells the agent to run the design probe.
    A prompt that cannot be built cannot be proven page-free, so it counts as needing one. Under the experiment sandbox no leaf may start a browser
    (the home is unreadable, application bundles do not exec), so such a case cannot pass there: it is not live."""
    if case.get("needs_render") is not None:
        return bool(case["needs_render"])
    try:
        acct = next(iter(case.get("accounts") or {}), None)
        text = "".join(str(f(acct)) if callable(f) else str(f or "") for f in (case.get("brief"), case.get("raw")))
    except Exception:  # noqa: BLE001 - any failure to build the prompt
        return True
    return bool(RENDER_RX.search(text))


def seat_names(parsed, accounts):
    """{account: set of agent names the patched component reaches} for an `agent:` or `annex:` component (patch or ablate); None for every other kind of
    component and for a seat overlay (those guard sets are unchanged). An annex reaches the agents whose body mentions it."""
    import run
    if parsed["type"] not in ("patch", "ablate"):
        return None
    kind, name = ablate.parse(parsed["component"])
    if kind not in ("agent", "annex"):
        return None
    out = {}
    for a in accounts:
        cfg = run.ACCOUNTS[a]["dir"]
        out[a] = {name} if kind == "agent" else {f.stem for f in annex_agents(cfg, name)}
    return out


def trace_evidence(runs_dir):
    """{(case id, account): (agent types the saved runs spawned, number of saved runs with a recorded trace that ran to the end)} from
    results/runs/*/<case>__<account>__*/wd.tools.json (a run its record shows cut short adds its spawns, never to the count: A2.32)."""
    out = {}
    base = Path(runs_dir)
    for f in sorted(base.glob("*/*__*__*/wd.tools.json")) if base.is_dir() else []:
        parts = f.parent.name.split("__")
        if len(parts) < 3:
            continue
        try:
            tools = json.loads(f.read_text())
        except (OSError, ValueError):
            continue
        if not isinstance(tools, list):
            continue
        spawned = {str((t.get("input") or {}).get("subagent_type")) for t in tools
                   if isinstance(t, dict) and t.get("name") in ("Agent", "Task") and isinstance(t.get("input"), dict) and (t["input"].get("subagent_type"))}
        key = (parts[0], parts[1])
        got, n = out.get(key, (set(), 0))
        out[key] = (got | spawned, n + (0 if _cut_short(f.parent / "wd.meta.json") else 1))
    return out


def _cut_short(meta):
    """A2.32: True when the run's own record (written by the runner beside the trace, never by the leaf) says it did not finish: an error (a timeout among
    them) or an error subtype (max turns). Such a trace may stop before the spawn would have happened, so it never counts as a run that did not spawn;
    what it did spawn still counts. A run with no record (older layout) counts as before."""
    try:
        m = json.loads(meta.read_text())
    except FileNotFoundError:
        return False
    except (OSError, ValueError):
        return True
    return not isinstance(m, dict) or m.get("error") is not None or str(m.get("subtype") or "").startswith("error")


def guard_reach(units, by_id, names, evidence):
    """(kept, not_reachable) for a guard set under an `agent:`/`annex:` patch (A2.12). A unit is kept when its case's own agent for the account is one the patch
    reaches, or a saved run's trace shows the case spawning one. It is dropped, and recorded with its evidence, only when at least GUARD_EVIDENCE_MIN_RUNS saved
    runs of the case on that account were traced and none of them spawned it: no evidence means reachable."""
    kept, gone = [], []
    for cid, acct in units:
        ns = names.get(acct, set())
        own = by_id[cid]["accounts"].get(acct)
        hit = lambda x: any(x == n or str(x).startswith(n) for n in ns)  # noqa: E731
        spawned, runs = evidence.get((cid, acct), (set(), 0))
        if (own and hit(own)) or any(hit(x) for x in spawned):
            kept.append((cid, acct))
        elif runs >= GUARD_EVIDENCE_MIN_RUNS:
            gone.append({"case": cid, "account": acct, "reason": "not reachable by this patch",
                         "evidence": f"{runs} saved traced run(s) of this case on {acct}, none spawned {sorted(ns)}; its own agent is {own!r}"})
        else:
            kept.append((cid, acct))
    return kept, gone


def pass_k(rows, k=GUARD_REPEATS):
    """{unit: True when the unit has at least k runs and every one passed} (pass^k)."""
    out = {}
    for r in rows:
        out.setdefault((r["case"], r["account"]), []).append(bool(r["ok"]))
    return {u: len(v) >= k and all(v) for u, v in out.items()}


def guard_regressed(base_rows, cand_rows, k=GUARD_REPEATS):
    """True when a guard unit passed pass^k on the baseline and does not on the candidate (units present on both arms)."""
    a, b = pass_k(base_rows, k), pass_k(cand_rows, k)
    return any(a[u] and not b[u] for u in set(a) & set(b))


def untrusted_cases(cases, record=None):
    """{case id: reason} of the cases whose check kind is `untrusted` (check_kinds.py, A2.25): their verdict can be forged by code a leaf wrote, so under the
    experiment sandbox they are never a target, pool, critical or holdout unit. `record`: the check-kind record (default: check_kinds.json)."""
    import check_kinds
    rec = check_kinds.load_record() if record is None else record
    return {c["id"]: check_kinds.reason_of(c["id"], rec) for c in cases if check_kinds.kind_of(c["id"], rec) == "untrusted"}


def select_units(s, cases, doc, faulty, accounts, boxed=None, kinds=None):
    """{"targets", "pool", "hold", "crit", "excluded", "not_live", "untrusted", "gaps"}: lists of (case, account); not_live: case ids; untrusted: {case id:
    reason}; gaps: critical case ids that are untrusted. Targets: target_cases. Pool: the decision set. Never a suspect unit, never a case with an open fault,
    never a holdout case as target or pool, never a draft case in the pool. `boxed` (default: the experiment sandbox is on): a case that needs a rendered page
    (not live) or whose check is untrusted is left out of every list before any session starts. `kinds`: the check-kind record (a test seam)."""
    import run
    boxed = run.sandbox_wanted() if boxed is None else boxed
    parsed, by_id = s["overlay"], {c["id"]: c for c in cases}
    not_live = sorted(c["id"] for c in cases if boxed and needs_render(c))
    untrusted = untrusted_cases(cases, kinds) if boxed else {}
    gaps = sorted(c["id"] for c in cases if c.get("critical") and c["id"] in untrusted and c.get("tier") not in ("holdout", "draft"))
    suspect = {(u["case"], u["account"]) for u in (doc or {}).get("bands", {}).get("suspect", [])}
    decision = [(u["case"], u["account"]) for u in (doc or {}).get("bands", {}).get("decision", [])]

    def usable(cid, a):
        c = by_id[cid]
        if a not in accounts or a not in c["accounts"]:
            return False
        return SO.applies(parsed["label"], c["accounts"][a]) if parsed["type"] == "seat" else True

    def banned(cid, a):
        return cid in faulty or (cid, a) in suspect or cid in not_live or cid in untrusted
    for t in s["target_cases"]:
        if t not in by_id:
            raise ValueError(f"target case {t!r} is not a known case")
        if by_id[t].get("tier") == "holdout":
            raise ValueError(f"target case {t!r} is a holdout case: holdouts are never targets")
    cand = [(t, a) for t in s["target_cases"] for a in accounts if usable(t, a)]
    targets = [u for u in dict.fromkeys(cand) if not banned(*u)]
    excluded = [u for u in dict.fromkeys(cand) if banned(*u)]
    pool = [u for u in dict.fromkeys(decision) if u not in targets and u[0] in by_id and by_id[u[0]].get("tier") not in ("holdout", "draft")
            and usable(*u) and not banned(*u)]
    random.Random(s["seed"]).shuffle(pool)
    hold = [(c["id"], a) for c in cases if c.get("tier") == "holdout" for a in accounts if usable(c["id"], a) and c["id"] not in not_live and c["id"] not in untrusted]
    crit = [(c["id"], a) for c in cases if c.get("critical") and c.get("tier") not in ("holdout", "draft") for a in accounts
            if usable(c["id"], a) and not banned(c["id"], a)]
    return {"targets": targets, "pool": pool, "hold": hold, "crit": crit, "excluded": excluded, "not_live": not_live, "untrusted": untrusted, "gaps": gaps}


def _placeholder(out, spec_id):
    """Replace `out` atomically with a rejected, inconclusive result: whatever a previous run left there must never be read as this run's answer."""
    lifecycle._write_atomic(out, json.dumps({"id": spec_id, "verdict": "inconclusive", "decision": "reject", "reasons": ["run did not complete"], "rule": "",
                                              "spend_usd": 0.0, "pairs": 0, "units": 0}, indent=1) + "\n")


def cli_version():
    """Installed Claude CLI version (no model call); "unknown" when it cannot be read."""
    try:
        p = subprocess.run(["claude", "--version"], capture_output=True, text=True, timeout=30)
        return (p.stdout.strip().split() or ["unknown"])[0]
    except (OSError, subprocess.SubprocessError):
        return "unknown"


def proof_kind(kind):
    return "rule-memory" if kind == "rule" and RULE_CHANNEL == "memory" else kind


def has_proof(kind, cli, path=None):
    """True when the latest probe of this overlay kind, probe design and CLI version proved delivery (a later failed probe withdraws it)."""
    rows = [r for r in lifecycle._read_jsonl(path or PROOFS) if r.get("kind") == kind and r.get("cli") == cli and r.get("design") == PROBE_DESIGN]
    return cli != "unknown" and bool(rows) and rows[-1].get("proven") is True


def record_proof(kind, cli, proven, component, spend, path=None):
    lifecycle._append(path or PROOFS, json.dumps({"ts": lifecycle._now(), "kind": kind, "cli": cli, "design": PROBE_DESIGN, "proven": bool(proven),
                                                  "component": component, "spend_usd": spend}))


UNAFFORDABLE = "unaffordable"  # A2.29: the decision of a spec whose guard sets do not fit usd_max: nothing ran, nothing was measured, the change is not judged


def _guard_plan(s, cases=None, history=None, sets_path=None, faults=None, accounts_available=None, trace_dir=None):
    """The units of a validated spec and the guard-set reserve, exactly as run_experiment computes them before its first session (no session, no model)."""
    parsed = s["overlay"]
    cases = cases if cases is not None else load_cases()
    by_id = {c["id"]: c for c in cases}
    hist = history if isinstance(history, list) else stats.load(history)[0]
    faulty = lifecycle.open_fault_cases(faults)
    doc = lifecycle.load_sets(sets_path) if sets_path else None
    doc = doc or lifecycle.sets_doc(hist, faults=faulty)
    accounts = accounts_available if accounts_available is not None else _accounts_for(parsed)
    accounts = [a for a in accounts if not s["accounts"] or a in s["accounts"]]
    u = select_units(s, cases, doc, faulty, accounts)
    hold, crit = u["hold"], u["crit"]
    names = seat_names(parsed, accounts)  # A2.12: for an agent:/annex: patch the guard sets are the cases that reach the patched seat
    not_reachable, holdout_gone = [], 0
    if names is not None:
        ev = trace_evidence(trace_dir if trace_dir is not None else lifecycle.RESULTS / "runs")
        hold, gone_h = guard_reach(hold, by_id, names, ev)
        crit, gone_c = guard_reach(crit, by_id, names, ev)
        not_reachable = gone_c  # holdout ids are never written into a result: only their number
        holdout_gone = len(gone_h)
    est = _est_costs(hist)
    reserve = 2 * GUARD_REPEATS * sum(est(c) for c, _ in hold + crit)  # the guard sets: every unit, GUARD_REPEATS rounds, both arms, whatever the target's repeats
    return {"cases": cases, "by_id": by_id, "hist": hist, "accounts": accounts, "u": u, "targets": u["targets"], "hold": hold, "crit": crit,
            "not_reachable": not_reachable, "holdout_gone": holdout_gone, "est": est, "reserve": reserve}


def _cost_numbers(s, g):
    return {"reserve_usd": round(g["reserve"], 2), "usd_max": s["usd_max"], "holdout_units": len(g["hold"]), "critical_units": len(g["crit"]),
            "repeats": GUARD_REPEATS, "arms": 2}


def unaffordable(s, g, fp):
    """A2.29: the result of a spec whose guard sets do not fit usd_max, decided before any session: decision UNAFFORDABLE (never `reject`: nothing was
    measured, so it says nothing against the change), spend 0, and the numbers."""
    n = _cost_numbers(s, g)
    why = (f"unaffordable: the guard sets alone cost about {n['reserve_usd']:.2f} USD ({n['holdout_units']} holdout + {n['critical_units']} critical units x 2 arms "
           f"x {GUARD_REPEATS} repeats) and usd_max is {s['usd_max']}: nothing ran (raise usd_max or run_usd, or narrow the patch)")
    return {"id": s["id"], "kind": s["kind"], "overlay": s["overlay"].get("label") or s["overlay"]["component"], "verdict": "inconclusive", "decision": UNAFFORDABLE,
            "unaffordable": n, "reasons": [why], "rule": "", "spend_usd": 0.0, "pairs": 0, "units": 0, "footprint_delta_bytes": fp,
            "guard": {"repeats": GUARD_REPEATS, "holdout_units": len(g["hold"]), "critical_units": [list(x) for x in g["crit"]], "not_reachable": g["not_reachable"]}}


def precheck(spec, **seams):
    """A2.29: the cost pre-check alone, for a caller that has not paid anything yet (the executor runs it before a builder session and before an
    acceptance): -> {"id", "affordable", reserve_usd, usd_max, holdout_units, critical_units, repeats, arms}. No session, no model, no AC check."""
    s = validate_spec(spec)
    g = _guard_plan(s, **seams)
    return {"id": s["id"], "affordable": g["reserve"] <= s["usd_max"] + 1e-9, **_cost_numbers(s, g)}


def run_experiment(spec, runner=None, *, cases=None, history=None, sets_path=None, faults=None, ac_fn=None, out=None, rows_dir=None,
                   accounts_available=None, footprint_fn=None, proofs=None, cli_fn=None, trace_dir=None):
    """Run the experiment and return the result dict (also written to `out` when given). Seams for tests: `runner(job) -> record` (a runner may
    carry `caveats`), `cases` (dicts with id, tier, accounts, critical), `history` (rows list or path), `sets_path`, `faults`, `ac_fn`,
    `accounts_available`, `footprint_fn(parsed, accounts) -> int`, `rows_dir`, `proofs` (the overlay-proofs file), `cli_fn`, `trace_dir` (saved runs scanned
    for the spawn evidence of A2.12). `out` is replaced by a
    rejected placeholder FIRST and only a completed run overwrites it. Raises ValueError (invalid spec, unsupported component, unproven overlay) and
    OnBattery (not started). A runner exception, a spend ceiling or battery power appearing mid-run end the experiment as `inconclusive` / `reject`."""
    if out:
        _placeholder(out, spec.get("id") if isinstance(spec, dict) and isinstance(spec.get("id"), str) else None)
    import clis
    if clis.current() != "claude":   # overlays are Claude flags (--settings, --agents, --plugin-dir) and the USD cap is Claude's
        raise ValueError(f"experiments run under claude only (EVAL_CLI={clis.current()}): their overlays and spend cap are Claude "
                         "features. Measure another CLI with run.py --cli instead.")
    s = validate_spec(spec)
    kind, parsed, seed, cap = s["kind"], s["overlay"], s["seed"], s["usd_max"]
    if parsed["type"] == "patch":  # a patch overlay is only used once a real run has shown the model receives it
        pk, cli = proof_kind(ablate.parse(parsed["component"])[0]), (cli_fn or cli_version)()
        if not has_proof(pk, cli, proofs):
            raise ValueError(f"unproven overlay: run experiment.py probe (no recorded proof for kind {pk!r} on Claude CLI {cli}, probe design {PROBE_DESIGN})")
    ac = ac_fn or _ac_ok
    if not ac():
        raise OnBattery("battery power: an experiment calls a model and never starts on battery")
    g = _guard_plan(s, cases, history, sets_path, faults, accounts_available, trace_dir)
    cases, by_id, hist, accounts, u, est = g["cases"], g["by_id"], g["hist"], g["accounts"], g["u"], g["est"]
    targets, hold, crit, not_reachable, holdout_gone, reserve = g["targets"], g["hold"], g["crit"], g["not_reachable"], g["holdout_gone"], g["reserve"]
    fp = (footprint_fn or _footprint)(parsed, accounts)
    if reserve > cap + 1e-9:  # A2.29: computed before the first session: the guard sets alone do not fit. Nothing was measured: not a reject
        result = unaffordable(s, g, fp)
        if out:
            lifecycle._write_atomic(out, json.dumps(result, indent=1, ensure_ascii=False) + "\n")
        return result
    chosen = targets + u["pool"]
    reasons, notes = [], []
    reasons += [f"target case {t!r} needs a rendered page: not live in an experiment sandbox, so it cannot be measured" for t in s["target_cases"] if t in u["not_live"]]
    if u["not_live"]:
        notes.append(f"{len(u['not_live'])} case(s) need a rendered page and are left out before any session starts (not live in an experiment sandbox): "
                     + ", ".join(u["not_live"]))
    reasons += [f"target case {t!r} has an untrusted check ({u['untrusted'][t]}): its verdict can be forged by code a leaf wrote, so it cannot be measured" for t in s["target_cases"] if t in u["untrusted"]]
    if u["untrusted"]:
        notes.append(f"{len(u['untrusted'])} case(s) have an untrusted check and are left out of the targets, the pool, the critical set and the holdout before any session starts (A2.25): "
                     + ", ".join(sorted(u["untrusted"])[:12]) + (" ..." if len(u["untrusted"]) > 12 else ""))
    if u["gaps"]:
        notes.append("GUARD GAP: critical case(s) with an untrusted check are not guarded in this experiment: " + ", ".join(u["gaps"]))
    if kind == "edit":
        if not s["target_cases"]:
            reasons.append("an edit needs target_cases: a non-empty list of promoted cases")
        reasons += [f"target case {t!r} is a draft case: only promoted cases can be targets of an edit" for t in s["target_cases"] if by_id[t].get("tier") == "draft"]
    n_tu = len(targets)
    pair_path = kind == "edit" and len({c for c, _ in targets}) < EDIT_BOOT_MIN_CASES
    if s["repeats"]:
        rep, how = s["repeats"], "spec"
    else:
        sub = [r for r in hist if (r["case"], r["account"]) in set(chosen)]
        rec = stats.plan(sub, "", None, s["delta"])[1] if sub else None
        rep, how = (min(max(rec, 1), MAX_REPEATS), "stats plan") if rec else (DEFAULT_REPEATS, "default (stats plan not estimable)")
        if pair_path and n_tu and rep * n_tu < PAIRS_MIN:
            rep, how = min(-(-PAIRS_MIN // n_tu), MAX_REPEATS), how + f"; raised so the {n_tu} target units give at least {PAIRS_MIN} pairs"
    main, planned = [], 0.0
    for unit in chosen:
        c = 2 * rep * est(unit[0])
        if planned + c + reserve <= cap:
            main.append(unit)
            planned += c
    main_set, target_set = set(main), set(targets)
    crit_extra = list(crit)  # A2.12: every critical unit runs in the guard phase (GUARD_REPEATS rounds), judged there; main-set rows of a critical unit do not stand in for it
    n_t = len([x for x in main if x in target_set])
    pair_path = kind == "edit" and len({c for c, x in main if (c, x) in target_set}) < EDIT_BOOT_MIN_CASES
    complete = not reasons
    if kind == "edit":
        if complete and pair_path and rep * n_t < PAIRS_MIN:
            complete = False
            reasons.append(_too_few(rep * n_t, len(targets) * rep, PAIRS_MIN, "target pairs", cap, rep))
        elif complete and not pair_path and n_t < stats.MIN_UNITS:
            complete = False
            reasons.append(_too_few(n_t, len(targets), stats.MIN_UNITS, "target units", cap, rep))
    elif len(main) < stats.MIN_UNITS:
        complete = False
        reasons.append(_too_few(len(main), len(chosen), stats.MIN_UNITS, "units", cap, rep))
    result = {"id": s["id"], "kind": kind, "overlay": parsed.get("label") or parsed["component"], "repeats": rep, "repeats_source": how,
              "guard_gaps": u["gaps"], "untrusted_cases": sorted(u["untrusted"]),
              "cases": {"main": [list(x) for x in main], "holdout": len(hold), "critical": [list(x) for x in crit],
                        "excluded": [list(x) for x in u["excluded"]]}}
    rows_path = Path(rows_dir or lifecycle.RESULTS / "experiments") / f"{s['id']}.rows.jsonl"
    hrows_path = rows_path.with_name(f"{s['id']}.holdout-rows.jsonl")  # holdout rows in their own file: whitelisted fields, and the name the fence denies
    result["rows"] = str(rows_path)
    arms = {k: [] for k in ("base", "cand", "hbase", "hcand", "cbase", "ccand")}
    all_rows, hold_rows, spend, pairs = [], [], 0.0, 0
    booked = []
    ran, errored = {"base": 0, "cand": 0}, {"base": 0, "cand": 0}
    scratch = Path(tempfile.mkdtemp(prefix=f"experiment-{s['id']}-"))
    try:
        if complete:
            runner = runner or Runner(parsed, accounts, scratch, scratch / "runs")  # patch overlays are built (and may be Unsupported) before any spend
            result["caveats"] = list(getattr(runner, "caveats", []))

            def one(unit, arm, bucket, floor):
                nonlocal spend
                case = by_id[unit[0]]
                budget = min(run_ceiling(case, s["run_usd"]), cap - spend - floor)
                rec = runner({"case": case, "account": unit[1], "arm": arm, "overlay": parsed, "budget": budget})
                cost, noted = book_cost(None if rec.get("cost_missing") else rec.get("cost"), budget)
                if noted:
                    booked.append(f"{unit[0]}/{unit[1]}/{arm}")
                ran[arm] += 1
                errored[arm] += bool(rec.get("error"))
                row = {"case": unit[0], "account": unit[1], "arm": arm, "ok": rec.get("ok") is True, "cost": cost,
                       **{k: rec[k] for k in stats.TOKENS if k in rec}, "turns": rec.get("turns"), "secs": rec.get("secs")}
                spend += cost
                bucket.append(row)
                if case.get("tier") == "holdout":
                    hold_rows.append(lifecycle.holdout_row({**rec, **row}))
                else:
                    all_rows.append({**row, "notes": str(rec.get("notes", ""))[:200]})

            def pair(unit, b, c, floor, what):
                nonlocal complete
                if not ac():
                    complete = False
                    reasons.append("battery power appeared: stopped cleanly")
                    return False
                if spend + 2 * run_ceiling(by_id[unit[0]], s["run_usd"]) > cap - floor + 1e-9:  # worst case: both runs end at their ceiling
                    complete = False
                    reasons.append(f"spend ceiling usd_max={cap} reached before the planned {what} finished (the next pair could cost up to "
                                   f"{2 * run_ceiling(by_id[unit[0]], s['run_usd']):.2f}; lower run_usd or raise usd_max)")
                    return False
                one(unit, "base", b, floor)
                if cap - spend - floor <= 0.01:
                    complete = False
                    reasons.append(f"spend ceiling usd_max={cap} reached inside a pair")
                    return False
                one(unit, "cand", c, floor)
                return True
            try:
                for _ in range(rep):
                    for unit in main:
                        if not pair(unit, arms["base"], arms["cand"], reserve, f"{rep} rounds"):
                            raise StopIteration
                        pairs += 1
                for _ in range(GUARD_REPEATS):
                    for unit in hold:
                        if not pair(unit, arms["hbase"], arms["hcand"], 0.0, "holdout runs"):
                            raise StopIteration
                    for unit in crit_extra:
                        if not pair(unit, arms["cbase"], arms["ccand"], 0.0, "critical runs"):
                            raise StopIteration
            except StopIteration:
                pass
            except Exception as e:  # noqa: BLE001 - a runner failure ends the experiment cleanly, never a half-finished admit
                complete = False
                reasons.append(f"runner error: {type(e).__name__} (the message is withheld: it may quote a holdout reply)")
    finally:
        shutil.rmtree(scratch, ignore_errors=True)
    if booked:
        notes.append(f"cost missing, non-numeric, non-finite or negative for {len(booked)} run(s), booked at the run's budget ceiling: {', '.join(booked[:5])}")
    if ran["base"] and errored["base"] > BASE_ERR_MAX * ran["base"]:  # the baseline is the known harness: its runner errors are the instrument's
        complete = False
        reasons.append(f"{errored['base']} of {ran['base']} baseline runs ended in a runner error (timeout or CLI failure): the measurement is not usable")
    # ---- analysis
    tset = target_set if kind == "edit" else None
    sel = lambda rows, keep: [r for r in rows if keep((r["case"], r["account"]))]  # noqa: E731
    if tset is None:
        an = analyse(arms["base"], arms["cand"], seed)
        others = {"units": len({(r["case"], r["account"]) for r in arms["base"]} - target_set)}  # units the caller named are not independent breadth
        o_worse = False
    else:
        tb, tc = sel(arms["base"], lambda k: k in tset), sel(arms["cand"], lambda k: k in tset)
        if pair_path:
            an = analyse_pairs(tb, tc)
            result["analysis"] = "paired-run exact McNemar (stratified by case)"
            result["claim"] = (f"limited to the {an['units']} target case(s) {sorted({k[0] for k in main if k in tset})}: no claim about any other case"
                               f"; {an['pairs']} pairs, discordant (baseline fail -> pass, pass -> fail) = {an['discordant']}")
            result["target_pairs"], result["strata"] = an["pairs"], an["strata"]
        else:
            an = analyse(by_case(tb), by_case(tc), seed)
            result["analysis"] = "cluster bootstrap over cases"
        ob, oc = sel(arms["base"], lambda k: k not in tset), sel(arms["cand"], lambda k: k not in tset)
        oa = analyse(ob, oc, seed)
        others, o_worse = oa, others_got_worse(oa)
    crit_set = set(crit)
    hold_cases = {c for c, _ in hold}
    holdout = {"n": len(arms["hcand"]), "passed": sum(r["ok"] for r in arms["hcand"]), "baseline_passed": sum(r["ok"] for r in arms["hbase"]),
               "cases": len(hold_cases), "vacuous": len(hold_cases) < HOLDOUT_MIN_CASES}
    holdout["regressed"] = guard_regressed(arms["hbase"], arms["hcand"])  # A2.12: a holdout unit that passed all GUARD_REPEATS runs on the baseline and not on the candidate
    critical = {"regressed": guard_regressed(arms["cbase"], arms["ccand"])}
    if holdout["vacuous"]:
        notes.append(f"only {len(hold_cases)} holdout case(s) (fewer than {HOLDOUT_MIN_CASES}): the holdout check is vacuous")
    if not crit:
        notes.append("no case is tagged critical yet: the critical check is vacuous")
    verdict = an["verdict"] if complete else "inconclusive"
    ci = an["pass"]["ci"]
    decision, why, rule = decide(kind, verdict, None if ci is None else ci[0], an["cost"]["a"], an["cost"]["b"], holdout["regressed"], critical["regressed"],
                                 fp, complete, o_worse, critical_n=len(crit), holdout_vacuous=holdout["vacuous"], nontarget_units=others["units"],
                                 spend=spend, usd_max=cap, live_units=len({(r["case"], r["account"]) for r in arms["base"] if r["ok"]}))
    import judge  # which judge graded this run; with judge.required an internal judge never admits (the loop must win on the frozen one)
    jd = judge.describe()
    result["judge"] = {"source": jd["source"], "commit": jd["commit"], "required": jd["required"]}
    if jd["required"] and jd["source"] != "external":
        decision, why = "reject", ["an external frozen judge is required (harness.json judge.required) and none is configured"] + list(why)
    result.setdefault("caveats", [])
    result["guard"] = {"repeats": GUARD_REPEATS, "judged": f"pass^{GUARD_REPEATS}", "holdout_units": len(hold), "holdout_not_reachable": holdout_gone,
                       "critical_units": [list(x) for x in crit], "not_reachable": not_reachable}
    result.update({"verdict": verdict, "pass": an["pass"], "cost": an["cost"], "tokens": an["tokens"], "holdout": holdout, "critical": critical,
                   "footprint_delta_bytes": fp, "pairs": pairs, "units": an["units"], "spend_usd": round(spend, 4), "decision": decision,
                   "reasons": reasons + why + notes, "rule": rule})
    rows_path.parent.mkdir(parents=True, exist_ok=True)
    rows_path.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in all_rows))
    if hold_rows:
        hrows_path.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in hold_rows))
    if out:
        lifecycle._write_atomic(out, json.dumps(result, indent=1, ensure_ascii=False) + "\n")
    return result


def _too_few(fit, eligible, need, word, cap, rep):
    """Reason text when the experiment has too few units: it says which limit was hit, the supply of eligible units or the budget."""
    if eligible < need:
        return (f"only {eligible} eligible {word} (suspect, faulted, draft and holdout cases are never chosen); {need} are needed: add promoted target cases "
                "or wait for more history")
    return (f"only {fit} of {eligible} eligible {word} fit the budget (usd_max={cap}, {rep} repeats, after reserving the holdout and critical runs); "
            f"{need} are needed: raise usd_max or lower run_usd")


def _footprint(parsed, accounts):
    """Bytes the component changes by, the worst case over the accounts where it exists (see the module docstring)."""
    import run
    t = parsed["type"]
    if t == "seat":
        return 0
    best = None
    for a in accounts:
        try:
            _, _, orig = component_original(parsed["component"], run.ACCOUNTS[a]["dir"], run.HOME)
        except ValueError:
            continue
        d = len(parsed["text"].encode()) - len(orig.encode()) if t == "patch" else -len(orig.encode())
        best = d if best is None else max(best, d)
    return best or 0


# =============================================================================================== the live proof (probe)
def harness_digest(home=None):
    """Hashes that must be identical before and after a run: both accounts' extended harness hash (config files, agents, skills, annexes,
    core), the codex agent definitions, and the top-level listing of each account's skills/agents/plugins dirs."""
    home = Path(home or Path.home())
    h = hashlib.sha256()
    for f in sorted((home / ".codex" / "agents").glob("*.toml")):
        h.update(str(f).encode() + f.read_bytes())
    listing = {}
    for d in (home / ".claude", home / ".config" / "claude-corporate"):
        for imp, size in sorted(footprint.claude_md(d, home).items()):  # CLAUDE.md and every file it imports (rule files, the user-model card)
            h.update(str(imp).encode() + imp.read_bytes())
        for sub in ("skills", "agents", "plugins"):
            p = d / sub
            listing[str(p)] = sorted(x.name for x in p.iterdir()) if p.is_dir() else []
    return {"hver": {a: footprint.hver(a, home) for a in ("personal", "corporate")}, "codex_agents": h.hexdigest()[:10],
            "listing": hashlib.sha256(json.dumps(listing, sort_keys=True).encode()).hexdigest()[:10]}


PROBE_PROMPTS = {
    "rule": "In your context find the line that starts with {head!r}. Reply with exactly that one line, verbatim, and nothing else. If no such line exists, reply NONE.",
    "agent": "In your context find the line that starts with {head!r}. Reply with exactly that one line, verbatim, and nothing else. If no such line exists, reply NONE.",
    "skill": "Use the Skill tool to load the skill whose name is, or ends with, {name!r}. Then reply with exactly the line of its instructions that starts with "
             "{head!r}, verbatim, and nothing else. If you cannot load it or the line does not exist, reply NONE.",
    "annex": "Your instructions point to an annex file. Open it with the Read tool, then reply with exactly the line of that file that starts with {head!r}, "
             "verbatim, and nothing else. If you cannot open it or the line does not exist, reply NONE.",
}
PROBE_TOOLS = {"rule": ["--tools", ""], "agent": ["--tools", ""], "skill": ["--tools", "Skill"], "annex": ["--tools", "Read"]}  # the least each kind needs


def _cheap(ov, model):
    """The overlay's agent entries on the probe model (and no effort pin), so a probe never runs a seat's own, dearer model. Applied to both arms."""
    for d in ov["agents"].values():
        d["model"] = model
        d.pop("effort", None)
    return ov


def probe(components, account="personal", model="haiku", usd_max=PROBE_USD_MAX, nonce=None, claude_fn=None, ac_fn=None, home=None, tmp=None, cfg=None,
          proofs=None, cli_fn=None):
    """Real-run proof of the patch overlay, per component (cost cap `usd_max` per component, at most PROBE_USD_MAX). A marker is appended to the first
    content line of the component's text; a case-free minimal `claude -p` run per arm is asked to quote that line. BOTH arms go through the overlay
    channel (baseline: the original text, candidate: the marked text), and the model gets only the tool its kind needs: a skill is loaded with the
    Skill tool (the only tool), an annex is opened with Read (the only tool, through the seat that points to it), a rule or agent body is read from
    the context. Proven = the baseline quotes the original line and not the marker, the candidate quotes the marker, the harness digest is the same
    before and after, and the working tree is empty. When `proofs` is a path, every component's outcome is appended to it (kind, CLI version, design)."""
    if not 0 < usd_max <= PROBE_USD_MAX:
        raise ValueError(f"usd_max is the cap per component and must be in (0, {PROBE_USD_MAX}]")
    if not (ac_fn or _ac_ok)():
        raise OnBattery("battery power: the probe calls a model")
    import run
    cfg, home = Path(cfg or run.ACCOUNTS[account]["dir"]), Path(home or run.HOME)
    nonce = nonce or hashlib.sha256(os.urandom(8)).hexdigest()[:6]
    scratch = Path(tempfile.mkdtemp(prefix="probe-", dir=tmp))
    wd = scratch / "wd"
    wd.mkdir()
    try:
        asks = []
        for i, comp in enumerate(components):
            kind, name, orig = component_original(comp, cfg, home)
            head = _first_line(orig)
            marker = f"OVL-MARK-{nonce}-{kind}"
            patched = orig.replace(head, f"{head} {marker}", 1)
            if not head or patched == orig:
                raise ValueError(f"{comp}: no content line to patch")
            arm_ov = {"baseline": _cheap(patch_overlay(comp, orig, cfg, home, scratch / f"o{i}" / "base"), model),
                      "candidate": _cheap(patch_overlay(comp, patched, cfg, home, scratch / f"o{i}" / "cand"), model)}
            asks.append((comp, kind, name, head, marker, arm_ov))
        before = harness_digest(home)
        res = {"account": account, "model": model, "cli": (cli_fn or cli_version)(), "design": PROBE_DESIGN, "components": []}
        total = 0.0
        fn = claude_fn or run.run_claude
        for comp, kind, name, head, marker, arm_ov in asks:
            seat = sorted(arm_ov["candidate"]["agents"])[0] if kind == "annex" else name
            extra_base = PROBE_TOOLS[kind] + ["--strict-mcp-config"] + ([] if kind == "skill" else ["--disable-slash-commands"]) + (["--agent", seat] if kind in ("agent", "annex") else [])
            prompt = PROBE_PROMPTS[kind].format(head=head[:40], name=name)
            arms, spend = {}, 0.0
            for arm in ("baseline", "candidate"):
                left = usd_max - spend
                budget = left if arm == "candidate" else usd_max / 2
                if left <= 0.005:
                    arms[arm] = {"skipped": "usd_max reached"}
                    continue
                o = fn(account, wd, prompt, model, overlay_args(extra_base, arm_ov[arm]), 300, budget, stream=False)
                cost, _ = book_cost(o.get("cost"), budget)
                spend += cost
                reply = o.get("reply", "") or ""
                arms[arm] = {"reply": reply.strip()[:300], "sees_marker": marker in reply, "sees_original_line": head.strip() in reply and marker not in reply,
                             "cost": cost, "error": o.get("error")}
            total += spend
            res["components"].append({"component": comp, "kind": kind, "marker": marker, "original_line": head, "arms": arms, "spend_usd": round(spend, 4),
                                      "delivered": bool(arms["candidate"].get("sees_marker")) and arms["baseline"].get("sees_original_line") is True
                                      and arms["baseline"].get("sees_marker") is False, "caveats": arm_ov["candidate"]["caveats"]})
        after = harness_digest(home)
        res.update({"spend_usd": round(total, 4), "harness_unchanged": before == after, "digest_before": before, "digest_after": after,
                    "working_tree_files": sorted(p.name for p in wd.iterdir())})
        clean = res["harness_unchanged"] and not res["working_tree_files"]
        for c in res["components"]:
            c["proven"] = c["delivered"] and clean
            if proofs is not None:
                record_proof(proof_kind(c["kind"]), res["cli"], c["proven"], c["component"], c["spend_usd"], proofs)
        return res
    finally:
        shutil.rmtree(scratch, ignore_errors=True)


# =============================================================================================== CLI
def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("--spec", required=True)
    r.add_argument("--out", required=True)
    r.add_argument("--history")
    r.add_argument("--sets")
    sub.add_parser("rules")
    pc = sub.add_parser("precheck")
    pc.add_argument("--spec", required=True)
    pc.add_argument("--history")
    pc.add_argument("--sets")
    p = sub.add_parser("probe")
    p.add_argument("--component", action="append", required=True)
    p.add_argument("--account", default="personal")
    p.add_argument("--model", default="haiku")
    p.add_argument("--usd-max", type=float, default=PROBE_USD_MAX, help=f"cap per component, at most {PROBE_USD_MAX}")
    a = ap.parse_args(argv)
    if a.cmd == "rules":
        print("\n".join(RULES.values()))
        return 0
    try:
        if a.cmd == "probe":
            print(json.dumps(probe(a.component, a.account, a.model, a.usd_max, proofs=PROOFS), indent=1))
            return 0
        if a.cmd == "precheck":
            try:
                spec = json.loads(Path(a.spec).read_text())
            except (OSError, ValueError) as e:
                raise ValueError(f"spec unreadable: {type(e).__name__}")
            print(json.dumps(precheck(spec, history=a.history, sets_path=a.sets)))
            return 0
        _placeholder(a.out, None)  # before anything can fail: a stale result must never outlive a run that did not complete
        try:
            spec = json.loads(Path(a.spec).read_text())
        except (OSError, ValueError) as e:
            raise ValueError(f"spec unreadable: {type(e).__name__}")
        res = run_experiment(spec, history=a.history, sets_path=a.sets, out=a.out)
        print(f"{res['id']}: {res['verdict']} -> {res['decision']} (spend ${res['spend_usd']}, {res['pairs']} pairs, {res['units']} units) -> {a.out}")
        return 0
    except ValueError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    except OnBattery as e:
        print(str(e), file=sys.stderr)
        return 3


if __name__ == "__main__":
    sys.exit(main())
