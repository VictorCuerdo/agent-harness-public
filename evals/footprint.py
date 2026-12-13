#!/usr/bin/env python3
"""Context footprint: bytes (and an estimated token count) of always-loaded text per account. Read-only except the append below.

  python3 footprint.py [--account personal|corporate|all] [--no-write]

Counted: the account CLAUDE.md plus its recursive @imports, the name+description frontmatter of every skill under skills/
(symlinks followed, each real file once) and of every agent under agents/ (parked ones live elsewhere and are not counted).
Not counted: MCP tools and instructions (see footprint_tools.py), project-level files, MEMORY.md. Tokens are an estimate (bytes / 4), not a tokenizer count.
Appends one line per account to results/footprint.jsonl (skipped when identical to the previous line), tagged with the
same version hash as history.jsonl, so growth is visible per version.
"""
import argparse
import datetime as dt
import glob
import hashlib
import json
import re
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
OUT = __import__("evals_paths").RESULTS / "footprint.jsonl"


def _imports(text, base, home):
    for m in re.finditer(r"(?:^|\s)@(~?[\w./-]+\.\w+)", text):
        p = m.group(1)
        yield (home / p[2:] if p.startswith("~/") else (base / p)).resolve()


def claude_md(cfg, home):
    """{real path: bytes} of cfg/CLAUDE.md and everything it imports (depth <= 5, each file once)."""
    seen, todo = {}, [(cfg / "CLAUDE.md", 0)]
    while todo:
        f, d = todo.pop()
        f = f.resolve()
        if f in seen or not f.is_file():
            continue
        raw = f.read_bytes()
        seen[f] = len(raw)
        if d < 5:
            todo += [(i, d + 1) for i in _imports(raw.decode("utf-8", "replace"), f.parent, home)]
    return seen


def frontmatter_bytes(path):
    """Bytes of the name/description entries (with their indented continuation lines) of a file's frontmatter."""
    text = Path(path).read_text(encoding="utf-8", errors="replace")
    m = re.match(r"---\n(.*?)\n---", text, re.S)
    if not m:
        return 0
    n, keep = 0, False
    for line in m.group(1).split("\n"):
        k = re.match(r"([\w-]+):", line)
        if k:
            keep = k.group(1) in ("name", "description")
        if keep:
            n += len(line.encode()) + 1
    return n


def _unique(paths):
    seen = {}
    for p in paths:
        seen.setdefault(p.resolve(), p)
    return list(seen)


def measure(cfg, home):
    cfg, home = Path(cfg), Path(home)
    skills = _unique(list(cfg.glob("skills/*/SKILL.md")) + list(cfg.glob("skills/*/*/SKILL.md")))
    agents = _unique(cfg.glob("agents/*.md"))
    md = claude_md(cfg, home)
    parts = {"claude_md": sum(md.values()), "skills": sum(frontmatter_bytes(p) for p in skills),
             "agents": sum(frontmatter_bytes(p) for p in agents)}
    total = sum(parts.values())
    return {**parts, "bytes": total, "est_tokens": -(-total // 4), "n_claude_md": len(md), "n_skills": len(skills), "n_agents": len(agents)}


def hver(acct="personal", home=None):
    """Extended harness hash (N1 R2): the files of run.version() plus every file of every first-party skill and every seat annex."""
    home = Path(home or Path.home())
    d = home / (".claude" if acct == "personal" else f".config/claude-{acct}")
    files = sorted(glob.glob(str(d / "agents" / "*.md"))) + [str(d / "CLAUDE.md"), str(d / "settings.json"), str(home / ".agents/shared/engineering-core.md")]
    files += sorted(str(p) for p in (home / ".agents/skills").rglob("*") if p.is_file() and "__pycache__" not in p.parts
                    and p.suffix != ".pyc" and p.name != ".DS_Store")
    files += sorted(glob.glob(str(home / ".agents/seat-annex/*.md")))
    h = hashlib.sha256()
    for f in files:
        p = Path(f).resolve()
        if p.is_file():
            h.update(f.encode())
            h.update(p.read_bytes())
    return h.hexdigest()[:10]


def selftest():
    """Fixture home: CLAUDE.md importing one file, a skill, a symlinked skill (two links, one real file), an agent, a parked skill outside skills/."""
    fails = []
    with tempfile.TemporaryDirectory() as t:
        t = Path(t).resolve()
        cfg, shared, ext = t / "cfg", t / ".agents" / "shared", t / "ext"
        for d in (cfg / "skills" / "a", cfg / "agents", shared, ext / "b", t / "parked" / "p"):
            d.mkdir(parents=True)
        md = b"# x\n@~/.agents/shared/core.md\n"
        (cfg / "CLAUDE.md").write_bytes(md)
        (shared / "core.md").write_bytes(b"12345")
        (cfg / "skills" / "a" / "SKILL.md").write_bytes(b"---\nname: a\ndescription: aa\nbody: zz\n---\nbody text\n")
        (ext / "b" / "SKILL.md").write_bytes(b"---\nname: b\ndescription: >\n  bb\n---\n")
        (cfg / "skills" / "b").symlink_to(ext / "b")
        (cfg / "skills" / "b2").symlink_to(ext / "b")  # same real file: counted once
        (cfg / "agents" / "g.md").write_bytes(b"---\nname: g\ndescription: gg\nmodel: x\n---\nprompt\n")
        (t / "parked" / "p" / "SKILL.md").write_bytes(b"---\nname: p\ndescription: pp\n---\n")  # outside skills/: not counted
        m = measure(cfg, t)
        want = {"claude_md": len(md) + 5, "skills": len(b"name: a\ndescription: aa\n") + len(b"name: b\ndescription: >\n  bb\n"),
                "agents": len(b"name: g\ndescription: gg\n"), "n_skills": 2, "n_agents": 1, "n_claude_md": 2}
        for k, v in want.items():
            if m[k] != v:
                fails.append(f"footprint {k}: expected {v}, got {m[k]}")
        if m["bytes"] != m["claude_md"] + m["skills"] + m["agents"] or m["est_tokens"] != -(-m["bytes"] // 4):
            fails.append("footprint total / token estimate inconsistent")
    return 6, fails


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--account", default="all")
    ap.add_argument("--no-write", action="store_true")
    a = ap.parse_args(argv)
    sys.path.insert(0, str(HERE))
    import run
    accts = list(run.ACCOUNTS) if a.account == "all" else [a.account]
    prev = {}
    if OUT.exists():
        for line in OUT.read_text().splitlines():
            try:
                r = json.loads(line)
                prev[r["account"]] = r
            except (ValueError, KeyError):
                continue
    new = []
    for acct in accts:
        m = measure(run.ACCOUNTS[acct]["dir"], run.HOME)
        row = {"ts": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), "account": acct, "version": run.version(acct), **m}
        p = prev.get(acct)
        same = p and all(p.get(k) == row[k] for k in ("version", "bytes", "n_skills", "n_agents", "n_claude_md"))
        delta = f"  (prev {p['bytes']} B, {row['bytes'] - p['bytes']:+d})" if p else ""
        print(f"{acct:9} {row['bytes']:>7} B ~{row['est_tokens']} tok  claude_md={m['claude_md']} ({m['n_claude_md']} files) "
              f"skills={m['skills']} ({m['n_skills']}) agents={m['agents']} ({m['n_agents']})  version={row['version']}{delta}" + ("  unchanged" if same else ""))
        if not same:
            new.append(row)
    if new and not a.no_write:
        OUT.parent.mkdir(exist_ok=True)
        with open(OUT, "a") as f:
            f.writelines(json.dumps(r) + "\n" for r in new)
    return 0


if __name__ == "__main__":
    sys.exit(main())
