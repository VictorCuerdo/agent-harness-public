# Agent constitution ledger

Every change to the agent definitions (`~/.codex/agents/*.toml`, the rendered CLAUDE.md / AGENTS.md blocks) and to the
skills (`~/.agents/skills/`) gets an entry here: date, file, reason (incident id, review, or your directive), approved by.
Constitution edits go through this flow: the A0 session drafts, you approve, the entry is written, `sync-agents-to-claude.py`
mirrors TOML changes to Claude. Nothing blocks such edits mechanically unless you add a hook; `ops/snapshot.sh` (local git)
is the rollback net when scheduled.

- {{date}} — harness installed from agent-harness. Approved by: {{user_name}}.
- {{date}} — ui-stack baseline: the shadcn/ui baseline packages (chosen-base primitives, clsx, tailwind-merge,
  class-variance-authority, lucide-react) are blanket-approved as dependencies; every other runtime dependency needs explicit
  approval in-session (see skills/ui-stack). Approved by: {{user_name}} (edit or delete this entry to withdraw the approval).
