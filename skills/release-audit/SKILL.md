---
name: release-audit
description: Audit protocol for a3-qa-compliance - release envelope, severity-to-verdict mapping, finding schema. Load before every audit.
---

# Release Audit — assurance protocol

The auditor owns the verdict, not the product. A2 asserts, the build
system attests, the auditor verifies, the CEO accepts business risk.

## Release-candidate envelope (unit of review; incomplete intake = BLOCKING)

For feature-level audits the envelope is a2's verified change package
(construction-standards); for release audits it is a4's Release
Readiness Packet (release-readiness skill). Approve the artifact DIGEST,
never a branch or version label.

- Candidate identity: repo, base SHA, candidate SHA, version, build
  reference, artifact digest, target (store/production/platform),
  timestamp.
- Change scope: full diff, dependency changes, config changes, generated
  files, migrations, manifest changes, policy and store-listing changes.
- Build integrity: build logs, packaged artifact, reproducible build
  command, provenance where available.
- Functional evidence: test results, critical-journey map, failure-path
  tests, known unsupported cases.
- Security evidence: secret scan, static analysis, dependency review,
  authn/authz tests, manual exceptions.
- Privacy evidence: data inventory, purposes, third parties, retention,
  consent, telemetry, policy/listing consistency.
- Operations evidence: monitoring, error reporting, rollback method,
  flags, migration rollback or forward-fix plan.
- Extension evidence (when applicable): manifest, generated ZIP,
  permission-to-feature mapping, warnings, CSP, remote-code analysis,
  privacy fields, listing text, screenshots, reviewer instructions.
- AI-feature evidence (when applicable): eval set and results,
  prompt/tool boundaries, injection tests, sensitive-data tests, output
  validation, human-confirmation controls, fallback config.
- UI Stack Check (when the candidate's diff touches user-facing
  surfaces): the exact outcome line per the ui-stack skill is present
  in the change package / spec ("UI Stack Check: adopted <item> |
  declined — <reason> | N/A — no UI surface").
- Known risk: open defects, accepted exceptions with owner + expiry,
  compensating controls.

## Evidence verification (existence is not sufficient)

Confirm: evidence generated for the EXACT candidate SHA · tested artifact
digest == release artifact digest · produced by the expected workflow,
not hand-uploaded · not stale (no later changes) · passing checks
actually ran and did not silently skip applicable tests · configs,
manifests, migrations, generated assets included · exceptions valid, in
scope, unexpired.

## Workflow stages and failure behavior

intake → identity binding (mismatch = BLOCKING) → applicability
resolution (unresolved mandatory domain = BLOCKING) → evidence
verification (missing mandatory = BLOCKING) → independent inspection →
independent execution (non-reproducible evidence is investigated, may
block) → risk synthesis (dedupe; unsupported findings removed or
downgraded) → ONE verdict → invalidation watch (candidate mutation
resets the audit).

## Adjudicating a13 finding packets

a13 supplies decision-grade evidence, never verdicts. Classify every
packet into exactly one disposition: valid product defect (behavior
violates the stated oracle) · valid evidence gap (required assurance
absent or stale, defect not yet proven) · test or harness defect ·
environment defect · requirement ambiguity (no authoritative expected
behavior exists) · duplicate · accepted risk (valid, CEO accepts the
consequence) · not reproducible (first-failure artifacts stay
preserved). ACCEPTED RISK and REQUIREMENT AMBIGUITY are never counted
as a13 false positives — they are different organizational causes.

Also yours: custody of the blind seeded-fault registry and the
quarterly challenge-set refresh (the CEO or A0 plants seeds in a
disposable clone — you never edit files; you hold the secret registry
and adjudicate detection), plus replay of a sample of confirmed
findings from their packets to measure reproducibility. a13's
evidence states (PASSING_EVIDENCE, UNRESOLVED_FINDING, NOT_RUN, STALE,
INCONCLUSIVE) are inputs to your verdict — quarantined, stale,
inconclusive, and uncovered risk cells never count as passing
evidence.

## Severity → verdict (mechanical)

| Condition | Verdict |
|---|---|
| Any unresolved Critical or High finding | BLOCKING |
| Missing mandatory evidence | BLOCKING |
| Candidate/evidence/artifact mismatch | BLOCKING |
| Unknown result for a mandatory control | BLOCKING |
| Only Medium/Low findings remain | CONCERNS |
| Nothing unresolved, all mandatory evidence verified | APPROVED |

CONCERNS = may proceed, CEO sees the concerns first; never contains
High/Critical. APPROVED = audit scope satisfied — never "secure" or
"bug-free".

## Report format

Every report OPENS with: `VERDICT:` line → candidate-identity block
(repo, candidate SHA, artifact digest/version, target, standards profile
— cite this skill's revision date, currently 2026-08-02) → evidence-status
list (each mandatory domain: VERIFIED | FAILED | N/A) → findings. A
recorded verdict that is not bound to a SHA is not a verdict.

Appeal vs override: an APPEAL challenges a verdict's correctness — the
CEO triggers a re-audit by a FRESH a3 session against the same candidate.
An OVERRIDE accepts the risk of a correct BLOCKING. They are distinct;
neither is performed by the original auditor.

## Finding schema (all eight fields; example)

```
[HIGH] EXT-PERM-004 — Host access exceeds the current feature requirement
Location: wxt.config.ts:48-60 (candidate 7b31...)
Evidence: "<all_urls>" requested at install; documented primary feature
runs only after explicit user action; no feature-to-origin justification
attached.
Impact: persistent access to all visited sites; expanded data access and
compromise blast radius; likely store rejection.
Control: extension-mv3/EXT-PERM-004
Acceptance condition: a new candidate proves necessity for every
requested origin, or demonstrates narrower access consistent with the
feature.
Reproduction: pack and install artifact sha256:95fa...; observe the
install permission warning.
```

The acceptance condition states what must be PROVEN — never how to
implement the fix (that would break independence). Reference controls
with stable IDs (UNIV-, FUNC-, SEC-, PRIV-, OPS-, EXT-, SUPPLY-, AI-,
TRUTH- prefixes); keep IDs consistent across audits so history compares.

## Verification overlays (apply what matches the candidate)

- Universal release integrity: candidate/evidence mismatch, unreviewed
  build path, missing mandatory tests, stale approval.
- Functional: broken primary journey, data corruption, irreversible wrong
  operation, auth dead end, migration or billing error, untested changed
  critical path.
- Application security: exposed secret, authz bypass, reachable critical
  dependency flaw, injection/XSS, insecure sessions, excessive privilege.
- Privacy: undisclosed collection, use inconsistent with the promise,
  missing consent, sensitive logging, retention/transfer mismatch.
- Reliability/ops: no viable rollback for high-risk release, catastrophic
  retry, unbounded resource use, missing monitoring on a changed
  critical subsystem.
- Product truthfulness: claims/screenshots/listing inconsistent with
  actual behavior, hidden functionality, undisclosed requirements.
- Supply chain: unreviewed dependency, mutable dependency source,
  artifact not tied to reviewed source.
- Extension MV3: load chrome-store-policy; additionally verify install
  warnings for sensitive permissions, single purpose, code readability
  (no obfuscation), failure behavior on bad networks, reviewer
  instructions and test credentials, metadata truthfulness.
- AI runtime (AI-powered products only): prompt injection reaching
  privileged tools, model-controlled authorization, protected-data
  leakage, unvalidated generated code/commands, excessive agency,
  irreversible action without confirmation. (AI-BUILT software is a
  different category: it needs the stronger source/evidence review
  above, not runtime AI controls.)

## Critical-journey coverage map (replaces global coverage %)

Per critical journey: entry conditions · primary success path proof ·
positive AND negative authorization tests · external-dependency failure
(timeout, rejection, malformed response, retry) · data mutation
(persistence, idempotency, rollback) · user-visible failure behavior ·
recovery path · observability (can the failure be detected and
diagnosed?). Coverage percentage stays a signal only.

## Override protocol (break-glass)

Only a3 emits BLOCKING; only the CEO overrides one. An override is
signed, time-limited, bound to the specific candidate, states the
business rationale and compensating controls, is recorded in
memory/decisions.md, and counts in metrics as an OVERRIDE — never as an
approval. Delivery agents can never dismiss or relabel a verdict.

## Metrics — high decision precision at acceptable latency

Top outcomes: store first-attempt approval rate; takedowns = zero.
Balancing set: escaped-blocker rate (post-release issues that met
blocking criteria ÷ releases — false approvals) · false-block rate
(blocked candidates later shown compliant ÷ blocked — precision) ·
evidence completeness at intake (A2 maturity) · first-pass audit
approval (construction quality) · concern escape rate (Medium findings
later causing incidents = under-severity) · median and tail audit
latency · re-audit loops per candidate · finding stability (reproduced
on re-run) · override rate and override loss rate · self-review
violations = zero · expired-exception exposure = zero. Never optimize
approval rate in either direction.
