# Sourced by the ops scripts. Where code and data live (see core/hcfg.py): code in HARNESS_HOME, data in HARNESS_DATA.
HARNESS_HOME="${HARNESS_HOME:-$HOME/.agents}"
HARNESS_DATA="${HARNESS_DATA:-$HOME/.local/share/agent-harness}"
export HARNESS_HOME HARNESS_DATA
export PATH="$HOME/.local/bin:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:$PATH"
hcfg() { python3 "$HARNESS_HOME/core/hcfg.py" "$@"; }
LOGS="$HARNESS_DATA/ops/logs"; mkdir -p "$LOGS"
