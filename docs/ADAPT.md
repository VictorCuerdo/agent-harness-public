# Adapting the harness

## New machine, no employer
`cp harness.example.yaml harness.yaml`, keep one account (`profile: company-os`), delete the corporate-ops account, `./install.sh`.

## Joining a company (a new corporate account)
1. Add an account: `name: acme`, `config_dir: ~/.config/claude-acme`, `profile: corporate-ops`, `transcript_retention_days: null` (the employer decides retention).
2. `./install.sh`, then start Claude Code with `CLAUDE_CONFIG_DIR=~/.config/claude-acme claude`.
3. Everything the company knows (systems, customers, workflows, conventions) lives in that company's repos: their `AGENTS.md`, `memory/`, runbooks. Nothing about them goes into this repo, `harness.yaml` or the user model's people profiles.
4. If the machine must be returned: `./uninstall.sh` removes the blocks, links and rendered files; delete `~/.config/claude-acme` (including `user-model/` and `recall/`) yourself. Personal data never shared a directory with it.

## Leaving a company
Delete that account's config dir; remove its entry from `harness.yaml`; re-run `./install.sh`. The personal account is untouched.

## Tuning the doctrine
- Brake budgets and red lines: `profiles/company-os/*.tmpl` and `red_lines` in `harness.yaml`.
- A seat's contract: its TOML in `profiles/company-os/codex-agents/`; run `python3 ~/.agents/bin/sync-agents-to-claude.py` after editing the installed copy, and write the ledger entry.
- Park or unpark seats: `PARKED` in `profiles/company-os/bin/sync-agents-to-claude.py` (parked seats are synced to `~/.agents/parked-agents/`, outside every session's agent listing).
- Models and efforts per seat: `CLAUDE_MODEL`, `CLAUDE_EFFORT` in the same script (a seat without both makes the script fail on purpose).
- Language: `user.language`. The eval cases for the language protocol use Spanish prompts as examples; copy `evals/cases_lang.py` entries into your language when you change it.

## Costs
Evals call `claude -p`: `--tier smoke` is cents, a full run is a few dollars, the hard tier about twenty. Nothing runs unless you run it or turn on `schedules.canary`.
