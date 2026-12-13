#!/usr/bin/env python3
"""Where things live. Python 3 stdlib only; shell scripts call the CLI at the bottom.

Two roots, both overridable by environment:
  HARNESS_HOME  code + rendered config   default ~/.agents                       (never holds data)
  HARNESS_DATA  runtime data             default: data_home in harness.json, else ~/.local/share/agent-harness (never in the repo)

`install.sh` renders harness.yaml into $HARNESS_HOME/harness.json. Accounts there carry a `role`:
"personal" (company-os profile) or "corporate" (corporate-ops profile). The eval suite, the user model
and recall know exactly these two roles; every extra account is installed and linked but is invisible to
them (ponytail: N roles would need an account registry in those tools).

    python3 hcfg.py home | data | config-dir <role> | roles | role
"""
import json
import os
import sys
from pathlib import Path

ROLES = ("personal", "corporate")
DEFAULT_DIRS = {"personal": ".claude", "corporate": ".config/claude-corporate"}


def home():
    return Path(os.environ.get("HOME") or Path.home())


def harness_home():
    return Path(os.environ.get("HARNESS_HOME") or home() / ".agents")


def data_home():
    if os.environ.get("HARNESS_DATA"):
        return Path(os.environ["HARNESS_DATA"])
    cfg = load().get("data_home")
    return _expand(cfg) if cfg else home() / ".local" / "share" / "agent-harness"


def load():
    p = harness_home() / "harness.json"
    try:
        return json.loads(p.read_text())
    except (OSError, ValueError):
        return {}


def _expand(s):
    return Path(str(s).replace("~", str(home()), 1)) if str(s).startswith("~") else Path(s)


def account_dirs(root=None):
    """{role: config dir}. `root` is a HOME-like directory (eval fixtures): anything but the real home uses the defaults."""
    if root is not None and Path(root).resolve() != home().resolve():
        return {r: Path(root) / d for r, d in DEFAULT_DIRS.items()}
    dirs, seen = {r: home() / d for r, d in DEFAULT_DIRS.items()}, set()
    for a in load().get("accounts", []):
        r = a.get("role")
        if r in ROLES and a.get("config_dir") and r not in seen:  # first account of a role wins
            dirs[r], _ = _expand(a["config_dir"]), seen.add(r)
    return dirs


def current_role():
    """Role of the session that runs this process, from CLAUDE_CONFIG_DIR ("" or the personal dir -> personal)."""
    cfg = os.environ.get("CLAUDE_CONFIG_DIR", "").rstrip("/")
    if cfg and Path(cfg).resolve() == account_dirs()["corporate"].resolve():
        return "corporate"
    return "personal"


def account_name(role):
    for a in load().get("accounts", []):
        if a.get("role") == role:
            return a.get("name") or role
    return role


def main(argv):
    if not argv:
        print(__doc__)
        return 2
    cmd = argv[0]
    if cmd == "home":
        print(harness_home())
    elif cmd == "data":
        print(data_home())
    elif cmd == "config-dir" and len(argv) == 2 and argv[1] in ROLES:
        print(account_dirs()[argv[1]])
    elif cmd == "role":
        print(current_role())
    elif cmd == "roles":
        print(" ".join(ROLES))
    else:
        print(__doc__)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
