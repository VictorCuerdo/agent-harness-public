"""Agent CLIs an eval session can run under: claude (default), codex, grok. Pick one with EVAL_CLI or run.py --cli.

Everything about the non-Claude CLIs lives here, as pure functions (command line in, parsed result out), so they are
tested without the CLIs installed. Each was checked against its own source or docs on 2026-12-13:
  codex  openai/codex: codex-rs/exec/src/exec_events.rs (JSONL events), exec/src/cli.rs and
         utils/cli/src/shared_options.rs (flags: --json, --skip-git-repo-check, --ephemeral, -s, -C, -m)
  grok   xai-org/grok-build: docs/user-guide/14-headless-mode.md (-p, --output-format streaming-messages-json, which is
         Claude's stream-json shape, --cwd, -m, --permission-mode, --deny) and 22-permissions-and-safety.md (Read/Edit
         deny rules with globs, also enforced on paths shell commands touch)

What differs from Claude, and how the runner treats it:
  - model: case models (haiku, sonnet, opus) are Claude names and are not passed. EVAL_CODEX_MODEL / EVAL_GROK_MODEL
    pick one; unset, the CLI's own default runs. The result records which.
  - budget: neither CLI takes a USD cap; the timeout is the only bound. A missing cost is booked as cost_missing, which
    experiment.py charges at the ceiling, never as free.
  - hidden eval material: grok gets the same deny rules as Claude (Read and Edit, absolute paths). codex has no read
    deny in exec, so its protection is detection only: the runner's oracle guard reads every command it ran and fails
    the case on a touch. The result says `integrity: detect_only`.
  - Claude-only extras (--settings, --agents, --plugin-dir overlays) are not passed; the result lists them as
    `extra_ignored`. Experiments that need overlays refuse to run under another CLI (experiment.py).
  - the macOS sandbox seam is built for Claude's config reads; under another CLI a sandboxed run is an error, never an
    unsandboxed one.
"""
import json
import os

CLIS = ("claude", "codex", "grok")


class CliError(RuntimeError):
    pass


def current():
    c = os.environ.get("EVAL_CLI", "claude").strip() or "claude"
    if c not in CLIS:
        raise CliError(f"EVAL_CLI={c!r}: use one of {', '.join(CLIS)}")
    return c


def model_for(cli):
    return os.environ.get(f"EVAL_{cli.upper()}_MODEL") or None


def command(cli, wd, prompt, model, deny_paths, stream=True):
    """argv for one headless session in `wd`."""
    if cli == "codex":
        cmd = ["codex", "exec", "--json", "--skip-git-repo-check", "--ephemeral", "-s", "workspace-write", "-C", str(wd)]
        return cmd + (["-m", model] if model else []) + ["--", prompt]
    if cli == "grok":
        cmd = ["grok", "-p", prompt, "--output-format", "streaming-messages-json", "--cwd", str(wd),
               "--permission-mode", "bypassPermissions"]
        for p in deny_paths:
            ap = os.path.expanduser(p)
            cmd += ["--deny", f"Read({ap})", "--deny", f"Edit({ap})"]
        return cmd + (["-m", model] if model else [])
    raise CliError(f"no command for {cli}")


def parse_codex(stdout):
    """codex exec --json (JSONL ThreadEvents) -> (tools, result dict) with the keys run_claude returns."""
    tools, reply, err = [], "", None
    tok = {"tok_in": 0, "tok_out": 0, "tok_cache_read": 0, "tok_cache_write": 0}
    turns = 0
    for line in stdout.splitlines():
        try:
            ev = json.loads(line)
        except json.JSONDecodeError:
            continue
        typ = ev.get("type")
        if typ == "item.completed":
            it = ev.get("item") or {}
            kind = it.get("type")
            if kind == "agent_message":
                reply = it.get("text") or reply
            elif kind == "command_execution":
                tools.append({"name": "Bash", "id": it.get("id"), "parent": None, "input": {"command": it.get("command", "")},
                              "exit": it.get("exit_code")})
            elif kind == "file_change":
                tools.append({"name": "apply_patch", "id": it.get("id"), "parent": None,
                              "input": {"paths": [c.get("path") for c in it.get("changes") or []]}})
            elif kind == "mcp_tool_call":
                tools.append({"name": f"mcp__{it.get('server')}__{it.get('tool')}", "id": it.get("id"), "parent": None,
                              "input": it.get("arguments")})
        elif typ == "turn.completed":
            turns += 1
            u = ev.get("usage") or {}
            tok["tok_in"] += u.get("input_tokens") or 0
            tok["tok_out"] += u.get("output_tokens") or 0
            tok["tok_cache_read"] += u.get("cached_input_tokens") or 0
            tok["tok_cache_write"] += u.get("cache_write_input_tokens") or 0
        elif typ == "turn.failed":
            err = ((ev.get("error") or {}).get("message")) or "turn failed"
        elif typ == "error":
            err = ev.get("message") or "error"
    if err and not reply:
        return tools, {"error": "codex: " + err[-300:]}
    if not turns and not reply:
        return tools, {"error": "codex: no turn completed: " + stdout[-300:]}
    return tools, {"reply": reply, "turns": turns, "subtype": "error" if err else "success", **tok}


def result_from_stream_event(d):
    """The terminal `result` line of a Claude-shaped stream (Claude, or grok's streaming-messages-json) -> result keys."""
    mu = (d.get("modelUsage") or {}).values()
    u = d.get("usage") or {}
    tok = {k: sum(m.get(mk) or 0 for m in mu) or u.get(uk) or 0 for k, mk, uk in (
        ("tok_in", "inputTokens", "input_tokens"), ("tok_out", "outputTokens", "output_tokens"),
        ("tok_cache_read", "cacheReadInputTokens", "cache_read_input_tokens"),
        ("tok_cache_write", "cacheCreationInputTokens", "cache_creation_input_tokens"))}
    return {"reply": d.get("result") or "", "turns": d.get("num_turns"), "subtype": d.get("subtype"),
            "models": sorted((d.get("modelUsage") or {}).keys()), "_cost": d.get("total_cost_usd"), **tok}
