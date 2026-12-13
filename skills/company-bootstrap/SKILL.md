---
name: company-bootstrap
description: One-time scaffold of a repo's company layer (memory/, PROTECTED_PATHS.md, pre-commit, AGENTS.md overlay). Load when a repo lacks memory/ or PROTECTED_PATHS.md and product work starts there.
---

# Company Bootstrap — per-repo layer

Run these steps once per product repo. Idempotent: skip anything that
already exists. Everything else (agents, skills, hooks, config) is
user-global and needs nothing per repo.

## 1. memory/ seeds
Create `memory/handoffs/.gitkeep` and these six files:

- `memory/decisions.md` — "# Decisions Log" + append-only note + table
  `| date | decision | rationale | decided by |` with one row recording the
  bootstrap itself.
- `memory/lessons.md` — "# Lessons Log" + append-only note + `- (none yet)`.
- `memory/metrics.md` — "# Metrics" + header stating it is a GENERATED
  publication from a12's metric registry, never a calculation surface:
  every number carries a metric ID, source snapshot, reporting cutoff,
  and confidence; metrics without a feasible source are NOT MEASURABLE,
  never estimated. Seed with the header only — rows appear when the
  registry mints its first metrics.
- `memory/compliance-status.md` — "# Compliance Status" + note that a12
  generates it weekly from the obligation register (open obligations,
  exceptions, upcoming deadlines).
- `memory/incidents.md` — "# Incidents" + note: append-only escaped-
  defect ledger per the incident-learning skill (id, severity, escape
  point, root-cause class, correction set, closure state).
- `memory/claims.md` — header: "Only claims listed here may appear in any
  public copy. Each claim needs evidence." + empty table
  `| claim | evidence | added |`.

## 2. PROTECTED_PATHS.md
List (extend with repo-specific credential patterns):
`auth/`, `payments/`, `billing/`, `**/.env*`, `**/secrets*`,
`**/client_secret*`, any change to permissions/host_permissions in
`manifest.json` or `wxt.config.ts`. State: edits require explicit CEO
approval in the current session AND `APPROVED_BY_CEO=1` at commit time;
enforcement = `.githooks/pre-commit` (portable) + any user-global PreToolUse
hook you configured (the file-jail in `bin/file-jail.py` covers write locations only).

## 3. .githooks/pre-commit
Copy this skill's `templates/pre-commit` — it handles the
APPROVED_BY_CEO bypass and quotePath-safe filename matching against
PROTECTED_PATHS.md. Adjust repo-specific credential patterns. Then:
```
chmod +x .githooks/pre-commit
git config core.hooksPath .githooks
```

If the repo has a GitHub remote, recommend to the CEO (do not configure
without approval): branch protection on main — PR required, no direct or
force pushes, required status checks — with the constructor identity on
no bypass list. Platform enforcement beats prompt rules.

## 4. Product overlay in the repo's AGENTS.md
Append (or create) with ONLY product-specific content — the org
constitution is global, do not duplicate it:
- Phase marker: `Phase: 0/1 (build)` | `2 (launch)` | `3 (growth)`.
- Product facts: what it is, target user, niche, billing provider, landing
  URL/repo, brand-asset source of truth, store-listing conventions.
- Stack rules and engineering iron rules (binding for a2). State
  unconditionally that the user-global ui-stack skill is the default
  component/icon/motion source; the overlay may override the default
  catalog CHOICES, never the mandatory UI Stack Check itself
  (consultation obligatory, adoption optional — N/A-costless for
  UI-less products). Recommend to the CEO (never configure alone):
  a PR-template field or CI check requiring the "UI Stack Check:"
  line when a diff touches declared UI source paths — belt over
  prompt.
- a2's product-source write paths for this repo.
Keep global + repo AGENTS.md combined well under 32 KiB — Codex truncates
the merged chain at that limit.

## 5. Confirm
Report the created paths to the CEO in a handoff packet and append the
bootstrap decision to memory/decisions.md.
