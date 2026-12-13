# claude-code adapter

Implemented in `lib/harness.py` (`account_files`, `hooks_fragment`, `seats`). Per account in `harness.yaml`:

- `<config_dir>/CLAUDE.md`: a managed block rendered from `profiles/<profile>/CLAUDE.md.tmpl` (your own text around it is kept).
- `<config_dir>/skills/<name>`: symlinks to `~/.agents/skills/<name>` for the profile's skills.
- `<config_dir>/agents/*.md`: symlinks to `~/.agents/core/agents/` (researcher, planner, ...); for company-os also the 13 seats,
  mirrored from the Codex TOMLs by `profiles/company-os/bin/sync-agents-to-claude.py`.
- `<config_dir>/settings.json`: `settings.base.json` + `profiles/<profile>/settings.fragment.json` + hooks, MERGED into your file
  (existing scalars win, lists are unioned; `--override-settings` lets the harness values win). A timestamped backup is taken first.
- `<config_dir>/user-model/`: empty data skeleton (local git, no remote).
