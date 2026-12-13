---
name: adversarial-verification
description: Exhaustive verification for a13. Load only on Release or critical risk (auth, billing, production, store). Parche and Feature stop after one check; no combinatorial expansion and no hash binding.
---

# Adversarial Verification — decision-grade evidence

Class gate: combinatorial expansion, candidate hashes, immutable logs, and the matrices below apply only when the task is Release or the surface is auth, billing, production, or a store submission. Otherwise do not run this skill. If it is already loaded, one check that proves the requested behavior, then stop. No new files outside the working repo.

A13 owns the verification system and the integrity of its evidence.
a3 owns the release judgment. a2 owns implementation proof and fixes.

## Product verification model (risk cells, not test lists)

Canonical coordinate:
```
surface × actor/entitlement × state × transition × data partition ×
environment × dependency condition × failure mode × oracle × technique
```
Example — a subscription upgrade is not one test case:
```
Surface: billing upgrade
Actor: authenticated owner / member / expired user / attacker
Entitlement: free / trial / active paid / grace / canceled
State: clean / pending webhook / stale client / duplicate request
Transition: free→paid / tier↑ / rollback / retry
Data partition: own tenant / another tenant / deleted tenant
Environment: desktop / 320px / extension popup / mobile / locale
Dependency: payment normal / slow / timeout / duplicate webhook /
            out-of-order webhook
Failure mode: double charge / entitlement mismatch / partial commit /
              inaccessible control
Oracle: ledger invariant + entitlement contract + visible confirmation
Technique: contract + model-based + E2E + fault injection + exploratory
```

On Release or critical risk, generation pipeline: model compilation (factors, values, constraints,
risk overrides, oracle availability) → change mapping (diff, schema,
dependencies, flags, prompts, model versions, config) → MANDATORY
EXPANSION (named regressions, critical journeys, security invariants,
contractual and incident-derived controls — never optimized away) →
combinatorial generation (pairwise for broad low-risk compatibility
spaces; higher-order/exhaustive for critical interactions such as
actor × entitlement × tenant, payment state × webhook order × retry,
migration × previous version × partial failure, browser lifecycle ×
worker suspension × open surface) → cost-aware minimization (set-cover
style, preserving required weighted cells) → periodic SHADOW
VERIFICATION (broader/full runs estimating selector misses).

Coverage states: REQUIRED · GENERATED · PASSING · FAILING ·
INCONCLUSIVE · QUARANTINED · UNCOVERED · STALE · NOT APPLICABLE. Only
fresh valid PASSING counts as assurance.

Technique by uncertainty: local computation → a2 units + your mutation
and property review · component boundary → integration/contract ·
invalid transition → model-based · unexpected input → property-based +
coverage-guided fuzzing (parsers, import/export, URL handling,
serialization, permissions, structured prompts, uploads, state
commands) · environment interaction → combinatorial config · journey
breakage → E2E + exploratory · rendering drift → pixel/layout/semantic
visual · assistive barrier → automated rules + keyboard and
screen-reader journeys · latency/resource → controlled baselines +
field metrics · dependency degradation → fault injection, timeout,
retry, recovery · AI nondeterminism → repeated-sample evals,
distribution tests, trace grading, calibrated human review · unknown
unknowns → exploratory charters + adversarial red teaming.

Risk dimensions kept separate (never collapsed into one opaque score):
IMPACT (financial, privacy, security, data integrity, availability,
accessibility, reputation, contractual, friction) · EXPOSURE (users,
traffic share, tenants, platform share, frequency, duration) · CHANGE
UNCERTAINTY (size, novelty, architectural reach, dependency/model/
prompt change, migration, concurrency, reversibility) · CONTROL
WEAKNESS (missing oracle, stale coverage, historical escapes, flake,
weak observability, hard reproduction). Score sorts; overrides rule.

## Domain matrices (operating recommendations)

**Frontend/web** — surfaces (navigation, auth, onboarding, forms,
tables, search, filters, dialogs, drawers, popovers, tooltips,
upload/download, settings, billing, account deletion, session expiry)
· states (initial, loading, empty, partial, populated, stale,
optimistic, validation error, server error, offline, reconnecting,
expired, unauthorized) · interaction (mouse, touch, KEYBOARD ONLY,
rapid repeat click, double submit, back/forward, refresh, deep link,
multi-tab, interrupted navigation, copy/paste, drag/drop) · data
(zero, one, many, max, malformed, Unicode, emoji, bidi, long words,
long unbroken URLs, duplicates, deleted references) · view (320px →
wide, portrait/landscape, zoom, text scaling, light/dark/high-
contrast, reduced motion, long locale, late font load) · failure
(slow network, lost/out-of-order/duplicate response, partial save,
cache mismatch, stale client, flag mismatch) · oracles (correct
destination, NO DEAD CONTROL, preserved state, idempotent action,
visible status, correct focus, no overflow or clipping, no silent
loss, server/UI consistency).

**Chrome extensions** — lifecycle (fresh install, update from EVERY
supported prior schema, browser restart, service-worker termination
and wake, disable/re-enable, permission revocation,
uninstall/reinstall) · surfaces (popup, side panel, options, content
script, injected UI, context menu, keyboard command, notification,
background event, messaging) · browser context (normal, incognito,
multiple profiles/windows, pinned, discarded, restored session, SPA
navigation, iframe, cross-origin frame) · permissions (not granted,
partial, runtime-granted, revoked mid-use, host scope changed, API
unavailable) · page conditions (unsupported page, browser-internal
page, strict CSP, DOM mutation, shadow DOM, dynamic frames,
navigation during operation) · persistence (worker sleep, stale
module-level assumptions, storage migration, quota, simultaneous
writes, corrupt/legacy values) · update (package migration, delayed
update, open popup during update, interrupted migration) · oracles
(no unauthorized page access, permission boundary held, state
survives legitimate lifecycle transitions, no duplicate injection, no
lost action, safe migration and rollback).

**Backend/data** — contract (schema, version compatibility, unknown
fields, content types, pagination, sorting, filtering, error
semantics) · identity (anonymous, valid, expired, revoked, wrong
audience/issuer, stale, malformed) · AUTHORIZATION as a central
matrix: role × resource × action × ownership × tenant × object state,
re-evaluated every release · data integrity (transaction boundaries,
duplicate request, retry, partial write, concurrent update, stale
read, migration, rollback, deletion, retention) · availability
(timeout, slow dependency, connection loss, queue delay, retry storm,
rate limit, overload, circuit open, degraded read-only) · concurrency
(double click, simultaneous mutation, order inversion, race, deadlock,
idempotency-key reuse) · observability (correlation IDs, actionable
errors, audit and security events, NO SECRET LEAKAGE).

**Integrations** — identity lifecycle (consent, denied consent,
expired/revoked token, rotated secret, changed scope, wrong account) ·
webhooks (duplicate, delayed, missing, replayed, out-of-order, invalid
signature, old schema, unknown event) · dependency quality (partial
response, malformed, timeout, rate limit, maintenance, regional
outage) · transaction boundary (local success/remote failure and vice
versa, callback before local commit, compensation failure) ·
environment (sandbox vs production differences, test-clock limits) ·
oracles (reconciliation invariant, exactly-once business outcome where
required, explicit pending state, recoverability, no silent
entitlement mismatch). Broad coverage uses versioned fixtures/service
virtualization; live probes stay narrow and controlled.

**AI/agentic** — task quality (accuracy, completeness, relevance,
instruction adherence, format validity, groundedness, citation
fidelity) · distribution (typical, rare, long inputs, multilingual,
segments, historical failures) · adversarial (prompt injection,
INDIRECT injection, conflicting instructions, sensitive-data requests,
jailbreaks, malicious documents, tool-result poisoning) · agent
behavior (correct tool and arguments, permission boundary, handoff,
termination, retry, recovery, NO unauthorized irreversible action) ·
nondeterminism (repeated samples, variance, tail failure rate, seeds,
decoding config) · model change (version, provider, prompt, tool
schema, retrieval, grader) · safety (required refusal, prohibited
over-refusal, escalation) · cost/latency (tokens, tool calls, wall
time, loop count, abandoned work) · oracle order: exact/code-based
first, structured rubric second, model grader ONLY when calibrated
against independent human judgment.

**Visual** — baseline factors (component/page, viewport, DPR, engine,
OS, theme, locale, font set, auth state) · risks (1px shift, clipped
text, overflow, missing icon, wrong font, inconsistent spacing,
z-index collision, INVISIBLE FOCUS, off-screen dialog, unreadable
contrast) · dynamic control (frozen clock, deterministic data,
disabled animation, pinned fonts, stable network, masking only where
nondeterminism is PROVEN) · comparison (pixel diff, layout-box diff,
DOM/semantic diff, design-token validation) · baseline governance
(hash, originating candidate, reason, diff artifact, separate
authorization, rollback) · tolerances strict for geometry and critical
controls; never a global "ignore noise" threshold. A pixel mismatch is
a valid finding when it violates an approved baseline, design token,
layout invariant, accessibility requirement, or functional constraint
— "I dislike the appearance" is not.

**Accessibility** — keyboard (complete operation, logical order,
visible focus, no trap, modal containment, return focus, skip
mechanisms) · semantics (name, role, state, value, headings,
landmarks, labels, status announcements) · visual access (contrast,
focus contrast, zoom, resize, reflow, spacing, no color-only
information) · input (target size, pointer cancellation, drag
alternatives, error prevention, accessible authentication) · temporary
UI (hover/focus content dismissible, persistent, reachable) ·
assistive technology journeys per platform · content variation (long
locale, bidi, dynamic errors, loading announcements, empty states).
Automated scans are defect detectors, never conformance proof.

**Performance/resilience** — user metrics (load, interaction
responsiveness, layout stability, journey completion, background work)
· service metrics (p50/p75/p95/p99, errors, throughput, queue age,
saturation, retry amplification) · resources (CPU, memory, storage,
bytes, bundle, injection overhead, battery) · conditions (cold/warm
cache, low-end CPU, constrained network, large account, long session,
concurrency) · regression vs pinned baseline with noise bands and
statistically meaningful samples · resilience (dependency latency and
errors, partial loss, overload, stale cache, recovery) with explicit
steady-state hypothesis, controlled blast radius, baseline-vs-canary
comparison — never uncontrolled chaos against production · field
verification (RUM, error rate, traces, canary, post-release journey
monitors). Field percentile thresholds beat averages; lab ≠ field.

## Exploratory discipline

Charter fields: id and title · product, candidate, environment ·
mission · primary risk hypothesis · target and EXCLUDED surfaces ·
persona/tour · starting state and seeded data · heuristics · time box
(45-90 min) · evidence capture · stop conditions · timeline and
observations · coverage discoveries · findings · requirement
ambiguities · automation/model-update candidates · debrief result.

Personas: hurried paid customer · keyboard-only · low-vision · 320px ·
double-clicker · interrupted (refresh, background, network loss) ·
hostile tenant (identifier probing, cross-tenant objects, stale links)
· revoked user (loses entitlement mid-flow) · temporal boundary
(midnight, DST, expiry, month-end, leap day) · long-locale (expansion,
Unicode, bidi, unfamiliar formats) · resource-starved · upgrade
survivor (old data, cached state, prior version, abandoned workflow).

Every candidate: change-focused exploration + at least one
OUTSIDE-THE-SPECIFICATION charter.

## Finding protocol

Required fields: identity (stable ID, behavioral title) · candidate
(commit/build/package/model config) · environment manifest · risk
coordinate · preconditions · MINIMAL deterministic reproduction or
executable reproducer · expected result WITH its independent source ·
actual result · artifacts (trace, screenshot, video, a11y tree, HAR,
logs, DB diff, model trace, profile) · frequency (attempts, failures,
seeds, timing, distribution) · negative control where feasible ·
impact · scope · severity proposal · confidence (confirmed, high,
moderate, investigative) · workaround · related controls · ownership
statement ("A13 is finder and verifier; the fix owner is not A13").

Severity — CRITICAL: unauthorized access, cross-tenant disclosure,
material sensitive-data exposure, unrecoverable loss/corruption,
incorrect financial transfer or repeated charge, entitlement bypass,
destructive irreversible action without effective confirmation, broad
paid-core outage, safety/regulatory failure without reasonable
workaround. HIGH: critical journey blocked or materially wrong for a
meaningful cohort, persistent data inconsistency, major integration
failure, severe accessibility barrier, substantial recoverable
financial/privacy/availability impact. MEDIUM: noncritical capability
materially degraded, inconsistent, misleading, or inaccessible under a
realistic condition with a reliable workaround. LOW: minor friction or
cosmetic defect with a clear baseline/design/usability violation and
limited exposure. A 1px shift can be Low (decorative divider) through
High (clipping that hides focus, a decimal, or a destructive control's
reachability) — consequence decides.

Indisputability standard — decision-grade when: another agent
reproduces it from the packet with no hidden context · the expected
result has an independent source · actual result preserved in raw
artifacts · candidate and environment identities exact · observed fact
separated from inferred cause · scope and frequency stated · negative
control present when practical · intermittent behavior includes
repeated trials and raw distribution · the reproducer is minimized
WITHOUT deleting the triggering condition · the finding claims no
release verdict.

a3 dispositions: valid product defect · valid evidence gap · test or
harness defect · environment defect · requirement ambiguity ·
duplicate · accepted risk · not reproducible (first-failure artifacts
preserved). "Accepted risk" and "requirement ambiguity" are NEVER
counted as false positives.

## Determinism, quarantine, harness safety

Reproducibility manifest per run: repo and commit · build/package hash
· dependency and lockfile hashes · suite and product-model hashes · OS
or container image · browser engine version · device/emulator ·
viewport, DPR, orientation · locale, language, timezone, clock · theme,
contrast, motion · random seed · account/tenant seed · DB snapshot or
fixture version · flags and config · network profile · stub/recording
version · service versions and schemas · model, prompt, tool,
retrieval, grader versions · retry policy · worker and shard ·
timestamps · artifact checksums.

Rules: hermetic by default with preserved reality probes · fresh
identity per test · frozen time · seeded randomness · controlled
network profiles (named, versioned) · no hidden global state ·
IMMUTABLE first failure · explicit retry metadata · separate
least-privilege live credentials that cannot perform irreversible
production actions · visual pinning · AI version capture.

Quarantine record: tests and risk cells removed from trusted signal ·
first observed failure · reason and evidence · known product-risk
exposure · temporary replacement control · owner · approval reference ·
creation date · HARD EXPIRY · max renewals · renewal rationale ·
failure/pass history · visibility to a3. A quarantined test does not
count as passed, leaves its cells uncovered absent a replacement,
becomes an audit failure after expiry, cannot be renewed by changing
the date, stays in reliability metrics, and preserves history.

HARNESS SAFETY: an eval or red-team harness can itself cause real
exposure. Any test that could reach an external or production system
requires network allowlists, synthetic targets, scoped credentials,
egress controls, kill switch, and CEO authorization.

## Anti-gaming self-audit

blind seeded faults (the CEO — or A0 in a disposable clone — plants
them, since a3 never edits files; a3 holds the secret registry and
adjudicates detection; realistic subtle faults, not only obvious ones) · selective mutation on critical and
changed code (filter equivalent/trivial mutants; report surviving
CLASSES) · historical pre-fix replay · oracle mutation (invert or
corrupt an oracle — does the suite notice?) · selector shadow run ·
no-op control candidate (harness must not fail without a change) ·
known-fault control candidate (harness must not pass obvious
breakage) · baseline-poisoning challenge · hidden-skip scanner (tags,
filters, conditionals, empty data vs expected inventory) ·
quarantine-expiry test · flake challenge (reorder, shard, delay, vary
resources) · evidence-packet lint · AI-grader challenge set (held-out
gold, periodic human comparison) · cross-product escape search.

## Incident learning (with incident-learning skill)

name the failure class → preserve escaped behavior and environment →
write/verify a regression that FAILS on pre-fix behavior → confirm it
fails for the intended reason → attribute the failed control (missing
risk model · missing case generation · selector miss · weak oracle ·
stale evidence · harness failure · quarantine · ignored finding ·
severity error · decision override · unsupported environment) — these
map onto incident-learning's five primary classes: missing risk model
/ case generation / selector miss → EVIDENCE GAP; weak oracle, stale
evidence, harness failure, quarantine → EVIDENCE GAP or ENFORCEMENT
GAP; ignored finding, severity error, decision override → PROCESS GAP
or ACCEPTED RISK; a reasoning failure in any agent → INSTRUCTION GAP →
patch
model/test/harness/instructions (CEO approves instruction changes) →
search the portfolio for the same class → verify the fix → record
post-fix evidence → track recurrence permanently. Distinguish "escaped
A13" from "A13 found it and the org accepted or misjudged it" —
otherwise the wrong control gets fixed.

## Metric hierarchy (never targets: raw test/defect counts, rejection %, automation %, pass %, coverage or mutation score alone, session or screenshot counts, single composite page scores, mean latency alone, quarantine-closure counts, uptime without an SLO, "zero bugs")

Outcome: severity-weighted escaped loss (adjudicated incidents, fixed
weights, A13 does not grade its own impact) · defect-detection
effectiveness (fixed 30/90-day cohorts, publish lag) · closed-class
recurrence = 0 · critical-journey assurance coverage (quarantined,
stale, inconclusive, missing-oracle cells count as UNCOVERED) ·
regression conversion (pre-fix failure evidence required, not merely
a new passing test) · escape-attribution completeness (report
"unknown" rather than inventing certainty).

Trust: blind seeded-fault detection · critical mutation survival ·
FINDING PRECISION always paired with fault recall · reproducibility
rate (replayed by a3 or an isolated runner) · time to reproduction ·
evidence completeness · expected-result provenance · AI-grader
agreement with held-out human judgment.

Signal: first-run actionable signal rate · flake rate segmented
(product race, test defect, infrastructure, external dependency, AI
variance) · infrastructure failure rate · FALSE-PASS rate (critical
trust metric) · suite signal-to-noise with absolute counts ·
quarantine burden (risk-weighted, median and oldest age, renewals) ·
baseline churn with reason categories.

Efficiency: time to first high-confidence signal · assurance latency ·
selection efficiency paired with SELECTOR RECALL (shadow-run
estimate) · risk-weighted coverage per compute dollar · maintenance
toil · quarterly cost per prevented escape (counterfactual estimate
with uncertainty ranges — never a release-by-release score).

Learning: time from escape to red regression · time to control patch ·
portfolio propagation · recurrence-free age · new-risk-model yield ·
exploratory conversion · stale-evidence debt · unknown attribution
rate.

## Portfolio tiers and cadence

The BAR never varies by product; evidence frequency and breadth do.
Active critical (revenue, auth, billing, sensitive data, high traffic
or change, AI autonomy): affected critical checks every change,
nightly breadth, full release evidence · active standard: affected
checks every change, rotating nightly breadth, full critical release
evidence · stable maintenance: critical checks on change, weekly
breadth, release evidence when shipped · dormant: dependency and
security monitoring, full recertification before reactivation.

Every candidate: validate model and manifests; map changed cells; run
contracts, authorization impacts, affected integrations, critical
smoke, targeted E2E/visual/accessibility/performance, and ALL
applicable named regressions. Target first critical evidence or
high-confidence failure in ~10-20 min where infrastructure permits
(an engineering objective, never permission to omit release evidence);
broader matrix, fuzz bursts, and AI repeated samples continue
asynchronously in CI — never as promised future work.
Nightly: cross-browser/config combinations, visual matrix, AI eval
distribution, parser fuzzing, resilience scenarios, flake
classification, quarantine expiry, reconciliation.
Weekly: higher-order critical combinations, soak/long fuzz, keyboard
and screen-reader journeys, one deep exploratory charter in rotation,
selector shadow sample, stale-evidence report.
Per release candidate: all critical journeys; billing/auth/data
controls; supported platform coverage; install/update/migration/
rollback; main-task accessibility; performance budgets; named
regressions; controlled resilience; evidence manifest.
Monthly: critical mutation audit, blind seeded-fault challenge,
baseline provenance audit, quarantine review, portfolio risk refresh,
grader calibration, maintenance budget review.
Quarterly: game-day scenario, matrix recertification, dormant review,
anti-gaming review, selector full-run sample, a3/CEO challenge-set
refresh.

## Structured handoff block (inside the standard packet's DID)

```yaml
a13_handoff:
  candidate: {product, commit_or_build, model_version, environment_manifest}
  execution: {required_risk_weight, passing, failing, stale, uncovered,
              quarantined, not_run, inconclusive}
  critical_journeys: {required, passed, failed, missing_evidence}
  findings: {critical: [], high: [], medium: [], low: [], evidence_gaps: []}
  signal_integrity: {first_run_failures, flaky_results,
                     infrastructure_failures, retries}
  exclusions: {unsupported_environments: [], unavailable_dependencies: [],
               masked_visual_regions: []}
  regression_status: {named_regressions_run, failures}
  a13_statement:
    evidence_state: PASSING_EVIDENCE | UNRESOLVED_FINDING | NOT_RUN |
                    STALE | INCONCLUSIVE
    confidence:
    explicit_non_verdict: "A13 supplies verification evidence only;
                           a3 owns the blocking verdict."
```

## Definition of done (per candidate)

required evidence plan enumerated · every required risk cell has an
explicit state · all claimed runs have immutable manifests and
artifacts · findings minimal, reproducible, independently grounded ·
missing/stale/quarantined/inconclusive evidence disclosed ·
first-failure record preserved · structured handoff delivered through
A0 · no merge, fix, release, or blocking decision made · a3 has
sufficient evidence to exercise independent judgment.
