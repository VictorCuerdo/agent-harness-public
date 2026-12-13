#!/bin/bash
# Daily improvement-loop executor (N4): one `executor.py cycle` (recover an unfinished journal, revert VERIFY_FAILs, then at most one
# candidate step: materialise, fence check, experiment, apply). Run by dispatch.py as job `improve` (ops/jobs.json): needs AC, one run per
# local day, timeout 4 h. The executor refuses by itself when paused, on battery, over its weekly spend or apply limit, or when the
# auditor's health is not ok. Exit: 0 done or nothing to do | 75 deferred (battery, auditor not ok, another executor holds the lock) |
# 78 blocked, needs the owner (a halt from an earlier failure: `executor.py status`, then `executor.py clear-halt`) | 1 failed.
set -u
export AUDITOR_EXECUTOR=1   # A1.7: the auditor's code refuses decide, resume and config writes for this process tree
export PATH="$HOME/.local/bin:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin"
# A2.3: the executor imports from source only: no bytecode is written, and a fresh private bytecode prefix means no __pycache__ a leaf could have
# planted is ever read. The executor refuses to run a cycle without them.
PYC="$(mktemp -d "${TMPDIR:-/tmp}/improve-pyc.XXXXXX")" || exit 1
trap 'rm -rf "$PYC"' EXIT
export PYTHONDONTWRITEBYTECODE=1
# A2.20: -I as well (no PYTHON* variable, no user site directory, no current directory on the import path); the executor refuses to run a cycle without it.
python3 -I -B -X "pycache_prefix=$PYC" "$HOME/.agents/auditor/executor.py" cycle
rc=$?
case $rc in
  0|75|78) exit $rc ;;
  *) echo "improve: executor exit $rc"; exit 1 ;;
esac
