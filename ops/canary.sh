#!/bin/bash
# Daily canary: eval `--tier smoke` on both accounts; `--tier core` as well once a week (weekly mark `canary-core`,
# due since the most recent Sunday 00:00, so a skipped Sunday is made up on the next run; one attempt per local day;
# marked when core produced result rows, whatever its pass rate).
# Run by dispatch.py (ops/jobs.json). Job success is not pass rate: exit 0 when every tier that ran produced result rows,
# 1 when a tier produced none (the measurement failed), 75 deferred (battery, or a live run holds the lock). A failing
# eval case never fails the job: it shows in canary-status.json and in the notification when a tier's pass rate drops.
. "$(dirname "$0")/env.sh"
set -u
HERE="$(cd "$(dirname "$0")" && pwd)"   # code: dispatch.py, on_ac.sh (HARNESS_HOME/ops)
OPS="${OPS_DIR:-$HARNESS_DATA/ops}"; export OPS_DIR="$OPS"   # data: state/, logs/, canary-status.json, locks
EV="${EVALS_DIR:-$HARNESS_HOME/evals}"
RES="${EVALS_RESULTS:-$HARNESS_DATA/evals/results}"; export EVALS_RESULTS="$RES"
mkdir -p "$OPS/logs" "$RES"
[ "${HARNESS_BATTERY_GUARD:-1}" = "0" ] || "$HERE/on_ac.sh" || { echo "$(date -u +%FT%TZ) skipped: on battery" >> "$OPS/logs/battery-skips.log"; echo "deferred: on battery"; exit 75; }
LOCK="$OPS/.canary.lock"
if ! mkdir "$LOCK" 2>/dev/null; then
  pid=$(cat "$LOCK/pid" 2>/dev/null)
  # stale = owner pid dead, or no pid file and the lock is over an hour old; otherwise a live run holds it
  if { [ -n "$pid" ] && ! kill -0 "$pid" 2>/dev/null; } || { [ -z "$pid" ] && [ -n "$(find "$LOCK" -maxdepth 0 -mmin +60 2>/dev/null)" ]; }; then
    rm -rf "$LOCK"
    mkdir "$LOCK" 2>/dev/null || { echo "deferred: lock held by live run"; exit 75; }
  else
    echo "deferred: lock held by live run"; exit 75
  fi
fi
echo $$ > "$LOCK/pid"
trap 'rm -rf "$LOCK"' EXIT

# canary-status.json is validated BEFORE any tier spends money: an unreadable or wrong-shaped file is reset to an empty
# structure (one log line), so a corrupt status can never turn a finished measurement into a failed run.
python3 - "$OPS/canary-status.json" <<'PY'
import json, os, sys
p = sys.argv[1]
try:
    d = json.load(open(p)) if os.path.exists(p) else {"last": {}}
    ok = isinstance(d, dict) and isinstance(d.get("last"), dict)
except (OSError, ValueError):
    ok = False
if not ok:
    tmp = p + ".tmp"
    with open(tmp, "w") as f:
        json.dump({"last": {}}, f)
        f.write("\n")
    os.replace(tmp, p)
    print("canary: canary-status.json was unreadable, reset to an empty structure")
PY
tiers=(smoke)
rc=0
python3 "$HERE/dispatch.py" weekly-due canary-core --weekday 7; w=$?   # 0 due, 1 not due, 2 internal error (a failed run)
if [ $w -eq 0 ]; then tiers+=(core); python3 "$HERE/dispatch.py" attempt canary-core
elif [ $w -ne 1 ]; then echo "-- exit $w : dispatch.py weekly-due canary-core"; rc=1; fi
for tier in "${tiers[@]}"; do
  before=$(wc -l < "$RES/history.jsonl" 2>/dev/null || echo 0)
  python3 "$EV/run.py" --tier "$tier" --keep-runs 30 > "$OPS/logs/canary-$tier.last.log" 2>&1
  HERE="$HERE" python3 - "$tier" "$before" <<'PY'
import json, os, subprocess, sys, datetime as dt
from pathlib import Path
tier, before = sys.argv[1], int(sys.argv[2])
ops = Path(os.environ["OPS_DIR"])
try:
    hist = (Path(os.environ["EVALS_RESULTS"]) / "history.jsonl").read_text().splitlines()[before:]
except OSError:
    hist = []  # no history file: the run produced no rows
rows = []
for x in hist:
    try:
        r = json.loads(x)
    except ValueError:
        continue  # a torn history line is not a row
    if isinstance(r, dict):
        rows.append(r)
ok = sum(bool(r.get("ok")) for r in rows)
cur = {"tier": tier, "ts": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"), "passed": ok, "total": len(rows),
       "pass_rate": round(ok / len(rows), 3) if rows else None, "cost_usd": round(sum(r.get("cost") or 0 for r in rows), 3),
       "failed": sorted({f"{r.get('case')}@{r.get('account')}" for r in rows if not r.get("ok")})[:20]}
sp = ops / "canary-status.json"
try:  # never fail after the tier spent money: anything unreadable counts as "no previous run"
    st = json.loads(sp.read_text()) if sp.exists() else {}
except (OSError, ValueError):
    st = {}
if not isinstance(st, dict) or not isinstance(st.get("last"), dict):
    st = {"last": {}}
prev = st["last"].get(tier)
pr = prev.get("pass_rate") if isinstance(prev, dict) else None
num = lambda v: isinstance(v, (int, float)) and not isinstance(v, bool)
dropped = bool(rows) and num(pr) and cur["pass_rate"] < pr
if dropped:
    prev = {"passed": prev.get("passed", "?"), "total": prev.get("total", "?")}
st["last"][tier] = cur
st["updated"] = cur["ts"]
tmp = str(sp) + ".tmp"  # atomic: temp file, then rename
with open(tmp, "w") as f:
    f.write(json.dumps(st, indent=1) + "\n")
os.replace(tmp, sp)
if not rows:
    print(f"canary {tier}: no rows produced (run failed?)")
elif dropped:
    msg = f"{tier}: {ok}/{len(rows)} passed (was {prev['passed']}/{prev['total']})"
    if not os.environ.get("CANARY_NO_NOTIFY"):
        subprocess.run([sys.executable, str(Path(os.environ["HERE"]) / "dispatch.py"), "notify", f"Harness canary: pass rate dropped, {msg}"])
    print("DROP", msg)
else:
    print(f"canary {tier}: {ok}/{len(rows)} passed")
sys.exit(0 if rows else 1)  # success = the measurement produced rows; failing cases are not a failed job
PY
  if [ $? -ne 0 ]; then rc=1; elif [ "$tier" = "core" ]; then python3 "$HERE/dispatch.py" mark canary-core; fi
done
# Version canary of the external classifier backend: only when one is configured in adapters/env.
if grep -q '^DECIDE_BACKEND=.' "$HOME/.agents/adapters/env" 2>/dev/null; then
  python3 "$HOME/.agents/shared/decide.py" --canary > "$OPS/logs/canary-decide.last.log" 2>&1; drc=$?
  DRIFT="$OPS/state/canary-classifier-drift"   # exists while the drift persists: notify when it appears, not on every run
  if [ $drc -ne 0 ]; then
    rc=1
    if [ ! -e "$DRIFT" ]; then
      [ -z "${CANARY_NO_NOTIFY:-}" ] && python3 "$HERE/dispatch.py" notify "Harness canary: classifier decision drift or pin mismatch"
      mkdir -p "$OPS/state" 2>/dev/null && date -u +%FT%TZ > "$DRIFT"
    fi
  else
    rm -f "$DRIFT"
  fi
  # Local hook: validate any newer backend version once, report and notify (never changes the pin).
  if [ -f "$HOME/.agents/adapters/version_check.py" ]; then
    python3 "$HOME/.agents/adapters/version_check.py" ${CANARY_NO_NOTIFY:+--no-notify} >> "$OPS/logs/version-check.log" 2>&1
  fi
fi
exit $rc
