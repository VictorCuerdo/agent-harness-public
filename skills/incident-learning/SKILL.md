---
name: incident-learning
description: Loop for escaped defects - fix, find the failed control, patch the agent, add tests and eval cases. Load on any production bug, store rejection, or should-have-been-caught moment.
---

# Incident Learning — every escaped defect makes the system stronger

An escaped defect means a control failed — a gate, a test, an
instruction, or a process. The loop is blameless toward humans and
ATTRIBUTED toward controls: we name which control should have caught
it, correct it, and prove the class can never escape again.

## Intake (any source, always through A0)

CEO report ("there's a bug in X") · a11 support signal · store review
or rejection · monitoring · any agent noticing post-approval. A0
classifies severity immediately: critical trust events (security,
data, billing) follow a11's SLA and a12's incident duties IN PARALLEL
with this loop — learning never delays containment.

## Step 1 — FIX FIRST (the repair lane)

A0 routes the bug to a2 as a MAINTENANCE bet (a1's risk bar: needs
reproducible problem + affected users + severity + acceptance test —
no market research; a1 is not involved unless product INTENT is in
question). Order is non-negotiable:
1. a13 (or a2 for unit-level) writes the failing regression test that
   reproduces the defect — RED.
2. a2 fixes on a feature branch — the test goes GREEN; no fix is
   accepted whose regression test never failed.
3. a3 audits the candidate (the regression test is mandatory
   evidence). CEO merges and, where relevant, releases via a4's flow.

## Step 2 — RETROSPECTIVE (within a week; blameless-but-attributed)

Structured record answering:
- What escaped, where was it seen, who was affected, timeline.
- ESCAPE POINT: which gate was the last that could have caught it?
  (a2 test gate · a13 plan/exploratory coverage · a3 audit scope · a5
  visual QA · a7 comprehension/copy QA · a8 content QA · a12
  compliance check · CI/hooks enforcement · CEO risk acceptance)
- ROOT-CAUSE CLASS, exactly one primary:
  * INSTRUCTION GAP — the responsible agent's TOML/skill reasoning
    never covered this case.
  * EVIDENCE GAP — mandate covered it, but no test/eval/check existed.
  * PROCESS GAP — the playbook sequence allowed it to slip.
  * ENFORCEMENT GAP — a rule existed on paper but nothing mechanical
    enforced it.
  * ACCEPTED RISK — the CEO knowingly accepted it (recorded in
    decisions.md); not a failure, but reviewed for whether the
    acceptance still holds.

## Step 3 — CORRECTION SET (every incident produces ALL that apply)

1. The named regression test (from step 1 — always).
2. An eval case added to the responsible agent's golden/adversarial
   suite, built from the real failure — seeding the suite from this
   incident if the agent has none yet. The suite lives in
   ~/.agents/evals (every account): add a fixture under
   fixtures/ and a case + checker in cases.py, prove the checker with
   `python3 ~/.agents/evals/run.py --selftest`, then run
   `run.py --case <id>`: the old instructions must fail it and the
   patched ones pass.
3. An INSTRUCTION PATCH when the root cause is reasoning: A0 drafts
   the exact diff to the agent's TOML or skill; the CEO approves
   (changing an agent's constitution is governance — recorded in the
   product repo's memory/decisions.md with the incident id AND in the
   global ledger ~/.agents/CHANGELOG.md, since agent files apply
   to every product). Where the file-jail or a protected-paths hook is enabled it asks before
   patches to ~/.codex/agents/ and ~/.agents/skills/ — constitution edits happen
   only through this approved flow. The patched reasoning is tested
   against the eval case: the OLD instructions should fail it.
4. A harness/enforcement improvement when the gap is mechanical
   (pre-commit pattern, CI check, hook, coverage-model row) — per
   construction-standards' audit-failure table.
5. A playbook amendment (company-os) when the gap is sequencing.

## Step 4 — LEDGER

memory/incidents.md entry (append-only): incident id · date ·
severity · surface · description · escape point · root-cause class ·
correction set with links (test name, eval case, decisions.md entry,
harness change) · closure state · the FULL retro text lives inside the
incidents.md entry. The distilled one-liner also goes to
memory/lessons.md; the delegation packets involved are in
memory/handoffs/ under their normal naming. Agents named by this
playbook count as explicitly instructed regardless of the repo's
current phase (per company-os).

## Step 5 — CLOSURE (verified, never declared)

An incident closes only when: the regression test demonstrably failed
on pre-fix behavior · the eval case fails under the old instructions
(when an instruction patch exists) · the fix shipped through a3's
gate. RECURRENCE WATCH: the same class reappearing REOPENS the
incident at escalated severity — recurrence of a closed class is the
system's most serious failure signal.

## Metrics

escaped-defect rate (per release and per surface) · % incidents with a
complete correction set = 100% · mean time from report to correction
set · recurrence of closed classes = 0 · escape-point distribution
(where do things slip past? a rising gate gets reinforced).

## Who does what when the CEO reports a bug

The CEO tells A0 (the only conversation that exists). A0 runs this
protocol: repair lane to a2+a13+a3 immediately, retro within the week,
correction set proposed for CEO approval where it touches agent
instructions. If the CEO addresses a1 directly, a1 classifies it as
maintenance and returns it to A0 — a1 writes research and PRDs, never
fixes.
