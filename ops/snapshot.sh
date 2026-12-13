#!/bin/bash
# Snapshot the constitution (code, agents, CLAUDE.md/AGENTS.md, settings) into a LOCAL git repo with no remote.
# Commits only when something changed. Symlinked directories are never followed (rsync -l); explicit files are
# dereferenced. Data (evals results, user-model data, recall DBs, spend) is excluded: it lives outside HARNESS_HOME.
set -u
. "$(dirname "$0")/env.sh"
REPO="$HARNESS_DATA/snapshots/repo"
LOCK="$HARNESS_DATA/snapshots/.lock"
mkdir -p "$REPO" "$(dirname "$LOCK")"
mkdir "$LOCK" 2>/dev/null || { [ -n "$(find "$LOCK" -mmin +30 2>/dev/null)" ] && rmdir "$LOCK" && mkdir "$LOCK" || exit 0; }
trap 'rmdir "$LOCK"' EXIT
[ -d "$REPO/.git" ] || git -C "$REPO" init -q

DIR_OPTS=(-rlpt --delete --exclude=.DS_Store --exclude=__pycache__)
rsync "${DIR_OPTS[@]}" --exclude=/evals/results --exclude=/backups --exclude=/ops/logs "$HARNESS_HOME/" "$REPO/harness-home/" 2>/dev/null
[ -d "$HOME/.codex/agents" ] && rsync "${DIR_OPTS[@]}" "$HOME/.codex/agents/" "$REPO/codex-agents/" 2>/dev/null
[ -f "$HOME/.codex/AGENTS.md" ] && mkdir -p "$REPO/codex" && rsync -L "$HOME/.codex/AGENTS.md" "$REPO/codex/AGENTS.md"
for role in personal corporate; do
  d="$(hcfg config-dir "$role")"; [ -d "$d" ] || continue
  mkdir -p "$REPO/$role"
  for f in CLAUDE.md settings.json; do [ -f "$d/$f" ] && rsync -L "$d/$f" "$REPO/$role/$f"; done
  [ -d "$d/agents" ] && rsync "${DIR_OPTS[@]}" "$d/agents/" "$REPO/$role/agents/" 2>/dev/null
done

cd "$REPO" || exit 1
git add -A >/dev/null 2>&1
git diff --cached --quiet && exit 0
n=$(git diff --cached --name-only | wc -l | tr -d ' ')
git -c user.name=harness-snapshot -c user.email=snapshot@localhost commit -q -m "snapshot $(date -u +%Y-%m-%dT%H:%M:%SZ): $n file(s)" && echo "$(date -u +%FT%TZ) committed $n file(s)"
