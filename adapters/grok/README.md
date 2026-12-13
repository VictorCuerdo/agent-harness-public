# grok adapter

For Grok Build, xAI's terminal coding agent (`grok`, open source at github.com/xai-org/grok-build). Implemented in
`lib/harness.py` (`grok_adapter`). Checked on 2026-12-13 against its user guide in that repo
(`crates/codegen/xai-grok-pager/docs/user-guide`: 08-skills, 10-hooks, 12-project-rules, 16-subagents).

What Grok already reads by default, through its Claude and Cursor compatibility:
- doctrine: `~/.claude/CLAUDE.md` and `~/.claude/rules/*.md` (cell `compat.claude.agents` / `compat.claude.rules`);
- skills: `~/.claude/skills/` and `~/.agents/skills/` (every skill there, not only the profile's);
- hooks: `~/.claude/settings.json` and `~/.cursor/hooks.json`. Grok sends camelCase keys (`toolName`, `toolInput`) and its
  own tool names (`run_terminal_command`, `read_file`, `search_replace`); `protect_secrets.py` and `file-jail.py` read
  both shapes, and Grok honors the `hookSpecificOutput.permissionDecision: deny` they print.

So when an account installs into `~/.claude`, the installer writes nothing for Grok. Otherwise it writes the first
account's doctrine to `~/.grok/rules/agent-harness.md` and its hooks to `~/.grok/hooks/agent-harness.json`.

Not ported:
- agents. A Grok agent file defines a whole session (model, tools); Claude agent files name Claude models. Grok's
  built-in subagents run under the same doctrine and its delegation rules.
- corporate accounts in another config dir: Grok does not read them, on purpose. Their rules are not copied into
  `~/.grok`, which every Grok session reads.
- not verified: the parameter name `search_replace` uses for its target file. The jail checks `path`, `file_path` and
  `target_file`; shell writes are covered either way.

Turn off with `adapters: {grok: false}` or `--only` without `grok`.
