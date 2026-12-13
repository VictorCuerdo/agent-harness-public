#!/usr/bin/env python3
"""Papercuts: friction reports that agents file themselves (a tool that exits 0 on an error, a flag its help lists but rejects, a doc
that is wrong). One JSON line per report in data/papercuts.jsonl (env PAPERCUT_FILE overrides). The free text lives ONLY there; the
auditor journals carry kind, target, fp, session and ts. `auditor.py run` ingests new rows; at >= 3 reports from >= 2 sessions in 30
days a PAPERCUT proposal opens (see gates.py).

  python3 ~/.agents/auditor/papercut.py --kind {tool,skill,doc,command,env} --target NAME --tried T --expected T --got T [--fix T] [--seat NAME]

Exit 0 and "papercut filed: kind:target"; exit 2 and one line on invalid input (the line names the argument and the reason, never a value you
supplied); exit 1 and one line only when the row could not be written or took too long.
Credentials: a field matching a credential pattern of guard.py (keys, tokens, assignment-shaped secrets such as password=...) is refused; a bare long
hex run (commit id, checksum) is allowed. An empty PAPERCUT_FILE counts as unset.
Never raises, never takes more than ~1 s (watchdog), works from any cwd. Python stdlib only."""
import argparse
import hashlib
import json
import os
import re
import signal
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

SCHEMA = 1
KINDS = ("tool", "skill", "doc", "command", "env")
TEXT_MAX = 200
TARGET = re.compile(r"^[A-Za-z0-9_.:/~+\-]{1,80}$")
FP = re.compile(r"^[0-9a-f]{10}$")
SEAT = re.compile(r"^[A-Za-z0-9_.:\-]{1,40}$")
SESSION = re.compile(r"^[A-Za-z0-9_.:\-]{1,80}$")
FIELDS = ("schema_version", "ts", "account", "session", "seat", "kind", "target", "tried", "expected", "got", "fix", "fp")


class Invalid(ValueError):
    pass


def data_file():
    f = os.environ.get("PAPERCUT_FILE")
    if f:
        return Path(os.path.expanduser(f))
    return Path(os.environ.get("AUDITOR_DATA") or Path(__file__).resolve().parent / "data") / "papercuts.jsonl"


def norm_got(s):
    """The `got` text with ids, hashes, paths and numbers removed, so the same failure maps to the same fp."""
    from parse import _NORM
    t = (s or "")[:400].lower()
    for rx, rep in _NORM:
        t = rx.sub(rep, t)
    return t.strip()


def fingerprint(kind, target, got):
    return hashlib.sha1("\0".join((kind, target, norm_got(got))).encode()).hexdigest()[:10]


def _creds(s):
    """Credential patterns in `s` (the patterns of guard.py / ops/secrets_scan.py). A bare long hex run is too generic to refuse
    on (commit ids, checksums), exactly as core.dirty treats it."""
    import guard
    return [h for h in guard.umlib.find_creds(s) if h != "long-hex"]


def one_line(s, cap=TEXT_MAX):
    return " ".join(str(s).split())[:cap]


def build_row(kind, target, tried, expected, got, fix=None, seat=None, now=None, env=None):
    """Validate and build the row. Raises Invalid with a one-line reason (never echoing the offending text)."""
    env = os.environ if env is None else env
    for name, v in (("kind", kind), ("target", target), ("seat", seat), ("tried", tried), ("expected", expected), ("got", got), ("fix", fix)):
        if isinstance(v, str):
            try:
                v.encode("utf-8")  # argv bytes that are not UTF-8 arrive as lone surrogates: invalid input, not a write failure
            except UnicodeEncodeError:
                raise Invalid(f"{name} is not valid UTF-8") from None
    if kind not in KINDS:
        raise Invalid(f"kind must be one of {','.join(KINDS)}")
    if not isinstance(target, str) or not TARGET.match(target):
        raise Invalid("target must be one token of 1-80 chars [A-Za-z0-9_.:/~+-]")
    if seat is not None and not SEAT.match(str(seat)):
        raise Invalid("seat must be one token of 1-40 chars [A-Za-z0-9_.:-]")
    fix = fix if isinstance(fix, str) and fix.strip() else None  # optional: an empty --fix is no fix
    for k, v in {"tried": tried, "expected": expected, "got": got, "fix": fix}.items():
        if v is None and k == "fix":
            continue
        if not isinstance(v, str) or not v.strip():
            raise Invalid(f"{k} must be non-empty text")
        if _creds(v):
            raise Invalid(f"{k} matches a credential pattern: not filed")
    for k, v in (("target", target), ("seat", seat)):
        if v and _creds(v):
            raise Invalid(f"{k} matches a credential pattern: not filed")
    t = now if now is not None else time.gmtime()
    cfg = env.get("CLAUDE_CONFIG_DIR")
    sess = env.get("CLAUDE_SESSION_ID") or env.get("CLAUDE_CODE_SESSION_ID") or None
    if sess is not None and (not SESSION.match(sess) or _creds(sess)):
        sess = None
    acct = os.path.basename(cfg.rstrip("/")) if cfg else ""
    return {"schema_version": SCHEMA, "ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", t),
            "account": acct if SESSION.match(acct) else "personal",
            "session": sess, "seat": seat, "kind": kind, "target": target, "tried": one_line(tried), "expected": one_line(expected),
            "got": one_line(got), "fix": one_line(fix) if fix else None, "fp": fingerprint(kind, target, got)}


def append_row(path, row):
    """One O_APPEND write per row. If a crash left the last row without its newline, the separator goes in the same write."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    line = (json.dumps(row, ensure_ascii=False, separators=(",", ":")) + "\n").encode()
    fd = os.open(path, os.O_RDWR | os.O_APPEND | os.O_CREAT, 0o600)
    try:
        size = os.fstat(fd).st_size
        if size and os.pread(fd, 1, size - 1) != b"\n":
            line = b"\n" + line
        os.write(fd, line)
    finally:
        os.close(fd)


_ARG_ERR = re.compile(r"^argument (--[a-z]+): (invalid choice|expected one argument|not allowed with)")
_REQ_ERR = re.compile(r"^the following arguments are required: ((?:--[a-z]+(?:, )?)+)$")


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        """argparse messages quote the offending value (invalid choice, unrecognized arguments): rebuild them from the argument name
        and the reason only, so a mistyped secret never reaches stdout, stderr or a log."""
        m, r = _ARG_ERR.match(message), _REQ_ERR.match(message)
        if m:
            raise Invalid(f"argument {m.group(1)}: {m.group(2)}")
        if r:
            raise Invalid(f"the following arguments are required: {r.group(1)}")
        if message.startswith("unrecognized arguments"):
            raise Invalid("unrecognized arguments")
        raise Invalid("invalid arguments")


def parse_args(argv):
    ap = _Parser(prog="papercut.py", description="file one friction report", allow_abbrev=False,
                 epilog="Text fields are capped at 200 chars. Credential-shaped values (keys, tokens, assignment-shaped secrets) are refused; a bare long hex "
                        "run (commit id, checksum) is allowed. An empty PAPERCUT_FILE counts as unset.")
    ap.add_argument("--kind", required=True, choices=KINDS)
    ap.add_argument("--target", required=True)
    ap.add_argument("--tried", required=True)
    ap.add_argument("--expected", required=True)
    ap.add_argument("--got", required=True)
    ap.add_argument("--fix")
    ap.add_argument("--seat")
    return ap.parse_args(argv)


def main(argv=None):
    """Exit code only; every outcome prints one line. Never raises."""
    try:
        if hasattr(signal, "SIGALRM"):
            def _late(signum, frame):
                raise TimeoutError("took more than 1 s")
            signal.signal(signal.SIGALRM, _late)
            signal.setitimer(signal.ITIMER_REAL, 0.9)
        a = parse_args(sys.argv[1:] if argv is None else argv)
        row = build_row(a.kind, a.target, a.tried, a.expected, a.got, a.fix, a.seat)
        append_row(data_file(), row)
        print(f"papercut filed: {row['kind']}:{row['target']}")
        return 0
    except SystemExit as e:  # --help
        return e.code if isinstance(e.code, int) else 0
    except Invalid as e:
        print(f"papercut refused: {e}", file=sys.stderr)
        return 2
    except BaseException as e:  # I/O, timeout, anything unforeseen: the agent's task must never fail because of this tool
        print(f"papercut not filed: {type(e).__name__}", file=sys.stderr)
        return 1
    finally:
        try:
            signal.setitimer(signal.ITIMER_REAL, 0)
        except (AttributeError, ValueError):
            pass


# ---- auditor side: ingest, lookup ------------------------------------------------------------------------------
def valid_row(r):
    """A row read from the file: schema fields only, token-shaped identifiers. Returns the reason string or None."""
    if not isinstance(r, dict) or r.get("schema_version") != SCHEMA:
        return "schema"
    if r.get("kind") not in KINDS or not isinstance(r.get("target"), str) or not TARGET.match(r["target"]):
        return "kind/target"
    if not isinstance(r.get("fp"), str) or not FP.match(r["fp"]):
        return "fp"
    s = r.get("session")
    if s is not None and not (isinstance(s, str) and SESSION.match(s)):
        return "session"
    from core import parse_ts
    if parse_ts(r.get("ts")) is None:
        return "ts"
    return None


def read_new(ctx):
    """Rows appended since the last run. Own watermark (data/papercut_wm.json: byte offset + cumulative bad-line count); a torn last
    line (no newline yet) is left for the next run. A file that shrank restarts at 0 (observations dedupe by obs_id).
    -> ([valid rows], bad_total_in_file)"""
    from core import read_json, write_json
    f = ctx.p("papercuts.jsonl")
    wm = read_json(ctx.p("papercut_wm.json"), {}) or {}
    off, bad = int(wm.get("offset", 0) or 0), int(wm.get("bad", 0) or 0)
    try:
        size = f.stat().st_size
    except OSError:
        return [], bad
    if size < off:
        off, bad = 0, 0
    if size == off:
        return [], bad
    with open(f, "rb") as fh:
        fh.seek(off)
        data = fh.read(size - off)
    end = data.rfind(b"\n") + 1  # complete lines only
    rows = []
    for line in data[:end].splitlines():
        if not line.strip():
            continue
        try:
            r = json.loads(line)
        except ValueError:
            bad += 1
            continue
        if valid_row(r):
            bad += 1
            continue
        r["_raw"] = hashlib.sha1(line).hexdigest()[:12]
        rows.append(r)
    write_json(ctx.p("papercut_wm.json"), {"offset": off + end, "bad": bad})
    return rows, bad


def ingest(ctx):
    """Observations (code PAPERCUT: kind, target, fp, session, ts only; no text) for new rows. -> stats dict."""
    import core
    from core import SCHEMA as S, append_rows, read_jsonl, sha
    rows, bad = read_new(ctx)
    core.BAD_LINES["papercuts.jsonl"] = bad
    have = {o.get("obs_id") for o in read_jsonl(ctx.p("observations.jsonl")) if o.get("code") == "PAPERCUT"} if rows else set()
    out = []
    for r in rows:
        oid = sha(f"papercut|{r['_raw']}|{r['ts']}", 14)
        if oid in have:
            continue
        have.add(oid)
        out.append({"schema_version": S, "obs_id": oid, "cycle_id": None, "session": r.get("session"), "rev": None, "ts": r["ts"],
                    "project_hash": None, "code": "PAPERCUT", "fingerprint": f"{r['kind']}:{r['target']}", "avoidable": "unknown",
                    "source": "detector", "judge": 0, "labeller": None, "shadow": False, "n": 1, "span_s": None, "tokens_est": None,
                    "evidence": None, "skill": None, "novel_hash": None, "kind": r["kind"], "target": r["target"], "fp": r["fp"]})
    try:
        append_rows(ctx, "observations", out)
    except core.guard.Refused:  # a row the guard refuses is a bad line, never a crashed run
        ok = []
        for o in out:
            try:
                core.guard.check("observations", o)
                ok.append(o)
            except core.guard.Refused:
                bad += 1
        core.BAD_LINES["papercuts.jsonl"] = bad
        append_rows(ctx, "observations", ok)
        out = ok
    return {"new": len(out), "bad": bad}


def observations(ctx):
    """All PAPERCUT observation rows, deduplicated by obs_id."""
    from core import read_jsonl
    seen, out = set(), []
    for o in read_jsonl(ctx.p("observations.jsonl")):
        if o.get("code") == "PAPERCUT" and o.get("obs_id") not in seen:
            seen.add(o["obs_id"])
            out.append(o)
    return out


def reports_for(ctx, fps, limit=6):
    """Report rows of papercuts.jsonl whose fp is in `fps`, newest first, capped. The only place the free text is read back."""
    from core import read_jsonl
    fps = set(fps)
    rows = [r for r in read_jsonl(ctx.p("papercuts.jsonl")) if isinstance(r, dict) and r.get("fp") in fps]
    rows.sort(key=lambda r: str(r.get("ts")), reverse=True)
    return rows[:limit]


if __name__ == "__main__":
    sys.exit(main())
