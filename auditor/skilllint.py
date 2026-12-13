"""Skill linter (skilllint.py: a module named lint.py collides with user-model/bin/lint.py on sys.path): deterministic checks over first-party active skills. Reports only; nothing here edits a skill.
FAIL codes: no_name, no_description, name_mismatch, too_long, missing_ref, abs_user_path.
WARN codes: no_when, no_recovery. Output carries codes and counts, never the text that matched."""
import json
import re
from pathlib import Path

from registry import parse_frontmatter

MAX_LINES = 500
FAIL_CODES = ("no_name", "no_description", "name_mismatch", "too_long", "missing_ref", "abs_user_path")
WARN_CODES = ("no_when", "no_recovery")

_FENCE = re.compile(r"^(```|~~~)[ \t]*([A-Za-z0-9_+-]*)[^\n]*\n(.*?)^\1[ \t]*$", re.S | re.M)
_LINK = re.compile(r"\]\(\s*<?([^)\s>]+)>?(?:\s+\"[^\"]*\")?\s*\)")
_SPAN = re.compile(r"`([^`\n]+)`")
_USER_PATH = re.compile(r"/Users/[A-Za-z0-9._-]+")
_WHEN = re.compile(r"\b(use (this )?(when|before|after|for|only|if|to|on|whenever)|load (this )?(when|before|after|for|only|on|at|if|it)|"
                   r"when (the user|you|a |an |asked|working|building|writing|about)|whenever|trigger|before (any|every|writing|you)|"
                   r"invoke|activate|only (when|for|on))\b", re.I)
_RECOVERY = re.compile(r"^#{1,6}[ \t]+.*\b(fail\w*|recover\w*|troubleshoot\w*|rollback|roll back|errors?)\b",
                       re.I | re.M)
_SHELL_LANG = {"bash", "sh", "shell", "zsh", "console", "terminal"}
# a backticked path counts as a reference to a file shipped with the skill only when it starts with ./ or ../, or with one of
# the conventional bundle directories (so `src/app.ts` in an example is never a missing file)
_BUNDLE_DIRS = {"references", "reference", "scripts", "assets", "templates", "examples", "resources", "refs"}
_PATH = re.compile(r"^(?:\.{1,2}/)?[A-Za-z0-9_.\-]+(?:/[A-Za-z0-9_.\-]+)*\.[A-Za-z0-9]{1,6}$")


def _prose(body):
    """The text with fenced code blocks removed (links and paths inside a code example are not references)."""
    return _FENCE.sub("", body)


def _has_shell(body):
    for m in _FENCE.finditer(body):
        lang, code = m.group(2).lower(), m.group(3)
        if lang in _SHELL_LANG or any(line.lstrip().startswith("$ ") for line in code.splitlines()):
            return True
    return False


def _refs(text):
    """Relative file references of the prose: markdown link targets and conventional backticked bundle paths."""
    out = set()
    for t in _LINK.findall(text):
        if "://" in t or t.startswith(("#", "/", "~", "mailto:", "<")) or re.search(r"[*?{}$<>|]", t):
            continue
        out.add(t.split("#", 1)[0].split("?", 1)[0])
    for t in _SPAN.findall(text):
        t = t.strip()
        if not _PATH.match(t):
            continue
        first = t.split("/", 1)[0]
        if t.startswith(("./", "../")) or ("/" in t and first in _BUNDLE_DIRS):
            out.add(t)
    return {r for r in out if r}


def lint_skill(skill_md):
    """-> {"fail": [codes], "warn": [codes]} for one SKILL.md path. Never raises: an unreadable file is a no_name + no_description FAIL."""
    path = Path(skill_md)
    fail, warn = [], []
    try:
        raw = path.read_text(errors="replace")
        d = path.resolve().parent
        fm, body = parse_frontmatter(raw)
        name, desc = (fm.get("name") or "").strip(), (fm.get("description") or "").strip()
        if not name:
            fail.append("no_name")
        elif name != d.name:
            fail.append("name_mismatch")
        if not desc:
            fail.append("no_description")
        elif not _WHEN.search(desc):
            warn.append("no_when")
        if len(raw.splitlines()) > MAX_LINES:
            fail.append("too_long")
        if any(not (d / r).exists() for r in _refs(_prose(body))):
            fail.append("missing_ref")
        if _USER_PATH.search(raw):
            fail.append("abs_user_path")
        if _has_shell(body) and not _RECOVERY.search(_prose(body)):
            warn.append("no_recovery")
    except (OSError, ValueError):
        return {"fail": ["no_name", "no_description"], "warn": []}
    return {"fail": fail, "warn": warn}


def lint_entries(skills):
    """[(name, result)] for every first-party active entry of a registry (dict of entries with `realpath`), sorted by name."""
    out = []
    for e in skills.values():
        if e.get("kind") == "first_party" and e.get("state") == "active" and e.get("realpath"):
            out.append((e["name"], lint_skill(e["realpath"])))
    return sorted(out, key=lambda x: x[0])


def annotate(skills):
    """Store lint_fail / lint_warn (counts) on each first-party active registry entry. Returns the number of skills with a FAIL."""
    n = 0
    for e in skills.values():
        if e.get("kind") == "first_party" and e.get("state") == "active" and e.get("realpath"):
            r = lint_skill(e["realpath"])
            e["lint_fail"], e["lint_warn"] = len(r["fail"]), len(r["warn"])
            n += bool(r["fail"])
        else:
            e.pop("lint_fail", None)
            e.pop("lint_warn", None)
    return n


def report(results, as_json=False):
    """(text, exit_code) of [(name, result)]. Exit 1 on any FAIL."""
    nf, nw = sum(bool(r["fail"]) for _, r in results), sum(bool(r["warn"]) for _, r in results)
    if as_json:
        txt = json.dumps({"skills": [{"name": n, "fail": r["fail"], "warn": r["warn"]} for n, r in results],
                          "summary": {"skills": len(results), "fail": nf, "warn": nw}}, indent=1)
    else:
        w = max([5] + [len(n) for n, _ in results])
        L = [f"{'skill':{w}}  {'FAIL':40} WARN"]
        for n, r in results:
            if r["fail"] or r["warn"]:
                L.append(f"{n:{w}}  {','.join(r['fail']) or '-':40} {','.join(r['warn']) or '-'}")
        clean = sum(1 for _, r in results if not r["fail"] and not r["warn"])
        L.append(f"first-party active {len(results)}: FAIL {nf} skills, WARN {nw} skills, clean {clean}")
        txt = "\n".join(L)
    return txt, 1 if nf else 0
