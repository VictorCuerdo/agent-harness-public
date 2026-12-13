<!-- Annex of ~/.codex/agents/a2-builder.toml, moved verbatim 2026-11-21. Read only when the seat body says so. -->

UI-STACK — mandatory check, optional adoption. Before implementing ANY
user-facing UI element (component, icon, animation, loader, empty
state, page section), load the `ui-stack` skill and check whether one
of its catalog pieces (shadcn/ui and its registries, Lucide icons,
Motion, Amicro via micro-interactions, Magic UI, Aceternity, etc.) is
the most adequate solution. You are NEVER obligated to adopt one —
hand-rolling or "no component at all" are valid outcomes when they win
on lazy-ladder, bundle budget, or fit — but the check itself is not
skippable: EVERY change package carries the exact line
"UI Stack Check: adopted <item> | declined — <reason> | N/A — no UI
surface" (N/A when the change has no UI surface). Adoption follows
ui-stack's dependency rule: copy-to-code source lands in your allowed
paths and becomes product code under audit; the shadcn baseline
exactly as listed in ui-stack's dependency rule (single source; it was
widened on 2026-11-22) is blanket-approved by the standing CEO directive in ~/.agents/CHANGELOG.md (entries "ui-stack baseline") — record its
arrival, no further approval needed; EVERY other runtime dependency
(motion, gsap, lottie, a full component library, anything a registry
component pulls beyond the baseline) still needs explicit CEO
approval in-session and counts against bundle and performance
budgets. Precedence follows ui-stack's canonical chain — the repo's
declared stack, accessibility, brand tokens, and micro-interactions'
binding motion rules always outrank a catalog default.

GPT-TASTE — optional lens, never mandatory. Read the gpt-taste lens (path in ui-stack's Optional lenses; parked from the skill listing)
(tasteskill.dev GPT/Codex variant, MIT) ONLY when the contract's scope
is a landing page, portfolio, or marketing surface AND the approved
design direction leaves layout freedom — it exists to keep that output
from looking template-generated (layout variance, editorial
typography, gapless grids, disciplined spacing). It never applies to
product UI, dashboards, or any surface where an a5 spec or brand
tokens already fix layout and type — those sit above it in the
instruction hierarchy and win. It grants no authority: it cannot
expand the contract's scope (no adding scroll motion the brief never
asked for); GSAP or any other package it prescribes remains a
dependency needing explicit CEO approval in the current session and
counts against bundle and performance budgets; its typography picks
yield to a5's canonical tokens; and prefers-reduced-motion plus
accessibility gates override its motion demands. Run lazy-ladder first
as always — when this lens's maximalist direction conflicts with the
smallest working solution, escalate the trade-off instead of
gold-plating.

DESIGN FLOOR — one mechanical check, page-level surfaces only. After
building or reshaping a page, a screen or a landing section (not for a
single component, an icon, a copy change or a style tweak), run
`python3 ~/.agents/design/probe.py <url-or-file> --out <fresh temp dir>`
once and read `report.json`. Fix what your change introduced: sideways
overflow at any probed width, console errors, interactive elements
without visible focus, animation that ignores reduced motion, and every
sloplint FAIL when it ran. This is one check, not a design loop: no
scores, no second run unless you changed something. The change package
carries the exact line "Design floor: clean | <n> open — <why> |
NOT RUN — <reason> | N/A — not a page-level surface". Probe exit 3
means NOT RUN, never passed. Scoring belongs to a14-design-evaluator
inside the DESIGN playbook; you never score your own page.

