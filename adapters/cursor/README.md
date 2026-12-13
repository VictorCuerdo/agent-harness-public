# cursor adapter

`adapter.py` builds `.cursor/rules/*.mdc` from `core/` plus a profile. The installer writes them to `<data home>/dist/cursor/` and,
for each path in `adapters.cursor.projects`, to `<project>/.cursor/rules/`. `00-engineering-core.mdc` is always applied (it is small);
the token-discipline and profile rules are agent-requested (`alwaysApply: false`), so an idle constitution costs nothing.
`user-rules.md` is for Cursor's global User Rules (a settings screen, not a file). Hooks: with `hooks.file_jail: true` the installer merges a `beforeShellExecution` hook into `~/.cursor/hooks.json` that
runs `bin/file-jail.py cursor`, so shell writes outside the workspace are denied. Cursor's file-edit hook (`afterFileEdit`)
only reports after the edit, so direct edits by Cursor's agent are not jailed; git review covers those. The format was
checked against Cursor's published hook payload types (npm `cursor-hooks` 1.1.6); cursor.com was not reachable to recheck.
