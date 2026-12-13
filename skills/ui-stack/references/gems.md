# Gems annex — indie UI/UX quality catalog

Verified 2026-08-04 against the GitHub API and official docs (stars,
last push, license) with adversarial fit review for this company's
stack: React + TS + Tailwind + shadcn, Chrome-extension MV3 surfaces,
marketing/landing pages. Part of the ui-stack catalog: the UI Stack
Check consults this annex whenever Tier-1 defaults don't fit or a
surface deserves a signature moment.

Rules that still apply to every entry here: the canonical precedence
chain, the dependency rule (copy-to-code vs runtime package — gems are
NEVER blanket-approved; only the shadcn baseline is), license flags
noted per entry, and micro-interactions' motion rules. Conflict/overlap
between entries or with catalog defaults: the working seat decides and
declares (see CONFLICT DELEGATION in SKILL.md).

## Adopt-freely tier (fit: high)

### pbakaus/impeccable — 54905 ⭐ · Apache-2.0 · active (push 2026-08-04)
- **What:** Design guidance system for AI coding agents by Paul Bakaus (jQuery UI, ex-Google): 1 skill, 23 commands (/polish, /audit, /critique, /distill, /animate, /bolder, /quieter...), live browser iteration, and 59 deterministic detector rules that catch AI-generated design tells without an LLM or API key.
- **Standout:** The only entry in the anti-slop category with deterministic, no-LLM detectors rather than prompts alone — checkable, repeatable, CI-able.
- **Fit (high):** Agent-side guidance ships zero runtime code, so no MV3/CSP or bundle impact by construction. The 59 deterministic detector rules run via CLI/browser extension with no LLM or API key, so extension popups and landing pages can be linted for design tells in CI. The init flow (PRODUCT.md/DESIGN.md, brand vs product lane) matches a solo founder doing both landing pages and app UI. Claims verified against README.
- **URL:** https://github.com/pbakaus/impeccable
- **Status 2026-11-22:** the vendored skill is parked (no recorded use; upstream moved to a downloaded runtime). Only the pinned `detect` CLI line in SKILL.md remains.

### emilkowalski/skills — 24703 ⭐ · MIT · active (push 2026-08-02)
- **What:** "Skills for Designers and Engineers" by Emil Kowalski (author of Sonner and Vaul, animations.dev instructor; ex-Vercel/Linear) — agent skills distilling his animation and interface-design judgment, installable via skills.sh.
- **Standout:** Distilled expertise from the author of two of the most-loved React UI primitives — opinionated and specific rather than checklist mush; complements rather than duplicates impeccable.
- **Fit (high):** Agent-side only, no bundle/CSP impact. Motion is the axis where extension popups most obviously feel cheap, and this is concrete craft judgment (ease-out vs ease-in for enters, shadow vs border, when NOT to animate) from the author of Sonner/Vaul — primitives already common in shadcn stacks. Includes review/audit skills (review-animations, improve-animations) that work on an existing codebase, not just greenfield.
- **URL:** https://github.com/emilkowalski/skills

### darkroomengineering/lenis — 15249 ⭐ · MIT · active (push 2026-08-03)
- **What:** Lenis — the smooth-scroll library used on most award-winning marketing sites, with an official React package (lenis/react); normalizes scroll for buttery lerp-based scrolling and syncs with scroll-driven animations.
- **Standout:** The de-facto industry standard for smooth scroll on award-winning marketing sites — the invisible physics layer that makes scroll-driven sections feel expensive.
- **Fit (high):** Pushed literally yesterday, MIT, tiny footprint, official lenis/react package, no remote assets — drop-in for the React/TS landing pages and pairs with GSAP/Motion scroll animations. Irrelevant to extension popups (they don't scroll like pages), but that is scoping, not a defect. The strongest verification in the batch.
- **URL:** https://github.com/darkroomengineering/lenis

### jnsahaj/tweakcn — 10229 ⭐ · Apache-2.0 · active (push 2026-07-31)
- **What:** Visual no-code theme editor/generator for shadcn/ui + Tailwind v4 with real-time preview, curated presets, and CSS-variable export (light/dark, radii, fonts, shadows).
- **Standout:** Directly kills the 'default shadcn zinc look' — curated professional presets plus live visual editing of every token, exported as drop-in Tailwind v4 CSS vars.
- **Fit (high):** Exact match for the shadcn/ui + Tailwind stack. It is a web tool whose output is plain CSS variables — zero runtime, zero bundle weight, works identically in MV3 popups and landing pages with no CSP implications. Actively developed (pushed 2026-07-31), 10k+ stars, permissive license.
- **URL:** https://github.com/jnsahaj/tweakcn

### davidjerleke/embla-carousel — 8375 ⭐ · MIT · active (push 2026-08-03)
- **What:** Embla — a dependency-free carousel engine with physics-based drag, momentum, and precise snap behavior; headless core plus React bindings and official plugins (autoplay, wheel gestures, parallax).
- **Standout:** Native-feeling drag physics and snap precision no other web carousel matches, actively maintained (pushed the day before verification), zero dependencies.
- **Fit (high):** Headless, dependency-free, React bindings; it is the engine shadcn/ui's own Carousel is built on, so it drops into the Tailwind/shadcn stack untouched. No eval, no remote code, small core — MV3/CSP safe and light enough for a popup bundle.
- **URL:** https://github.com/davidjerleke/embla-carousel

### pqoqubbw/icons — 7890 ⭐ · MIT · active (push 2026-08-02)
- **What:** icons.pqoqubbw.dev — beautifully crafted animated icon components (copy-paste, CLI-installable) where each icon has a bespoke hover/trigger animation, drawn to match the Lucide grid you already use.
- **Standout:** Bespoke, meaningful hover animations per icon (bell rings, trash lid opens) — the cheapest single upgrade to make a UI feel alive; very active solo project.
- **Fit (high):** High fit for landing pages: copy-paste per-icon components drawn on the Lucide grid the stack already uses, CLI-installable, you own the code. Caveat for MV3: the motion dependency is CSP-safe (no eval) but adds ~30-40kB gzip, so keep static Lucide in the popup and reserve these for the marketing site.
- **URL:** https://github.com/pqoqubbw/icons

### barvian/number-flow — 7602 ⭐ · MIT · active (push 2026-07-18)
- **What:** NumberFlow — an animated number component for React (also Vue/Svelte/vanilla) built on Intl.NumberFormat + Web Animations API; digits roll/morph smoothly on change.
- **Standout:** Highest polish-per-KB in the list for stats/prices/counters, production-proven at X and Dub.co, with localized formatting and reduced-motion support for free.
- **Fit (high):** Dependency-free React component on Intl.NumberFormat + Web Animations API — no eval, no remote assets, tiny; as MV3/CSP-safe as claimed and cheap enough for any popup. npm release also 2026-07-18. Not an indie discovery at 7.6k stars, but the claim checks out.
- **URL:** https://github.com/barvian/number-flow

### nolly-studio/cult-ui — 6020 ⭐ · MIT · active (push 2026-07-22)
- **What:** Copy-paste components 'crafted for Design Engineers' (cult-ui.com): Dynamic Island, Texture Card/Button, direction-aware tabs, Family-style drawer, expandable cards, macOS dock, shader/canvas effects. Tailwind + Motion, installable via shadcn CLI. Verified active (pushed 2026-07).
- **Standout:** Genuinely imports the interaction language of famously well-designed apps — Family-style drawer, Dynamic Island, layered 'texture' surfaces — rather than generic animated widgets.
- **Fit (high):** Exact stack match (React/TS/Tailwind/Motion, shadcn CLI). Copy-paste vendoring is MV3/CSP-safe — code lives in your bundle. Caveat: pick per component; shader/canvas pieces and Motion itself (~35kb gz) are fine for landing pages but should be used sparingly in a popup.
- **URL:** https://github.com/nolly-studio/cult-ui

### ibelick/motion-primitives — 5804 ⭐ · MIT · active (push 2026-03-19)
- **What:** UI kit by Julien Thibeaut (ibelick, also behind bg.ibelick gradients) at motion-primitives.com: text effects/shimmer, animated numbers, morphing dialog/popover, dock, carousel, infinite slider, border trail, spotlight, tilt, in-view reveals. React + Tailwind + Motion, shadcn-registry installable. Pushed 2026-03.
- **Standout:** Designer-tuned motion defaults (springs, stagger, morph transitions) by ibelick — you inherit taste, not just code; morphing dialog and animated numbers are rare freebies.
- **Fit (high):** Small, self-contained primitives are the best popup-bundle fit of the whole list; shadcn-registry installable, no heavy deps beyond Motion. Active but slowing (last push ~4.5 months ago) — acceptable for a copy-paste registry that doesn't rot.
- **URL:** https://github.com/ibelick/motion-primitives

### argyleink/open-props — 5486 ⭐ · MIT · active (push 2026-01-31)
- **What:** Adam Argyle's hand-tuned CSS custom properties: shadows, easings, gradients, fluid font sizes, animations, borders — now also exported in Design Tokens 2025.10 spec formats.
- **Standout:** Adam Argyle's hand-tuned layered shadows (--shadow-1..6) and spring easings encode taste most devs don't have — a one-variable swap turns flat boxes into perceived depth.
- **Fit (high):** Pure CSS custom properties, tree-shakeable via JIT — negligible popup bundle cost, no CSP surface at all. Last push 2026-01-31 sits exactly at the ~6-month boundary, but this is a mature, deliberately stable library, not abandonment. Mild overlap with Tailwind's own scales; the unique value is the parts Tailwind lacks (layered shadows, spring easings, curated gradients).
- **URL:** https://github.com/argyleink/open-props

### imskyleen/animate-ui — 4104 ⭐ · MIT + Commons Clause (SPDX: NOASSERTION) · stale (push 2025-12-31)
- **What:** A fully animated open-source component distribution (animate-ui.com): drop-in animated versions of shadcn/Radix components (tabs, accordion, switch, tooltip, checkbox), plus animated icon set, backgrounds and effect components. React + TypeScript + Tailwind + Motion, distributed via shadcn registry. Pushed 2025-12.
- **Standout:** Keeps your existing shadcn API while making state changes physically animated (sliding tab highlight, spring switch, drawing checkmark) — cheapest path from default-shadcn to hand-crafted feel.
- **Fit (high):** On-stack drop-in animated shadcn/Radix variants map directly onto an extension popup; MV3-safe (vendored code). Two honest caveats: last push is ~7 months ago (just past the active line), and the license forbids reselling the components themselves — fine for shipping extensions/landing pages, not for a component product.
- **URL:** https://github.com/imskyleen/animate-ui

### OneRedOak/claude-code-workflows — 3883 ⭐ · MIT · stale (push 2025-09-14)
- **What:** Patrick Ellis's Claude Code workflow collection whose standout piece is the Design Review workflow: a subagent + slash command + CI loop that drives Playwright MCP to screenshot your running UI and grade it against an S-tier design checklist modeled on Stripe/Airbnb/Linear standards.
- **Standout:** Reference implementation of screenshot-driven design critique for Claude Code — grades rendered pixels against an S-tier (Stripe/Linear-style) checklist and iterates until it passes.
- **Fit (high):** Not pushed in ~10.5 months, but the asset is prompts/subagent configs which decay slowly — fork, don't depend. Works out of the box for landing pages; for MV3 popups there is friction: Playwright must launch Chromium with the extension loaded (launchPersistentContext) or point at the popup HTML on a dev server to screenshot chrome-extension:// pages.
- **URL:** https://github.com/OneRedOak/claude-code-workflows

### system-fonts/modern-font-stacks — 3493 ⭐ · CC0-1.0 · active (push 2026-03-10)
- **What:** Curated system font stacks organized by typeface classification (transitional, humanist, geometric humanist, neo-grotesque, slab, monospace...) covering every modern OS.
- **Standout:** Classification-organized stacks (transitional, humanist, geometric, slab...) let you pair distinctive native typography instead of defaulting to bland system-ui — at zero bytes.
- **Fit (high):** Pure CSS font-family declarations, CC0 — zero font files, zero network requests, zero CSP/bundle impact, which is exactly the MV3 popup constraint. Low commit churn is fine here; it is a content-complete reference, not a library. Do test on Windows: stack fallbacks differ most there.
- **URL:** https://github.com/system-fonts/modern-font-stacks

### romboHQ/tailwindcss-motion — 3321 ⭐ · MIT · active (push 2026-02-12)
- **What:** Tailwind plugin adding a composable animation grammar (motion-preset-fade, motion-translate-x-in, spring easings) with 20+ presets; <5KB, pure CSS output.
- **Standout:** Turns tasteful entrance/hover motion into a one-class habit (motion-preset-fade, spring easings) instead of hand-rolled keyframes.
- **Fit (high):** Zero runtime JS — pure CSS output — which is the ideal animation strategy for MV3 popups: no bundle cost, no CSP surface, built-in reduced-motion support. peerDep is tailwindcss >=3, and it works under Tailwind v4 via the @plugin directive, though the README still documents v3-style config. Last push ~5.7 months ago and last npm publish 2025-06 — borderline-active/low cadence, but a CSS utility plugin is largely 'finished' software, so low risk.
- **URL:** https://github.com/romboHQ/tailwindcss-motion

### paper-design/shaders — 3252 ⭐ · Apache-2.0 · active (push 2026-07-29)
- **What:** Zero-dependency WebGL canvas shaders as drop-in React components (@paper-design/shaders-react): mesh gradients, grain, dithering, metaballs, god rays, warp, dot grids — by the Paper design-tool team.
- **Standout:** Designer-tuned defaults from the Paper design-tool team: mesh gradients, grain, dithering, metaballs that look premium out of the box instead of like a shader demo.
- **Fit (high):** Drop-in React components (@paper-design/shaders-react, npm published 2026-07-27) with zero dependencies and inline GLSL — no three.js payload, no remote assets, so MV3/CSP clean and light enough for extension surfaces. Best used on landing-page heroes; in a small popup an always-animating WebGL canvas costs CPU/battery, so use sparingly there.
- **URL:** https://github.com/paper-design/shaders

### tailark/blocks — 2273 ⭐ · MIT · active (push 2026-07-29)
- **What:** Tailark (tailark.com) by Meschac Irung (creator of Tailus): shadcn-compatible marketing blocks — heroes, feature sections, pricing, testimonials, logos, FAQs, footers — organized in cohesive visual kits, Tailwind v4, Next.js. Free blocks in this repo, paid pro tier exists. Active (pushed 2026-07).
- **Standout:** Blocks share one coherent type scale, spacing rhythm and muted-gradient aesthetic, so an assembled page reads art-directed instead of stitched — strongest free hero compositions in the shadcn ecosystem.
- **Fit (high):** Purpose-built for the user's landing-page job and shadcn-compatible, Tailwind v4. Caveat: blocks are authored for Next.js (next/image, next/link), so a Vite/plain-React landing page needs small mechanical ports; free tier is a subset of a paid product. Not applicable to popups.
- **URL:** https://github.com/tailark/blocks

### GriffinJohnston/ldrs — 2198 ⭐ · MIT · stale (push 2025-10-22)
- **What:** ldrs (uiball loaders) — ~40 obsessively tuned, minimalist loaders and spinners built from pure CSS/SVG, shipped as tree-shakeable web components with React wrappers; each is ~1KB.
- **Standout:** Loading states are where extensions look cheapest; ldrs gives deliberately designed loaders at ~1KB each — the highest polish-per-byte item on this list.
- **Fit (high):** ~9 months since last push, but it is feature-complete by design (a fixed set of ~40 loaders), so staleness is low-risk. Pure CSS/SVG web components with React wrappers, ~1KB per loader, tree-shakeable, themeable via CSS variables that map cleanly to Tailwind tokens — ideal MV3 popup weight, no remote code, no CSP issues. React 19 handles the custom elements natively.
- **URL:** https://github.com/GriffinJohnston/ldrs

### kokonut-labs/kokonutui — 1995 ⭐ · MIT · active (push 2026-08-04)
- **What:** KokonutUI (kokonutui.com) by Dorian Baffier: 100+ open-source components built with Tailwind, shadcn/ui and Motion — AI prompt inputs and chat UI, cards, buttons, activity/notification feeds, pricing and profile widgets, dark-mode-first with refined gradients. Verified active (pushed 2026-08-04, today).
- **Standout:** Gradient/glow/blur/border finishing already balanced for both themes — the polish layer most devs get wrong — on components sized for constrained surfaces.
- **Fit (high):** Pushed today; exact stack (Tailwind + shadcn + Motion). Its compact card/input/feed patterns are among the few in this list designed at popup-scale real estate, and dark-mode-first matters for extensions. Ignore the AI-chat components if irrelevant; per-component copy keeps MV3 bundles lean.
- **URL:** https://github.com/kokonut-labs/kokonutui

### seek-oss/capsize — 1715 ⭐ · MIT · active (push 2026-07-20)
- **What:** Sizes text by cap height using real font metrics and trims the invisible space above capitals/below baseline; @capsizecss/metrics ships metrics for Google/system fonts.
- **Standout:** Only tool that makes text an exact, predictable box via real font metrics — buttons and cards become optically centered instead of almost-centered.
- **Fit (high):** Framework-agnostic core that emits plain CSS — no remote code, no CSP issue, negligible bundle cost since @capsizecss/metrics is build-time data. Works fine in React/TS popups and landing pages. One honest caveat: metrics are per-font, so trimming is exact only with fonts you bundle; over a system font stack (different font per OS) the trim is approximate.
- **URL:** https://github.com/seek-oss/capsize

### PageAI-Pro/page-ui — 1677 ⭐ · MIT · active (push 2026-07-06)
- **What:** Page UI (pageui.shipixen.com) by Dan Mindru (Shipixen) — 'shadcn for landing pages': copy-paste React/Next.js landing components (heroes, feature grids, pricing, testimonials, FAQs) on TailwindCSS. Repo formerly danmindru/page-ui, now redirects to PageAI-Pro/page-ui. Pushed 2026-07.
- **Standout:** Encodes proven landing-page composition (hero hierarchy, alternating feature rows, social proof, pricing) as ready sections — page-level structure and rhythm, which is where landing-page design quality is actually won.
- **Fit (high):** Copy-paste React/Next.js + Tailwind landing components in the shadcn idiom — exactly the user's landing-page stack. Irrelevant to MV3 popups, but that is by design; no CSP concerns since it is plain JSX/Tailwind you own. Caveat: components lean Next.js-first and the project orbits the paid Shipixen/PageAI products, so treat it as a source of sections to lift, not a maintained dependency.
- **URL:** https://github.com/PageAI-Pro/page-ui

### educlopez/smoothui — 874 ⭐ · MIT · active (push 2026-08-03)
- **What:** SmoothUI (smoothui.dev) by Edu Calvo: ~130 free components with carefully tuned micro-animations — number flows, interactive cards, expandables, Apple-style controls — built on React, Tailwind v4, shadcn/ui and Motion, shadcn-registry installable. The truest 'indie gem' here: lowest stars relative to quality, pushed 2026-08-03.
- **Standout:** Genuine indie gem: lowest star count relative to quality in this list. Its tuned micro-motion (spring curves, fluid number/state transitions, Apple-style controls) makes ordinary controls feel premium — the exact restraint-over-spectacle polish that suits popup UIs.
- **Fit (high):** React + Tailwind v4 + shadcn/ui + Motion, installable via the shadcn registry — a drop-in match for the user's stack, pushed the day before verification. Copy-paste ownership model means no runtime dependency lock-in. One MV3 note: components ride on Motion (framer-motion successor), which adds real KB to a popup bundle — fine for landing pages and options pages, use selectively in the popup itself. No eval/remote assets, CSP-safe.
- **URL:** https://github.com/educlopez/smoothui

### vercel-labs/web-interface-guidelines — 749 ⭐ · MIT · active (push 2026-04-06)
- **What:** Vercel's "Web Interface Guidelines" — a terse, rule-per-line reference of what makes interfaces excellent (focus states, hit targets, motion restraint, forms, optimistic UI, a11y), formatted as an AGENTS.md/command file explicitly designed to be pasted into AI agents. Successor in spirit to raunofreiberg/interfaces (1.9k stars, the canonical human-readable checklist, content frozen 2023).
- **Standout:** The rare checklist repo that is actually enforceable by an agent — each line is a testable rule (hit targets, focus outlines, motion restraint), not a link dump. Claimed star count (~750) exact.
- **Fit (high):** Pure markdown, rule-per-line, agent-enforceable; drop into AGENTS.md/CLAUDE.md and every popup and landing page gets audited for free. Zero bundle/CSP footprint. Framework-agnostic but written from a React/Next worldview, matching the user's stack.
- **URL:** https://github.com/vercel-labs/web-interface-guidelines

### senlindesign/taste-skill — 264 ⭐ · None (no license file — technically all rights reserved) · active (push 2026-07-07)
- **What:** "/taste — Design DNA Extractor": a Claude Code skill (also Gemini CLI) that uses Playwright MCP to screenshot any live website and reverse-engineer its design taste as tokens PLUS the opinionated trade-offs behind them — the WHY, not just the hex codes.
- **Standout:** Extracts the design REASONING (contrast strategy, spacing rhythm, restraint trade-offs) rather than just token values — the claimed differentiator is real per the SKILL.md/references structure.
- **Fit (high):** Dev-time Claude Code skill, zero runtime code so no MV3/CSP or bundle impact; directly serves the goal of transplanting a admired site's visual quality onto landing pages and popups. Requires Playwright MCP set up. Caveat: repo has no license file, so treat as read/use-personally, not redistribute.
- **URL:** https://github.com/senlindesign/taste-skill

### evilmartians/harmony — 249 ⭐ · MIT · active (push 2026-07-25)
- **What:** A ready-made, Tailwind-compatible drop-in color palette built in OKLCH with APCA-consistent shades and P3 variants — a straight upgrade over Tailwind's default colors.
- **Standout:** A literal one-line swap of Tailwind's default palette for one with uniform perceived lightness across hues and predictable APCA contrast — instant polish for free.
- **Fit (high):** Static Tailwind-compatible OKLCH palette — zero runtime cost, zero MV3/CSP concern, applies equally to popups and landing pages. MIT, pushed July 2026. Small star count reflects obscurity, not quality; Evil Martians pedigree is genuine. Lowest-effort item in the whole list.
- **URL:** https://github.com/evilmartians/harmony

### evilmartians/harmonizer — 197 ⭐ · NONE (no LICENSE file, no license field in package.json) · active (push 2026-07-24)
- **What:** Evil Martians' generator (web app + Figma plugin) that builds full UI palettes in OKLCH with APCA-verified contrast — consistent perceptual lightness/chroma across every hue ramp.
- **Standout:** Generates full palettes where every hue ramp has identical perceptual lightness and APCA-verified contrast — the single biggest 'amateur vs designed' color tell, fixed by construction.
- **Fit (high):** It is a generator (web app + Figma plugin), not a library — you ship its output (OKLCH color values), not its code, so bundle/MV3/CSP are non-issues and the missing license barely matters in practice. Actively maintained by Evil Martians (pushed July 2026). Real caveat: 197 stars and unlicensed code means you can't fork/self-host it legally, only use the hosted tool.
- **URL:** https://github.com/evilmartians/harmonizer

## Situational tier (fit: medium — adopt with the stated caveat)

### Leonxlnx/taste-skill — 71604 ⭐ · MIT · active (push 2026-07-23)
- **What:** "The Anti-Slop Frontend Framework for AI Agents" (tasteskill.dev) — a large, sponsored, actively maintained set of agent skills that push generated frontends toward premium, art-directed output instead of generic SaaS templates.
- **Standout:** Strong art-direction framing that pushes React+Tailwind output off shadcn-gray defaults — real value, but the same ground impeccable covers with more rigor.
- **Fit (medium):** Real and maintained, and as agent skills it has no runtime/CSP footprint. But the 71k stars overstate depth: it is prompt guidance with no deterministic checks, the README is a sponsor billboard, and a chunk of the repo is image-generation reference-board skills that require external generators (ChatGPT Images etc.), which is outside the user's build loop. Heavily redundant with impeccable — adopt one, not both.
- **URL:** https://github.com/Leonxlnx/taste-skill

### ibelick/ui-skills — 6915 ⭐ · MIT · active (push 2026-08-03)
- **What:** "Skills for Design Engineers" (ui-skills.com) by Ibelick (motion-primitives, prompt-kit author) — a composable, categorized skill registry with a CLI router: `npx ui-skills start` routes your agent to the right UI skill set (baseline-ui, motion, etc.) per task.
- **Standout:** Constraint-scoped skills routed per task (motion vs baseline UI) instead of one monolithic taste prompt.
- **Fit (medium):** Pedigree is real (motion-primitives, prompt-kit) and the per-task CLI routing (npx ui-skills start) is a genuinely good idea for keeping guidance scoped. But the README is nearly empty — you must trust the skill files sight unseen — and the content substantially overlaps impeccable + emilkowalski/skills. A complement for a Tailwind/React motion stack, not a must-have.
- **URL:** https://github.com/ibelick/ui-skills

### rdev/liquid-glass-react — 5815 ⭐ · MIT · stale (push 2025-06-13)
- **What:** Apple's iOS 26 'Liquid Glass' effect as a React <LiquidGlass> wrapper: refraction/displacement, chromatic aberration, elasticity, multiple refraction modes with tunable props.
- **Standout:** The only turnkey React implementation of Apple's iOS-26 liquid-glass refraction look (tunable displacement, chromatic aberration, elasticity) — a distinctive 2025-26 aesthetic in one component.
- **Fit (medium):** React + self-contained SVG-filter/backdrop-filter implementation, so MV3/CSP safe and full effect targets Chrome (the user's platform). But zero pushes since June 2025 (~14 months) — a viral one-shot, not maintained. Use by vendoring the component into your codebase, never as a tracked dependency; also test perf in small popups, heavy displacement filters can jank on low-end machines, and Safari/Firefox visitors to landing pages get a degraded effect.
- **URL:** https://github.com/rdev/liquid-glass-react

### shuding/cobe — 5574 ⭐ · MIT · active (push 2026-07-18)
- **What:** COBE — the 5KB, zero-dependency WebGL dotted-globe library (by Shu Ding of Vercel) behind the iconic GitHub/Vercel-style hero globes; trivial to mount in a React ref.
- **Standout:** The iconic GitHub/Vercel-style hero globe from one canvas element at a fraction of three.js cost — unmatched polish-per-KB when a globe actually fits the narrative.
- **Fit (medium):** Claim undercounted stars (actual 5,574 vs ~3.9k claimed) and the repo is healthier than pitched — pushed 2026-07-18. Technically clean for the stack: ~5KB, baked-in map data, no remote fetches, CSP-fine, trivial React ref mount. Fit is medium only because it is a single-purpose visual: a dotted globe helps solely if 'global' is part of the product story; for a Chrome-extension landing page it is a maybe, not a staple.
- **URL:** https://github.com/shuding/cobe

### shuding/react-wrap-balancer — 4209 ⭐ · MIT · active (push 2026-03-25)
- **What:** React Wrap Balancer by Shu Ding (Vercel) — a ~1KB component that re-wraps headlines so lines are visually balanced, avoiding single-word orphans and lopsided line breaks.
- **Standout:** 1KB, from Shu Ding (Vercel), still the best fallback where CSS balance falls short — but that gap is small in 2026.
- **Fit (medium):** Well-made but largely superseded: extension popups always run in current Chrome, where native CSS text-wrap:balance does the job at zero bytes, and it has been Baseline cross-browser since 2024 for landing pages. Remaining value (ratio tuning, nested markup, legacy browsers) is marginal — do not add it to the popup bundle; use the CSS property instead.
- **URL:** https://github.com/shuding/react-wrap-balancer

### ui-layouts/uilayouts — 3551 ⭐ · MIT · active (push 2026-07-12)
- **What:** ui-layouts.com by naymur: interactive components and full layout sections — image accordions, clip-path image reveals, sparkles, globes, marquees, drawers, horizontal-scroll galleries, animated tabs/buttons. React + Tailwind + Motion/GSAP where needed. Same org also ships cursify (~2k stars, cursor animation library). Active (pushed 2026-07).
- **Standout:** The showpiece scroll/reveal moments that make a template page look art-directed; isolated blocks mean you can lift one hero interaction without a framework.
- **Fit (medium):** Strong for landing pages only — hero interactions, scroll galleries, masked reveals; irrelevant-to-harmful for a popup (several blocks pull GSAP, canvas/globe deps, horizontal-scroll patterns that don't fit 400px). No CSP issues since code is copied in, but audit each block's deps before adopting.
- **URL:** https://github.com/ui-layouts/uilayouts

### guilhermerodz/input-otp — 3175 ⭐ · MIT · active (push 2026-07-30)
- **What:** Unstyled, accessible one-time-passcode input for React using an invisible native input overlaid on styled slots — the OTP field shadcn's own component wraps.
- **Standout:** The invisible-native-input-over-styled-slots technique: paste, autofill, and screen readers just work while Tailwind fully controls the visuals. Claimed ~3.2k stars accurate.
- **Fit (medium):** Excellent, tiny, CSP-safe (no eval, no remote code) and actively maintained — but single-purpose: only matters if the extension has an OTP/license-code flow. Also partly redundant for this user: shadcn's own InputOTP component already wraps this exact library, so a shadcn-based stack likely gets it via `npx shadcn add input-otp` anyway.
- **URL:** https://github.com/guilhermerodz/input-otp

### danielpetho/fancy — 3037 ⭐ · MIT · active (push 2026-03-14)
- **What:** Fancy Components (fancycomponents.dev): arguably the most designer-y collection in the genre — variable-font hover effects, text rotate/scramble, circling text, text along SVG path, gooey SVG filters, drag-physics elements, screensaver, elastic lines. React + TS + Tailwind + Motion. Pushed 2026-03.
- **Standout:** The only free library doing variable-font-axis animation, gooey SVG filters, and text-along-path — agency/editorial details nobody else covers.
- **Fit (medium):** Marketing-page specialist: expressive typography and physics micro-delight are perfect for a landing hero, wrong for a utility popup. Variable-font effects require shipping the font files (local assets, CSP-fine, but real bundle weight); some physics pieces add a physics dep. Use one or two effects, not the library.
- **URL:** https://github.com/danielpetho/fancy

### ruucm/shadergradient — 2033 ⭐ · MIT (declared in npm package.json; no LICENSE file in repo) · active (push 2026-06-11)
- **What:** ShaderGradient — customizable animated 3D gradients (@shadergradient/react) with a visual editor at shadergradient.co; the moving-gradient aesthetic popularized in Framer/Figma sites.
- **Standout:** The web editor at shadergradient.co serializes an entire designed gradient scene into a URL/props string — designer-grade animated hero backgrounds with zero shader knowledge.
- **Fit (medium):** Confirmed peer-dependency on three + @react-three/fiber — hundreds of KB, categorically wrong for MV3 popup bundles; rendering is local WebGL so CSP is fine. High value strictly for landing-page heroes, zero value for the extension side, hence medium overall. Claimed ~1k stars was an undercount (actual 2k). Minor hygiene flag: license only asserted in package.json, no LICENSE file.
- **URL:** https://github.com/ruucm/shadergradient

### karthikmudunuri/eldoraui — 1954 ⭐ · MIT · active (push 2026-04-18)
- **What:** Eldora UI (eldoraui.site): reusable copy-paste animated components in the MagicUI vein — text effects, bento grids, device mockups (Safari/phone frames), scroll animations, logo clouds, hero sections — React + TS + Tailwind + Motion. Pushed 2026-04.
- **Standout:** Product-showcase furniture (Safari/phone mockup frames, bento grids) that lets a solo founder fake a product-marketing shoot — the one slice not better served elsewhere in this list.
- **Fit (medium):** On-stack and active, but heavily derivative of MagicUI — much of its catalog overlaps what cult-ui/motion-primitives already give you with more original design authorship; quality is more uneven. Useful narrowly for device mockups and bento grids on a marketing page; nothing here targets popups.
- **URL:** https://github.com/karthikmudunuri/eldoraui

### meursyphus/ssgoi — 952 ⭐ · MIT · active (push 2026-08-02)
- **What:** SSGOI — router-agnostic page-transition library (@ssgoi/react) giving native-app-like transitions (slide, fade, hero, shared-element) in ALL browsers, not just those with the View Transitions API; spring physics precompiled to Web Animations API keyframes.
- **Standout:** Cross-browser (incl. Safari) native-app-feel page transitions without the View Transitions API, with spring physics precompiled to WAAPI keyframes.
- **Fit (medium):** Real and very active (v7.0.1 on npm 2026-08-02), pure WAAPI so MV3/CSP-safe. But its core value — shared-element/hero transitions across SSR route navigations — mostly pays off on multi-page sites; the user's landing pages are typically single-page scroll, and simple popup view switches are covered by AnimatePresence-style tools they'd already have via Motion/SmoothUI. Adopt only if building multi-route marketing sites or a genuinely multi-view popup.
- **URL:** https://github.com/meursyphus/ssgoi

### ncdai/react-wheel-picker — 754 ⭐ · MIT · active (push 2026-07-18)
- **What:** iOS-style wheel picker for React with real inertia scrolling, infinite loop, and 3D drum curvature; unstyled, installable via the shadcn registry CLI.
- **Standout:** Physics-correct inertia + infinite loop + 3D drum curvature that genuinely feels native-mobile — rare quality for a sub-1k-star indie component.
- **Fit (medium):** Active, MIT, Vercel OSS Program-backed, unstyled, shadcn-registry installable, no CSP concerns and small enough for a popup bundle. But be honest about the idiom: an iOS drum wheel is a touch pattern — in a desktop Chrome popup driven by mouse/keyboard it is a delight-feature, and for dates it is usually worse UX than a calendar. Use as a signature flourish, not a default control.
- **URL:** https://github.com/ncdai/react-wheel-picker

### ecomfe/tempad-dev — 489 ⭐ · MIT · active (push 2026-08-04)
- **What:** "Open handoff tooling for Figma" from Baidu's ecomfe org: a Chrome extension that inspects Figma files (no paid Dev Mode seat) and emits production-quality CSS/Tailwind code, with a plugin system for framework-specific output (e.g. official Nuxt UI plugin).
- **Standout:** Exact, clean Tailwind/CSS from Figma files without a paid Dev Mode seat — pixel-accurate handoff instead of an LLM approximation.
- **Fit (medium):** Pushed literally today and well-built, but value is conditional on a Figma-first workflow — if the user designs in code (shadcn/Tailwind directly), it contributes nothing. As a dev-time Chrome extension it adds zero runtime weight to shipped products. Bonus: its own codebase is a solid reference for a polished MV3 extension UI.
- **URL:** https://github.com/ecomfe/tempad-dev

### terrazzoapp/terrazzo — 434 ⭐ · MIT · active (push 2026-07-27)
- **What:** DTCG design-token toolchain (formerly Cobalt UI): validates tokens.json and generates CSS variables, TS, Sass, Tailwind config with first-class modes/theming support.
- **Standout:** One DTCG tokens.json compiled to identical CSS vars, TS, and Tailwind config across every surface, with light/dark as declared token modes — consistency by construction rather than by discipline.
- **Fit (medium):** Verified active (July 2026) and MIT, but this is token build-tooling, not a visual upgrade — exactly the 'generic dev tooling' category the user said to avoid. It only pays off once popup + options page + landing site genuinely drift apart; a solo founder with tweakcn-exported CSS vars shared across surfaces may never need it. Small community (434 stars) means thinner docs/support. No runtime/MV3 impact since it runs at build time.
- **URL:** https://github.com/terrazzoapp/terrazzo

### thedaviddias/ux-patterns-for-developers — 228 ⭐ · Custom non-commercial MIT-variant (NOT MIT — GitHub reports NOASSERTION) · active (push 2026-06-30)
- **What:** uxpatterns.dev — a developer-first UX pattern encyclopedia (by the author of Front-End-Checklist): per-pattern docs covering when to use, anatomy, accessibility, and concrete implementation guidance, maintained as an open monorepo.
- **Standout:** Per-pattern behavior + accessibility contract written for implementers, in clean markdown that feeds well to an agent — but as reference only, given the license.
- **Fit (medium):** Hype kill on the license: the candidate claimed MIT, but LICENCE.md is a modified MIT restricted to NON-COMMERCIAL use with attribution required — a solo founder shipping commercial extensions cannot copy its code/components without a separate commercial license. Reading the pattern docs as agent context or design reference is fine, and the content (a11y contracts, when-to-use, anatomy per pattern) is genuinely implementer-grade.
- **URL:** https://github.com/thedaviddias/ux-patterns-for-developers

### adobe/leonardo — 2.2k stars · Apache-2.0 · slow (last push 2026-07-08, releases 2026-02)
- **What:** `@adobe/leonardo-contrast-colors` — generates swatches from key colors by TARGET contrast ratio; one definition yields light, dark (`lightness`) and high-contrast (`contrast` multiplier) values. WCAG 2 or APCA.
- **Standout:** The only licensed, scriptable contrast-first generator on this list.
- **Fit (medium):** Build-time only. Pinned devDependency (`1.1.0` exact) in the product repo, run from a token-build script that writes the primitive color tokens; never bundle it in an extension. Request targets with headroom (4.6 / 3.1 / 7.1, not 4.5 / 3 / 7): output can land about 0.005-0.02 below target (upstream issue #299). The generated file, not the library, is the source of truth and still passes the normal contrast check. Do NOT install its MCP (v0.1.0, open breaking bug) or its skill (duplicates this entry).
- **URL:** https://github.com/adobe/leonardo

## Rejected (do NOT adopt without new evidence — reasons recorded)

### oframe/ogl — 4609 ⭐ · Unlicense (npm package.json; NO license file in repo — GitHub /license endpoint 404s) · stale (push 2025-04-13)
- **What:** OGL — a minimal WebGL library (~8KB gzipped, zero deps, ES modules) with a three.js-like API but tightly coupled to raw WebGL; the engine React Bits uses for its animated backgrounds (Aurora, Particles, etc.).
- **Standout:** Genuinely small (~8KB gzip) three.js-like substrate if you already know how to write shaders — but that is a capability, not a quality upgrade.
- **Fit (low):** The 'maintained, releases through 2025' claim is falsified: last push 2025-04-13 (~16 months ago) and last npm publish 2025-01 (v1.0.11). It is also a raw WebGL engine, not a design library — you must write GLSL yourself, so it does not raise visual quality by itself. For this user, paper-design/shaders covers the shader-background need with maintained, designer-tuned components. Only legitimate role: transitive dependency when copying React Bits background snippets. The missing in-repo license file adds ambiguity, though npm declares Unlicense.
- **URL:** https://github.com/oframe/ogl

### barvian/fluid-tailwind — 1781 ⭐ · MIT · stale (push 2025-03-17)
- **What:** Tailwind plugin (fluid.tw) that makes any utility interpolate smoothly between breakpoints via clamp() — ~text-base/xl, ~p-4/8 — with built-in checks that flag inaccessible clamp combos.
- **Standout:** The WCAG-aware clamp generation (refuses inaccessible combos) is genuinely rare — but it is trapped in a v3-only plugin.
- **Fit (low):** No push in ~16 months and Tailwind v4 compatibility is still an OPEN issue (#66). Current shadcn stacks default to Tailwind v4, so this likely will not even install for the user. Bump to medium only if pinned to Tailwind v3; otherwise generate the same clamp() values with utopia-core or hand-rolled CSS variables.
- **URL:** https://github.com/barvian/fluid-tailwind

### superdesigndev/superdesign-skill — 380 ⭐ · MIT · active (push 2026-08-04)
- **What:** The design skill companion to superdesign (superdesigndev/superdesign, ~6.8k stars, open-source AI product design agent): `npx skills add superdesigndev/superdesign-skill` gives Claude Code/Cursor design judgment — find design direction, derive a design system from your codebase, then generate and iterate UI drafts on an infinite canvas.
- **Standout:** The direction-first workflow (explore multiple art directions as drafts before implementing) is the right habit — but you can practice it with impeccable's shape/craft commands without a SaaS login.
- **Fit (low):** The candidate's framing is misleading: its own README says the ~6.8k-star parent VS Code extension is a legacy, separate project (parent last pushed 2026-06-29, license NOASSERTION), so the star halo does not apply. The skill is a front-end for a commercial hosted service — requires installing @superdesign/cli and `superdesign login`. At 380 stars it is a SaaS onboarding funnel, not a self-contained OSS gem, and adds an account/service dependency to the dev loop.
- **URL:** https://github.com/superdesigndev/superdesign-skill
