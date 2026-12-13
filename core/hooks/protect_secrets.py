#!/usr/bin/env python3
"""PreToolUse hook: stop Claude from reading, printing or editing secrets.

Blocks (exit 2, reason on stderr so Claude sees it):
  - Read / Edit / Write / MultiEdit / Grep on a .env file (.env, .env.local, ...), except
    .env.example, .env.sample and .env.template.
  - Bash commands that name a .env file, read the OS keychain, or dump the environment
    (printenv, bare env), because the environment may carry credentials.
Scripts that load a .env internally (for example `python3 demo.py`) are not affected:
their command line does not name the file.
Everything else exits 0. A malformed payload is allowed (fail open) so a hook bug never
blocks normal work; the permission deny rules in settings.json are the second layer.
"""
import json
import re
import sys

ALLOWED_TEMPLATES = (".env.example", ".env.sample", ".env.template")
ENV_FILE = re.compile(r"(^|[\s'\"/=<>(])\.env(\.[\w-]+)?(?=$|[\s'\";|&)>])")
KEYCHAIN = re.compile(r"\bsecurity\s+(find|dump)-(generic|internet)-password\b|\bsecurity\s+dump-keychain\b|\bsecret-tool\s+lookup\b")
ENV_DUMP = re.compile(r"(^|[;&|]\s*)(printenv\b|env\s*($|[;&|]))")


# Other tools' names for the same operations, so one hook serves Claude Code, Codex and Grok Build:
# Grok sends camelCase keys (toolName, toolInput) and its own tool names (Grok Build docs, 10-hooks.md, "Tool Name
# Aliases"); Codex names its shell `Bash` and sends edits as `apply_patch` (openai/codex, core/src/tools/hook_names.rs).
ALIASES = {"run_terminal_command": "Bash", "run_terminal_cmd": "Bash", "read_file": "Read", "search_replace": "Edit", "grep": "Grep"}
PATCH_FILE = re.compile(r"^\*\*\* (?:(?:Add|Update|Delete) File|Move to): (.+)$", re.M)


def is_env_path(path: str) -> bool:
    name = path.rstrip("/").rsplit("/", 1)[-1]
    if name in ALLOWED_TEMPLATES:
        return False
    return name == ".env" or name.startswith(".env.")


def block(reason: str) -> None:
    print(f"Blocked by protect_secrets hook: {reason}. Secrets are read by scripts, never by the agent.", file=sys.stderr)
    sys.exit(2)


def main() -> None:
    try:
        payload = json.load(sys.stdin)
    except Exception:
        sys.exit(0)
    tool = payload.get("tool_name") or payload.get("toolName") or ""
    tool = ALIASES.get(tool, tool)
    data = payload.get("tool_input") or payload.get("toolInput") or {}
    if not isinstance(data, dict):
        data = {}
    paths = [str(data.get(k, "")) for k in ("file_path", "path", "notebook_path", "target_file") if data.get(k)]
    if tool == "apply_patch":   # Codex edits arrive as a patch in tool_input.command; its file headers name the paths
        paths += PATCH_FILE.findall(str(data.get("command", "")))
    for p in paths:
        if is_env_path(p):
            block(f"{tool} on a .env file")
    if tool == "Grep" and is_env_path(str(data.get("glob", ""))):
        block("Grep over .env files")
    if tool == "Bash":
        cmd = str(data.get("command", ""))
        hits = [m.group(0).strip() for m in ENV_FILE.finditer(cmd)]
        if any(not h.lstrip("'\"/=<>(").startswith(ALLOWED_TEMPLATES) for h in hits):
            block("the command names a .env file")
        if KEYCHAIN.search(cmd):
            block("the command reads the OS keychain")
        if ENV_DUMP.search(cmd.strip()):
            block("the command prints the whole environment")
    sys.exit(0)


if __name__ == "__main__":
    main()
