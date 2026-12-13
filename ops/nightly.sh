#!/bin/bash
# Nightly user-model job: incremental labelling, compile, metrics, lint, secrets scan, recall index; digest on Mondays.
# Labelling calls `claude -p` (a few cents, capped by --max-usd). Memory sharing between accounts is OFF unless
# HARNESS_SHARE_MEMORY=1: never enable it when one account is employer-owned.
. "$(dirname "$0")/env.sh"
"$HARNESS_HOME/ops/on_ac.sh" || { echo "$(date -u +%FT%TZ) skipped: on battery" >> "$LOGS/battery-skips.log"; exit 0; }
set -u
OPS="$HARNESS_HOME/ops"; UM="$HARNESS_HOME/user-model/bin"
LOCK="$HARNESS_DATA/ops/.nightly.lock"
mkdir "$LOCK" 2>/dev/null || { echo "nightly already running"; exit 0; }
trap 'rmdir "$LOCK"' EXIT
rc=0
step() { echo "== $(date -u +%FT%TZ) $*"; "$@" || { echo "-- exit $? : $*"; rc=1; }; }
step python3 "$UM/label_turns.py" --max-usd "${HARNESS_LABEL_MAX_USD:-2}"
step python3 "$UM/metrics.py"
step python3 "$UM/digest.py" --evaluate
if [ "$(date +%u)" = "1" ]; then step python3 "$UM/digest.py"; fi
step python3 "$UM/compile.py" --commit
step python3 "$UM/lint.py"
[ "${HARNESS_SHARE_MEMORY:-0}" = "1" ] && step python3 "$OPS/share_memory.py"
step python3 "$OPS/secrets_scan.py"
step python3 "$HARNESS_HOME/recall/recall_index.py"   # incremental FTS5 transcript index, one DB per account
for role in personal corporate; do
  d="$(hcfg config-dir "$role")/user-model"; [ -d "$d/.git" ] || continue
  git -C "$d" add -A >/dev/null 2>&1
  git -C "$d" diff --cached --quiet || git -C "$d" -c user.name=user-model -c user.email=user-model@localhost commit -q -m "nightly $(date -u +%F)"
done
echo "{\"ts\":\"$(date -u +%FT%TZ)\",\"rc\":$rc}" > "$HARNESS_DATA/ops/nightly-status.json"
exit $rc
