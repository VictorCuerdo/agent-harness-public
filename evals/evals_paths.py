"""Paths and accounts for the eval suite (repo-native; the exporter rewrites the generated modules to use this).

RESULTS      where results, saved runs, replies, ledgers and metrics go: $EVALS_RESULTS, else <data home>/evals/results.
             Never inside the repo (core/hcfg.py decides the data home).
ACCOUNTS     {role: how to run `claude -p` as that role}; config dirs come from harness.json (core/hcfg.py).
ACCOUNT_DIRS {role: config dir}.
"""
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "core"))
import hcfg  # noqa: E402

HOME = hcfg.home()
RESULTS = Path(os.environ.get("EVALS_RESULTS") or hcfg.data_home() / "evals" / "results")
RESULTS.mkdir(parents=True, exist_ok=True)
ACCOUNT_DIRS = hcfg.account_dirs()
ACCOUNTS = {
    "personal": {"dir": ACCOUNT_DIRS["personal"], "unset": ["CLAUDE_CONFIG_DIR"], "set": {}},
    "corporate": {"dir": ACCOUNT_DIRS["corporate"], "unset": [], "set": {"CLAUDE_CONFIG_DIR": str(ACCOUNT_DIRS["corporate"])}},
}
# A personal account on a non-default config dir must not inherit CLAUDE_CONFIG_DIR from the shell.
if ACCOUNT_DIRS["personal"] != HOME / ".claude":
    ACCOUNTS["personal"].update(unset=[], set={"CLAUDE_CONFIG_DIR": str(ACCOUNT_DIRS["personal"])})
