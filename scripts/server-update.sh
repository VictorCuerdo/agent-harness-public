#!/usr/bin/env bash
# Update this install to the newest RELEASED harness (a harness-v* tag), never to main. Kept for the server's daily job;
# the logic lives in scripts/harness_update.py (same on macOS, Linux and Windows), which this only calls:
#     ~/agent-harness/scripts/server-update.sh [--dry-run] [--config <harness.yaml>]
# HARNESS_REQUIRE_SIGNED=1 accepts only tags that `git verify-tag` accepts.
# Exit 0: installed, already current, or --dry-run. Exit 1: no release tag, unsigned tag, local edits, or a failed
# snapshot, install, doctor or verify: the machine then keeps what it had, and nothing from main is ever installed.
set -euo pipefail
here="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
exec python3 "$here/scripts/harness_update.py" run "$@"
