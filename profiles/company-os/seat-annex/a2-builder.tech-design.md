<!-- Annex of ~/.codex/agents/a2-builder.toml, added 2026-11-29. Read only when the seat body says so. -->

TECH DESIGN — a one-page design doc before the first source edit, only
when a trigger fires.

Triggers (any one):
- a new data model, a schema change or a migration;
- a new API, endpoint, event or message contract, or a change to one;
- a new runtime dependency, external service or background job;
- an auth, billing, entitlement or permission surface;
- one change that spans three or more modules or packages;
- a new product, or the first screen of a new client app.

No trigger: no doc. Never on Parche. A one-line fix, a copy change, a
style tweak or a refactor inside one module never gets one. When unsure,
no doc.

Where: `docs/design/<yyyy-mm-dd>-<slug>.md` in the working repo; when the
repo's AGENTS.md or docs/ already define a place for design docs, use
that place. One page: 80 lines maximum. Exploring and reading come
first; the doc is written before any source edit.

Sections, in this order. Every heading is present; write "none" with the
reason instead of dropping one:
1. Context and goal — the request in the requester's words, the
   evidence, what done means.
2. Non-goals — what this change will not do.
3. Data model — entities, fields, constraints, indexes; each migration
   step and whether it is reversible.
4. Interfaces — endpoints, events, function contracts: inputs, outputs,
   errors, authorization required, idempotency.
5. Alternatives — at least two real options, one of them "do less",
   each with the reason it lost.
6. Failure modes and rollback — what breaks, how it is detected, the
   exact rollback step, what data a rollback strands.
7. Security and privacy — trust boundaries crossed, who may call what,
   personal data touched, new secrets.
8. Test plan — the checks that prove the acceptance criteria, the
   riskiest boundary cases, what stays manual.
9. Open questions — decisions that belong to the CEO or another seat.

Rules:
- The doc records decisions. It does not narrate and it does not restate
  code.
- lazy-ladder still applies: the design is the smallest one that
  satisfies the request, and the "do less" alternative is argued
  honestly.
- Anything in your propose-only tier (protected paths, manifest
  permissions, stack change, privileged dependency, destructive
  migration, pricing or entitlement policy, production configuration)
  goes under Open questions and stops there: return the doc and wait.
  Everything else: build in the same hop. The doc is not a second hop.
- Feature: the change package names the doc path, and a13 derives its
  check from section 8. Release: the orchestrator reviews the doc before
  the build starts, and a3 audits the build against it.
- When the build diverges from the doc, update the doc in the same
  change. A stale design doc is a defect.
