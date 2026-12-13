#!/usr/bin/env python3
"""MCP tool footprint per account and server, from past session transcripts. Read-only, writes nothing.

  python3 footprint_tools.py [--account personal|corporate|all] [--days N]     (default: all accounts, 30 days)

Source: <config>/projects/**/*.jsonl. Per session the harness records `deferred_tools_delta` (tool names added/removed
from the per-request deferred list) and `mcp_instructions_delta` (per-server instruction text). Replaying them gives the
loaded set. Per server: tools, bytes of tool names (name + newline) and of the instruction block, taken from the heaviest
session active in the window (session = file mtime >= window start); sess% = share of those sessions that had the server.
Transcript files include subagent runs, so a session is a transcript file.
Calls come from `tool_use` blocks named mcp__<server>__<tool> (deduped by id): total over all history, within the window
(by record timestamp), and date of last use. Tokens are an estimate (bytes / 4).
NOT recovered: JSON schemas of deferred tools (they enter context only after a tool is fetched, and are not a per-request
cost), tool descriptions, and non-deferred MCP schemas. Config files are never read, so a connector that never loaded in
any transcript is not listed. Only server names, tool names, counts, sizes and dates are printed.
"""
import argparse
import datetime as dt
import json
import re
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
KEYS = ("mcp__", "mcp_instructions_delta", "deferred_tools_delta")


def norm(server):
    """Instruction blocks name servers like 'claude.ai Todoist'; tool names use 'claude_ai_Todoist'."""
    return re.sub(r"[^a-zA-Z0-9_-]", "_", server)


def split_tool(name):
    s, _, t = name[5:].partition("__")
    return s, t


def _ts(r):
    try:
        return dt.datetime.fromisoformat(r["timestamp"].replace("Z", "+00:00"))
    except (KeyError, ValueError, AttributeError):
        return None


def measure(cfg, now, days=30):
    """{server: {tools: {name: bytes}, instr: bytes, calls, calls_window, last, sessions}} plus the session count."""
    cutoff = now - dt.timedelta(days=days)
    srv, seen_ids, n_sessions = {}, set(), 0

    def row(s):
        return srv.setdefault(s, {"tools": {}, "instr": 0, "calls": 0, "calls_window": 0, "last": None, "sessions": 0})

    files = sorted(Path(cfg).glob("projects/**/*.jsonl"), key=lambda p: p.stat().st_mtime)  # oldest first: latest instr wins
    for f in files:
        in_window = dt.datetime.fromtimestamp(f.stat().st_mtime, dt.timezone.utc) >= cutoff
        tools, instr, saw_delta = set(), {}, False
        with open(f, errors="replace") as fh:
            for line in fh:
                if not any(k in line for k in KEYS):
                    continue
                try:
                    r = json.loads(line)
                except ValueError:
                    continue
                if r.get("type") == "attachment":
                    a = r.get("attachment") or {}
                    if a.get("type") == "deferred_tools_delta":
                        saw_delta = True
                        tools |= {n for n in a.get("addedNames", []) if n.startswith("mcp__")}
                        tools -= set(a.get("removedNames", []))
                    elif a.get("type") == "mcp_instructions_delta":
                        for n, b in zip(a.get("addedNames", []), a.get("addedBlocks", [])):
                            instr[norm(n)] = len(b.encode())
                        for n in a.get("removedNames", []):
                            instr.pop(norm(n), None)
                elif r.get("type") == "assistant":
                    ts = _ts(r)
                    for c in (r.get("message") or {}).get("content") or []:
                        if not (isinstance(c, dict) and c.get("type") == "tool_use" and str(c.get("name", "")).startswith("mcp__")):
                            continue
                        if c.get("id") in seen_ids:
                            continue
                        seen_ids.add(c.get("id"))
                        x = row(split_tool(c["name"])[0])
                        x["calls"] += 1
                        if ts and ts >= cutoff:
                            x["calls_window"] += 1
                        if ts and (x["last"] is None or ts > x["last"]):
                            x["last"] = ts
        if in_window and saw_delta:
            n_sessions += 1
            per = {}
            for t in tools:
                per.setdefault(split_tool(t)[0], {})[t] = len(t.encode()) + 1
            for s in set(per) | set(instr):
                x, tl, ib = row(s), per.get(s, {}), instr.get(s, 0)
                x["sessions"] += 1
                if sum(tl.values()) + ib >= _bytes(x):  # keep the heaviest session, not a union across tool-list churn
                    x["tools"], x["instr"] = tl, ib
    return srv, n_sessions


def _bytes(x):
    return sum(x["tools"].values()) + x["instr"]


def report(acct, srv, n_sessions, days):
    print(f"== {acct}: {n_sessions} sessions with MCP records in the last {days} days ==")
    hdr = f"{'server':38} {'tools':>5} {'nameB':>6} {'instrB':>6} {'loadedB':>7} {'~tok':>5} {'calls':>6} {'c/win':>6} {'last use':>10} {'sess%':>5}"
    print(hdr)
    rows = sorted(srv.items(), key=lambda kv: -_bytes(kv[1]))
    for s, x in rows:
        b = _bytes(x)
        last = x["last"].strftime("%Y-%m-%d") if x["last"] else "-"
        pct = f"{100 * x['sessions'] // n_sessions}%" if n_sessions else "-"
        print(f"{s[:38]:38} {len(x['tools']):>5} {sum(x['tools'].values()):>6} {x['instr']:>6} {b:>7} {-(-b // 4):>5} {x['calls']:>6} {x['calls_window']:>6} {last:>10} {pct:>5}")
    tb = sum(_bytes(x) for x in srv.values())
    print(f"{'TOTAL':38} {sum(len(x['tools']) for x in srv.values()):>5} {sum(sum(x['tools'].values()) for x in srv.values()):>6} "
          f"{sum(x['instr'] for x in srv.values()):>6} {tb:>7} {-(-tb // 4):>5}")
    zero = [(s, x) for s, x in rows if x["calls_window"] == 0 and _bytes(x) > 0]
    print(f"zero calls in window ({len(zero)}), by loaded bytes:")
    for s, x in zero:
        print(f"  {s}  {_bytes(x)} B  ~{-(-_bytes(x) // 4)} tok  {len(x['tools'])} tools")
    print()


def selftest():
    """Fixture: server Foo (2 tools, instructions, one tool later removed, 1 in-window call + 1 old call + 1 duplicated id),
    server bar (1 tool, 0 calls), server old (only in a session outside the window, last call long ago)."""
    import os
    fails = []
    now = dt.datetime(2026, 11, 23, tzinfo=dt.timezone.utc)

    def att(a, ts):
        return json.dumps({"type": "attachment", "timestamp": ts, "attachment": a}) + "\n"

    def call(i, name, ts):
        return json.dumps({"type": "assistant", "timestamp": ts, "message": {"content": [{"type": "tool_use", "id": i, "name": name}]}}) + "\n"

    with tempfile.TemporaryDirectory() as t:
        d = Path(t) / "projects" / "p"
        d.mkdir(parents=True)
        s1, s2 = d / "s1.jsonl", d / "s2.jsonl"
        s1.write_text(
            att({"type": "deferred_tools_delta", "addedNames": ["Read", "mcp__claude_ai_Foo__t1", "mcp__claude_ai_Foo__t2", "mcp__bar__q"], "removedNames": []}, "2026-11-20T00:00:00Z")
            + att({"type": "mcp_instructions_delta", "addedNames": ["claude.ai Foo"], "addedBlocks": ["x" * 100], "removedNames": []}, "2026-11-20T00:00:01Z")
            + att({"type": "deferred_tools_delta", "addedNames": [], "removedNames": ["mcp__claude_ai_Foo__t2"]}, "2026-11-20T00:00:02Z")
            + call("a", "mcp__claude_ai_Foo__t1", "2026-11-20T00:01:00Z")
            + call("a", "mcp__claude_ai_Foo__t1", "2026-11-20T00:01:00Z")  # same tool_use id written twice
            + call("b", "mcp__claude_ai_Foo__t1", "2026-09-01T00:00:00Z")  # outside window
            + call("c", "Bash", "2026-11-20T00:02:00Z"))
        s2.write_text(att({"type": "deferred_tools_delta", "addedNames": ["mcp__old__z"], "removedNames": []}, "2026-08-01T00:00:00Z")
                      + call("d", "mcp__old__z", "2026-08-02T00:00:00Z"))
        os.utime(s1, (now.timestamp() - 86400,) * 2)
        os.utime(s2, (now.timestamp() - 100 * 86400,) * 2)
        srv, n = measure(t, now, 30)
        want_names = len(b"mcp__claude_ai_Foo__t1") + 1
        checks = {
            "sessions": (n, 1),
            "servers": (sorted(srv), ["bar", "claude_ai_Foo", "old"]),
            "Foo tools (removal replayed)": (sorted(srv["claude_ai_Foo"]["tools"]), ["mcp__claude_ai_Foo__t1"]),
            "Foo loaded bytes": (_bytes(srv["claude_ai_Foo"]), want_names + 100),
            "Foo calls total (dedupe by id)": (srv["claude_ai_Foo"]["calls"], 2),
            "Foo calls in window": (srv["claude_ai_Foo"]["calls_window"], 1),
            "Foo last use": (srv["claude_ai_Foo"]["last"].strftime("%Y-%m-%d"), "2026-11-20"),
            "bar loaded, zero calls": ((len(srv["bar"]["tools"]), srv["bar"]["calls"]), (1, 0)),
            "old not loaded in window": (_bytes(srv["old"]), 0),
            "old calls total / window": ((srv["old"]["calls"], srv["old"]["calls_window"]), (1, 0)),
        }
        for k, (got, exp) in checks.items():
            if got != exp:
                fails.append(f"footprint_tools {k}: expected {exp!r}, got {got!r}")
    return len(checks), fails


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--account", default="all")
    ap.add_argument("--days", type=int, default=30)
    ap.add_argument("--selftest", action="store_true")
    a = ap.parse_args(argv)
    if a.selftest:
        n, fails = selftest()
        print("\n".join(fails) or f"PASS ({n} checks)")
        return 1 if fails else 0
    sys.path.insert(0, str(HERE))
    import run
    accts = list(run.ACCOUNTS) if a.account == "all" else [a.account]
    now = dt.datetime.now(dt.timezone.utc)
    for acct in accts:
        srv, n = measure(run.ACCOUNTS[acct]["dir"], now, a.days)
        report(acct, srv, n, a.days)
    print("Not recovered: JSON schemas and descriptions of deferred tools (not a per-request cost until fetched). Bytes are names + "
          "instruction blocks only; tokens = bytes / 4. Servers that never loaded in any transcript are not listed (config not read).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
