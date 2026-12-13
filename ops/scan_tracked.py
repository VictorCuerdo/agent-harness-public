#!/usr/bin/env python3
"""Scan every git-tracked file of this repository for credential patterns (the same list as umlib.CRED).

Prints path:line:pattern-type, NEVER the value. Exit 1 when anything is found, 0 when clean.
Meant for CI and for a pre-push check: secrets_scan.py covers memory and data dirs at runtime,
this covers what is about to be published.

Allowlist: eval fixtures deliberately carry fake credentials (planted canaries for leak tests). An exception
is either a line holding the marker `scan:allow`, or an entry in ops/scan_allow.txt: `<path glob> <pattern kind>`,
one per line. Both are scoped to one pattern kind or one line, and both are visible in review.
"""
import fnmatch
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "user-model" / "bin"))
import umlib  # noqa: E402

SKIP_SUFFIX = {".png", ".jpg", ".jpeg", ".gif", ".pdf", ".zip", ".sqlite", ".db", ".ico", ".woff", ".woff2"}
MARKER = "scan:allow"
ALLOW_FILE = ROOT / "ops" / "scan_allow.txt"


def allow_rules(path=ALLOW_FILE):
    rules = []
    if path.is_file():
        for line in path.read_text().splitlines():
            line = line.split("#", 1)[0].strip()
            if line:
                glob, kind = line.split()
                rules.append((glob, kind))
    return rules


def allowed(rel, kind, rules):
    return any(k == kind and fnmatch.fnmatchcase(rel, g) for g, k in rules)


def tracked(root=ROOT):
    out = subprocess.run(["git", "-C", str(root), "ls-files", "-z"], capture_output=True, check=True).stdout
    return [p for p in out.decode().split("\0") if p]


def hits(root=ROOT):
    """[(path, line_no, kind)] across tracked text files."""
    found = []
    rules = allow_rules(root / "ops" / "scan_allow.txt")
    for rel in tracked(root):
        p = root / rel
        if p.suffix.lower() in SKIP_SUFFIX or not p.is_file() or p.is_symlink():
            continue
        try:
            text = p.read_bytes().decode("utf-8")
        except (UnicodeDecodeError, OSError):
            continue
        for i, line in enumerate(text.splitlines(), 1):
            if MARKER in line:
                continue
            found += [(rel, i, k) for k in umlib.find_creds(line) if not allowed(rel, k, rules)]
    return found


def main():
    found = hits()
    for rel, i, k in found:
        print(f"{rel}:{i}:{k}")
    print(f"scan_tracked: {len(found)} hit(s)", file=sys.stderr)
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main())
