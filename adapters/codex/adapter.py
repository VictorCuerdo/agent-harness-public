"""Codex agent-role TOMLs for the harness core agents (researcher, planner, builder, tester, reviewer, ops-worker).

core/agents/*.md stays the single source: Claude reads them as they are, and this renders the same role for Codex as
~/.codex/agents/<name>.toml. The mapping was checked against the Codex source (openai/codex, codex-rs/agent-roles and
codex-rs/config/src/config_toml.rs): a role file holds `name`, `description` and any config key, of which these use
`developer_instructions`, `sandbox_mode` and `model_reasoning_effort`.

  description, name   copied
  body                developer_instructions
  tools               sandbox_mode: workspace-write when the agent may Edit or Write (or has no tools line, so it gets
                      every tool), read-only otherwise. A read-only role can still run commands, inside the sandbox.
  effort              model_reasoning_effort when it is a value Codex knows
  model               not copied: sonnet, opus and haiku are Claude names. The role inherits the session's Codex model.
  maxTurns            not copied: Codex role files have no turn cap. The orchestrator's stop rules still apply.
"""
import re
from pathlib import Path

EFFORTS = {"minimal", "low", "medium", "high", "xhigh"}
WRITE_TOOLS = {"Edit", "Write", "MultiEdit", "NotebookEdit"}


def frontmatter(text):
    m = re.match(r"^---\n(.*?)\n---\n?(.*)$", text, re.S)
    if not m:
        raise ValueError("no frontmatter")
    fm = {}
    for line in m.group(1).splitlines():
        if ":" in line and not line.startswith((" ", "\t", "#")):
            k, v = line.split(":", 1)
            fm[k.strip()] = v.strip()
    return fm, m.group(2).strip() + "\n"


def toml_str(s):
    return '"' + s.replace("\\", "\\\\").replace('"', '\\"') + '"'


def toml_multiline(s):
    if "'''" not in s:
        return "'''\n" + s + "'''"   # literal: no escapes needed
    return '"""\n' + s.replace("\\", "\\\\").replace('"""', '\\"\\"\\"') + '"""'


def render(md_text, source_name):
    fm, body = frontmatter(md_text)
    name, desc = fm.get("name"), fm.get("description")
    if not name or not desc:
        raise ValueError(f"{source_name}: name and description are required")
    tools = {t.strip() for t in fm["tools"].split(",")} if fm.get("tools") else None
    sandbox = "workspace-write" if tools is None or tools & WRITE_TOOLS else "read-only"
    lines = [f"# Generated from core/agents/{source_name} by adapters/codex/adapter.py. Edit the .md, not this file.",
             f"name = {toml_str(name)}", f"description = {toml_str(desc)}", f"sandbox_mode = {toml_str(sandbox)}"]
    if fm.get("effort") in EFFORTS:
        lines.append(f"model_reasoning_effort = {toml_str(fm['effort'])}")
    lines.append(f"developer_instructions = {toml_multiline(body)}")
    return "\n".join(lines) + "\n"


def build(repo, names):
    """{"<name>.toml": text} for the given core agent names."""
    out = {}
    for n in names:
        src = Path(repo) / "core" / "agents" / f"{n}.md"
        out[f"{n}.toml"] = render(src.read_text(encoding="utf-8"), src.name)
    return out
