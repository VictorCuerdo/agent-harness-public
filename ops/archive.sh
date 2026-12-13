#!/bin/bash
# Nightly append-only copy of the corpus to the encrypted volume (password from the login keychain; never read here).
# Never deletes in the archive. Transcripts grow while sessions run, so changed files are re-copied.
# Exit: 0 done, or no archive image | 78 attach failed, blocked: needs the owner (reason on the log line) | 1 copy error.
# Env (tests): MOUNT_BIN, HDIUTIL_BIN, RSYNC_BIN, ARCHIVE_VOL. launchd's PATH has no /sbin, hence the absolute mount.
set -u
MOUNT="${MOUNT_BIN:-/sbin/mount}"; HDIUTIL="${HDIUTIL_BIN:-/usr/bin/hdiutil}"; RSYNC="${RSYNC_BIN:-rsync}"
IMG="$HOME/Documents/HarnessArchive.sparsebundle"; VOL="${ARCHIVE_VOL:-/Volumes/HarnessArchive}"
[ -d "$IMG" ] || { echo "no archive image"; exit 0; }
mounted_here=0
if ! "$MOUNT" 2>/dev/null | grep -q " on $VOL "; then
  if ! err=$("$HDIUTIL" attach -nobrowse -noautoopen "$IMG" < /dev/null 2>&1 > /dev/null); then
    echo "archive: attach failed (blocked, needs the owner): $(printf '%s\n' "${err:-no reason given}" | head -n 1)"
    exit 78
  fi
  mounted_here=1
fi
rc=0
mkdir -p "$VOL/history" "$VOL/user-model"
# rsync 24 = a source file vanished mid-copy (live transcripts): not an error. Any other non-zero is a copy error.
copy() { "$RSYNC" "$@"; _s=$?; [ $_s -eq 0 ] || [ $_s -eq 24 ] || { echo "archive: copy failed (rsync exit $_s): ${!#}"; rc=1; }; }
for pair in "personal:$HOME/.claude/projects" "corporate:$HOME/.config/claude-corporate/projects"; do
  name=${pair%%:*}; src=${pair#*:}
  [ -d "$src" ] && copy -a --exclude 'memory' --exclude '-private-*' "$src/" "$VOL/transcripts/$name/"
done
[ -e "$HOME/.claude/history.jsonl" ] && copy -a "$HOME/.claude/history.jsonl" "$VOL/history/personal-history.jsonl"
[ -d "$HOME/.local/share/agent-harness" ] && copy -aL "$HOME/.local/share/agent-harness/" "$VOL/shared-data/"
[ -d "$HOME/.claude/user-model" ] && copy -a "$HOME/.claude/user-model/" "$VOL/user-model/personal/"
[ -d "$HOME/.config/claude-corporate/user-model" ] && copy -a "$HOME/.config/claude-corporate/user-model/" "$VOL/user-model/corporate/"
echo "archive: $(du -sh "$VOL" | cut -f1) on volume, $(date -u +%FT%TZ)"
[ "$mounted_here" = 1 ] && "$HDIUTIL" detach "$VOL" > /dev/null 2>&1
exit $rc
