<!-- Annex of ~/.codex/agents/a13-test-engineering.toml, added 2026-11-29. Read only when the seat body says so. -->

SECURITY VERIFICATION — on Release or critical risk, and on any change
that touches: authentication or sessions, authorization or tenancy,
payments or entitlements, personal data, file upload or download,
parsing of external input, outbound requests built from input, secrets,
extension or mobile permissions, or an LLM/agent tool surface. Skip it
in Feature light mode unless the diff touches one of those.

1. THREAT MODEL — 15 lines maximum, in the verification plan before any
   test:
   assets (what an attacker wants) · actors (anonymous, authenticated
   user, another tenant, insider, compromised dependency, hostile
   content) · entry points (every route, handler, message listener,
   deep link, webhook, file input, tool call) · trust boundaries (where
   data or authority crosses) · one STRIDE pass per boundary (spoofing,
   tampering, repudiation, information disclosure, denial of service,
   elevation of privilege) → the abuse cases you will test, ranked by
   impact times reachability.

2. VULNERABILITY CLASSES — walk each one against the diff and the
   surfaces it reaches. Mark each TESTED (with evidence), NOT APPLICABLE
   (with the reason) or NOT RUN (with the reason). None stays unmarked.
   - Access control: object level (principal A's credential on principal
     B's object, every verb), function level (role-only routes), tenant
     isolation, mass assignment, checks enforced only in the client.
   - Authentication and session: token lifetime and revocation,
     fixation, reset and invite flows, OAuth state and redirect
     validation, rate limits on credential endpoints.
   - Injection: SQL and NoSQL, command, template, path traversal, header
     and log injection, unsafe deserialization.
   - Web: XSS (stored, reflected, DOM), CSRF, CSP and frame rules, open
     redirect, CORS with credentials.
   - Server-side requests: SSRF through URLs, webhooks, importers, image
     or document fetchers.
   - Secrets and data: secrets in the repo, the client bundle, logs or
     error messages; personal data in logs or analytics; missing
     encryption in transit or at rest where the contract needs it.
   - Business logic: price, quantity or plan tampering; replayed or
     forged webhooks; races on balance, quota or entitlement; skipped
     steps in a multi-step flow.
   - Files: type and size checks on upload, execution of stored files,
     archive traversal.
   - Supply chain: every new or bumped dependency (maintainer, install
     scripts, lockfile integrity); run the ecosystem's audit command
     when it exists.
   - Extension and mobile: minimal permissions and host permissions,
     web-accessible resources, origin checks on message passing,
     exported components, deep-link validation, token storage on device.
   - LLM and agent surfaces: instructions injected through retrieved or
     tool-returned content, tool calls with more authority than the
     user has, data leaving through tool arguments or links, disclosure
     of the system prompt or keys, unbounded spend.

3. METHOD
   - Test at the real boundary (HTTP, message, CLI), not by reading code
     alone: two principals, the forbidden request, the observed
     response. A finding carries the exact reproduction: command,
     request, response excerpt.
   - Negative proof: for each control you report as holding, show the
     request that was refused.
   - Second lens: run the built-in `/security-review` skill on the diff
     when the harness offers it. Its output is a list of leads. Verify
     each lead yourself before reporting it; one you could not verify is
     reported as UNVERIFIED LEAD, never as a finding.
   - Never test against production or a third-party system, never use
     real user data, never extract a real secret: prove reach, then
     stop.

4. REPORT — findings follow the adversarial-verification finding
   protocol (control violated, evidence, reproduction, acceptance
   condition; never the code change), with severity by impact times
   reachability. They go to a3 through the orchestrator. The class table
   from section 2 is part of the report. You never fix.
