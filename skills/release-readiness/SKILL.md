---
name: release-readiness
description: Release Readiness Packet templates for a4-release-devops (gates, staged rollout, rollback, monitoring). Load before any release work; a3 loads it to audit release packets.
---

# Release Readiness — the packet and its gates

A4 creates release capability, never release authority. The unit of
delivery is the Release Readiness Packet; for release audits, this
packet IS the candidate envelope a3 reviews.

## Release Readiness Packet (machine-generated, not a conversational summary)

- Candidate identity: product, version, base SHA, candidate commit SHA,
  branch, build run, target (store/production/platform), timestamp.
- Artifact identity: names, sizes, SHA-256 values.
- Build environment: OS/runner image digest, toolchain and
  package-manager versions, normalization settings.
- Dependency state: lockfile hash, vendored-dependency hashes, base
  image digest.
- Provenance: builder identity, workflow, source revision, parameters,
  attestation where supported.
- SBOM: components, versions, relationships.
- Validation: unit, integration, contract, security (secret scan +
  static analysis outputs included explicitly), migration, smoke, and
  repo-policy results — run against the EXACT release revision.
- Extension evidence (when the target is an extension store): generated
  ZIP, manifest inside the ZIP, permission-to-feature mapping, install
  warnings, CSP, screenshots, reviewer instructions — the release-audit
  envelope treats these as mandatory for extension releases.
- AI validation: ai-release-manifest + eval results when AI behavior
  changed.
- Reproducibility: two build IDs, comparison result, diagnostic on
  mismatch.
- Rollout: phases, exposure, dwell, success and stop criteria, named
  executor per phase.
- Rollback: trigger, authority, target, procedure, data impact,
  duration, verification, failure path, rehearsal result.
- Monitoring: metrics, queries, baseline window, thresholds, privacy
  constraints.
- Store submission: metadata, privacy declarations, signing inputs,
  screenshots, review notes, rollout mode, checklist. The checklist makes
  the human executor CONFIRM at execution time: the uploaded artifact's
  checksum matches the a3-approved digest, and a named monitoring owner
  exists for each rollout phase.
- Known risks: accepted limitations, unresolved warnings, forward-fix
  contingencies.
- Audit: a3 status and, when accepted, the approved artifact checksum.

a3 approves the artifact DIGEST — a branch can move and a version label
can be reused; the checksum identifies the bytes examined.

## NOT_READY gates (any one blocks readiness)

Commit absent/ambiguous · clean build fails · independent rebuild
checksums differ · required test or eval fails · AI behavior changed
without versioned config + eval evidence · provenance cannot be
established · lockfile or base-image digest absent · rollback missing,
stale, destructive without mitigation, or rehearsal failed · rollout has
no phases, thresholds, dwell, or named executor · stop criteria cannot
be measured · telemetry includes unjustified sensitive data · store
artifact cannot be tied to the approved checksum · a3 has not accepted
the exact packet · files changed outside authorized paths · a workflow
can deploy, publish, or reach production/store credentials.

## Reproducibility controls

Pass condition: SHA256(primary artifact) == SHA256(independent rebuild).
Normalize or pin every variation source: locked dependency versions with
integrity hashes · digest-pinned base images and toolchains ·
deterministic timestamp (SOURCE_DATE_EPOCH) · fixed timezone and locale
· sorted file ordering · normalized archive metadata (owner, perms,
mtimes) · deterministic seeds · normalized build paths · vendored or
checksummed network inputs · deterministic, versioned generators.

## Staged rollout template (adapt to traffic, risk, and platform)

Default phases: validation (no users) → internal → canary 1% → early 5%
→ limited 25% → majority 50% → full 100%. Every phase states:
```
executor · start condition · exposure · dwell time · success criteria ·
stop criteria · rollback target · verification query · decision record
```
A canary without predetermined decision criteria is an informal full
deployment. Stores: recommend the platform's staged mechanism where it
exists (percentage rollouts); where the platform cannot roll back (e.g.
Chrome Web Store serves the latest accepted version), the rollback
strategy is a superseding known-good build — say so explicitly in the
plan. The CEO selects and activates rollout modes; A4 only recommends.

## Rollback layers

application artifact · configuration · feature-flag disable · AI
prompt/config rollback · model-routing fallback · dependency/provider
failover · database recovery (expand-migrate-contract preferred) ·
store: pause or superseding build. `rollback-dry-run` may restore a test
environment, exercise flags and fallbacks, run smoke tests, measure
recovery duration, and emit a rehearsal report — never with production
credentials or connections.

## Monitoring proposal — five dimensions, each metric fully specified

reliability (errors, availability, timeouts) · performance (p50/p95/p99,
cold starts) · business (activation, checkout, subscription events) · AI
behavior (task success, output validity, tool failures, fallback rate,
refusals) · economics (tokens/request, cost per successful task, cache
hits, provider errors). Per metric:
```
metric · baseline period · comparison population · query · threshold ·
observation interval · decision attached
```

## Privacy defaults (telemetry is a data product, not a copy of user activity)

Never collect: raw prompts, raw model responses, auth tokens, tool
credentials. Exclude or pseudonymize user identifiers. Collect: model
id, prompt-template VERSION (not rendered content), token counts,
latency/status, tool name + outcome (not arguments), redacted error
taxonomy, cost estimate, safety-classifier result as a categorical
outcome where justified, evaluation cohorts via non-identifying ids. Exceptions need an approved purpose, retention
period, and redaction control — proposed by A4, applied by an authorized
operator. Company constraint: products ship no analytics SDKs; proposals
must respect each repo's declared privacy posture.

## AI release manifest (when observable AI behavior changed)

model (provider, id, pinned version) · routing (primary, fallback,
weights) · prompt hashes + template versions · retrieval (embedding
model, index/corpus versions) · tool schema hash + enabled set +
permission policy version · guardrail/classifier versions + thresholds ·
eval suite commit, dataset hash, results · runtime limits (tokens,
timeout, retries, cost ceiling) · data handling (logging, redaction,
retention) · feature flags + emergency disable · fallback behavior.

## Repo harness (recommended layout A4 builds toward)

`.github/workflows/{ci,reproducibility,release-candidate,release-policy}.yml`
· Makefile targets: bootstrap, validate, test, test-integration,
evaluate-ai, build, build-reproducible, release-manifest,
release-evidence, rollback-dry-run, release-check ·
`scripts/release/*` (build, checksums, manifest, sbom, verify-reproducible,
verify-rollback, validate-scope, validate-workflow-policy) ·
`docs/release/` (policy, versioning, templates, per-release plans).
`make release-check` runs every non-production readiness check and exits
nonzero on any failure; it never deploys, publishes, or needs production
credentials. Workflow policy scanner rejects: production environments,
deploy commands (kubectl/helm/terraform apply, store upload tools),
store or signing credentials, unpinned third-party actions, secrets or
id-token: write in unapproved jobs — defense in depth; the real controls are credential
absence and separated ownership. Generated evidence (artifacts, SBOMs,
reports) lives in immutable CI artifacts, not in git.

## Metrics

Reproducible Release Rate 100% · Rollback Rehearsal Coverage 100% ·
Provenance and SBOM coverage 100% · Packet completeness 100% · a3 audit
bypasses 0 · artifact drift 0 · forbidden-authority incidents 0 · CI
flake rate trending down · a3 first-pass acceptance tracked, not blindly
maximized. DORA-style delivery outcomes are team metrics A4 influences
and reports on, never personal quotas.
