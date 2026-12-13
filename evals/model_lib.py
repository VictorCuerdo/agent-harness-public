"""Shared helpers for every harness step that calls a model outside a case run (fuzz, oracle audit, judge).

Rules: AC power only (`~/.agents/ops/on_ac.sh`), one budget cap per call (`--max-budget-usd`), a running total
checked against the caller's --max-usd, no session persistence. Nothing here is imported by --selftest paths
that must stay free: the functions only run when called.
"""
import json
import os
import subprocess
import time
from pathlib import Path

ON_AC = Path.home() / ".agents" / "ops" / "on_ac.sh"
HOME = Path.home()
ACCOUNT_ENV = {"personal": {}, "corporate": {"CLAUDE_CONFIG_DIR": str(HOME / ".config/claude-corporate")}}


def on_ac():
    """True on AC power. HARNESS_BATTERY_GUARD=0 overrides it for a run the user started by hand."""
    if os.environ.get("HARNESS_BATTERY_GUARD", "1") == "0":
        return True
    try:
        return subprocess.run(["bash", str(ON_AC)], capture_output=True).returncode == 0
    except OSError:
        return False


def require_ac(later_cmd):
    """True on AC. On battery print how to run it later and return False (callers must then stop, not degrade)."""
    if on_ac():
        return True
    print(f"battery power: refusing to call a model. Run later on AC:\n  {later_cmd}")
    return False


LEAN_SYSTEM = "You are a precise evaluation helper. Follow the user's instructions exactly and answer only in the format asked for."


def claude_json(prompt, model="sonnet", budget=0.10, cwd=None, timeout=300, account="personal", tools_off=True, extra=()):
    """One `claude -p` call. Returns {"text", "cost", "error"}; never raises.

    tools_off calls run lean: own system prompt, no settings, MCP, skills or CLAUDE.md. The account's full
    context costs ~$0.33 per cold sonnet call versus ~$0.003 lean, and blew the judge's $0.05 cap."""
    env = os.environ.copy()
    env.pop("CLAUDE_CONFIG_DIR", None)
    env.update(ACCOUNT_ENV[account])
    cmd = ["claude", "-p", prompt, "--model", model, "--output-format", "json", "--no-session-persistence",
           "--max-budget-usd", str(budget), *(["--tools", ""] if tools_off else []), *extra]
    if tools_off:
        cmd += ["--disable-slash-commands", "--strict-mcp-config", "--setting-sources", "", "--system-prompt", LEAN_SYSTEM]
    t = time.time()
    try:
        p = subprocess.run(cmd, cwd=cwd, env=env, capture_output=True, text=True, timeout=timeout, stdin=subprocess.DEVNULL)
        d = json.loads(p.stdout)
    except subprocess.TimeoutExpired:
        return {"text": "", "cost": 0.0, "error": "timeout"}
    except (OSError, ValueError) as e:
        return {"text": "", "cost": 0.0, "error": f"{type(e).__name__}: {str(e)[:100]}"}
    return {"text": d.get("result") or "", "cost": round(d.get("total_cost_usd") or 0, 4), "secs": round(time.time() - t),
            "error": None if not d.get("is_error") else str(d.get("subtype"))}


def json_in(text):
    """First JSON object or array in a model reply (fenced or bare); None when there is none."""
    import re
    for m in re.finditer(r"```(?:json)?\s*(.*?)```", text, re.S):
        try:
            return json.loads(m.group(1))
        except ValueError:
            pass
    dec = json.JSONDecoder()
    for i, ch in enumerate(text):
        if ch in "[{":
            try:
                return dec.raw_decode(text[i:])[0]
            except ValueError:
                pass
    return None
