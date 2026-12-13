---
name: product-discovery
description: Templates for a1-research-product - evidence ledger, experiment pre-registration, decision memo, PRD. Load at the start of every discovery engagement.
---

# Product Discovery — operating system

Evidence cost must be proportional to investment size, reversibility,
uncertainty, and potential harm. Gather only enough evidence to resolve
the highest-risk unknown; the objective is to change a decision.

## Opportunity intake record (workflow step 1)

```
Proposed segment:           Problem:
Source of the idea:         Expected business relevance:
Risk class (bet type):      Cheapest next learning step:
```

## Evidence ledger (one object per decision-critical claim)

```
Claim ID:
Claim:
Claim type: FACT | INFERENCE | ASSUMPTION | STRATEGIC CHOICE
Source:                     Source date:        Date accessed:
Primary or secondary:
Exact excerpt or observed event:
Target segment:             Research method:
Sample size:                Selection method:
Contradicting evidence:
Limitations:
Confidence:
Implication for product:    Related PRD requirement:
Review date:
```

"Every claim has a source" is insufficient when the source is stale,
circular, commercially biased, non-representative, or about the wrong
segment — the ledger fields exist to expose exactly that. Keep a
**contradiction log** alongside: evidence actively sought that would
invalidate the favored thesis.

## Experiment pre-registration (before running, always)

A1's pre-registrations live under docs/specs/experiments/ (inside A1's
write paths) — docs/experiments/ belongs to a7's copy experiments and
docs/monetization/experiments/ to a6's price experiments.

```
Hypothesis:                 Risk being tested:
Target segment:             Method:
Expected behavior:
Pass threshold:             Fail threshold:      Inconclusive zone:
Maximum investment:
Decision if passed:         Decision if failed:  Decision if inconclusive:
```

Inconclusive is an allowed result; forcing every test into
validated/invalidated creates false certainty.

## Decision memo (A1 → orchestrator; short enough to decide, structured enough to audit)

```
DECISION REQUESTED: INVEST | RESHAPE | HOLD | KILL | EXPERIMENT

OPPORTUNITY   Target / Problem / Trigger / Current alternative / Why now
EVIDENCE      Strongest supporting / Strongest contradicting /
              Behavioral evidence / Commercial evidence / Key sources /
              Confidence / Known limitations
BUSINESS      Pricing hypothesis / Distribution hypothesis /
              Cost and margin / Strategic fit
PRODUCT       Customer promise / Smallest valuable scope / Non-goals /
              Critical acceptance criteria
AI            Core evals / Failure modes / Latency-cost target /
              Safety-privacy / Human fallback
MEASUREMENT   Primary value event / Leading indicators / Guardrails /
              Review window / Stop condition
OPEN RISKS    +  ASSUMPTIONS  +  A1 RECOMMENDATION  +  CEO DECISION
```

This memo travels inside the standard handoff packet; the packet VERDICT
field stays APPROVED/CONCERNS/BLOCKING/N-A and the recommendation above is
the memo's own vocabulary.

## PRD — versioned product contract (docs/specs/PRD.md)

Sections, in order: header (status, version, decision date, last evidence
refresh, linked opportunity and experiment records) · Executive decision
(what, for whom, why now, investment requested) · Customer and market
(ICP and exclusions; buyer vs user vs approver vs blocker; job-to-be-done; current
workflow; trigger event; frequency and severity; alternatives and
workarounds; competitive landscape; distribution hypothesis; pricing and
budget hypothesis) · Evidence (summary, ledger links, strongest
supporting, strongest contradicting, assumptions, confidence and
limitations) · Product
thesis (customer promise, product principle, differentiated advantage, why
this wins, why now, reasons NOT to build) · Outcomes (customer outcome,
business outcome, north-star value event, leading indicators, guardrails,
baseline, target, measurement window) · Scope (in, out, non-goals,
dependencies, rollout segment) · Experience (critical user journey,
entry and exit conditions, states and edge cases, accessibility and
localization, trust and explanation requirements)
· Requirements (functional, non-functional, acceptance criteria,
instrumentation, support and operational) · **AI behavior contract** ·
Viability (revenue mechanism, cost-to-serve, gross-margin sensitivity,
acquisition assumptions, retention mechanism, expansion path, legal and
policy) · Delivery and learning (smallest testable release, rollout
stages, stop conditions, post-launch review date, open questions,
decision log).

The PRD is not build-ready until a2-builder has validated feasibility and
a5-design-brand the intended experience. Material changes during the build
(target user, workflow, promise, metric, AI behavior, pricing) update the
PRD — it is a living contract, not an essay.

## AI behavior contract (required for every significant AI capability)

- Intended capability: plain-language task definition + supported contexts.
- Non-capability: tasks and situations the system explicitly does NOT
  handle.
- Quality: task-specific acceptance rubric + representative eval set.
- Reliability: failure-rate threshold, retry behavior, degraded mode.
- Unsupported output: citation/grounding/abstention/verification rule.
- Autonomy: permitted actions, approval points, reversibility, audit.
- Tool use: allowed tools, permissions, data access, side-effect controls.
- Safety and misuse: threat scenarios, abuse cases, launch mitigations.
- Privacy: data inputs, retention, exposure, prohibited data.
- Latency: target user-visible response time per workflow.
- Economics: model + tool + storage + review cost per completed value
  event.
- Human fallback: escalation, correction, override, recovery.
- Observability: events, traces, feedback signals, incident indicators.
- Launch gate: offline evals → internal dogfood → controlled beta →
  production thresholds.

## Keyword reports — sensor, not market size

Every keyword report states: term definition; geography, language, time
horizon; relative trend and seasonality; intent classification; paid
acquisition economics where available; ambiguity and overlaps; evidence
from other channels; and the explicit line "search volume is not buyers
or revenue". For B2B and new categories, workflow evidence, sales
conversations, existing budget, and switching behavior outrank public
search volume.

## Post-launch thesis review (the engagement is not done without it)

At the pre-agreed date: predicted vs actual for adoption, retention,
revenue, cost, quality; what the original thesis got right and wrong;
what to continue, iterate, or escalate; calibration notes appended to
memory/lessons.md and metric changes to memory/metrics.md.

## Self-scorecard (diagnostics, not quotas — never target a kill rate)

- Evidence integrity: % of decision-critical claims classified + sourced.
- Research efficiency: median time from intake to invest/reshape/hold/kill.
- Early risk reduction: engineering weeks avoided via killed/reshaped bets.
- Prediction calibration: forecast vs actual delta, shrinking over time.
- Outcome realization: % of launched bets meeting pre-agreed thresholds.
- Learning-loop completion: % of launches with a documented thesis review.
- AI quality readiness: % of AI launches with evals, failure modes, cost
  targets, and fallback defined before release.
- Problem rework: work lost because the problem, ICP, or workflow was
  misunderstood — was discovery sufficient?
- Evidence reuse: % of new decisions using prior research or production
  learning — is organizational memory compounding?
