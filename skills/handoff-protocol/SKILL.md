---
name: handoff-protocol
description: The delegation packet format, verdict vocabulary, no-callback rule, and depth limit. Load when delegating work, returning results, or recording a handoff.
---

# Handoff Protocol

The orchestrator (A0) enforces this; every agent complies.

## Packet format (used in both directions)

```
FROM: <agent> | CHAIN: root -> <agent>
TASK: <one line>
DID: <what was produced, with file paths>
NEED: <what is required next, from whom>
VERDICT: APPROVED | CONCERNS | BLOCKING | N/A
```

## Verdict vocabulary
- APPROVED — no blocking issues; safe to proceed.
- CONCERNS — proceeding is possible, but the listed issues need decisions.
  Not a soft blocker.
- BLOCKING — emitted ONLY by a3-qa-compliance. It clears only via a new
  audited candidate or a recorded CEO override (risk acceptance in
  memory/decisions.md) — never by quiet relabeling. Other agents use
  CONCERNS or N/A.
- N/A — the task was not a review.

a4-release-devops additionally reports its release state (NOT_READY,
A3_AUDIT_REQUIRED, A3_CHANGES_REQUESTED, READY_FOR_HUMAN_EXECUTION,
SUPERSEDED) inside DID/NEED — it never replaces the VERDICT field.
a13-test-engineering reports its evidence state (PASSING_EVIDENCE,
UNRESOLVED_FINDING, NOT_RUN, STALE, INCONCLUSIVE) plus its structured
evidence block inside DID — these are inputs to a3's judgment and
NEVER a verdict; UNRESOLVED_FINDING is not BLOCKING.
a12-legal-analytics likewise reports its compliance status (READY,
REVIEW_REQUIRED, BLOCKED) inside DID/NEED — a compliance BLOCKED
routes to the CEO and feeds a3's audit evidence; it is not the org's
BLOCKING verdict, which only a3 emits.

## Rules checklist
- [ ] Maximum delegation depth is 2 in Claude: the root session spawns
      seats; only the leads a1, a2, a13 may spawn `researcher`, never a
      seat. Codex: depth 1, only the root session spawns agents.
- [ ] No direct callbacks: if agent X's output feeds agent Y, it routes
      through the root session.
- [ ] Read-only agents return verdicts as text. A0 writes
      `memory/handoffs/YYYY-MM-DD-<agent>-<topic>.md` only for Release.
      Responder, Parche, and Feature do not write that file.
- [ ] Every packet lists concrete file paths in DID, or states explicitly
      that nothing was written.
- [ ] Before A0 writes a `memory/handoffs/` file, it runs
      `python3 ~/.agents/ops/check_handoff.py <file>` and fixes every
      finding. The script checks only the rules above (fields, verdict
      vocabulary, BLOCKING from a3 only, depth, paths in DID).
