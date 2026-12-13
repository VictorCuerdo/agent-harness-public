#!/usr/bin/env python3
"""Lint a delegation packet against skills/handoff-protocol/SKILL.md, deterministically.

The protocol was prose only: a packet with a missing field, an invented verdict, a BLOCKING from a seat that
may not emit it, or a chain deeper than the depth limit was caught (or not) by whoever read it next. This checks
the rules the skill states and nothing more:
  - FROM, CHAIN, TASK, DID, NEED and VERDICT are present and not empty;
  - VERDICT is one of APPROVED, CONCERNS, BLOCKING, N/A;
  - BLOCKING comes only from a3 (a3-qa-compliance);
  - CHAIN has at most 2 delegation hops after root;
  - DID names at least one file path, or says that nothing was written.

Usage: check_handoff.py FILE...   (or `-` for stdin). Prints FILE: problem per finding; exit 1 on any finding.
"""
import re
import sys
from pathlib import Path

FIELDS = ("FROM", "CHAIN", "TASK", "DID", "NEED", "VERDICT")
VERDICTS = {"APPROVED", "CONCERNS", "BLOCKING", "N/A"}
MAX_DEPTH = 2
FIELD_RE = re.compile(r"^\s*(FROM|CHAIN|TASK|DID|NEED|VERDICT)\s*:\s*(.*)$")
PATH_RE = re.compile(r"(?:^|[\s(`'\"])(?:~?/|\.{1,2}/)?[\w.\-]+(?:/[\w.\-]+)*\.[A-Za-z0-9]{1,8}(?::\d+)?\b|(?:^|\s)~?/[\w.\-/]+")
NOTHING_RE = re.compile(r"(?i)\bnothing (?:was )?written\b|\bno files? (?:were |was )?written\b")


def parse(text):
    """{field: value}. FROM and CHAIN may share a line, split by `|`. A value runs until the next field."""
    out, cur = {}, None
    for raw in text.splitlines():
        for part in raw.split("|") if raw.lstrip().startswith("FROM") else [raw]:
            m = FIELD_RE.match(part)
            if m:
                cur = m.group(1)
                out[cur] = m.group(2).strip()
            elif cur and part.strip() and part is raw:
                out[cur] = (out[cur] + " " + part.strip()).strip()
    return out


def problems(text):
    f = parse(text)
    found = [f"missing or empty field {k}" for k in FIELDS if not f.get(k)]
    verdict = f.get("VERDICT", "").split()[0].rstrip(".,;") if f.get("VERDICT") else ""
    if verdict and verdict not in VERDICTS:
        found.append(f"VERDICT '{verdict}' is not one of {', '.join(sorted(VERDICTS))}")
    sender = f.get("FROM", "").split()[0].lower() if f.get("FROM") else ""
    if verdict == "BLOCKING" and not sender.startswith("a3"):
        found.append(f"BLOCKING is emitted only by a3-qa-compliance, not by '{sender}'")
    if f.get("CHAIN"):
        hops = [h.strip() for h in f["CHAIN"].split("->") if h.strip()]
        if hops and hops[0].lower() == "root":
            hops = hops[1:]
        if len(hops) > MAX_DEPTH:
            found.append(f"CHAIN has {len(hops)} hops after root; the limit is {MAX_DEPTH}")
    did = f.get("DID", "")
    if did and not (PATH_RE.search(did) or NOTHING_RE.search(did)):
        found.append("DID names no file path and does not say that nothing was written")
    return found


def main(argv=sys.argv[1:]):
    if not argv:
        print(__doc__.strip().splitlines()[-1], file=sys.stderr)
        return 2
    bad = 0
    for name in argv:
        text = sys.stdin.read() if name == "-" else Path(name).read_text()
        for p in problems(text):
            print(f"{name}: {p}")
            bad += 1
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
