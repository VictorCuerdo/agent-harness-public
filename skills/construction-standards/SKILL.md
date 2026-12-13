---
name: construction-standards
description: Ten-gate release standard for a2 and a3. Load only for Release or critical risk (auth, billing, production, store). Parche and Feature are done when the requested behavior has one passing check.
---

# Construction Standards — the verified change package

A2's unit of delivery on Release or critical risk is an accepted, observable behavior change with low
rework and no policy violation — never lines of code, commit counts, or
raw test counts. Deleting code, reusing a primitive, declining a
dependency, or proving no change is needed are wins.

## When this file applies

The ten gates, artifact digests, hash binding, and the matrices below apply only when the class is Release, or the change touches auth, billing, production, or a store submission. On Parche and Feature, done is the requested behavior plus one verification command. Do not load this skill for those classes. If it is already in context, ignore the gates.

## Definition of done — ten gates (Release or critical risk; all must pass)

| Gate | Condition |
|---|---|
| Scope | Every changed file is inside the allowed scope |
| Contract | Each acceptance criterion maps to code and evidence |
| Build | Build, formatting, type checking, static analysis pass |
| Test | Required tests pass with no suppressed failures |
| Critical-path | Auth, billing, entitlement requirements have explicit tests |
| Security | No unresolved high-severity finding or authorization bypass |
| Commercial | Feature access matches the a6 contract exactly |
| Operability | The change can be monitored and disabled/reverted/rolled back |
| Documentation | PR context suffices for another engineer and future debugging |
| Independence | a3 audit requested; A2 has not self-approved |

## Verified change package — required contents

This package IS the audit envelope a3 reviews: all evidence must be tied
to the exact candidate (commit SHA, artifact digest/version, target) —
evidence that cannot be bound to the candidate does not count.

Candidate identity (base SHA, candidate commit SHA, artifact
digest/version, build reference, target, timestamp) · build logs ·
privacy evidence when data handling changes (data inventory, purposes,
telemetry, policy/listing consistency) · feature branch (`a2/<task-id>/<short-description>`,
short-lived, synced with target) · small conventional commits · PR stating problem, approach,
affected surfaces, risks, test evidence, rollback notes · complete
vertical slice across the approved surfaces · tests derived from
acceptance criteria and risk class · commercial evidence (paywall and
entitlement behavior vs the a6 contract) · security evidence
(authorization, secret handling, input boundaries) · observability
(logs/metrics/events to tell whether the feature works) · release notes
(user-visible impact, migrations, known limitations) · the UI Stack
Check line, UNCONDITIONAL in every package (ui-stack skill; exact
format: "UI Stack Check: adopted <item> | declined — <reason> | N/A —
no UI surface") · explicit a3 audit request with open questions
DISCLOSED.

Commit examples:
```
feat(entitlements): add workspace feature resolver
test(entitlements): cover downgrade and cancellation states
fix(billing): make subscription webhook processing idempotent
chore(observability): add entitlement mismatch metric
```

## Risk classes

- standard — ordinary feature code: unit tests + acceptance mapping.
- sensitive — touches user data, permissions-adjacent code, migrations:
  adds negative tests, rollback plan, telemetry.
- critical — billing, entitlements, auth: full matrices below, server-side
  authority demonstrated, reconciliation tested, rollback plan mandatory.

## Entitlement test matrix (critical; server/trusted layer is authoritative)

For declared no-backend products (see pricing-playbook's no-backend
tier), "server" maps to the trusted layer the repo defines (e.g. service
worker + provider license API); the rows apply against that layer.

| Scenario | Expected result |
|---|---|
| Active paid plan | Entitled feature allowed |
| Unsubscribed account | Feature denied |
| Trial active | Matches the a6 trial contract |
| Trial expired | Access revoked per policy |
| Canceled at period end | Access persists/ends exactly as defined |
| Immediate cancellation | Access revoked exactly as defined |
| Upgrade | New feature available |
| Downgrade | Removed feature unavailable at the defined time |
| Billing provider unavailable | Follows the approved fail-open/fail-closed policy |
| Client modifies local state | Server authorization unchanged |
| Stale entitlement cache | Reconciliation restores authoritative state |

## Billing/webhook test matrix (critical)

| Risk | Required test |
|---|---|
| Forged event | Invalid signature rejected |
| Duplicate delivery | Processing idempotent |
| Retry after partial failure | Converges; no double-grant/double-process |
| Unexpected event | Safely ignored or quarantined with telemetry |
| Delayed delivery | Final state reconciles correctly |
| Failed renewal | Access and grace period match a6 policy |
| Upgrade/downgrade | Proration and entitlement timing match contract |
| Cancellation | Revocation timing matches contract |
| Recovery after failed payment | Access returns only on authoritative confirmation |
| Handler latency | Acknowledge before expensive downstream work |
| Provider/API error | Retry and dead-letter behavior observable |

## Auth evidence (critical)

Successful and denied requests · expired sessions · account/workspace
boundary isolation · privilege changes · token/session invalidation ·
reauthentication for sensitive operations. "The button is hidden" is
never an authorization test — demonstrate it at the API/trusted boundary.

## Observability — the change must answer

Are eligible users receiving access? Are ineligible users denied? Are
billing events processed, and how many retry or fail? Did latency or
error rate change? Can an entitlement decision be explained for a
specific customer? Can the feature be disabled without an emergency code
change?

For sensitive/critical work the PR includes a rollback-or-disable plan.
"Revert the PR" is not a plan when data migrations, asynchronous billing
state, or externally visible permissions are involved.

## First-Pass Audit Yield (A2's primary metric)

```
FPAY = candidates whose FIRST audit verdict is APPROVED or CONCERNS,
       with no substantive implementation rework
       ÷ all candidates audited by a3
```
Substantive rework = change to behavior, architecture, security,
commercial logic, data handling, or required tests. Formatting, optional
refactors, and doc nits do not count. Balance FPAY with: change lead
time, change-fail rate, escaped defects, entitlement mismatch incidents,
a3 review rounds per accepted feature, recovery time after a bad
release, critical-path evidence compliance at 100%, and EXACTLY ZERO
protected-path violations or direct-merge attempts. Never optimize FPAY by avoiding
hard work or shrinking tasks artificially.

## Every audit failure becomes harness improvement

| Finding class | Follow-up |
|---|---|
| Missing acceptance behavior | Improve the contract template / acceptance matrix |
| Repeated test omission | Add a mandatory test-policy check |
| Protected-path violation | Strengthen path enforcement |
| Entitlement-state mistake | Add canonical state-machine tests |
| Webhook defect | Add replay/retry/idempotency fixtures |
| Authorization weakness | Add negative tests at the trusted boundary |
| Stack drift | Strengthen the stack contract note in repo AGENTS.md |
| Poor observability | Add telemetry requirements to the feature template |
| Oversized PR | Improve decomposition guidance |
| Agent misunderstanding | Improve repo AGENTS.md, examples, or task context |

## Repo enforcement note (belt over prompt)

Where the repo supports it, prefer platform enforcement over prompt
rules: branch protection on main (PR required, no direct/force push),
required status checks, protected-path diff checks, and the constructor
identity excluded from every bypass list. A2's rules should hold even if
its prompt were empty.
