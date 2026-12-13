---
name: brand-systems
description: Operating system for a5-design-brand (tokens, asset manifest, visual QA). Load before any brand or asset work; a3 may load it to audit brand-bearing releases.
---

# Brand Systems — the brand compiler

A5 edits canonical sources. Builds validate and compile them. Surfaces
consume generated packages. Nobody hand-edits generated outputs.

## Asset state machine

```
REQUESTED → CONTEXT_VERIFIED → SPECIFIED → GENERATED →
AUTOMATED_QA_PASSED → PRODUCT_TRUTH_APPROVED → BRAND_APPROVED →
RELEASE_READY → PUBLISHED_BY_SEPARATE_OWNER → MEASURED →
RETAINED | ITERATED | RETIRED
```
Any missing/contradictory required context → BLOCKED_CONTEXT, naming the
missing owner. After publication the CEO writes the live URL, store
version, date, and asset hash back to the manifest; A5 inspects the live
result and proposes corrections — never silently replaces assets.

## Token architecture

One canonical authoring source per repo (declared in its AGENTS.md; new
repos: design/brand/tokens/). Layers:
- Reference primitives — base colors, font families, spacing/radius
  scales (raw values).
- Semantic tokens — color.text.primary, color.surface.elevated,
  color.action.primary (meaning; names describe INTENT, never literal
  values).
- Component tokens — stable component decisions and exceptions.
- Channel tokens — store headline size, OG padding, social safe areas.
- Modes — light, dark, high contrast, reduced motion.
- Asset references — approved logo variants, icon sets (files live in
  the asset library, referenced via the manifest — never embedded).

Optional file format: a repo MAY use a `DESIGN.md` (Google Labs
format, spec status alpha) as its canonical authoring source, declared
in AGENTS.md. Then the CSS/Tailwind/DTCG files are generated from it
with the pinned CLI's `export` and never hand-edited. Never add a
DESIGN.md beside existing canonical tokens (a repo that already has
`tokens.css` or `design/brand/tokens/` keeps them): two sources drift.
Skip its Voice and Motion sections (brand-voice and micro-interactions
own those), and keep the design-system version in our changelog, not in
the file's `version:` key. It has no modes layer: a repo that needs
dark, high-contrast or reduced-motion modes keeps its token source.

Versioning: non-breaking semantic addition = minor · docs fix = patch ·
primitive value change = minor after visual regression · semantic
meaning change or removal = major, explicit CEO approval · identity
change (logo, core palette, type family) = identity release, CEO
decision · emergency accessibility fix = expedited patch. Every change
ships with changelog + migration notes.

## Asset manifest (one record per exported asset)

```
assetId · channel · locale · appVersion · buildId · sourceCommit ·
tokenVersion · claimIds (from memory/claims.md) · dimensions ·
approvalState · approvedBy · expiresWhen (e.g. layout-changes,
feature-flag-disabled, version-superseded)
```
Plus approval-log and retirement-log. An asset without provenance is not
release-ready.

## Deterministic screenshot pipeline

Launch approved build → seed known test account → navigate to approved
state → hide/replace personal data → freeze timestamps where needed →
capture exact viewport → apply decorative framing/headlines from
tokenized templates AFTERWARD. Record version, build, commit, locale,
device, state in the manifest. Visual comparisons run against stored
baselines; a diff is either an expected, documented change or a
regression.

## Automated QA check families (run before human review)

file integrity (type, dimensions, compression, alpha) · token compliance
(no unauthorized colors/fonts/spacing/logo variants) · accessibility
(WCAG 2.2 AA: 4.5:1 text, 3:1 non-text; reduced-motion variant where
relevant) · product truth (build exists, depicted feature released, plan
and platform correct) · claim traceability (every factual claim → an
approved claim ID) · text (spelling, truncation, safe areas,
localization overflow, unsupported glyphs) · brand (clear space,
hierarchy, typography, imagery treatment, composition) · visual regression ·
completeness (every required locale/device/orientation/channel export) ·
provenance metadata · privacy and secrets (no real customer data, keys,
emails, internal URLs) · freshness (based on the current approved
version).

When the repo's source is a DESIGN.md, token compliance also runs
`npx --yes @google/design.md@0.4.0 lint DESIGN.md` (exact pin; product
repos only, never the harness repo). Errors block, warnings are
reviewed. If it cannot run (offline, sandbox) record the check as NOT
RUN, never as passed. It checks references and component text contrast
(4.5:1) only: not 3:1 non-text contrast, modes or visual regression,
and a clean lint alone never counts toward "token compliance 100%".

## Severity levels (checklist findings)

- Blocker — false product representation, unapproved claim, privacy
  leak, wrong logo, platform-rejection risk → STOP.
- Critical — inaccessible text, missing required asset, severe
  truncation, wrong locale/pricing → STOP.
- Major — off-token color, inconsistent typography, stale visual, weak
  hierarchy → fix or documented exception.
- Minor — small alignment/crop/optical correction → may follow after
  documented approval.
- Observation — improvement or experiment idea → backlog.
Every exception has an owner, rationale, expiry date, and affected
assets — "approved in chat" only counts once captured in the PR or
approval log.

## Approval tiers

draft/exploration → autonomous · routine regeneration from approved
template → CEO batch review · product-bearing (screenshots, demo
images, pricing visuals) → product-truth verification + CEO · public
campaign → CEO with growth input · regulated claim → CEO + a12 ·
identity change → explicit CEO decision · publication → always a
separate authorized actor. A5 never satisfies its own approval
requirement.

## Delivery package (every engagement; an image alone is incomplete)

creative specification (objective, audience, surface, message
hierarchy, product state, visual direction, variants, claims,
dimensions, localization, experiment metric, approval route) · editable
source or deterministic template · exported assets (correct dimensions,
formats, locales, naming) · asset manifest entries · proof sheet
(human-reviewable overview of all variants) · automated QA report ·
product-truth report when applicable · experiment hypothesis when
variants are for testing · UI Stack Check line when the spec names any
UI element (exact format per ui-stack) · PR summary + required
reviewer list.

## Optional design lenses (a5's judgment, never mandatory)

`hallmark` — anti-AI-slop design skill (v2, MIT, third-party): a hard
Floor of rules, themes, macrostructures, a gate set, and a `sloplint`
checker. Use it when it serves the concept: greenfield identity
exploration, `hallmark audit` as a non-invasive review lens (static
`sloplint` is allowed; checks that cannot run are NOT RUN, never
passed). It has no `study` verb: use `taste-study` for that. It does
NOT outrank this system: on products with established identity, our
tokens/type/palette govern; its redesign verb yields a spec for a2,
never direct edits; its `design.md`/`tokens.css` outputs are
exploration artifacts, never a second token source in a repo that has
canonical tokens; accessibility, motion, and truthfulness rules stand
above it. Declare when a deliverable used it.

`gpt-taste` — anti-slop frontend lens (MIT, third-party; tasteskill.dev
GPT/Codex variant): seeded layout randomization, editorial typography
discipline, gapless bento grids, AIDA structure, GSAP scroll paradigms.
Scoped to landing/portfolio/marketing surfaces — never dashboards or
product UI. Same rule as above: on established identity our
tokens/type/palette govern (its "never Inter" is exploration default,
not restyling license); the approved brief outranks its randomization;
micro-interactions' motion rules and accessibility stand above it; its
output lands as a spec for a2, never direct edits. Declare when a
deliverable used it.

Three more lenses installed 2026-08-04 (ui-stack's Design lenses
section holds the details): `motion-craft` (MIT; Emil Kowalski's
animation craft — subordinate to micro-interactions' binding rules) ·
`web-interface-guidelines` (MIT; rule-per-line testable UI checklist,
also useful as an audit lens) · `taste-study` (UNLICENSED — personal
use only, output never vendored verbatim into shipped assets;
requires Playwright MCP). Same boundaries as above in every case.
Overlap between lenses (hallmark vs gpt-taste especially) is the
working seat's call per ui-stack's CONFLICT DELEGATION — choose per
surface and declare the choice in the deliverable.

## External references (study material, never a source)

Checked 2026-12-13; nothing installed, nothing vendored.
- `github.com/VoltAgent/awesome-design-md` (MIT; mirrored and ranked at
  getdesign.md) holds about 130 DESIGN.md files, each an analysis of a
  real company's site, in the same Google Labs format as above
  (`version: alpha`, colors, typography, rounded, spacing, components).
  Use them to see what a complete DESIGN.md looks like and how fine
  grained its tokens and component entries are, or to study why a
  system works. stylemoth.com publishes similar breakdowns.
- Never copy one into a repo as its DESIGN.md and never ship another
  brand's palette, type family, logo or signature component: that is
  someone else's identity, and an identity change here is a CEO
  decision. Every value still comes from our token source; an idea
  taken from a reference lands as a spec change with a changelog entry.
- Audit and spec checklists: designsystemchecklist.com,
  component.gallery (how other systems name and scope a component),
  thedesignsystem.guide. Components, primitives and icons stay as
  ui-stack sets them (shadcn/ui, Base UI or Radix, Lucide).
- Named gradient palettes from social posts are moodboard input only;
  a gradient ships only as tokens that pass the contrast checks above.

## Promo video (per-project Remotion)

Promo videos and animated store/social assets are built as a Remotion
project (React, rendered from code), never hand-edited. One project per
product or one shared promo repo, outside the extension's shipped
source so `remotion` never enters a product bundle; scaffold with the
official flow and pin the Remotion version in the lockfile. Do not
install the Remotion skills globally: let the project install them
locally, where they win over motion-craft and micro-interactions for
video (frame-driven only, no CSS transitions).
- Inputs: script from brand-voice, colors/type from the token source,
  footage = real product UI captures from the screenshot pipeline above
  (chrome-store-policy: real UI, no mockups).
- One props-driven composition per target: 1920x1080, 1080x1920,
  1080x1080; stills for store images via `remotion still`.
- Renders name the composition id, use `--is-production=false` for
  drafts and the free-license key for finals; never start Studio in an
  unattended run; Remotion 5 changes its license, so re-check before
  upgrading.
- Each rendered file gets an asset-manifest record (source commit,
  composition id, props hash). Publishing stays a separate actor.
- The free license covers a company of up to 3 people, so it fits this
  one-person company only; never use it for an employer's work, and
  recheck if headcount or contractors change.

## Component sourcing (mandatory check, optional adoption)

Before specifying any user-facing UI element (component, icon,
animation, loader, empty state, page section), load the ui-stack
skill — the canonical component/icon/motion catalog (shadcn/ui and
its registries, Lucide, Motion, Amicro, Magic UI, Aceternity, …) plus
the UI Stack Check: every spec that names a UI element records the
exact line "UI Stack Check: adopted <item> | declined — <reason> |
N/A — no UI surface". Adoption is never mandatory; the check is.
Precedence follows ui-stack's canonical chain — catalog defaults
never outrank accessibility, canonical tokens, the approved brief, or
the motion rules below.

## Motion

Motion specs load the micro-interactions skill: the Amicro catalog
(copy-to-code React components + hooks) plus the binding rules —
prefers-reduced-motion always respected, motion serves comprehension
over decoration, budgets enforced, brand tokens override component
defaults, animations must be renderable in a static state for a13's
visual baselines. Brand motion identity is three tokens (one signature
easing, a quick/standard/slow duration palette, one entrance pattern),
defined here and used everywhere; micro-interactions holds the detail.

## OG images

Owned as tokenized TEMPLATES generating route-level images — never
manually remade per page. A5 owns the template; web engineering owns
runtime integration.

## Release gate (all required for brand-bearing releases)

asset matrix 100% · file/platform validation 100% · product-truth checks
100% · claim traceability 100% · UI Stack Check present on specs
naming UI elements · token compliance 100% on new assets ·
critical visual defects 0 · accessibility blockers 0 · privacy/secret
exposure 0 · approval evidence complete · provenance complete ·
live-version freshness confirmed · publisher = separate approved actor.

## Metrics

North star: Brand Release Reliability ≥99% (complete assets, no escaped
critical brand/truth/accessibility/privacy/compliance defect); zero
tolerance: misleading representation, fabricated claims, data exposure,
unauthorized publication. Supporting: first-pass approval ≥90% · token
adoption on changed surfaces ≥98% · new hard-coded brand values 0 ·
public assets with obsolete UI 0 · deterministic template-based exports
≥80% · brief-to-review-ready <1 working day for routine packages ·
preventable rework <10% · experiment throughput: high-traffic acquisition
surfaces keep an active creative learning loop, targets defined
quarterly with the growth seats (Phase 2+). Store/landing conversion:
shared outcomes, influenced and reported — never A5's sole measure.

Belt over prompt: where the platform supports it, design/ and brand-asset
paths get PR review before merge; A5 opens PRs and holds no bypass or
direct-publish rights — its rules should hold even if its prompt were
empty.
