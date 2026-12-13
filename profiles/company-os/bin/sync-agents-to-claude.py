#!/usr/bin/env python3
"""sync-agents-to-claude: mirror the Codex agent TOMLs (~/.codex/agents/*.toml) into Claude Code agent files (*.md).

One direction only: the TOMLs are the source of truth; this script writes only the Claude side. Deterministic and
idempotent: an unchanged TOML never touches its .md. Conversion rules (ledger: ~/.agents/CHANGELOG.md):

  - frontmatter: name + description verbatim from the TOML.
  - disallowedTools: Agent for every seat except the leads in CLAUDE_LEADS (delegation depth 2 in Claude: a lead
    spawns only `researcher`; Codex stays at depth 1); sandbox_mode "read-only" adds Edit, Write, MultiEdit,
    NotebookEdit.
  - body: developer_instructions VERBATIM (checked after writing).
  - the TOML's leading "#" comments become an HTML provenance comment.
  - model / effort: from ~/.codex/agents/seat-pins.json; skills: from CLAUDE_SKILLS (Claude side only: Codex model
    names differ). Every seat MUST have model and effort, or the script fails, so no seat inherits the session's
    most expensive model.
  - orphans: .md files that are symlinks (shared agents from ~/.agents/core/agents) are not reported.

Usage:
  python3 ~/.agents/bin/sync-agents-to-claude.py [--dry-run] [--src DIR] [--dst DIR] [--parked-dst DIR]
Defaults: --src ~/.codex/agents  --dst ~/.claude/agents  --parked-dst ~/.agents/parked-agents  (HOME-relative, so a
test prefix works with HOME=<prefix>). Requires python3 >= 3.11 (tomllib).
"""
import argparse
import glob
import os
import re
import sys

try:
    import tomllib
except ModuleNotFoundError:
    sys.exit("Needs python3 >= 3.11 (tomllib).")

# Parked seats (low expected use): still synced, but into PARKED_DST so they stay out of every session's agent
# listing. To use one in a repo, copy its .md into that repo's .claude/agents/; to unpark globally, remove it from
# PARKED and re-run.
PARKED = {"a6-monetization", "a7-copywriter-cro", "a8-seo-content", "a9-social-community",
          "a10-growth-outreach", "a12-legal-analytics"}
READONLY_EXTRA = ["Edit", "Write", "MultiEdit", "NotebookEdit"]


def load_pins(path):
    """-> (model by seat, effort by seat). Fails closed: a missing or malformed file, or a value outside the lists it declares, stops the sync."""
    import json
    try:
        with open(path, encoding="utf-8") as f:
            d = json.load(f)
        seats, models, efforts = d["seats"], d["models"], d["efforts"]
        bad = [n for n, v in seats.items() if not isinstance(v, dict) or v.get("model") not in models or v.get("effort") not in efforts]
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as e:
        sys.exit(f"Lint: {path} unreadable or malformed: {e}")
    if bad:
        sys.exit("Lint: model/effort outside the lists in seat-pins.json: " + ", ".join(sorted(bad)))
    return {n: v["model"] for n, v in seats.items()}, {n: v["effort"] for n, v in seats.items()}


# Claude-side model and effort per seat live in <--src>/seat-pins.json (data, one seat per line; Codex model names differ), so a pin
# change is a one-line diff. Every seat must be listed there (lint).
CLAUDE_MODEL, CLAUDE_EFFORT = {}, {}  # loaded in main() from <--src>/seat-pins.json
# Leads keep the Agent tool (only to spawn `researcher`).
CLAUDE_LEADS = {"a1-research-product", "a2-builder", "a13-test-engineering"}
CLAUDE_SKILLS = {"a2-builder": ["lazy-ladder"]}


def yaml_quote(s: str) -> str:
    return '"' + s.replace("\\", "\\\\").replace('"', '\\"') + '"'


def head_comments(toml_path: str) -> str:
    out = []
    for line in open(toml_path, encoding="utf-8"):
        if line.startswith("#"):
            out.append(line.lstrip("#").strip())
        elif line.strip():
            break
    return " ".join(x for x in out if x)


def render(toml_path: str) -> tuple[str, str]:
    with open(toml_path, "rb") as f:
        t = tomllib.load(f)
    name = t["name"]
    tools = [] if name in CLAUDE_LEADS else ["Agent"]
    if t.get("sandbox_mode") == "read-only":
        tools += READONLY_EXTRA
    comment = head_comments(toml_path)
    src_rel = "~/.codex/agents/" + os.path.basename(toml_path)
    fm = (
        "---\n"
        f"name: {name}\n"
        f"description: {yaml_quote(t['description'])}\n"
        + (f"disallowedTools: {', '.join(tools)}\n" if tools else "")
        + f"model: {CLAUDE_MODEL[name]}\n"
        + f"effort: {CLAUDE_EFFORT[name]}\n"
        + ("skills:\n" + "".join(f"  - {x}\n" for x in CLAUDE_SKILLS[name])
           if name in CLAUDE_SKILLS else "")
        + "---\n"
    )
    prov = f"<!-- Synced from {src_rel} (same org, Codex harness). {comment} -->\n"
    body = t["developer_instructions"]
    if not body.endswith("\n"):
        body += "\n"
    return name, fm + prov + "\n" + body


def body_of(md_text: str) -> str:
    parts = md_text.split("---\n", 2)
    if len(parts) < 3:
        return md_text
    return re.sub(r"\A\s*<!--.*?-->\s*\n", "", parts[2], count=1, flags=re.S)


GENERATED_FROM_CORE = "# Generated from core/agents/"


def main() -> int:
    global CLAUDE_MODEL, CLAUDE_EFFORT
    home = os.path.expanduser("~")
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--src", default=os.path.join(home, ".codex", "agents"))
    ap.add_argument("--dst", default=os.path.join(home, ".claude", "agents"))
    ap.add_argument("--parked-dst", default=os.path.join(home, ".agents", "parked-agents"))
    a = ap.parse_args()
    dry, SRC, DST, PARKED_DST = a.dry_run, a.src, a.dst, a.parked_dst
    CLAUDE_MODEL, CLAUDE_EFFORT = load_pins(os.path.join(SRC, "seat-pins.json"))
    os.makedirs(DST, exist_ok=True)
    os.makedirs(PARKED_DST, exist_ok=True)
    # Core agents rendered for Codex from core/agents/*.md (adapters/codex/adapter.py) are not seats: Claude reads
    # their .md directly, so mirroring them back would overwrite the source links. They carry this marker on line 1.
    tomls = [t for t in sorted(glob.glob(os.path.join(SRC, "*.toml")))
             if not open(t, encoding="utf-8").readline().startswith(GENERATED_FROM_CORE)]
    if not tomls:
        sys.exit(f"No TOMLs in {SRC}")

    missing = []
    for tp in tomls:
        with open(tp, "rb") as f:
            n = tomllib.load(f)["name"]
        if n not in CLAUDE_MODEL or n not in CLAUDE_EFFORT:
            missing.append(n)
    if missing:
        sys.exit("Lint: seats without model/effort in CLAUDE_MODEL/CLAUDE_EFFORT: " + ", ".join(missing))
    synced_names, changed = set(), 0
    for tp in tomls:
        name, new = render(tp)
        synced_names.add(name + ".md")
        dst = os.path.join(PARKED_DST if name in PARKED else DST, name + ".md")
        stale = os.path.join(DST, name + ".md")
        if name in PARKED and os.path.isfile(stale) and not dry:
            os.remove(stale)
            print(f"  - {name}: parked (removed from {DST})")
        old = open(dst, encoding="utf-8").read() if os.path.isfile(dst) else None
        if old == new:
            print(f"  = {name}: unchanged")
            continue
        changed += 1
        state = "NEW" if old is None else "updated"
        if dry:
            print(f"  ~ {name}: {state} (dry run, not written)")
            continue
        with open(dst, "w", encoding="utf-8") as f:
            f.write(new)
        with open(tp, "rb") as f:
            src_body = tomllib.load(f)["developer_instructions"]
        if body_of(open(dst, encoding="utf-8").read()).strip() != src_body.strip():
            print(f"  ! {name}: FIDELITY FAILURE after writing, check by hand")
            return 1
        print(f"  ✓ {name}: {state} and verified")

    for orphan in sorted(set(os.listdir(DST)) - synced_names):
        if orphan.endswith(".md") and not os.path.islink(os.path.join(DST, orphan)):
            print(f"  ? orphan: {DST}/{orphan} has no TOML, delete by hand if unused")

    print(f"\n{len(tomls)} agents, {changed} changed" + (" (dry run)" if dry else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())
