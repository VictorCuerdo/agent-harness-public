# codex adapter

Implemented in `lib/harness.py` (`codex_adapter`):

- `~/.codex/agents/*.toml`: the 13 company-os seats (the source of truth; `sync-agents-to-claude.py` mirrors them to Claude).
- `~/.codex/AGENTS.md`: a managed block rendered from `profiles/<profile>/AGENTS.md.tmpl` (company-os if any account uses it).
- Skills: Codex reads `~/.agents/skills`. If your Codex version does not, set `adapters.link_codex_skills: true`.
- The constitution ledger lives at `~/.agents/CHANGELOG.md` (created once from `profiles/company-os/CHANGELOG.template.md`).
- Hooks: `~/.codex/hooks.json` gets the same PreToolUse hooks as Claude (`protect_secrets` always, `file-jail.py codex`
  when `hooks.file_jail: true`), matched on `Bash|apply_patch`, Codex's names for its shell and edit tools. Codex runs a
  user hook only after you trust it: open Codex and approve them with `/hooks` once after each install that changes them.
  The installer never writes that trust for you. Format checked against the Codex source (openai/codex, `codex-rs/hooks`).
- Core agents: `~/.codex/agents/<name>.toml` for every core agent the profiles in use list (researcher, planner, builder,
  tester, reviewer, ops-worker), rendered by `adapter.py` from the same `core/agents/*.md` that Claude reads. Edit the
  .md; the TOML is regenerated on install. Tools become `sandbox_mode` (Edit or Write: workspace-write; otherwise
  read-only), effort becomes `model_reasoning_effort`. Not carried over: the Claude model name (the role uses your Codex
  model) and `maxTurns` (Codex role files have no turn cap). The seat sync script skips these files (first-line marker).
