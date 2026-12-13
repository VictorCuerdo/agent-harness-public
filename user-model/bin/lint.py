#!/usr/bin/env python3
"""Validate user-model data: rule/person schemas, deny-term linter, credential patterns, tombstones.

  lint.py                      lint both data dirs (rules.jsonl, inbox.jsonl, people/*, card.md, contexts/*)
  lint.py --dir DIR            lint one data dir
  lint.py --text "..."         deny-term + credential check of a string (profile 'people')
Exit 0 clean, 1 violations. Violations print path:line:rule, never the matching value.
"""
import argparse
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import umlib  # noqa: E402

SCHEMA = {n: json.loads((umlib.CODE / "schema" / f"{n}.schema.json").read_text()) for n in ("rule", "person")}

# Sensitive categories of section 3.5 (EN + ES stems). 'people' applies all; 'rules' skips finances/legal,
# which are legitimate business vocabulary for red-line rules (money, billing, legal commitments).
DENY = {
    "health": r"\b(?:health|illness|ill|sick|disease|diagnosed with|cancer|diabet\w*|therapy|therapist|medication|pregnan\w*|disabilit\w*|"
              r"depress\w*|anxiety|enfermed\w*|enfermo|salud|diagnosticad[oa] con|terapia|medicaci[oó]n|embaraz\w*|discapacidad|ansiedad|depresi[oó]n)\b",
    "religion": r"\b(?:religio\w*|church|iglesia|mosque|mezquita|synagogue|sinagoga|christian\w*|cristian\w*|muslim\w*|musulm\w*|jewish|jud[ií]o|"
                r"catholic\w*|cat[oó]lic\w*|atheis\w*|ateo|buddhis\w*|hindu)\b",
    "politics": r"\b(?:politic\w*|pol[ií]tic\w*|election\w*|elecci[oó]n\w*|democrat\w*|republican\w*|left-wing|right-wing|"
               r"voted? for|votar por|votó por)\b",
    "sexuality": r"\b(?:sexual\w*|gay|lesbian\w*|bisexual\w*|transgender|lgbt\w*|homosexual\w*|orientaci[oó]n sexual)\b",
    "ethnicity": r"\b(?:ethnic\w*|etnia|etnic\w*|racial\w*|racis\w*|nationality|nacionalidad|immigra\w*|inmigra\w*|skin color)\b",
    "finances": r"\b(?:salary|salario|sueldo|debt|deuda|loan|pr[eé]stamo|mortgage|hipoteca|bankrupt\w*|net worth|savings|ahorros|income|ingresos)\b",
    "legal-trouble": r"\b(?:lawsuit|demanda|sued|arrest\w*|arrestado|criminal|convict\w*|court case|juicio|divorce|divorcio|custody|custodia)\b",
    "family-conflict": r"\b(?:family conflict|family fight|argu(?:e|ed|ment) with (?:his|her|my) (?:wife|husband|mother|father|parents?|brother|sister)|"
                       r"estranged|conflicto familiar|pelea familiar|pelea con (?:su|mi) (?:mujer|esposa|marido|madre|padre))\b",
    "personality-typing": r"\b(?:personality|personalidad|introvert\w*|extrovert\w*|narcissis\w*|neurotic|mbti|enneagram|disc profile|temperament|"
                          r"mood|moody|emotional\w*|emocional\w*|sentiment|anger|angry|upset|resentful|irritable|difficult person|"
                          r"underperform\w*|incompeten\w*|lazy|vago|perezoso|poor performer|bajo rendimiento)\b",
}
RULES_SKIP = {"finances", "legal-trouble"}
DENY_RE = {k: re.compile(v, re.I) for k, v in DENY.items()}


def deny_hits(text, profile):
    return sorted(k for k, r in DENY_RE.items() if (profile == "people" or k not in RULES_SKIP) and r.search(text))


def strings(o):
    if isinstance(o, str):
        yield o
    elif isinstance(o, dict):
        for v in o.values():
            yield from strings(v)
    elif isinstance(o, list):
        for v in o:
            yield from strings(v)


def validate(v, s, path="$"):
    """JSON Schema subset: type, enum, pattern, min/max, minLength/maxLength, minItems/maxItems, required,
    properties, additionalProperties:false, items."""
    errs = []
    if "enum" in s and v not in s["enum"]:
        return [f"{path}: not in enum"]
    t = s.get("type")
    tests = {"object": dict, "array": list, "string": str, "integer": int, "number": (int, float)}
    if t:
        ok = isinstance(v, tests[t]) and not (t in ("integer", "number") and isinstance(v, bool))
        if not ok:
            return [f"{path}: expected {t}"]
    if isinstance(v, str):
        if "pattern" in s and not re.search(s["pattern"], v):
            errs.append(f"{path}: pattern mismatch")
        if len(v) < s.get("minLength", 0) or len(v) > s.get("maxLength", 10 ** 9):
            errs.append(f"{path}: length out of range")
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        if v < s.get("minimum", -1e18) or v > s.get("maximum", 1e18):
            errs.append(f"{path}: out of range")
    if isinstance(v, list):
        if len(v) < s.get("minItems", 0) or len(v) > s.get("maxItems", 10 ** 9):
            errs.append(f"{path}: item count out of range")
        for i, x in enumerate(v):
            errs += validate(x, s.get("items", {}), f"{path}[{i}]")
    if isinstance(v, dict):
        props = s.get("properties", {})
        for k in s.get("required", []):
            if k not in v:
                errs.append(f"{path}.{k}: missing")
        for k, x in v.items():
            if k in props:
                errs += validate(x, props[k], f"{path}.{k}")
            elif s.get("additionalProperties") is False:
                errs.append(f"{path}.{k}: unknown key")
    return errs


def parse_scalar(s):
    s = s.strip()
    if s.startswith("["):
        inner = s[1:s.rindex("]")]
        return [parse_scalar(x) for x in split_top(inner)] if inner.strip() else []
    if s.startswith("{"):
        inner = s[1:s.rindex("}")]
        out = {}
        for part in split_top(inner):
            k, _, v = part.partition(":")
            out[k.strip()] = parse_scalar(v)
        return out
    if len(s) >= 2 and s[0] == s[-1] and s[0] in "\"'":
        return s[1:-1]
    if re.fullmatch(r"-?\d+", s):
        return int(s)
    return s.split(" #")[0].strip()


def split_top(s):
    parts, depth, cur, q = [], 0, "", None
    for ch in s:
        if q:
            cur += ch
            q = None if ch == q else q
        elif ch in "\"'":
            q = ch
            cur += ch
        elif ch in "[{":
            depth += 1
            cur += ch
        elif ch in "]}":
            depth -= 1
            cur += ch
        elif ch == "," and depth == 0:
            parts.append(cur)
            cur = ""
        else:
            cur += ch
    if cur.strip():
        parts.append(cur)
    return parts


def parse_person(path):
    """people/*.json, or the flat YAML subset of 3.5 (key: scalar | [list] | {map}; # comments)."""
    text = Path(path).read_text()
    if str(path).endswith(".json"):
        return json.loads(text)
    out = {}
    for ln in text.splitlines():
        if not ln.strip() or ln.lstrip().startswith("#"):
            continue
        if ln[0] in " \t":
            raise ValueError("nested YAML not supported; use flow style")
        k, sep, v = ln.partition(":")
        if not sep:
            raise ValueError("line without key")
        out[k.strip()] = parse_scalar(v)
    return out


def lint_dir(d, show):
    d = Path(d)
    bad = 0

    def err(loc, what):
        nonlocal bad
        bad += 1
        show(f"{loc}: {what}")

    ids, seen_tomb = set(), set()
    tomb = {r.get("id") for r in umlib.read_jsonl(d / "tombstones.jsonl")}
    rp = d / "rules.jsonl"
    for i, line in enumerate(rp.read_text().splitlines() if rp.exists() else [], 1):
        if not line.strip():
            continue
        try:
            r = json.loads(line)
        except json.JSONDecodeError:
            err(f"{rp}:{i}", "invalid-json")
            continue
        for e in validate(r, SCHEMA["rule"]):
            err(f"{rp}:{i}", "schema " + e)
        if r.get("id") in ids:
            err(f"{rp}:{i}", "duplicate-id")
        ids.add(r.get("id"))
        if r.get("id") in tomb and r.get("status") != "retired":
            err(f"{rp}:{i}", "tombstoned-rule-not-retired")
        txt = "\n".join(strings({k: r.get(k) for k in ("id", "when", "do")}))
        for h in deny_hits(txt, "rules"):
            err(f"{rp}:{i}", f"deny-term:{h}")
        for h in umlib.find_creds(json.dumps(r)):
            err(f"{rp}:{i}", f"credential:{h}")
        if r.get("status") == "pinned" and r.get("source") != "stated":
            err(f"{rp}:{i}", "pinned-must-be-stated")
    for name in ("inbox.jsonl", "tombstones.jsonl"):
        p = d / name
        for i, line in enumerate(p.read_text().splitlines() if p.exists() else [], 1):
            if line.strip():
                try:
                    json.loads(line)
                except json.JSONDecodeError:
                    err(f"{p}:{i}", "invalid-json")
                for h in umlib.find_creds(line):
                    err(f"{p}:{i}", f"credential:{h}")
                for h in deny_hits(line, "rules"):
                    err(f"{p}:{i}", f"deny-term:{h}")
    for pf in sorted((d / "people").glob("*")) if (d / "people").is_dir() else []:
        if pf.name.upper().startswith("README") or pf.name.startswith("."):
            continue
        try:
            person = parse_person(pf)
        except Exception as e:  # noqa: BLE001
            err(str(pf), f"unparseable ({type(e).__name__})")
            continue
        for e in validate(person, SCHEMA["person"]):
            err(str(pf), "schema " + e)
        for h in deny_hits("\n".join(strings(person)), "people"):
            err(str(pf), f"deny-term:{h}")
        for h in umlib.find_creds(pf.read_text()):
            err(str(pf), f"credential:{h}")
        if person.get("id") in tomb:
            err(str(pf), "tombstoned-person-present")
    for cf in [d / "card.md", *sorted((d / "contexts").glob("*.md"))]:
        if cf.exists():
            for i, line in enumerate(cf.read_text().splitlines(), 1):
                for h in umlib.find_creds(line):
                    err(f"{cf}:{i}", f"credential:{h}")
    return bad


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dir")
    ap.add_argument("--text")
    ap.add_argument("--profile", default="people", choices=["people", "rules"])
    a = ap.parse_args()
    if a.text is not None:
        hits = [f"deny-term:{h}" for h in deny_hits(a.text, a.profile)] + [f"credential:{h}" for h in umlib.find_creds(a.text)]
        for h in hits:
            print(h)
        return 1 if hits else 0
    dirs = [Path(a.dir)] if a.dir else [umlib.DATA[x] for x in umlib.ACCOUNTS]
    bad = 0
    for d in dirs:
        n = lint_dir(d, print)
        print(f"{d}: {'OK' if not n else str(n) + ' violation(s)'}")
        bad += n
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
