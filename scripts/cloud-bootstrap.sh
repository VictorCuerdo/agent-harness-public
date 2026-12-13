#!/usr/bin/env bash
# Install the harness into a cloud / ephemeral Claude Code environment (the sandbox HOME is empty and disposable).
# Idempotent. Use it as the environment's setup script:
#     git clone "https://x-access-token:${GITHUB_TOKEN}@github.com/<you>/agent-harness.git" ~/agent-harness && ~/agent-harness/scripts/cloud-bootstrap.sh [company-os|corporate-ops]
# GITHUB_TOKEN comes from the cloud provider's secret store: never commit it, never put it in harness.yaml.
set -eu
profile="${1:-company-os}"
here="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cfg="$(mktemp)"
cat > "$cfg" <<YAML
org:
  name: "${HARNESS_ORG:-My Company}"
user:
  name: "${HARNESS_USER:-the user}"
  language: "${HARNESS_LANG:-en}"
accounts:
  - name: cloud
    config_dir: ~/.claude
    profile: ${profile}
transcript_retention_days: 30
adapters:
  claude_code: true
  codex: false
  chatgpt: false
  cursor:
    enabled: false
hooks:
  protect_secrets: true
  file_jail: false
schedules:
  enabled: false
YAML
"$here/install.sh" --config "$cfg" --adopt --no-schedules
"$here/doctor.sh" --config "$cfg"
