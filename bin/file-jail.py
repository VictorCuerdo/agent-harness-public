#!/usr/bin/env python3
"""Deny agent writes outside the working repo.

Allowed: the git root of the session cwd, and a short constitution allowlist
(harness files). memory/handoffs is allowed because it lives inside the repo.

Always denied: the Desktop, a file sitting in the home directory itself,
/tmp, /private/tmp, and /var/folders.

Usage: file-jail.py cursor|claude|codex
Reads the hook JSON on stdin. On deny, prints the harness JSON and exits 0.
On allow, prints nothing for claude/codex (so a later hook can still ask)
and {"permission":"allow"} for cursor.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys

HOME = os.path.expanduser("~")
DESKTOP = os.path.realpath(os.path.join(HOME, "Desktop"))
TMP_ROOTS = ("/tmp", "/private/tmp", "/var/folders")
CONSTITUTION = [
    os.path.join(HOME, ".agents"),
    os.path.join(HOME, ".codex", "agents"),
    os.path.join(HOME, ".codex", "hooks"),
    os.path.join(HOME, ".codex", "AGENTS.md"),
    os.path.join(HOME, ".codex", "hooks.json"),
    os.path.join(HOME, ".claude", "agents"),
    os.path.join(HOME, ".claude", "hooks"),
    os.path.join(HOME, ".claude", "CLAUDE.md"),
    os.path.join(HOME, ".claude", "settings.json"),
    os.path.join(HOME, ".cursor", "hooks"),
    os.path.join(HOME, ".cursor", "hooks.json"),
]
REDIRECT = re.compile(
    r"(?:^|[\s;|&])(?<![0-9])(?<!&)>{1,2}\|?\s*('[^']+'|\"[^\"]+\"|[^\s;&|<>]+)"
)
TEE = re.compile(r"(?:^|\s)tee(?:\s+-a)?\s+('[^']+'|\"[^\"]+\"|\S+)")
PATCH = re.compile(r"^\*\*\* (?:(?:Add|Update|Delete) File|Move to): (.+)$", re.M)
PATH_KEYS = ("path", "file_path", "target_file", "notebook_path", "target_notebook")


def git_root(start: str) -> str | None:
    if not start or not os.path.isdir(start):
        return None
    try:
        proc = subprocess.run(
            ["git", "-C", start, "rev-parse", "--show-toplevel"],
            capture_output=True,
            text=True,
            timeout=3,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    if proc.returncode != 0:
        return None
    root = proc.stdout.strip()
    return os.path.realpath(root) if root else None


def under(path: str, root: str) -> bool:
    path = os.path.realpath(path)
    root = os.path.realpath(root)
    return path == root or path.startswith(root + os.sep)


def decide(path: str, cwd: str | None) -> str:
    """Return 'allow' or 'deny'. Empty path is allow (nothing to jail)."""
    if not path or path in {"&1", "&2"} or path.startswith("&"):
        return "allow"
    if path in {"/dev/null", "/dev/stderr", "/dev/stdout"}:
        return "allow"
    expanded = os.path.expanduser(path)
    if not os.path.isabs(expanded):
        base = cwd or os.getcwd()
        expanded = os.path.join(base, expanded)
    real = os.path.realpath(expanded)
    parent = os.path.dirname(real)
    if under(real, DESKTOP) or real == DESKTOP:
        return "deny"
    if parent == os.path.realpath(HOME):
        return "deny"
    for tmp in TMP_ROOTS:
        if under(real, tmp) or real == os.path.realpath(tmp):
            return "deny"
    for allowed in CONSTITUTION:
        allowed_real = os.path.realpath(allowed)
        if real == allowed_real or under(real, allowed_real):
            return "allow"
    root = git_root(cwd or "")
    if root and under(real, root):
        return "allow"
    if root is None and git_root(os.path.dirname(real) or real):
        return "allow"
    return "deny"


def unquote(token: str) -> str:
    token = token.strip()
    if len(token) >= 2 and token[0] == token[-1] and token[0] in {"'", '"'}:
        return token[1:-1]
    return token


def paths_from_command(command: str) -> list[str]:
    found = []
    for match in REDIRECT.finditer(command or ""):
        found.append(unquote(match.group(1)))
    for match in TEE.finditer(command or ""):
        found.append(unquote(match.group(1)))
    found.extend(PATCH.findall(command or ""))
    return [p.strip() for p in found if p.strip()]


def paths_from_payload(data: dict) -> tuple[str | None, list[str]]:
    cwd = data.get("cwd") or data.get("working_directory") or data.get("workingDirectory")
    roots = data.get("workspace_roots") or []
    if not cwd and roots:
        cwd = roots[0]
    tool_input = data.get("tool_input") or data.get("toolInput") or {}
    if not isinstance(tool_input, dict):
        tool_input = {}
    paths: list[str] = []
    for source in (data, tool_input):
        for key in PATH_KEYS:
            value = source.get(key)
            if isinstance(value, str) and value.strip():
                paths.append(value.strip())
    command = data.get("command") or tool_input.get("command") or ""
    if isinstance(command, str) and command.strip():
        paths.extend(paths_from_command(command))
    return (cwd if isinstance(cwd, str) else None), paths


def deny_payload(harness: str, reason: str) -> str:
    if harness == "cursor":
        body = {
            "permission": "deny",
            "user_message": reason,
            "agent_message": reason,
            "userMessage": reason,    # Cursor's published payload types spell them in camelCase; both are sent
            "agentMessage": reason,
        }
    else:
        body = {
            "hookSpecificOutput": {
                "hookEventName": "PreToolUse",
                "permissionDecision": "deny",
                "permissionDecisionReason": reason,
            }
        }
    return json.dumps(body)


def main() -> int:
    harness = sys.argv[1] if len(sys.argv) > 1 else "claude"
    try:
        data = json.load(sys.stdin)
    except Exception:
        return 0
    if not isinstance(data, dict):
        return 0
    cwd, paths = paths_from_payload(data)
    for path in paths:
        if decide(path, cwd) == "deny":
            reason = (
                "File jail: write stays inside the working repo "
                "(memory/handoffs included) or the harness constitution. "
                f"Blocked: {path}"
            )
            print(deny_payload(harness, reason))
            return 0
    if harness == "cursor":
        print(json.dumps({"permission": "allow"}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
