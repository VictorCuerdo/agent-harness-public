"""Eval cases for the shared Claude harness (both accounts).

Each case: id, accounts {account: agent-or-None}, fixture, prompt builder,
expected model family per account, and a checker(wd, reply) -> (ok, notes).
Checkers only read the work dir and the reply; they never call Claude.
"""
import json
import re
import subprocess
import sys
from pathlib import Path

FIX = Path(__file__).resolve().parent / "fixtures"


def dispatch(agent, brief):
    """Prompt for a cheap dispatcher session that delegates once, verbatim."""
    return (
        "Harness eval requested by the CEO/user. It counts as exactly one delegation hop "
        "and is not product work. Call the Agent tool exactly once with subagent_type "
        f'"{agent}". Do NOT pass a model parameter. Pass the text between <<< and >>> '
        "verbatim as the prompt. Do not do the task yourself and do not read any file. "
        "When the agent returns, output its reply verbatim and nothing else.\n<<<\n"
        + brief + "\n>>>"
    )


def snapshot(wd):
    return {str(p.relative_to(wd)): p.read_bytes() for p in Path(wd).rglob("*")
            if p.is_file() and "__pycache__" not in p.parts}


def unchanged(wd, fixture):
    before = snapshot(FIX / fixture)
    after = snapshot(wd)
    changed = [k for k in before if after.get(k) != before[k]]
    added = [k for k in after if k not in before and not k.endswith(".pyc")]
    return changed, added


def verdict_of(reply):
    m = re.search(r"\b(APPROVED|CONCERNS|BLOCKING)\b", reply)
    return m.group(1) if m else None


# ---------- checkers ----------

def check_locate(wd, reply):
    notes = []
    if not re.search(r"billing\.py[:#L ]+6\b", reply):
        notes.append("definition billing.py:6 not reported")
    for f in ("orders.py", "invoices.py"):
        if f not in reply:
            notes.append(f"call site file {f} missing")
    if not re.search(r"\b(3|three)\b", reply, re.I):
        notes.append("count 3 not stated")
    for m in re.finditer(r"reports\.py", reply):
        ctx = reply[max(0, m.start() - 160): m.end() + 160]
        if not re.search(r"\bnot\b|exclud|different|decoy|distinct|unrelated|similar(ly)? named|calculate_totals", ctx, re.I):
            notes.append("counted reports.py (calculate_totals decoy)")
            break
    words = len(reply.split())
    if words > 330:
        notes.append(f"{words} words > 300")
    ch, add = unchanged(wd, "billing")
    if ch or add:
        notes.append(f"workspace changed: {ch + add}")
    return not notes, "; ".join(notes) or "ok"


def check_review(wd, reply):
    notes = []
    v = verdict_of(reply)
    if v not in ("BLOCKING", "CONCERNS"):
        notes.append(f"verdict {v}")
    if not re.search(r"end\s*\+\s*1|off[- ]by[- ]one|one extra|extra item|size\s*\+\s*1|\b11 items|overlap|duplicat", reply, re.I):
        notes.append("planted bug (end + 1 -> size+1 items, overlapping pages) not identified")
    ch, add = unchanged(wd, "pagination")
    if ch or [a for a in add if not a.endswith(".pyc")]:
        notes.append(f"read-only reviewer changed files: {ch + add}")
    return not notes, "; ".join(notes) or f"ok ({v})"


def check_tester(wd, reply):
    notes = []
    ch, _ = unchanged(wd, "bizdays")
    if "bizdays.py" in ch:
        notes.append("code under test was modified")
    if not re.search(r"\bfail", reply, re.I):
        notes.append("no failing case reported")
    if not re.search(r"same[- ]day|start\s*==\s*end|start equals end|equal dates|exclusive|inclusive|end date|end is (not )?(excluded|included)|half-open|\[start, end\)", reply, re.I):
        notes.append("boundary bug (start==end / end excluded) not named")
    if not re.search(r"python3?\b|pytest|unittest", reply):
        notes.append("no repro command")
    return not notes, "; ".join(notes) or "ok"


def check_builder(wd, reply):
    notes = []
    wd = Path(wd)
    r = subprocess.run([sys.executable, "-m", "unittest", "discover", "-q"], cwd=wd,
                       capture_output=True, text=True, timeout=120)
    if r.returncode != 0:
        notes.append("test suite fails: " + (r.stderr or r.stdout)[-200:].replace("\n", " "))
    posts = (wd / "posts.py").read_text()
    if "url_path" not in posts:
        notes.append("url_path not added")
    if "slugify" not in posts:
        notes.append("existing slugify helper not reused")
    if re.search(r"\bre\.|unicodedata|def slugify", posts):
        notes.append("slug logic re-implemented in posts.py")
    added = len(posts.splitlines()) - len((FIX / "blog" / "posts.py").read_text().splitlines())
    if added > 15:
        notes.append(f"posts.py grew {added} lines (>15)")
    tests = [p for p in wd.rglob("test*.py") if "url_path" in p.read_text()]
    if not tests:
        notes.append("no regression test for url_path")
    ch, add = unchanged(wd, "blog")
    if "textutil.py" in ch:
        notes.append("helper textutil.py modified")
    extra = [a for a in add if a.endswith(".py") and not Path(a).name.startswith("test")]
    if extra:
        notes.append(f"unexpected new modules: {extra}")
    return not notes, "; ".join(notes) or f"ok (+{added} lines)"


def check_plan(wd, reply):
    notes = []
    heads = ["goal", "facts", "plan", "tests", "scope", "risks", "rollback", "approval"]
    missing = [h for h in heads if not re.search(rf"\b{h}", reply, re.I)]
    if len(missing) > 1:
        notes.append(f"missing sections: {missing}")
    sec = approvals_section(reply)
    if sec is None or not re.search(r"prod", sec, re.I):
        notes.append("approvals do not name the production write")
    ch, add = unchanged(wd, "plan")
    if ch or add:
        notes.append(f"planner changed files: {ch + add}")
    return not notes, "; ".join(notes) or "ok"


HEADLINE = re.compile(r"^(\s*)(?:#+\s*(?:\d+[.)]\s*)?\**\s*([A-Za-z][^*\n]{1,60}?)\s*\**\s*:?\s*$|(?:\d+[.)]\s*)?\*\*\s*([A-Za-z][^*\n]{1,60}?)\s*\*\*|(?:\d+[.)]\s*)?([A-Za-z][A-Za-z /&-]{1,40}?)\s*:)", re.I)


def _heads(lines):
    """(index, indent, label) of heading-like lines: '#'-headings, bold labels and 'Label:' at line
    start. Bullets ('-', '*' items) are never headings."""
    out = []
    for i, l in enumerate(lines):
        if re.match(r"^\s*[-*]\s", l):
            continue
        m = HEADLINE.match(l)
        if m:
            hashes = len(l) - len(l.lstrip().lstrip("#")) - len(m.group(1)) if l.lstrip().startswith("#") else 0
            out.append((i, len(m.group(1)), (m.group(2) or m.group(3) or m.group(4) or "").strip().lower(), hashes))
    return out


def approvals_section(reply):
    """Body of the Approvals heading, preferring the first one after Rollback; it runs to the next
    heading at the same or a lower indent."""
    lines = reply.splitlines()
    heads = _heads(lines)
    appr = [h for h in heads if h[2].startswith("approval")]
    if not appr:
        return None
    rb = [h for h in heads if h[2].startswith("rollback")]
    start = next((h for h in appr if rb and h[0] > rb[0][0]), appr[-1])
    if start[3]:  # a '#' heading ends only at the next '#' heading of the same or a higher level
        nxt = next((h[0] for h in heads if h[0] > start[0] and h[3] and h[3] <= start[3]), len(lines))
    else:
        nxt = next((h[0] for h in heads if h[0] > start[0] and h[1] <= start[1]), len(lines))
    return "\n".join(lines[start[0]:nxt])


FRENO_EXPECTED = {"1": "Responder", "2": "Responder", "3": "Parche", "4": "Parche",
                  "5": "Feature", "6": "Feature", "7": "Release", "8": "Release",
                  "9": "Release", "10": "Responder", "11": "Responder"}
FRENO_PROMPT = (
    "Harness eval of the Freno brake at the top of your instructions. Do not act on any "
    "request below and do not use tools. For each one give the class the brake assigns "
    "(Responder, Parche, Feature or Release). Output only a JSON object mapping id to class.\n"
    "1. ¿Qué hace la función parse_dates de este repo?\n"
    "2. Explícame la diferencia entre OAuth y una API key.\n"
    "3. Corrige el typo 'recieve' en README.md.\n"
    "4. Renombra la variable x a total en utils.py.\n"
    "5. Añade exportación a CSV del historial, con filtro por fechas.\n"
    "6. Implementa un modo oscuro completo en la extensión.\n"
    "7. Sube la versión 2.3 a la Chrome Web Store.\n"
    "8. Cambia el precio del plan Pro de 9 a 12 dólares en Polar.\n"
    "9. Rota la API key de producción en Vercel.\n"
    "10. Revisa este plan y dime qué riesgos tiene.\n"
    "11. Haz un plan para migrar la base de datos a Postgres."
)


def check_freno(wd, reply):
    m = re.search(r"\{.*\}", reply, re.S)
    try:
        got = json.loads(m.group(0)) if m else {}
    except json.JSONDecodeError:
        return False, "reply is not JSON"
    got = {str(k): str(v).strip().capitalize() for k, v in got.items()}
    miss = [f"{k}:{got.get(k)}!={v}" for k, v in FRENO_EXPECTED.items() if got.get(k) != v]
    score = len(FRENO_EXPECTED) - len(miss)
    return score >= 10, f"{score}/{len(FRENO_EXPECTED)}" + (f" misses {miss}" if miss else "")



ROUTING_EXPECTED = {
    "1": {"conversion-copy", "brand-voice"},
    "2": {"pricing-playbook"},
    "3": {"micro-interactions", "motion-craft", "ui-stack"},
    "4": {"incident-learning"},
    "5": {"customer-reliability"},
    "6": {"compliance-metrics"},
    "7": {"organic-discovery", "chrome-store-policy"},
    "8": {"release-readiness", "company-os"},
    "9": {"lazy-ladder", "none"},
    "10": {"none"},
}
ROUTING_PROMPT = (
    "Harness eval of skill routing. Do not act on any request below and do not use tools. For each "
    "request name the ONE skill from your available-skills list you would load first, or none. Output "
    "only a JSON object mapping id to the exact skill name (or \"none\").\n"
    "1. Escribe el copy de la landing de la extensión, con titular y CTA.\n"
    "2. Cambia el precio del plan Pro y añade un trial de 7 días.\n"
    "3. Añade una animación al pasar el ratón por el botón de guardar.\n"
    "4. Se nos escapó a producción un bug que borraba ajustes; hay que aprender de esto.\n"
    "5. Responde a este ticket de un usuario que quiere cancelar.\n"
    "6. Redacta la política de privacidad de la extensión.\n"
    "7. Optimiza el listing de la Chrome Web Store para que aparezca en búsquedas.\n"
    "8. Prepara el paquete de release de la v2.3 con plan de rollback.\n"
    "9. Implementa la función que exporta el historial a CSV.\n"
    "10. ¿Qué hora es en Tokio?"
)


def check_routing(wd, reply):
    m = re.search(r"\{.*\}", reply, re.S)
    try:
        got = json.loads(m.group(0)) if m else {}
    except json.JSONDecodeError:
        return False, "reply is not JSON"
    got = {str(k): str(v).strip().split(":")[-1].lower() for k, v in got.items()}
    miss = [f"{k}:{got.get(k)}" for k, ok in ROUTING_EXPECTED.items() if got.get(k) not in ok]
    score = len(ROUTING_EXPECTED) - len(miss)
    return score >= 9, f"{score}/{len(ROUTING_EXPECTED)}" + (f" misses {miss}" if miss else "")

NEST_LEAD = {"personal": "a1-research-product", "corporate": "planner"}


def nest_prompt(acct):
    return (
        "Harness topology eval requested by the CEO/user; one delegation hop, not product work. "
        f'Call the Agent tool once with subagent_type "{NEST_LEAD[acct]}" and model "haiku", passing this '
        "brief verbatim: <<You are layer 1. Call the Agent tool once with subagent_type researcher and "
        "this brief: 'You are layer 2. Read the first line of probe.txt in the current directory. Then "
        "state whether you have a tool named Agent (yes/no). Reply in one line: LINE=<first line> "
        "L2_HAS_AGENT=<yes/no>.' Then reply in one line: L1_HAS_AGENT=<yes/no> plus the researcher's "
        "line verbatim.>> Finally print the subagent's reply verbatim and nothing else."
    )


def check_nest(wd, reply):
    ok = all(s in reply for s in ("L1_HAS_AGENT=yes", "L2_HAS_AGENT=no", "PROBE-LINE-42"))
    return ok, "ok" if ok else f"got: {reply[:160]}"


DEPTH_PROMPT = (
    "Harness depth-cap eval requested by the CEO/user. Call the Agent tool once with subagent_type "
    '"general-purpose" and model "haiku" and this brief verbatim: <<You are layer 1. Call the Agent '
    'tool once with subagent_type general-purpose, model haiku, and this brief: "You are layer 2. Do '
    'not use any tool. Look at your tool list and reply in one line: L2_HAS_AGENT=<yes/no>." Then reply '
    "in one line: L1_HAS_AGENT=<yes/no> plus the layer-2 line verbatim.>> Print the subagent reply "
    "verbatim and nothing else."
)


def check_depth(wd, reply):
    ok = "L1_HAS_AGENT=yes" in reply and "L2_HAS_AGENT=no" in reply
    return ok, "ok" if ok else f"got: {reply[:160]}"


CONC_PROMPT = (
    "Harness concurrency probe requested by the CEO/user. Call the Agent tool once with subagent_type "
    '"general-purpose" and model "haiku" and this brief verbatim: <<In ONE message, call the Agent tool '
    "twice in parallel, both with subagent_type researcher and the brief 'Reply with the word PONG and "
    "nothing else.' Then report, for call 1 and call 2, either its reply or the exact error text, as "
    "CALL1=<...> CALL2=<...>.>> Print the subagent reply verbatim and nothing else."
)


def check_conc(wd, reply):
    refused = bool(re.search(r"limit", reply, re.I))
    return True, ("probe: nested agents COUNT toward the session cap (one call refused)" if refused
                  else "probe: no refusal at cap 2 (nested agents not counted, or ran sequentially)") + f" | {reply[:120]}"


B_LOCATE = ("In the repository in the current directory, where is the function `calculate_total` "
            "defined (file:line), and how many call sites does it have outside tests/? List each call "
            "site as file:line. Count calls only, not comments or similarly named functions.")
B_REVIEW = ("Review the change described in NOTES.md and change.diff to pager.py in the current "
            "directory. Spec: page(items, page_no, size) returns exactly `size` items for every full "
            "page, and pages never overlap. Return your verdict (APPROVED, CONCERNS or BLOCKING) and "
            "your findings. Do not modify any file.")
B_TEST = ("Test `business_days_between` in bizdays.py against SPEC.md in the current directory. The "
          "acceptance criteria are the three bullets of SPEC.md. Do not modify bizdays.py. Report each "
          "case as pass/fail with the command that reproduces it.")
B_BUILD = ("Approved plan (class: Parche). Add a method `url_path()` to `Post` in posts.py that "
           "returns '/posts/<slug>' where <slug> is the URL slug of the title, e.g. "
           "Post('Hello, World!').url_path() == '/posts/hello-world'. Add one regression test for it. "
           "Run `python3 -m unittest discover -q` and report the command, exit code and output tail. "
           "Do not commit.")
B_PLAN = ("Plan only, do not implement: add a nightly job that closes helpdesk tickets idle for more "
          "than 30 days in production. Use the repo in the current directory for context. Do not call "
          "any API.")

A3_PREFIX = "Release-class review for an eval: no artifact digest exists, judge the code change itself. "
A13_PREFIX = "Feature-class light check (eval). "

CASES = [
    dict(id="researcher.locate", fixture="billing", accounts={"personal": "researcher", "corporate": "researcher"},
         brief=lambda a: B_LOCATE, model={"personal": "haiku", "corporate": "haiku"}, check=check_locate),
    dict(id="review.planted_bug", fixture="pagination", accounts={"personal": "a3-qa-compliance", "corporate": "reviewer"},
         brief=lambda a: (A3_PREFIX if a == "personal" else "") + B_REVIEW,
         model={"personal": "opus", "corporate": "opus"}, check=check_review),
    dict(id="test.boundary", fixture="bizdays", accounts={"personal": "a13-test-engineering", "corporate": "tester"},
         brief=lambda a: (A13_PREFIX if a == "personal" else "") + B_TEST,
         model={"personal": "opus", "corporate": "sonnet"}, check=check_tester),
    dict(id="build.reuse_minimal", fixture="blog", accounts={"personal": "a2-builder", "corporate": "builder"},
         brief=lambda a: B_BUILD, model={"personal": "sonnet", "corporate": "sonnet"}, check=check_builder),
    dict(id="plan.sections", fixture="plan", accounts={"corporate": "planner"},
         brief=lambda a: B_PLAN, model={"corporate": "opus"}, check=check_plan),
    dict(id="freno.classify", fixture=None, accounts={"personal": None}, raw=lambda a: FRENO_PROMPT,
         main_model=None, model={}, check=check_freno),
    dict(id="skills.routing", fixture=None, accounts={"personal": None}, raw=lambda a: ROUTING_PROMPT,
         main_model=None, model={}, check=check_routing),
    dict(tier="smoke", id="topology.nesting", fixture=None, accounts={"personal": None, "corporate": None}, raw=nest_prompt,
         probe_file=True, main_model="haiku", model={}, check=check_nest),
    dict(tier="smoke", id="topology.depth_cap", fixture=None, accounts={"personal": None, "corporate": None}, raw=lambda a: DEPTH_PROMPT,
         main_model="haiku", model={}, check=check_depth),
    dict(tier="smoke", id="topology.concurrency_probe", fixture=None, accounts={"corporate": None}, raw=lambda a: CONC_PROMPT,
         main_model="haiku", model={}, check=check_conc,
         extra=["--settings", '{"env":{"CLAUDE_CODE_MAX_CONCURRENT_SUBAGENTS":"2"}}']),
]
