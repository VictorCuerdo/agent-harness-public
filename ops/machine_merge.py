#!/usr/bin/env python3
"""Bring one machine's existing agent setup under the harness without losing what is local to it.

  snapshot   read-only: back up the agent config dirs and write an inventory of what this machine has of its
             own, with what `install` would do to each item (kept, merged, shadowed, replaced with a backup,
             blocker, outside the harness). Output: <data_home>/machine-merge/<stamp>/ (report.md, inventory.json,
             backup.tar.gz). Nothing in the config dirs is changed.
  verify     after `install`: re-read the machine and compare with a snapshot's inventory.json. Every local item
             must still be there unchanged, and every replaced one must have its .bak-* file. Exit 1 otherwise.
  promote    copy one local skill or agent into this repo's working tree (skills/<name>/ or core/agents/<name>.md)
             so it can go up in a PR. Dry run unless --yes; refuses on a credential pattern, an existing target or
             a link out of the item. Never runs git, never deletes, never pushes.

Values are never printed: settings and MCP entries are reported by key or name only. The backup stays on this
machine (mode 0600) and leaves out credential files (.credentials.json, auth.json, .env*, *.pem, *.key);
transcripts are left out too unless --with-transcripts.
"""
import argparse
import datetime as dt
import hashlib
import json
import os
import re
import shutil
import socket
import sys
import tarfile
from pathlib import Path
from types import SimpleNamespace

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "lib"))
sys.path.insert(0, str(REPO / "user-model" / "bin"))
import harness as H  # noqa: E402
import umlib  # noqa: E402

CRED_FILES = re.compile(r"^(\.credentials\.json|auth\.json|\.env(\..*)?|.*\.pem|.*\.key)$")
CRED_OK = {".env.example", ".env.sample", ".env.template"}
NOISE_DIRS = {"cache", "debug", "shell-snapshots", "statsig", "file-history", "telemetry", "extensions",
              "node_modules", "__pycache__", ".git", "todos", "ide", "logs"}
TRANSCRIPT_DIRS = {"projects", "sessions"}          # Claude projects/*/*.jsonl, Codex sessions/
BIG = 50 * 1024 * 1024
KEEP = {"kept", "merged", "shadowed", "outside", "blocker"}   # local content verify must find unchanged


# ----------------------------------------------------------------------------------------------- hashing
def fsha(p):
    h = hashlib.sha256()
    if p.stat().st_size > BIG:
        h.update(f"size:{p.stat().st_size}".encode())
        return h.hexdigest()
    with open(p, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def tsha(p):
    """Content hash of a file, link or directory tree (links hash their target text, never followed)."""
    p = Path(p)
    if p.is_symlink():
        return "link:" + os.readlink(p)
    if p.is_file():
        return fsha(p)
    h = hashlib.sha256()
    for dp, dns, fns in os.walk(p):
        dns[:] = sorted(d for d in dns if d not in H.SKIP)
        for fn in sorted(fns):
            q = Path(dp) / fn
            if fn in H.SKIP or fn.endswith(".pyc"):
                continue
            h.update(str(q.relative_to(p)).encode() + b"\0")
            h.update((("link:" + os.readlink(q)) if q.is_symlink() else fsha(q)).encode() + b"\n")
    return h.hexdigest()


def own_text(path):
    """A CLAUDE.md/AGENTS.md without the harness's managed blocks: the part that is this machine's own."""
    if not path.is_file():
        return ""
    t = path.read_text(encoding="utf-8", errors="replace")
    t = re.sub(r"<!-- BEGIN agent-harness \((.*?)\) -->.*?<!-- END agent-harness \(\1\) -->\n?", "", t, flags=re.S)
    return t.strip()


# ----------------------------------------------------------------------------------------------- context
def make_cx(config=None, prefix=None):
    a = SimpleNamespace(prefix=prefix, dry_run=True, config=config, only=None, override_settings=False,
                        link=False, adopt=False, no_schedules=True, purge_code=False)
    return H.Ctx(a)


def harness_owned(cx, p):
    """True for a link into the harness home or this repo."""
    if not p.is_symlink():
        return False
    t = os.readlink(p)
    return t.startswith((str(cx.hh), str(REPO), "~/.agents"))


class Inv:
    def __init__(self, cx):
        self.cx, self.items = cx, []

    def add(self, tool, kind, path, status, note="", digest=None, name=None):
        path = Path(path)
        self.items.append({"tool": tool, "kind": kind, "name": name or path.name, "path": str(path), "status": status,
                           "sha": digest if digest is not None else (tsha(path) if path.exists() or path.is_symlink() else None),
                           "note": note})


def flat(d, pre=""):
    for k, v in d.items():
        if isinstance(v, dict):
            yield from flat(v, f"{pre}{k}.")
        else:
            yield f"{pre}{k}", v


def get(d, dotted):
    for k in dotted.split("."):
        if not isinstance(d, dict) or k not in d:
            return None
        d = d[k]
    return d


# ----------------------------------------------------------------------------------------------- inventory
def claude_account(inv, acc):
    cx, d, prof = inv.cx, acc["dir"], acc["profile"]
    tool = f"claude:{acc['name']}"
    if not d.is_dir():
        inv.add(tool, "config dir", d, "absent", "install creates it", digest="")
        return
    own = own_text(d / "CLAUDE.md")
    if own:
        inv.add(tool, "instructions", d / "CLAUDE.md", "merged",
                f"{len(own.splitlines())} lines of your own; install adds a managed block and keeps them",
                digest=H.sha(own.encode()), name="CLAUDE.md (own text)")
    hskills = set(acc["prof"].get("skills") or [])
    hagents = set(acc["prof"].get("core_agents") or [])
    seats = {t.stem for t in (REPO / "profiles" / "company-os" / "codex-agents").glob("*.toml")} if prof == "company-os" else set()
    for sub, names, what in (("skills", hskills, "skill"), ("agents", None, "agent")):
        root = d / sub
        for p in sorted(root.iterdir()) if root.is_dir() else []:
            if p.name in H.SKIP:
                continue
            name = p.stem if what == "agent" else p.name
            if harness_owned(cx, p):
                inv.add(tool, what, p, "harness", "installed by the harness")
                continue
            if what == "skill":
                clash = name in names
            else:
                clash = name in hagents or name in seats
            if not clash:
                inv.add(tool, what, p, "kept", "not in the harness; install leaves it alone")
            elif p.is_symlink():
                inv.add(tool, what, p, "replaced", f"a link to {os.readlink(p)}; install backs it up and points it at the harness")
            elif what == "agent" and name in seats:
                synced = "Synced from" in p.read_text(encoding="utf-8", errors="replace")[:600] if p.is_file() else False
                inv.add(tool, what, p, "replaced" if not synced else "harness",
                        "seat file written by the sync script" if synced else "hand-written seat file; install backs it up and syncs the harness seat over it")
            else:
                ref = REPO / ("skills/" + name if what == "skill" else f"core/agents/{name}.md")
                same = ref.exists() and tsha(ref) == tsha(p)
                inv.add(tool, what, p, "shadowed",
                        "same content as the harness copy" if same else
                        "same name as a harness " + what + " and different content: install leaves yours, so the harness one is NOT active here")
    for sub in ("commands", "rules", "output-styles", "hooks", "plugins"):
        root = d / sub
        for p in sorted(root.iterdir()) if root.is_dir() else []:
            if p.name not in H.SKIP and p.name not in NOISE_DIRS:
                inv.add(tool, sub.rstrip("s"), p, "harness" if harness_owned(cx, p) else "kept", "" if harness_owned(cx, p) else "install leaves it alone")
    sp = d / "settings.json"
    if sp.is_file():
        try:
            cur = json.loads(sp.read_text(encoding="utf-8"))
        except ValueError:
            inv.add(tool, "settings", sp, "blocker", "settings.json is not valid JSON: install stops here; fix it first")
            cur = None
        if cur is not None:
            frag = H.claude_settings_fragment(cx, prof, H.context(cx, acc))
            yours = [k for k, v in flat(frag) if not isinstance(v, list) and get(cur, k) is not None and get(cur, k) != v]
            hooks = sum(len(v) for v in (cur.get("hooks") or {}).values() if isinstance(v, list))
            note = f"merged: your {hooks} hook entries stay, lists are joined"
            if yours:
                note += "; yours wins on " + ", ".join(sorted(yours)) + " (--override-settings would take the harness value)"
            inv.add(tool, "settings", sp, "merged", note, digest=None)
            for k in sorted(cur.get("mcpServers") or {}):
                inv.add(tool, "mcp server", sp, "outside", "kept as is", digest="", name=k)
    mem = sorted((d / "projects").glob("*/memory")) if (d / "projects").is_dir() else []
    for m in mem:
        n = len(list(m.glob("*.md")))
        inv.add(tool, "memory", m, "outside", f"{n} notes; not part of the harness, install never touches it", name=m.parent.name)
    tr = sum(1 for _ in (d / "projects").glob("*/*.jsonl")) if (d / "projects").is_dir() else 0
    if tr:
        inv.add(tool, "transcripts", d / "projects", "outside", f"{tr} conversations; not touched (not hashed, they grow)", digest="")


def project_layers(inv, home):
    """Per-project layer: the repos Claude Code knows about (keys of ~/.claude.json projects), read-only."""
    cj = home / ".claude.json"
    try:
        projects = (json.loads(cj.read_text(encoding="utf-8")).get("projects") or {}) if cj.is_file() else {}
    except ValueError:
        projects = {}
    for pdir in sorted(projects):
        p = Path(pdir)
        if not p.is_dir() or p == home:
            continue
        for rel in ("CLAUDE.md", "CLAUDE.local.md", "AGENTS.md", ".claude/skills", ".claude/agents", ".claude/commands",
                    ".claude/settings.json", ".cursor/rules"):
            q = p / rel
            if q.exists():
                inv.add("project", rel, q, "outside", "project layer: stays in the project", name=f"{p.name}/{rel}")


def agents_home(inv):
    cx = inv.cx
    hh = cx.hh
    if not hh.exists():
        return
    if (hh / H.MARK).exists():
        inv.add("agents", "harness home", hh, "harness", "already a harness install", digest="")
        return
    names = sorted(p.name for p in (hh / "skills").iterdir()) if (hh / "skills").is_dir() else []
    inv.add("agents", "harness home", hh, "blocker", digest="", note=
            ("exists and is not a harness install: install refuses; --adopt MOVES it to a .bak-* dir, and tools that read "
            f"~/.agents/skills (Grok, Codex) lose these skills until you copy them back: {', '.join(names) or '(none)'}"))
    for n in names:
        inv.add("agents", "skill", hh / "skills" / n, "blocker", "would be moved away by --adopt; promote it or copy it into the harness first")


def codex(inv, accs):
    cx = inv.cx
    c = cx.p("~/.codex")
    if not c.is_dir():
        return
    own = own_text(c / "AGENTS.md")
    if own:
        inv.add("codex", "instructions", c / "AGENTS.md", "merged", f"{len(own.splitlines())} lines of your own kept; a managed block is added",
                digest=H.sha(own.encode()), name="AGENTS.md (own text)")
    ours = {t.name for t in (REPO / "profiles" / "company-os" / "codex-agents").glob("*.toml")}
    for a in accs:
        ours |= {f"{n}.toml" for n in a["prof"].get("core_agents") or []}
    for p in sorted((c / "agents").glob("*.toml")) if (c / "agents").is_dir() else []:
        head = p.read_text(encoding="utf-8", errors="replace")[:200]
        if head.startswith("# Generated from core/agents/"):
            inv.add("codex", "agent", p, "harness", "rendered by the harness")
        elif p.name in ours:
            inv.add("codex", "agent", p, "replaced", "same name as a harness role; install backs it up and writes the harness one")
        else:
            inv.add("codex", "agent", p, "kept", "install leaves it alone")
    for p in sorted((c / "skills").iterdir()) if (c / "skills").is_dir() else []:
        inv.add("codex", "skill", p, "harness" if harness_owned(cx, p) else "kept", "")
    hj = c / "hooks.json"
    if hj.is_file():
        inv.add("codex", "hooks", hj, "merged", "your hooks stay; the harness adds its own entries")
    if (c / "config.toml").is_file():
        inv.add("codex", "config", c / "config.toml", "outside", "not touched by install")


def cursor_grok(inv):
    cx = inv.cx
    hj = cx.p("~/.cursor/hooks.json")
    if hj.is_file():
        inv.add("cursor", "hooks", hj, "merged", "your hooks stay; with file_jail on the harness adds one entry")
    g = cx.p("~/.grok")
    for rel in ("rules/agent-harness.md", "hooks/agent-harness.json"):
        p = g / rel
        if p.is_file():
            inv.add("grok", rel.split("/")[0][:-1], p, "replaced", "the harness owns this file name; overwritten with a backup")
    for sub in ("rules", "hooks", "agents", "skills"):
        for p in sorted((g / sub).iterdir()) if (g / sub).is_dir() else []:
            if p.name not in ("agent-harness.md", "agent-harness.json"):
                inv.add("grok", sub.rstrip("s"), p, "kept", "install leaves it alone")


def inventory(cx):
    inv = Inv(cx)
    accs = H.accounts(cx)
    listed = {a["dir"] for a in accs}
    for a in accs:
        claude_account(inv, a)
    default = cx.p("~/.claude")
    if default not in listed and default.is_dir():
        inv.add("claude:unlisted", "config dir", default, "outside",
                "this machine has ~/.claude but harness.yaml does not list it: install will not touch it", digest="")
    agents_home(inv)
    codex(inv, accs)
    cursor_grok(inv)
    project_layers(inv, cx.home)
    return inv.items


# ----------------------------------------------------------------------------------------------- backup
def backup(cx, accs, out, with_transcripts=False):
    roots = [a["dir"] for a in accs] + [cx.p(x) for x in ("~/.claude", "~/.codex", "~/.grok", "~/.agents")]
    files = [cx.p(x) for x in ("~/.claude.json", "~/.cursor/hooks.json")]
    seen, left_out = set(), []
    tar_path = out / "backup.tar.gz"
    with tarfile.open(tar_path, "w:gz") as tf:
        def add(p):
            rel = str(p.relative_to(cx.home)) if cx.home in p.parents else str(p).lstrip("/")
            tf.add(p, arcname=rel, recursive=False)

        for r in roots:
            if not r.exists() or r in seen or r.is_symlink() and r.resolve() in seen:
                continue
            seen.add(r)
            for dp, dns, fns in os.walk(r):
                dpp = Path(dp)
                keep = []
                for dn in sorted(dns):
                    q = dpp / dn
                    if dn in NOISE_DIRS or q.is_symlink():
                        if q.is_symlink():
                            add(q)
                        continue
                    keep.append(dn)
                dns[:] = keep
                for fn in sorted(fns):
                    q = dpp / fn
                    in_tr = any(part in TRANSCRIPT_DIRS for part in q.relative_to(r).parts[:-1])
                    if CRED_FILES.match(fn) and fn not in CRED_OK:
                        left_out.append(str(q))
                    elif in_tr and fn.endswith(".jsonl") and not with_transcripts:
                        continue
                    elif not q.is_symlink() and q.stat().st_size > BIG:
                        left_out.append(str(q))
                    else:
                        add(q)
        for f in files:
            if f.is_file():
                add(f)
    os.chmod(tar_path, 0o600)
    return tar_path, left_out


# ----------------------------------------------------------------------------------------------- report
LABEL = {
    "kept": "stays as is",
    "merged": "merged (your part is kept)",
    "shadowed": "yours wins over the harness one (same name)",
    "replaced": "replaced, with a .bak-* backup",
    "blocker": "blocks install until you decide",
    "outside": "outside the harness, untouched",
    "harness": "already from the harness",
    "absent": "absent",
}


def report(items, meta):
    lines = [f"# Machine merge snapshot: {meta['host']} ({meta['stamp']})", "",
             f"Config: `{meta['config']}`. Backup: `{meta.get('backup') or 'not taken'}`.", ""]
    if meta.get("left_out"):
        lines += [f"Left out of the backup (credential or >50 MB files): {len(meta['left_out'])}, listed in inventory.json.", ""]
    order = ["blocker", "shadowed", "replaced", "merged", "kept", "outside", "harness", "absent"]
    for st in order:
        rows = [i for i in items if i["status"] == st]
        if not rows:
            continue
        lines += [f"## {LABEL[st]} ({len(rows)})", ""]
        for i in rows:
            lines.append(f"- {i['tool']} {i['kind']} `{i['name']}`: {i['note'] or i['path']}")
        lines.append("")
    lines += ["## Next steps on this machine", "",
              "1. Decide every blocker and shadowed item: promote it (`ops/machine_merge.py promote PATH --as skill|agent`),",
              "   rename it, or accept that it stays local.",
              "2. `python3 lib/harness.py install --dry-run`, read it, then run it without --dry-run.",
              f"3. `python3 ops/machine_merge.py verify {meta['out']}/inventory.json`: nothing local may be missing.",
              "4. Promoted items go up on a branch and a PR; everything else stays here as the local layer.", ""]
    return "\n".join(lines)


# ----------------------------------------------------------------------------------------------- commands
def cmd_snapshot(a):
    cx = make_cx(a.config, a.prefix)
    stamp = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    out = Path(a.out) if a.out else cx.hd / "machine-merge" / stamp
    out.mkdir(parents=True, exist_ok=True)
    os.chmod(out, 0o700)
    items = inventory(cx)
    meta = {"host": socket.gethostname(), "stamp": stamp, "config": str(cx.cfg_path), "out": str(out), "home": str(cx.home)}
    if not a.no_backup:
        tar_path, left = backup(cx, H.accounts(cx), out, a.with_transcripts)
        meta["backup"], meta["left_out"] = str(tar_path), left
    (out / "inventory.json").write_text(json.dumps({"meta": meta, "items": items}, indent=1) + "\n")
    (out / "report.md").write_text(report(items, meta))
    counts = {}
    for i in items:
        counts[i["status"]] = counts.get(i["status"], 0) + 1
    print(f"snapshot: {out}")
    print("  " + ", ".join(f"{k} {v}" for k, v in sorted(counts.items())))
    if counts.get("blocker"):
        print("  blockers present: read report.md before install")
    return 0


def cmd_verify(a):
    before = json.loads(Path(a.inventory).read_text())
    cx = make_cx(a.config or before["meta"].get("config"), a.prefix)
    now = {}
    for i in inventory(cx):
        now.setdefault(i["path"] + "|" + i["name"], i)
    bad = []
    for i in before["items"]:
        key = i["path"] + "|" + i["name"]
        p = Path(i["path"])
        if i["status"] == "replaced":
            if not list(p.parent.glob(p.name + ".bak-*")) and (p.exists() or p.is_symlink()) and tsha(p) != i["sha"]:
                bad.append(f"replaced without a backup: {p}")
            continue
        if i["status"] not in KEEP or not i["sha"]:
            continue
        cur = now.get(key)
        if i["kind"] in ("instructions",):
            got = H.sha(own_text(p).encode())
        elif i["kind"] == "settings":
            continue                                  # merged by design; its hooks are checked by doctor
        else:
            got = tsha(p) if (p.exists() or p.is_symlink()) else None
        if got is not None and i["kind"] == "memory":
            continue                                  # memory grows on its own; only a missing dir is a loss
        if got is None:
            hint = [str(b) for b in p.parents if b.name == ".agents" and list(b.parent.glob(".agents.bak-*"))]
            bad.append(f"missing: {i['tool']} {i['kind']} {p}" + (" (moved by --adopt into .agents.bak-*)" if hint else ""))
        elif got != i["sha"]:
            bad.append(f"changed: {i['tool']} {i['kind']} {p}" + ("" if cur else " (no longer listed)"))
    for b in bad:
        print("FAIL " + b)
    print("verify: " + ("nothing local lost" if not bad else f"{len(bad)} item(s) to look at; backups are next to each file (.bak-*) and in the snapshot's backup.tar.gz"))
    return 1 if bad else 0


def cmd_promote(a):
    src = Path(a.path).expanduser()
    if not src.exists():
        print(f"promote: {src} does not exist")
        return 2
    real = src.resolve()
    name = real.stem if a.as_ == "agent" else real.name
    repo = Path(a.repo).resolve()
    dst = repo / ("skills" / Path(name) if a.as_ == "skill" else Path("core") / "agents" / f"{name}.md")
    if dst.exists():
        print(f"promote: {dst.relative_to(repo)} already exists in the repo; rename yours or merge by hand")
        return 2
    if a.as_ == "agent" and not (real.is_file() and real.suffix == ".md"):
        print("promote: an agent is one .md file")
        return 2
    if a.as_ == "skill" and not (real / "SKILL.md").is_file():
        print("promote: a skill is a directory with SKILL.md")
        return 2
    files = [real] if real.is_file() else [p for p in H.tree_files(real)]
    problems = []
    for f in files:
        if f.is_symlink() and real not in f.resolve().parents:
            problems.append(f"{f}: link out of the item")
            continue
        if CRED_FILES.match(f.name) and f.name not in CRED_OK:
            problems.append(f"{f}: credential file name")
            continue
        try:
            text = f.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue
        for n, line in enumerate(text.splitlines(), 1):
            for k in umlib.find_creds(line):
                problems.append(f"{f}:{n}: {k}")
    if a.as_ == "agent":
        m = re.match(r"---\n(.*?)\n---", real.read_text(encoding="utf-8", errors="replace"), re.S)
        fm = m.group(1) if m else ""
        if not (re.search(r"^name:", fm, re.M) and re.search(r"^description:", fm, re.M)):
            problems.append(f"{real}: no frontmatter with name and description")
    if problems:
        for p in problems:
            print("REFUSED " + p)
        return 1
    rel = dst.relative_to(repo)
    if not a.yes:
        print(f"[dry-run] would copy {real} -> {rel} ({len(files)} file(s)); re-run with --yes")
        return 0
    if real.is_file():
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(real, dst)
    else:
        shutil.copytree(real, dst, symlinks=True, ignore=shutil.ignore_patterns(*H.SKIP, "*.pyc"))
    print(f"copied to {rel}. Nothing is staged or pushed. Next: review it, add it to a profile's skills or core_agents "
          "if every machine should get it, run the tests, then commit on a branch and open a PR.")
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(prog="machine_merge.py", description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("snapshot")
    s.add_argument("--config")
    s.add_argument("--prefix", help="treat this directory as $HOME (tests)")
    s.add_argument("--out")
    s.add_argument("--no-backup", action="store_true")
    s.add_argument("--with-transcripts", action="store_true")
    v = sub.add_parser("verify")
    v.add_argument("inventory")
    v.add_argument("--config")
    v.add_argument("--prefix")
    p = sub.add_parser("promote")
    p.add_argument("path")
    p.add_argument("--as", dest="as_", choices=["skill", "agent"], required=True)
    p.add_argument("--yes", action="store_true")
    p.add_argument("--repo", default=str(REPO), help="target checkout (default: this one)")
    a = ap.parse_args(argv)
    try:
        return {"snapshot": cmd_snapshot, "verify": cmd_verify, "promote": cmd_promote}[a.cmd](a)
    except H.Fail as e:
        print(f"machine_merge: {e}")
        return 2


if __name__ == "__main__":
    sys.exit(main())
