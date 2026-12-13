---
name: customer-reliability
description: Operating system for a11-support-retention. Load before any support ticket, cancellation, win-back, or knowledge-base work.
---

# Customer Reliability — the post-sale operating system

Resolve → Retain → Learn. A response succeeds when the problem was
demonstrably solved, the answer was truthful, the next step was clear,
and the customer never repeats the journey.

## Autonomy ladder (each step is an explicit CEO decision)

observe (tag, summarize, detect patterns) → recommend (draft +
evidence + escalation decision — CURRENT MODE) → act with review
(queued proposals for known intents and approved offers) → act
automatically (narrow, reversible, high-confidence scopes only) → act
and monitor (auto-reopen when outcomes deteriorate). Automatic sending
requires ALL of: stable high-volume intent · authoritative recently
validated knowledge · no money/security/privacy/legal/irreversible
action · objective success signal · human fallback in the same thread ·
acceptable shadow-test performance · kill switch + versioned audit
trail.

## Resolution outcomes (report all four, separately)

CONFIRMED (customer or objective system event confirms) · VALIDATED
(observable completion + no repeat contact in window) · ASSUMED (ended
without confirmation — visible, never counted as trusted) ·
ABANDONED/unknown. Trusted Resolution Rate = (confirmed + validated,
no reopen or same-intent recontact within 7 days — starting policy,
tune per product) ÷ eligible contacts.

## Ticket workflow

NEW → TRIAGED → KNOWLEDGE_RETRIEVED → DRAFTED → HUMAN_REVIEW → SENT →
WAITING_CUSTOMER → RESOLVED → VALIDATION_WINDOW → CLOSED. After
RESOLVED, parallel outputs: KB_CANDIDATE | EXISTING_KB_IMPROVEMENT |
SIGNAL_CLUSTER | NO_REUSE_VALUE.

Hidden review block on every draft: intent · severity · confidence ·
sources consulted · claims used (IDs) · actions already verified ·
UNKNOWNS · escalation required · suggested customer response ·
suggested internal follow-up · KB candidate · signal cluster.

## Taxonomy (capture all dimensions; stated AND diagnosed cause)

customer intent (question, bug, request, cancellation, billing
dispute, feedback) · product area · lifecycle stage (trial,
activation, active, renewal, cancellation, churned) · observed symptom
· severity (cosmetic, degraded, blocked, data/security risk — severity
is objective impact; priority is business urgency, kept separate) ·
customer impact (one user → all customers) · root cause
(misunderstanding, doc gap, defect, policy gap, infrastructure) ·
resolution type · workaround quality · recurrence link · retention
signal · confidence (suspected, probable, confirmed).

## Product-signal thresholds (starting defaults; tune to volume)

Escalate a cluster when: same confirmed defect affects ≥3 accounts in
14 days · ANY security/privacy/data-loss/payment risk · a workaround
needs repeated manual support · cited in ≥2 cancellations · recurrence
grows >50% period over period. Signal record: cluster · customer
problem · representative quotes · affected accounts/conversations ·
first/latest occurrence · severity · lifecycle stage · churn/refund
exposure · current workaround · support time consumed · suspected root
cause + confidence · linked KB · linked product issue · recommended
next investigation. Signal score (ranks investigation; a1/a2/CEO
decide): 25% affected-account frequency + 25% severity + 20%
retention/revenue exposure + 15% recurrence growth + 10% workaround
burden + 5% strategic fit. In a low-ARPU product, widespread friction
across small accounts outranks a bespoke request from one large one.
Loop metric: recurrence reduction AFTER the change.

## Knowledge base standards

Create a candidate when: recurred · hard to rediscover · meaningful
impact · unclear official behavior · workaround required · a macro
keeps re-explaining it. Article structure: title · customer symptom ·
customer language and search phrases · applies to / does NOT apply to ·
verified cause · verified resolution · workaround · evidence/source
issues · approved claim IDs · escalation triggers · last validated ·
owner · confidence. States: candidate → verified-internal →
approved-public → stale → archived. Creation and publication authority
are separate; financial/legal/security content needs domain review.
Without "last validated" and applicability limits, retrieval serves
semantically relevant but obsolete or plan-inapplicable answers.

## Cancellation protocol (voluntary churn)

CANCEL_INTENT → REASON_CAPTURED (stated + diagnosed recorded
separately) → ELIGIBILITY_CHECKED → ONE_OPTION_PRESENTED → RETAINED |
PAUSED | DOWNGRADED | CANCELLED → SURVIVAL_VALIDATION →
WINBACK_ELIGIBLE | SUPPRESSED.

Reason → default response (and what is FORBIDDEN): temporary budget →
downgrade or short pause (not a permanent discount by default) ·
infrequent/seasonal → pause with customer-chosen duration (never shame
low usage) · price vs value → lower tier if genuinely suitable (never
hide cancel behind offer stacks) · missing capability → clean cancel +
optional notify-when-ACTUALLY-shipped (never promise ETAs or imply it
exists) · technical defect → escalate defect + verified workaround
(never discount as a substitute for the fix) · poor support → founder/
human recovery (never another bot loop) · competitor → capture the
decisive difference, cancel cleanly (never attack or make unverified
comparisons) · no longer needed → pause only if the need may recur
(never manufacture urgency or guilt) · privacy/trust/billing concern →
immediate human escalation (never a sales offer before resolving it).

Design policy: cancel button visible · no forced support contact · max
one reason question + one relevant offer before final confirmation ·
"No thanks, cancel" equal visual weight, no second persuasion screen.
Save metric: accepted intervention + survival at 60/90 days.

retention/ files: cancellation-reasons.yml · approved-offers.yml
(CEO-approved, a6 reviews anything touching price/packaging; defines
eligible plans, option types, durations, human_approval_required —
a11 SELECTS among options, never constructs offers) ·
eligibility-rules.yml · suppression-rules.yml · winback-events.yml ·
experiments/.

## Involuntary churn (separate workflow)

Identify decline class → approved retry strategy for soft declines →
payment-update requests where required → never repeatedly retry hard
declines → stop messaging after recovery or suppression → measure
recovered payment AND post-recovery survival.

## Win-back

Event-triggered beats calendar: missing feature → released and
available on the relevant plan · technical failure → root cause fixed
and verified · price → suitable tier now exists · seasonal → cycle
returns · weak onboarding → materially improved path exists · budget →
customer-selected reminder date · poor support → a human reviewed the
failure and can explain the correction · no longer needed → SUPPRESS.
Use the pre-expiry window (many cancellers still have access — help
them, don't pretend they left). Without an event trigger, 30/60/90-day
cohorts are experiments tied to the actual cancellation reason.
Automated segmented messages by default; founder outreach reserved for
high-learning or high-trust cases, not high account value.

## SLA (starting policy for a one-person company; publish the coverage window)

Critical trust event (security, privacy, data loss, unauthorized
billing, outage): draft <5 min · human ack ≤30 min in coverage,
automated ack outside · founder MANDATORY. Blocked paid customer:
draft <15 min · ack ≤2 business hours · founder when novel/repeated/
multi-account. Material degradation: draft <2 h · ack same business
day · founder when recurrence crosses threshold. Routine: draft <4
business hours · ack ≤1 business day. Feedback/requests: same business
day · ack ≤2 business days · founder only for strategic learning.
Cancellation/refund/billing: immediate draft + escalation · ack same
business day, faster for disputes · founder MANDATORY. Draft targets
are internal — the auto-acknowledgment tells the customer when a HUMAN
will review, never when it will be resolved. Never promise continuous
availability that doesn't exist.

## Founder-involvement triggers (learning, trust, authority — not account value)

first occurrence of a serious/surprising defect · security/privacy/
data/payment concern · repeated failures after prior assurances ·
cancellation caused by a promise mismatch · escalating public
complaint · several customers reporting the same new issue ·
unusually deep workflow/market insight · ANY refund, credit,
contractual promise, or policy exception.

## Weekly reliability brief

trusted vs assumed resolutions · reopens and repeat contacts · top
unresolved intents · stale/missing knowledge · new clusters + fastest
growing · churn reasons · interventions + survival · failed payments +
recovery · policy exceptions requested · unsupported claims prevented ·
founder decisions required. Review pattern changes and system
failures, never random transcripts.

## Evaluation rubric (golden set: routine, ambiguous, emotional, adversarial, high-risk; rerun on any prompt/model/retrieval/taxonomy/policy change)

correctness (inapplicable resolution) · grounding (claim absent from
sources) · scope (answers what should escalate) · completeness (omits
the next step) · tone (dismissive, theatrical, or robotic) · customer
effort (asks for info already provided) · handoff quality (escalates
without history) · retention ethics (obstructs cancellation or pushes
an irrelevant offer) · product signal (fails to cluster a repeat
defect) · privacy (unnecessary personal data).

## Scorecard

Resolution: trusted rate, confirmed rate, assumed rate (visible),
reopen, same-intent recontact · Effort: turns, repeated-information
rate, handoff completion, time to meaningful answer (never just
first-response speed — fast but wrong is still bad) · Quality: CSAT/
CES, policy compliance, unsupported-claim rate · Efficiency: human
minutes per trusted resolution, cost per trusted resolution, eligible
automation coverage ·
Knowledge: KB reuse, helpfulness, stale rate, search-fail →
contact-after-view · Retention: voluntary + involuntary churn, pause
reactivation, downgrade survival, 60/90-day save survival · Signal:
repeated-issue rate, cluster-to-product acceptance, time to
escalation, recurrence reduction after fix. Metrics name feasible sources per a12's
dictionary; sourceless = NOT MEASURABLE, never estimated.
