#!/usr/bin/env bash
# uninstall.sh [--config harness.yaml] [--prefix DIR] [--dry-run] ...   (see README.md; engine: lib/harness.py)
set -eu
here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
command -v python3 >/dev/null 2>&1 || { echo "python3 is required" >&2; exit 1; }
exec python3 "$here/lib/harness.py" uninstall "$@"
