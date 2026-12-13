#!/usr/bin/env python3
"""Scan every account's project memory dirs and user-model data dirs for credential patterns.
Prints path:line:pattern-type, NEVER the value. Exit 1 when anything is found.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "user-model" / "bin"))
import umlib  # noqa: E402

SKIP_SUFFIX = {".png", ".jpg", ".jpeg", ".gif", ".pdf", ".zip", ".sqlite", ".db"}


def allowed_kinds(p):
    """Pattern kinds ignored for the frozen eval holdout only: <account data dir>/holdout.jsonl, whose rows carry
    state_sha digests (64 hex chars), and holdout.sha256, its checksum. Neither is a credential. Only the long-hex kind is ignored, only in those exact
    files; every other pattern still applies there and every other file is scanned exactly as before (2026-11-23)."""
    try:
        rp = Path(p).resolve()
        if any(rp == (umlib.DATA[a] / n).resolve() for a in umlib.ACCOUNTS for n in ("holdout.jsonl", "holdout.sha256")):
            return {"long-hex"}
    except OSError:
        pass
    return set()


def file_hits(p):
    """[(line_no, kind)] for one file, allowlist applied."""
    ok = allowed_kinds(p)
    out = []
    for i, line in enumerate(Path(p).read_text(errors="replace").splitlines(), 1):
        out += [(i, name) for name in umlib.find_creds(line) if name not in ok]
    return out


def targets():
    for _cfg, d, _name, _acct in umlib.project_dirs():
        if (d / "memory").is_dir():
            yield from sorted(p for p in (d / "memory").rglob("*") if p.is_file())
    for a in umlib.ACCOUNTS:
        ud = umlib.DATA[a]
        if ud.is_dir():
            yield from sorted(p for p in ud.rglob("*") if p.is_file() and ".git" not in p.parts)


def main():
    hits, files = 0, 0
    for p in targets():
        if p.suffix.lower() in SKIP_SUFFIX or p.stat().st_size > 5_000_000:
            continue
        files += 1
        for i, name in file_hits(p):
            print(f"{p}:{i}:{name}")
            hits += 1
    print(f"secrets_scan: {files} files, {hits} hit(s)")
    return 1 if hits else 0


if __name__ == "__main__":
    sys.exit(main())
