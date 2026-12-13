#!/usr/bin/env python3
"""agent-harness installer engine. Python 3 stdlib only. Use the wrappers: install.sh, doctor.sh, uninstall.sh.

  install    render harness.yaml, deploy code to ~/.agents, wire every account and adapter, create empty data dirs
  doctor     check an install (read-only); exit 1 on any FAIL
  uninstall  undo what install recorded (never touches data dirs or backups)

Rules the installer keeps:
  - idempotent: a second run with the same inputs changes nothing and creates no backup;
  - never overwrites a user file without a timestamped backup (<file>.bak-YYYYmmddTHHMMSSZ);
  - CLAUDE.md / AGENTS.md get a MANAGED BLOCK (your own text around it is kept); settings.json is MERGED
    (existing scalars win, lists are unioned) unless --override-settings;
  - --prefix DIR installs into DIR as if it were $HOME (tests, containers); "~" in harness.yaml means DIR;
  - --dry-run prints every action and writes nothing.
"""
import argparse
import datetime as dt
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "lib"))
import miniyaml  # noqa: E402
from render import LANG, RenderError, render, render_json  # noqa: E402

VERSION = 1
MARK = ".agent-harness"                    # marker file inside the harness home
MANIFEST = ".install-manifest.json"
HASHES = ".code-hashes.json"
BEGIN, END = "<!-- BEGIN agent-harness ({what}) -->", "<!-- END agent-harness ({what}) -->"
CODE_DIRS = ("core", "skills", "evals", "user-model", "ops", "graph", "recall", "profiles")
SKIP = {"__pycache__", ".DS_Store"}


class Fail(Exception):
    pass


# ----------------------------------------------------------------------------------------------- helpers
def sha(b):
    return hashlib.sha256(b).hexdigest()


def tree_files(root):
    for dp, dns, fns in os.walk(root):
        dns[:] = sorted(d for d in dns if d not in SKIP)
        for fn in sorted(fns):
            if fn not in SKIP and not fn.endswith(".pyc"):
                yield Path(dp) / fn


class Ctx:
    def __init__(self, a):
        self.a = a
        self.prefix = Path(a.prefix).resolve() if a.prefix else None
        self.home = self.prefix or Path(os.path.expanduser("~"))
        self.dry = a.dry_run
        self.stamp = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        self.log = []
        self.rec = {"files": [], "links": [], "blocks": [], "settings": [], "dirs": [], "schedules": []}
        self.prev = {}
        cfg_path = Path(a.config) if a.config else (REPO / "harness.yaml" if (REPO / "harness.yaml").is_file() else REPO / "harness.example.yaml")
        self.cfg_path = cfg_path
        try:
            self.cfg = miniyaml.load(cfg_path)
        except (OSError, ValueError) as e:
            raise Fail(f"cannot read {cfg_path}: {e}")
        self.hh = self.p("~/.agents")
        self.hd = self.p(self.cfg.get("data_home") or "~/.local/share/agent-harness")

    # path handling: "~" and "~/x" resolve against the prefix; absolute paths must stay inside it
    def p(self, s):
        s = str(s)
        if s == "~":
            return self.home
        if s.startswith("~/"):
            return self.home / s[2:]
        q = Path(s)
        if not q.is_absolute():
            return self.home / q
        if self.prefix and self.prefix not in q.parents and q != self.prefix:
            raise Fail(f"{s}: absolute paths are not allowed under --prefix (use ~/...)")
        return q

    def say(self, msg):
        self.log.append(msg)
        print(("[dry-run] " if self.dry else "") + msg)

    # actions -------------------------------------------------------------------------------------
    def backup(self, path):
        b = path.with_name(path.name + f".bak-{self.stamp}")
        if not self.dry:
            shutil.copy2(path, b, follow_symlinks=False) if path.is_symlink() or path.is_file() else shutil.copytree(path, b, symlinks=True)
        self.say(f"backup {path} -> {b.name}")
        return str(b)

    def mkdir(self, path):
        if not path.is_dir():
            self.say(f"mkdir {path}")
            if not self.dry:
                path.mkdir(parents=True, exist_ok=True)
            self.rec["dirs"].append(str(path))

    def write(self, path, text, mode=None, track=True):
        data = text if isinstance(text, bytes) else text.encode("utf-8")
        existed = path.is_file() or path.is_symlink()
        if existed and not path.is_symlink() and path.read_bytes() == data:
            if track:
                self._track(path, data, None, existed_before=True)
            return False
        bak = self.backup(path) if existed else None
        self.say(f"write {path}")
        if not self.dry:
            path.parent.mkdir(parents=True, exist_ok=True)
            if path.is_symlink():
                path.unlink()
            path.write_bytes(data)
            if mode:
                os.chmod(path, mode)
        if track:
            self._track(path, data, bak, existed_before=existed)
        return True

    def _track(self, path, data, bak, existed_before):
        cur = next((f for f in self.rec["files"] if f["path"] == str(path)), None)
        if cur:                                           # written twice in one run (e.g. a seat TOML): keep the first record
            cur["sha256"] = sha(data)
            return
        old = next((f for f in self.prev.get("files", []) if f["path"] == str(path)), {})
        self.rec["files"].append({"path": str(path), "sha256": sha(data), "backup": bak or old.get("backup"),
                                  "created": (not existed_before) or old.get("created", False)})

    def link(self, path, target):
        target = Path(target)
        if path.is_symlink():
            if os.readlink(path) == str(target):
                self._link_rec(path)
                return
            self.backup(path)
            if not self.dry:
                path.unlink()
        elif path.exists():
            self.say(f"WARN {path} exists and is not a link: left alone (move it away to link)")
            return
        self.say(f"link {path} -> {target}")
        if not self.dry:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.symlink_to(target)
        self._link_rec(path)

    def _link_rec(self, path):
        self.rec["links"].append(str(path))

    def block(self, path, what, body):
        """Insert or refresh a managed block, keeping everything else in the file."""
        b, e = BEGIN.format(what=what), END.format(what=what)
        blk = f"{b}\n{body.rstrip()}\n{e}\n"
        existed = path.is_file()
        cur = path.read_text(encoding="utf-8") if existed else ""
        rx = re.compile(re.escape(b) + r".*?" + re.escape(e) + r"\n?", re.S)
        if rx.search(cur):
            new = rx.sub(lambda m: blk, cur, count=1)
        else:
            new = (cur.rstrip("\n") + "\n\n" if cur.strip() else "") + blk
        if new != cur:
            bak = self.backup(path) if existed and cur.strip() else None
            self.say(f"{'update' if rx.search(cur) else 'add'} managed block in {path}")
            if not self.dry:
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(new, encoding="utf-8")
            old = next((x for x in self.prev.get("blocks", []) if x["path"] == str(path) and x["what"] == what), {})
            self.rec["blocks"].append({"path": str(path), "what": what, "created_file": (not existed) or old.get("created_file", False), "backup": bak})
        else:
            old = next((x for x in self.prev.get("blocks", []) if x["path"] == str(path) and x["what"] == what), None)
            self.rec["blocks"].append(old or {"path": str(path), "what": what, "created_file": False, "backup": None})

    def settings(self, path, frag, override=False):
        cur = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
        merged, added = merge(cur, frag, override)
        text = json.dumps(merged, indent=2, ensure_ascii=False) + "\n"
        existed = path.is_file()
        old = next((x for x in self.prev.get("settings", []) if x["path"] == str(path)), {})
        if existed and path.read_text(encoding="utf-8") == text:
            self.rec["settings"].append(old or {"path": str(path), "sha256": sha(text.encode()), "backup": None, "created": False, "added": []})
            return
        bak = self.backup(path) if existed else None
        self.say(f"merge settings into {path} (+{len(added)} keys)")
        if not self.dry:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")
        self.rec["settings"].append({"path": str(path), "sha256": sha(text.encode()), "backup": bak or old.get("backup"),
                                     "created": (not existed) or old.get("created", False), "added": sorted(set(added) | set(old.get("added", [])))})


def merge(cur, frag, override=False, prefix=""):
    """Deep merge. dict: recurse; list: union keeping order; scalar: existing wins unless override. -> (merged, added keys)"""
    out, added = dict(cur), []
    for k, v in frag.items():
        key = f"{prefix}{k}"
        if k not in out:
            out[k] = v
            added.append(key)
        elif isinstance(v, dict) and isinstance(out[k], dict):
            out[k], a = merge(out[k], v, override, key + ".")
            added += a
        elif isinstance(v, list) and isinstance(out[k], list):
            new = [x for x in v if x not in out[k]]
            if new:
                out[k] = out[k] + new
                added.append(key)
        elif override and out[k] != v:
            out[k] = v
            added.append(key)
    return out, added


# ----------------------------------------------------------------------------------------------- config
def accounts(cx):
    accs, seen = [], set()
    for a in cx.cfg.get("accounts") or []:
        name, prof = a.get("name"), a.get("profile")
        if not name or not a.get("config_dir") or prof not in ("company-os", "corporate-ops"):
            raise Fail(f"bad account entry {a!r}: needs name, config_dir and profile company-os|corporate-ops")
        if str(a["config_dir"]) in seen:
            raise Fail(f"two accounts share config_dir {a['config_dir']}")
        seen.add(str(a["config_dir"]))
        prof_cfg = miniyaml.load(REPO / "profiles" / prof / "profile.yaml")
        accs.append({"name": name, "profile": prof, "role": prof_cfg["role"], "logical": str(a["config_dir"]),
                     "dir": cx.p(a["config_dir"]), "prof": prof_cfg, "raw": a})
    if not accs:
        raise Fail("harness.yaml defines no accounts")
    return accs


def context(cx, acc=None):
    c = cx.cfg
    models = c.get("models") or {}
    user = c.get("user") or {}
    lang = str(user.get("language") or "en")
    reds = c.get("red_lines") or []
    ctx = {
        "org_name": (c.get("org") or {}).get("name") or "My Company", "user_name": user.get("name") or "the user",
        "user_language": lang, "user_language_name": LANG.get(lang.lower(), lang),
        "main_model": models.get("main") or "opus", "advisor_model": models.get("advisor") or "",
        "subagent_model": models.get("subagent") or "sonnet", "subagent_effort": models.get("subagent_effort") or "medium",
        "red_lines": "\n".join(f"{i}. {r}" for i, r in enumerate(reds, 1)),
        "user_model": bool(c.get("user_model", True)), "date": cx.stamp[:4] + "-" + cx.stamp[4:6] + "-" + cx.stamp[6:8],
        "home": "~", "harness_home": "~/.agents", "harness_data": str(c.get("data_home") or "~/.local/share/agent-harness"),
        "account_name": "", "config_dir": "", "transcript_retention_days": None,
        "engineering_core": (REPO / "core" / "engineering-core.md").read_text(encoding="utf-8").strip(),
        "token_discipline": (REPO / "core" / "token-discipline.md").read_text(encoding="utf-8").strip(),
    }
    if acc:
        ctx["account_name"], ctx["config_dir"] = acc["name"], acc["logical"]
        days = acc["raw"].get("transcript_retention_days", c.get("transcript_retention_days") if acc["role"] == "personal" else None)
        ctx["transcript_retention_days"] = days
    return ctx


# ----------------------------------------------------------------------------------------------- steps
def deploy_code(cx):
    hh = cx.hh
    if hh.exists() and not (hh / MARK).exists() and any(hh.iterdir()):
        if not cx.a.adopt:
            raise Fail(f"{hh} exists and was not created by this installer. Re-run with --adopt to move it to {hh.name}.bak-{cx.stamp} "
                       f"and install fresh, or move it away yourself.")
        bak = hh.with_name(hh.name + f".bak-{cx.stamp}")
        cx.say(f"adopt: move {hh} -> {bak}")
        if not cx.dry:
            hh.rename(bak)
    cx.mkdir(hh)
    link = cx.a.link
    prev_hashes = {}
    hp = hh / HASHES
    if hp.is_file():
        prev_hashes = json.loads(hp.read_text())
    new_hashes = {}
    plan = []                                           # (source file, dest file)
    for d in CODE_DIRS:
        for f in tree_files(REPO / d):
            plan.append((f, hh / d / f.relative_to(REPO / d)))
    for f in tree_files(REPO / "bin"):
        plan.append((f, hh / "bin" / f.name))
    for f in tree_files(REPO / "profiles" / "company-os" / "bin"):
        plan.append((f, hh / "bin" / f.name))
    for f in tree_files(REPO / "profiles" / "company-os" / "seat-annex"):
        plan.append((f, hh / "seat-annex" / f.name))
    if link:                                            # development mode: the repo is the live copy
        for d in CODE_DIRS:
            cx.link(hh / d, REPO / d)
        cx.mkdir(hh / "bin")
        for s, d in plan:
            if d.parent == hh / "bin":
                cx.link(d, s)
        cx.link(hh / "seat-annex", REPO / "profiles" / "company-os" / "seat-annex")
    else:
        changed = 0
        for s, d in plan:
            data = s.read_bytes()
            new_hashes[str(d.relative_to(hh))] = sha(data)
            if d.is_file() and not d.is_symlink():
                cur = d.read_bytes()
                if cur == data:
                    continue
                if sha(cur) != prev_hashes.get(str(d.relative_to(hh))):
                    cx.backup(d)                        # edited by hand since the last install
            if not cx.dry:
                d.parent.mkdir(parents=True, exist_ok=True)
                if d.is_symlink():
                    d.unlink()
                d.write_bytes(data)
                os.chmod(d, 0o755 if s.stat().st_mode & 0o111 else 0o644)
            changed += 1
        for rel in sorted(set(prev_hashes) - set(new_hashes)):  # removed upstream: drop if untouched
            d = hh / rel
            if d.is_file() and sha(d.read_bytes()) == prev_hashes[rel] and not cx.dry:
                d.unlink()
        cx.say(f"code: {len(plan)} files in {hh} ({changed} written)")
        if not cx.dry:
            hp.write_text(json.dumps(new_hashes, indent=0, sort_keys=True) + "\n")
    if not cx.dry:
        mk = hh / MARK
        first = json.loads(mk.read_text()).get("installed", cx.stamp) if mk.is_file() else cx.stamp
        mk.write_text(json.dumps({"version": VERSION, "repo": str(REPO), "mode": "link" if link else "copy", "installed": first}) + "\n")


def write_harness_json(cx, accs):
    c = cx.cfg
    obj = {"version": VERSION, "user_language": (c.get("user") or {}).get("language") or "en",
           "data_home": str(c.get("data_home") or "~/.local/share/agent-harness"),
           "accounts": [{"name": a["name"], "role": a["role"], "profile": a["profile"], "config_dir": a["logical"]} for a in accs],
           "schedules": c.get("schedules") or {}}
    j = c.get("judge") or {}
    if j.get("dir"):  # the frozen judge (evals/judge.py): a checkout outside this repo, pinned to one commit that only a person changes
        obj["judge"] = {"dir": str(j["dir"]), "commit": str(j.get("commit") or ""), "required": bool(j.get("required"))}
    cx.write(cx.hh / "harness.json", json.dumps(obj, indent=2) + "\n", track=False)


def data_skeleton(cx, accs):
    for d in ("ops/logs", "evals/results", "spend", "dist"):
        cx.mkdir(cx.hd / d)
    for a in accs:
        um = a["dir"] / "user-model"
        for sub in ("", "contexts", "people"):
            cx.mkdir(um / sub if sub else um)
        for fn, txt in (("card.md", "<!-- user-model card: filled by compile.py from rules.jsonl -->\n"), ("rules.jsonl", ""),
                        ("inbox.jsonl", ""), ("tombstones.jsonl", "")):
            if not (um / fn).exists():
                cx.say(f"create {um / fn}")
                if not cx.dry:
                    (um / fn).write_text(txt)
                cx.rec["files"].append({"path": str(um / fn), "sha256": sha(txt.encode()), "backup": None, "created": True, "data": True})
        if not (um / ".git").exists() and not cx.dry:
            subprocess.run(["git", "init", "-q", str(um)], check=False)
    # accounts.json (project map for the user model): data, rendered from the example, never overwritten
    acc_json = cx.hh / "user-model" / "accounts.json"
    if not acc_json.exists() and not cx.dry:
        ex = (REPO / "user-model" / "accounts.example.json").read_text()
        acc_json.write_text(render(ex, {"home": str(cx.home)}, "accounts.example.json"))


def account_files(cx, acc, ctx):
    d, prof = acc["dir"], acc["profile"]
    cx.mkdir(d)
    if not cx.a.only or "claude-code" in cx.a.only:
        if (cx.cfg.get("adapters") or {}).get("claude_code", True):
            tmpl = (REPO / "profiles" / prof / "CLAUDE.md.tmpl").read_text(encoding="utf-8")
            cx.block(d / "CLAUDE.md", "profile " + prof, render(tmpl, ctx, f"{prof}/CLAUDE.md.tmpl"))
            for s in acc["prof"].get("skills") or []:
                if not (REPO / "skills" / s).is_dir():
                    raise Fail(f"profile {prof} lists unknown skill {s}")
                cx.link(d / "skills" / s, cx.hh / "skills" / s)
            for ag in acc["prof"].get("core_agents") or []:
                cx.link(d / "agents" / f"{ag}.md", cx.hh / "core" / "agents" / f"{ag}.md")
            if prof == "company-os":
                seats(cx, d / "agents")
            cx.settings(d / "settings.json", claude_settings_fragment(cx, prof, ctx), cx.a.override_settings)


def claude_settings_fragment(cx, prof, ctx):
    """What install merges into an account's settings.json (also read by ops/machine_merge.py to predict conflicts)."""
    base = render_json((REPO / "adapters" / "claude-code" / "settings.base.json").read_text(), ctx, "settings.base.json")
    frag = render_json((REPO / "profiles" / prof / "settings.fragment.json").read_text(), ctx, "settings.fragment.json")
    frag = merge(base, frag, True)[0]
    return merge(frag, hooks_fragment(cx), False)[0]


def hooks_fragment(cx):
    hooks = cx.cfg.get("hooks") or {}
    pre = []
    if hooks.get("protect_secrets", True):
        pre.append({"matcher": "Read|Edit|Write|MultiEdit|Grep|Bash",
                    "hooks": [{"type": "command", "command": "python3 -I ~/.agents/core/hooks/protect_secrets.py"}]})
    if hooks.get("file_jail", False):
        pre.append({"matcher": "Edit|Write|MultiEdit|NotebookEdit|Bash",
                    "hooks": [{"type": "command", "command": "python3 ~/.agents/bin/file-jail.py claude"}]})
    return {"hooks": {"PreToolUse": pre}} if pre else {}


def codex_hooks_fragment(cx):
    """~/.codex/hooks.json for Codex: same scripts and the same Claude-style shape (PreToolUse, matcher, command handler),
    checked against the Codex source (codex-rs/protocol/src/hooks.rs, core/src/tools/hook_names.rs). Codex names its
    shell tool `Bash` and its edit tool `apply_patch` (whose payload is the patch text in tool_input.command, which
    file-jail parses). Codex runs a user hook only after the user trusts it (/hooks in Codex): the installer never
    writes trust state for the user."""
    hooks = cx.cfg.get("hooks") or {}
    hh = cx.hh
    pre = []
    if hooks.get("protect_secrets", True):
        pre.append({"matcher": "Bash|apply_patch",
                    "hooks": [{"type": "command", "command": f"python3 -I {hh}/core/hooks/protect_secrets.py"}]})
    if hooks.get("file_jail", False):
        pre.append({"matcher": "Bash|apply_patch",
                    "hooks": [{"type": "command", "command": f"python3 {hh}/bin/file-jail.py codex"}]})
    return {"hooks": {"PreToolUse": pre}} if pre else {}


def cursor_hooks_fragment(cx):
    """~/.cursor/hooks.json (version 1). Cursor can deny a shell command before it runs (beforeShellExecution), so the
    file jail covers shell writes there. Its file-edit hook (afterFileEdit) only reports after the fact, so direct edits
    by Cursor's agent are NOT jailed: the doctrine and git review cover those. protect_secrets is not wired here because
    it speaks the exit-code protocol, not Cursor's JSON one."""
    if not (cx.cfg.get("hooks") or {}).get("file_jail", False):
        return {}
    return {"version": 1, "hooks": {"beforeShellExecution": [{"command": f"python3 {cx.hh}/bin/file-jail.py cursor"}]}}


def seats(cx, dst):
    """Claude agent files for the 13 seats: install the TOMLs (Codex source of truth), then mirror them with the sync script."""
    src = cx.p("~/.codex/agents")
    cx.mkdir(src)
    seat_dir = REPO / "profiles" / "company-os" / "codex-agents"
    pins = [p for p in [seat_dir / "seat-pins.json"] if p.is_file()]   # the sync script fails closed without it
    for t in sorted(seat_dir.glob("*.toml")) + pins:
        cx.write(src / t.name, t.read_bytes())
    ledger = cx.hh / "CHANGELOG.md"
    if not ledger.exists():
        cx.say(f"create ledger {ledger}")
        if not cx.dry:
            ledger.write_text(render((REPO / "profiles" / "company-os" / "CHANGELOG.template.md").read_text(), context(cx), "CHANGELOG.template.md"))
    for t in sorted(src.glob("a*.toml")) if src.is_dir() else []:   # existing hand-written agent files are backed up first
        md = dst / (t.stem + ".md")
        if md.is_file() and not md.is_symlink() and "Synced from" not in md.read_text(encoding="utf-8", errors="replace")[:600]:
            cx.backup(md)
    cx.say(f"sync seats -> {dst}")
    if not cx.dry:
        sync = cx.hh / "bin" / "sync-agents-to-claude.py"
        r = subprocess.run([sys.executable, str(sync), "--src", str(src), "--dst", str(dst), "--parked-dst", str(cx.hh / "parked-agents")],
                           capture_output=True, text=True)
        if r.returncode:
            raise Fail("sync-agents-to-claude failed: " + (r.stdout + r.stderr)[-400:])
        for md in sorted(dst.glob("a*.md")):
            cx.rec["files"].append({"path": str(md), "sha256": sha(md.read_bytes()), "backup": None, "created": True})


def codex_adapter(cx, accs, ctx):
    ad = cx.cfg.get("adapters") or {}
    if not ad.get("codex", True) or (cx.a.only and "codex" not in cx.a.only):
        return
    prof = "company-os" if any(a["profile"] == "company-os" for a in accs) else accs[0]["profile"]
    cdir = cx.p("~/.codex")
    if prof == "company-os":
        for t in sorted((REPO / "profiles" / "company-os" / "codex-agents").glob("*.toml")):
            cx.write(cdir / "agents" / t.name, t.read_bytes())
    core = []   # the core agents of every profile in use, rendered as Codex roles from the same .md files Claude reads
    for a in accs:
        core += [n for n in a["prof"].get("core_agents") or [] if n not in core]
    for name, text in load_adapter("codex").build(REPO, core).items():
        cx.write(cdir / "agents" / name, text)
    tmpl = (REPO / "profiles" / prof / "AGENTS.md.tmpl").read_text(encoding="utf-8")
    cx.block(cdir / "AGENTS.md", "profile " + prof, render(tmpl, ctx, f"{prof}/AGENTS.md.tmpl"))
    if ad.get("link_codex_skills"):
        for s in accs[0]["prof"].get("skills") or []:
            cx.link(cdir / "skills" / s, cx.hh / "skills" / s)
    frag = codex_hooks_fragment(cx)
    if frag:
        cx.settings(cdir / "hooks.json", frag)


def load_adapter(name):
    import importlib.util
    spec = importlib.util.spec_from_file_location(f"harness_adapter_{name}", REPO / "adapters" / name / "adapter.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def cursor_adapter(cx, accs, ctx):
    ad = (cx.cfg.get("adapters") or {}).get("cursor")
    on = ad.get("enabled", True) if isinstance(ad, dict) else bool(ad if ad is not None else True)
    if not on or (cx.a.only and "cursor" not in cx.a.only):
        return
    cur = load_adapter("cursor")
    prof = (ad or {}).get("profile") if isinstance(ad, dict) else None
    prof = prof or accs[0]["profile"]
    files = cur.build(REPO, prof, dict(ctx, config_dir="~/.claude"))
    out = cx.hd / "dist" / "cursor"
    for name, text in files.items():
        cx.write(out / name, text, track=False)
    frag = cursor_hooks_fragment(cx)
    if frag:
        cx.settings(cx.p("~/.cursor") / "hooks.json", frag)
    projects = (ad or {}).get("projects") if isinstance(ad, dict) else []
    for proj in projects or []:
        pd = cx.p(proj)
        for name, text in files.items():
            if name.endswith(".mdc"):
                cx.write(pd / ".cursor" / "rules" / name, text)


def grok_adapter(cx, accs, ctx):
    """Grok Build (xai-org/grok-build). Checked against its user guide (docs/user-guide 08-skills, 10-hooks,
    12-project-rules): by default it reads ~/.claude/CLAUDE.md and ~/.claude/rules, ~/.claude/skills and ~/.agents/skills,
    and the hooks in ~/.claude/settings.json and ~/.cursor/hooks.json, in its own payload shape (camelCase keys, its own
    tool names mapped from Claude's in matchers). So when an account installs into ~/.claude, Grok already gets the
    doctrine, the skills and the hooks, and nothing is written. Otherwise the first account's doctrine goes to
    ~/.grok/rules/agent-harness.md and its hooks to ~/.grok/hooks/agent-harness.json, Grok's own locations.
    Not ported: agents. Grok agent files define a whole session (its model and tools), so Claude's agent files with
    Claude model names would not fit; Grok's built-in subagents and the doctrine's delegation rules apply instead."""
    ad = cx.cfg.get("adapters") or {}
    if not ad.get("grok", True) or (cx.a.only and "grok" not in cx.a.only):
        return
    if ad.get("claude_code", True) and any(a["dir"] == cx.p("~/.claude") for a in accs):
        cx.say("grok: reads ~/.claude (CLAUDE.md, rules, skills, hooks) through its Claude compatibility; nothing to write")
        return
    prof = accs[0]["profile"]
    tmpl = (REPO / "profiles" / prof / "CLAUDE.md.tmpl").read_text(encoding="utf-8")
    gdir = cx.p("~/.grok")
    cx.write(gdir / "rules" / "agent-harness.md", render(tmpl, ctx, f"{prof}/CLAUDE.md.tmpl"))
    hooks = hooks_fragment(cx)
    if hooks:
        hooks = json.loads(json.dumps(hooks).replace("~/.agents/", str(cx.hh) + "/"))
        cx.write(gdir / "hooks" / "agent-harness.json", json.dumps(hooks, indent=2) + "\n")


def chatgpt_adapter(cx, accs, ctx):
    on = (cx.cfg.get("adapters") or {}).get("chatgpt", True)
    if not on or (cx.a.only and "chatgpt" not in cx.a.only):
        return
    gpt = load_adapter("chatgpt")
    out = cx.hd / "dist" / "chatgpt"
    try:
        files = gpt.build(REPO, accs[0]["profile"], ctx)
    except ValueError as e:
        raise Fail(f"chatgpt adapter: {e}")
    for name, text in files.items():
        cx.write(out / name, text, track=False)


def schedules(cx, accs):
    s = cx.cfg.get("schedules") or {}
    if not s.get("enabled") or cx.a.no_schedules:
        cx.say("schedules: off (set schedules.enabled: true in harness.yaml to render them)")
        return
    mech = s.get("mechanism", "auto")
    if mech == "auto":
        mech = "launchd" if sys.platform == "darwin" else "cron"
    nh, nm = (str(s.get("nightly_time", "03:30")).split(":") + ["0"])[:2]
    ch, cm = (str(s.get("canary_time", "07:00")).split(":") + ["0"])[:2]
    interval = int(s.get("snapshot_interval_minutes", 15))
    ctx = {"label_prefix": s.get("label_prefix", "dev.agent-harness"), "home": str(cx.home), "harness_home": str(cx.hh),
           "harness_data": str(cx.hd), "battery_guard": "1" if s.get("battery_guard", True) else "0",
           "snapshot_interval_seconds": interval * 60, "snapshot_interval_minutes": interval,
           "nightly_hour": int(nh), "nightly_minute": int(nm), "canary_hour": int(ch), "canary_minute": int(cm)}
    jobs = [j for j in ("snapshot", "nightly", "canary") if s.get(j, j != "canary")]
    if mech == "launchd":
        la = cx.home / "Library" / "LaunchAgents"
        for j in jobs:
            plist = render((REPO / "ops" / "launchd" / f"harness-{j}.plist.tmpl").read_text(), ctx, f"harness-{j}.plist.tmpl")
            target = la / f"{ctx['label_prefix']}.harness-{j}.plist"
            cx.write(target, plist)
            cx.rec["schedules"].append(str(target))
            if not cx.dry and not cx.prefix and sys.platform == "darwin":
                uid = str(os.getuid())
                subprocess.run(["launchctl", "bootout", f"gui/{uid}/{ctx['label_prefix']}.harness-{j}"], capture_output=True)
                r = subprocess.run(["launchctl", "bootstrap", f"gui/{uid}", str(target)], capture_output=True, text=True)
                cx.say(f"launchctl bootstrap {j}: rc={r.returncode}")
            else:
                cx.say(f"not loading {j} (dry run, prefix or not macOS)")
    else:
        cron = render((REPO / "ops" / "cron" / "harness.cron.tmpl").read_text(), ctx, "harness.cron.tmpl")
        target = cx.hh / "ops" / "cron" / "harness.cron"
        cx.write(target, cron)
        cx.say(f"cron lines rendered to {target}: add them with  crontab -l | cat - {target} | crontab -")
    if s.get("share_memory"):
        cx.say("NOTE: share_memory is on: export HARNESS_SHARE_MEMORY=1 for the nightly job (never with an employer-owned account)")


def save_manifest(cx):
    if cx.dry:
        return
    obj = {"version": VERSION, "stamp": cx.stamp, "repo": str(REPO), **cx.rec}
    for k in ("files", "links", "blocks", "settings", "dirs", "schedules"):  # keep earlier records of paths not touched this run
        seen = {(x["path"] if isinstance(x, dict) else x, x.get("what") if isinstance(x, dict) else None) for x in obj[k]}
        for x in cx.prev.get(k, []):
            key = (x["path"] if isinstance(x, dict) else x, x.get("what") if isinstance(x, dict) else None)
            if key not in seen:
                obj[k].append(x)
    for k in obj:
        if isinstance(obj[k], list):
            obj[k].sort(key=lambda x: (x["path"], x.get("what") or "") if isinstance(x, dict) else x)
    mp = cx.hh / MANIFEST
    if mp.is_file() and {k: v for k, v in json.loads(mp.read_text()).items() if k != "stamp"} == {k: v for k, v in obj.items() if k != "stamp"}:
        return                                           # nothing changed: keep the file byte-identical
    mp.write_text(json.dumps(obj, indent=1) + "\n")


# ----------------------------------------------------------------------------------------------- commands
def cmd_install(a):
    cx = Ctx(a)
    mp = cx.hh / MANIFEST
    cx.prev = json.loads(mp.read_text()) if mp.is_file() else {}
    accs = accounts(cx)
    print(f"agent-harness install: config {cx.cfg_path.name}, home {cx.home}, {len(accs)} account(s)" + (" [dry-run]" if cx.dry else ""))
    deploy_code(cx)
    write_harness_json(cx, accs)
    data_skeleton(cx, accs)
    for acc in accs:
        account_files(cx, acc, context(cx, acc))
    codex_adapter(cx, accs, context(cx, accs[0]))
    cursor_adapter(cx, accs, context(cx, accs[0]))
    chatgpt_adapter(cx, accs, context(cx, accs[0]))
    grok_adapter(cx, accs, context(cx, accs[0]))
    schedules(cx, accs)
    save_manifest(cx)
    print("done." + ("" if cx.dry else f" Next: ./doctor.sh{' --prefix ' + str(cx.prefix) if cx.prefix else ''}"))
    return 0


def cmd_uninstall(a):
    cx = Ctx(a)
    mp = cx.hh / MANIFEST
    if not mp.is_file():
        print(f"nothing to uninstall: no {mp}")
        return 0
    m = json.loads(mp.read_text())
    for s in m.get("schedules", []):
        p = Path(s)
        if p.exists():
            cx.say(f"remove schedule file {p} (unload it yourself with launchctl bootout if loaded)")
            if not cx.dry:
                p.unlink()
    for b in m.get("blocks", []):
        p = Path(b["path"])
        if p.is_file():
            bg, en = BEGIN.format(what=b["what"]), END.format(what=b["what"])
            cur = p.read_text(encoding="utf-8")
            new = re.sub(r"\n*" + re.escape(bg) + r".*?" + re.escape(en) + r"\n?", "\n", cur, flags=re.S).strip("\n")
            if new != cur.strip("\n"):
                cx.say(f"remove managed block from {p}")
                if not cx.dry:
                    if not new and b.get("created_file"):
                        p.unlink()
                    else:
                        p.write_text(new + "\n", encoding="utf-8")
    for s in m.get("settings", []):
        p = Path(s["path"])
        if not p.is_file():
            continue
        if sha(p.read_bytes()) == s["sha256"]:
            if s.get("created"):
                cx.say(f"remove {p} (created by install, unchanged)")
                if not cx.dry:
                    p.unlink()
            elif s.get("backup") and Path(s["backup"]).is_file():
                cx.say(f"restore {p} from {Path(s['backup']).name}")
                if not cx.dry:
                    shutil.copy2(s["backup"], p)
        else:
            cx.say(f"WARN {p} changed since install: remove these keys yourself: {', '.join(s.get('added', [])) or '(none)'}")
    for f in m.get("files", []):
        p = Path(f["path"])
        if f.get("data") or not p.is_file():
            continue
        if sha(p.read_bytes()) == f["sha256"]:
            if f.get("created"):
                cx.say(f"remove {p}")
                if not cx.dry:
                    p.unlink()
            elif f.get("backup") and Path(f["backup"]).is_file():
                cx.say(f"restore {p} from {Path(f['backup']).name}")
                if not cx.dry:
                    shutil.copy2(f["backup"], p)
        else:
            cx.say(f"WARN {p} changed since install: left alone")
    for l in m.get("links", []):
        p = Path(l)
        if p.is_symlink() and os.readlink(p).startswith((str(cx.hh), str(REPO))):
            cx.say(f"remove link {p}")
            if not cx.dry:
                p.unlink()
    if a.purge_code and (cx.hh / MARK).exists():
        cx.say(f"purge code dir {cx.hh} (data dirs and backups are NOT touched)")
        if not cx.dry:
            if cx.hh.is_symlink():
                cx.hh.unlink()
            else:
                shutil.rmtree(cx.hh)
    elif not cx.dry:
        mp.unlink()
    print("uninstalled. Data dirs (user-model, evals results, spend, snapshots) and *.bak-* backups were left in place.")
    return 0


def cmd_doctor(a):
    cx = Ctx(a)
    res = []

    def chk(level, what, detail=""):
        res.append(level)
        print(f"  {level:<4} {what}" + (f": {detail}" if detail else ""))

    def tilde(s):
        return cx.p(s) if str(s).startswith("~") else Path(s)

    print(f"agent-harness doctor: home {cx.home}")
    chk("ok" if sys.version_info >= (3, 11) else "WARN", "python >= 3.11 (tomllib for the seat sync)", sys.version.split()[0])
    for tool in ("git", "rsync"):
        chk("ok" if shutil.which(tool) else "WARN", f"{tool} on PATH")
    chk("ok" if shutil.which("claude") else "WARN", "claude CLI on PATH (needed for evals and the nightly labeller, not for installing)")
    hh = cx.hh
    if not (hh / MARK).is_file():
        chk("FAIL", f"{hh} is not an agent-harness install", "run ./install.sh first")
        return 1
    mode = json.loads((hh / MARK).read_text()).get("mode")
    chk("ok", "harness home", f"{hh} ({mode})")
    for f in ("core/engineering-core.md", "core/hcfg.py", "core/statusline.py", "skills/company-os/SKILL.md", "evals/run.py", "ops/on_ac.sh",
              "user-model/bin/umlib.py", "recall/recall", "graph/cg", "bin/file-jail.py", "bin/sync-agents-to-claude.py", "harness.json"):
        chk("ok" if (hh / f).exists() else "FAIL", f"installed {f}")
    try:
        hj = json.loads((hh / "harness.json").read_text())
    except (OSError, ValueError):
        return 1 if "FAIL" in res else 0
    for acc in hj.get("accounts", []):
        d = tilde(acc["config_dir"])
        print(f" account {acc['name']} ({acc['profile']}, {d})")
        chk("ok" if d.is_dir() else "FAIL", "config dir exists")
        cm = d / "CLAUDE.md"
        txt = cm.read_text(encoding="utf-8") if cm.is_file() else ""
        chk("ok" if BEGIN.format(what="profile " + acc["profile"]) in txt else "FAIL", "CLAUDE.md has the managed block")
        chk("ok" if "{{" not in txt else "FAIL", "CLAUDE.md has no unrendered placeholder")
        for imp in re.findall(r"^@(\S+)$", txt, re.M):
            chk("ok" if tilde(imp).is_file() else "FAIL", f"import resolves {imp}")
        prof = miniyaml.load(REPO / "profiles" / acc["profile"] / "profile.yaml")
        bad = [s for s in prof.get("skills", []) if not (d / "skills" / s / "SKILL.md").is_file()]
        chk("ok" if not bad else "FAIL", f"{len(prof.get('skills', []))} skill links resolve", ", ".join(bad))
        want = [f"{x}.md" for x in prof.get("core_agents", [])]
        if acc["profile"] == "company-os":
            want += [f"a{i}-{n}.md" for i, n in ((1, "research-product"), (2, "builder"), (3, "qa-compliance"), (4, "release-devops"),
                                                (5, "design-brand"), (11, "support-retention"), (13, "test-engineering"))]
        bad = [w for w in want if not (d / "agents" / w).is_file()]
        chk("ok" if not bad else "FAIL", f"{len(want)} agent files present", ", ".join(bad))
        sp = d / "settings.json"
        try:
            st = json.loads(sp.read_text(encoding="utf-8"))
            chk("ok", "settings.json is valid JSON")
            chk("ok" if "statusLine" in st and "env" in st else "WARN", "settings.json has env + statusLine")
        except (OSError, ValueError) as e:
            chk("FAIL", "settings.json", str(e))
        um = d / "user-model"
        chk("ok" if um.is_dir() and (um / "rules.jsonl").exists() else "FAIL", "user-model data skeleton")
    sys_env = dict(os.environ, HOME=str(cx.home), HARNESS_HOME=str(hh), HARNESS_DATA=str(cx.hd))
    r = subprocess.run([sys.executable, str(hh / "user-model" / "bin" / "lint.py")], env=sys_env, capture_output=True, text=True)
    chk("ok" if r.returncode == 0 else "FAIL", "user-model lint on the empty skeleton", (r.stdout + r.stderr).strip()[-160:] if r.returncode else "")
    r = subprocess.run([sys.executable, str(hh / "evals" / "run.py"), "--list"], env=sys_env, capture_output=True, text=True)
    chk("ok" if r.returncode == 0 and r.stdout.strip() else "FAIL", "eval runner lists its cases (no model calls)")
    for t in sorted((cx.p("~/.codex/agents")).glob("*.toml")) if cx.p("~/.codex/agents").is_dir() else []:
        try:
            import tomllib
            tomllib.loads(t.read_text(encoding="utf-8"))
        except Exception as e:  # noqa: BLE001
            chk("FAIL", f"codex agent {t.name} parses", str(e))
    leaks = []
    sys.path.insert(0, str(hh / "user-model" / "bin"))
    try:
        import umlib
        for acc in hj.get("accounts", []):
            for fn in ("CLAUDE.md", "settings.json"):
                p = tilde(acc["config_dir"]) / fn
                if p.is_file() and umlib.find_creds(p.read_text(encoding="utf-8")):
                    leaks.append(str(p))
    except Exception:  # noqa: BLE001
        pass
    chk("ok" if not leaks else "FAIL", "no credential patterns in rendered CLAUDE.md / settings.json", ", ".join(leaks))
    for dd in ("ops/logs", "evals/results", "spend"):
        chk("ok" if (cx.hd / dd).is_dir() else "WARN", f"data dir {dd}")
    fails = res.count("FAIL")
    print(f"doctor: {res.count('ok')} ok, {res.count('WARN')} warnings, {fails} failures")
    return 1 if fails else 0


def main(argv):
    ap = argparse.ArgumentParser(prog="harness.py", description=__doc__.split("\n")[0])
    ap.add_argument("command", choices=["install", "doctor", "uninstall"])
    ap.add_argument("--config", help="harness.yaml (default: ./harness.yaml, else harness.example.yaml)")
    ap.add_argument("--prefix", help="install into this directory as if it were $HOME")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--link", action="store_true", help="symlink code from the repo instead of copying (development)")
    ap.add_argument("--adopt", action="store_true", help="move an existing non-harness ~/.agents aside (backup) and install fresh")
    ap.add_argument("--only", action="append", choices=["claude-code", "codex", "cursor", "chatgpt", "grok"], help="limit the adapters")
    ap.add_argument("--override-settings", action="store_true", help="let harness.yaml values replace existing settings.json scalars")
    ap.add_argument("--no-schedules", action="store_true")
    ap.add_argument("--purge-code", action="store_true", help="uninstall: also remove the code dir (data and backups stay)")
    a = ap.parse_args(argv)
    try:
        return {"install": cmd_install, "doctor": cmd_doctor, "uninstall": cmd_uninstall}[a.command](a)
    except (Fail, RenderError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
