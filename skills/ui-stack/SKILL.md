---
name: ui-stack
description: Canonical UI stack (shadcn/ui, Lucide, Motion, GSAP) and the MANDATORY UI Stack Check. Load before specifying (a5) or implementing (a2) any user-facing UI element.
---

# UI Stack — canonical catalog + the mandatory check

One catalog for every product. Consulting it is obligatory; adopting
from it is not. Versions/commands verified against official sources
2026-08-04; the shadcn, Magic UI and Motion parts were rechecked
2026-11-22. When precision matters (a dependency decision, a breaking
major), re-verify via the context7 MCP or npm before relying on a
number below.

## The UI Stack Check (binding)

Before ANY user-facing UI element is specified or built (component,
icon, animation, loader, empty state, page section), answer: is a
piece of this catalog the most adequate base for it? Then record the
outcome as this EXACT one-liner:

```
UI Stack Check: adopted <item> | declined — <reason> | N/A — no UI surface
```

The line is UNCONDITIONAL: it appears in EVERY a2 change package (N/A
when the change has no UI surface) and in every a5 spec that names a
UI element. a3 audits its presence via construction-standards (a2
side) and brand-systems' delivery package (a5 side). Hand-rolling or
"no component at all" are legitimate outcomes — when they win on the
smallest-solution principle, bundle budget, or fit — but a silent
skip of the check is a process violation.

Canonical precedence (this catalog NEVER overrides; other files
reference this chain instead of restating it): security/legal >
accessibility (WCAG 2.2 AA, prefers-reduced-motion) > repo stack
contract and approved architecture > brand tokens and the approved
brief > micro-interactions' binding motion rules > the smallest
solution that meets the spec (a2 formalizes this via lazy-ladder,
which is scoped to a2 alone — a5 applies the plain principle, never
the skill) > catalog defaults.

Dependency rule: copy-to-code source becomes product code (audited,
MIT attribution kept where the source carries it). The baseline
packages `shadcn init/add` auto-pulls — the chosen base's primitives
(Base UI by default, `radix-ui` with `-b radix`), `cn` (replaces
`clsx` + `tailwind-merge` since 2026-09; older repos keep both until
`shadcn migrate cn`), `class-variance-authority`, `tw-animate-css`,
and the `shadcn` package that serves `shadcn/tailwind.css`
(removable with `shadcn eject`) — plus `lucide-react` are
BLANKET-APPROVED by the CEO directive that created this catalog and
its widening on 2026-11-22 (see ~/.agents/CHANGELOG.md,
entries "ui-stack baseline"): record their arrival in the change
package, no further approval needed. Anything else `init` adds needs
approval. EVERY other runtime package — motion, gsap, lottie, @mantine/*, @heroui/*, and anything a
registry component pulls beyond the baseline (e.g. Aceternity pulling
motion) — still needs explicit CEO approval in-session and counts
against a4/a13 bundle and performance budgets.

CONFLICT DELEGATION (CEO directive 2026-08-04): when a catalog piece,
gems-annex entry, or installed design lens overlaps or conflicts with
another (hallmark vs gpt-taste, a gem duplicating a Tier-1 default,
two gems covering the same job), the seat doing the work decides —
a5 for specs, a2 for implementation — and declares the choice and
reason in the spec / check line. This delegation covers CHOICE only:
it never bypasses the precedence chain, the dependency rule, license
restrictions flagged in the annex, or any approval gate.

## Tier 1 — defaults (first choice, in this order)

- **Components: shadcn/ui** — copy-to-code (TSX lands in the repo;
  MV3 no-remote-code holds). CLI v4: `npx shadcn@latest init` once per
  repo, `add <component>`. Three bases: **Base UI is the default since
  2026-07**; Radix via `-b radix`, React Aria via `-b aria`. Never mix
  bases in one repo and never migrate an existing Radix repo unasked.
  Before writing component code run `npx shadcn@latest info --json`
  (base, Tailwind version, icon library, installed components) and
  `docs <component>`: Base UI composes with `render`, Radix with
  `asChild`. Docs target Tailwind v4. Preview any add with `--dry-run`
  or `--diff`. Theme as a unit with a preset (`init --preset`,
  `apply --preset`).
- **Icons: lucide-react** (v1.28+, ISC) — tree-shakable via named
  imports (never dynamic icon maps), offline, MV3-safe. It is our
  default; shadcn presets can set another icon library, so pass a
  Lucide preset or read `iconLibrary` from `info` before assuming.
- **Animation: motion** (v12, MIT) — `npm i motion`, import from
  `"motion/react"` (NOT framer-motion). ~35 kB full; prefer
  LazyMotion + `m` (~6 kB) in extension popups. MV3-safe. The
  micro-interactions skill's motion rules bind every use. API rules
  and the shadcn exit-animation recipe: `references/motion-api.md`;
  read it before writing Motion code.
- **Micro-interactions: Amicro** — load the micro-interactions skill;
  its catalog and binding rules govern that whole category.

## Component registries (ride the shadcn CLI; copy-to-code)

The CLI auto-resolves these namespaces from the official registry
index and writes the namespace into `components.json` (CLI 3.0+). The
shadcn MCP does not: it sees only registries already in that file:

- **Magic UI** — `npx shadcn@latest add @magicui/<name>`. Free/MIT
  set (79 components, checked 2026-11-22); Pro is paid (token). About
  a third declare `motion`; about half declare no npm dependency
  (marquee, grid/dot patterns, shimmer/rainbow buttons, device
  mockups, terminal) and are the extension-safe subset. Read the
  item's `dependencies` in the registry JSON before adopting; never
  assume. Few sources honor `prefers-reduced-motion` (7 of 80): a2
  adds the guard on copy (motion rule 1). Some items add keyframes to
  the global stylesheet: in a content script scope them or decline.
  Landing surfaces first; popups only for the no-dependency subset.
  Do NOT install its MCP (`@magicuidesign/mcp`) or its agent skill:
  the CLI already serves this registry.
- **Aceternity UI** — `npx shadcn@latest add @aceternity/<name>` (or
  the direct registry URL). Pulls `motion clsx tailwind-merge`. Heavy,
  showy components: landing surfaces yes; extension popups only past
  a bundle check.
- **21st.dev** — community registry/marketplace for browsing. Its
  "21st MCP" needs an API key (21st.dev/mcp) and is NOT installed;
  treat the site as a browsing source only.
- Search before hand-writing: `npx shadcn@latest search @magicui -q
  "<term>" -l 10` (or `view @ns/item`).
- Non-`@shadcn` sources (namespaces, URLs, `owner/repo/item` GitHub
  registries) can write any project file: `add --dry-run` first, and
  reject items that touch agent or CI files.
- Chat/agent UI: shadcn chat components and AI Elements patterns are
  copy-in with no package.

## Icon fallbacks (an a5 call)

When Lucide lacks the glyph or the brand needs a different voice:
`@phosphor-icons/react` (weights) · `@tabler/icons-react` (breadth) ·
`@heroicons/react` (Tailwind-flavored). All MIT/offline/MV3-safe.
**Iconify (`@iconify/react`): the default `<Icon>` fetches icon data
from Iconify's API at RUNTIME — forbidden in MV3 and in any offline
surface.** Only its offline mode (per-set `@iconify-json/<prefix>`
data + the offline entry) is acceptable, and only when a set exists in
no dedicated package.

## Animation beyond Motion (each = CEO-approved dependency)

- **GSAP** (v3.15) — 100% free since v3.13 including all formerly-paid
  Club plugins (SplitText, MorphSVG, ScrollSmoother…), bundled in the
  public `gsap` package. NOT MIT: custom "Standard" license — free for
  our use; only animation-builder products competing with Webflow need
  permission. Use for complex timeline/scroll work Motion can't do
  cleanly; gpt-taste's GSAP mandates stay subordinate to motion rules.
- **AutoAnimate** (`@formkit/auto-animate`, ~3 kB) — one-hook
  list/DOM transitions; the cheapest yes in the whole catalog.
- **Lottie** — canonical: `@lottiefiles/dotlottie-react` (.lottie
  preferred, ~80% smaller). **MV3 blocker by default: its WASM engine
  (~500 kB) loads from a CDN.** In extensions: ship the .wasm in the
  bundle, point to it via `setWasmUrl(chrome.runtime.getURL(...))`,
  and add `wasm-unsafe-eval` to the extension CSP — or fall back to
  lottie-web's `lottie_light` build (no eval). Legacy `lottie-react`
  is not for new work.

## Gems annex (indie catalog — part of the check)

`references/gems.md` holds 44 additional repos verified 2026-08-04
(stars, push, license, adversarial fit review; adobe/leonardo added
2026-11-22): 25 adopt-freely, 16 situational with stated caveats, 3
rejected with reasons. Consult it
during the UI Stack Check whenever Tier-1 defaults don't fit or a
surface deserves a signature moment. Highlights by job — components
with taste: smoothui · cult-ui · kokonutui · motion-primitives ·
animate-ui; premium details: pqoqubbw/icons · number-flow · ldrs ·
embla; landing motion: lenis · tailwindcss-motion · paper-design/
shaders; color+type: tweakcn · evilmartians harmony/harmonizer ·
capsize · modern-font-stacks; landing blocks: tailark · page-ui.
Gems are NEVER blanket-approved: the dependency rule applies
unchanged, and license flags in the annex bind (e.g. animate-ui's
Commons Clause, unlicensed tools usable only hosted).

## Full component libraries (exception, never default)

**Mantine** (v9) or **HeroUI** (v3, Tailwind 4, ex-NextUI) only when a
product genuinely needs a batteries-included framework (dense
dashboard-class UI) AND the repo's stack contract says so — that is a
stack decision (a2 may propose, never execute) plus CEO dependency
approval. Never mix them with shadcn on the same surface without an
explicit a5 ruling.

## MV3 / extension rules (binding)

No runtime-fetched code, icon data, or WASM — everything ships inside
the bundle. Copy-to-code is preferred over dependencies for exactly
this reason. Every addition passes the bundle/perf budgets (a4, a13);
popup startup weight matters more than landing-page weight. Animations
must be renderable in a static state for a13's visual baselines.

## Design lenses (third-party skills — a5/a2 judgment)

Five third-party lenses: `hallmark` (v2, anti-slop floor and gates;
listed skill, also reachable from a5) · `gpt-taste` · `motion-craft`
(Emil Kowalski's animation craft: exact easings/springs +
review/improve workflows) · `web-interface-guidelines` (Vercel's
rule-per-line, agent-testable UI checklist) · `taste-study`
(reverse-engineer an admired site's design DNA; Playwright MCP;
UNLICENSED — personal use only, never vendor its output verbatim into
shipped assets; listed skill). None is mandatory; overlap between them
(notably hallmark vs gpt-taste) is resolved by CONFLICT DELEGATION
above — pick per surface, declare the choice. All of them sit BELOW the
precedence chain: tokens, motion rules, accessibility, and approved
briefs always win. motion-craft guidance is subordinate to
micro-interactions' binding motion rules.

Optional slop scan (use-time, never a hook): `DO_NOT_TRACK=1 npx -y
impeccable@4.10.0 detect --json <path>` (exit 2 = findings, 1 = scan
failed). The first run downloads a checksum-verified engine binary to
`~/.impeccable/bin/`: ask the CEO before the first run on a machine.
Never run its installer or log in.

## Tooling (installed MCPs — ~/.codex/config.toml)

- **shadcn CLI first, MCP optional per project.** The MCP (7 tools,
  about 1k tokens of schema per request) searches and views items from
  the registries configured in that repo's `components.json` and
  returns the `add` command; it does not install, and with no
  `components.json` it sees nothing. Set it up per project only
  (`npx shadcn@latest mcp init --client claude`). The CLI (`search`,
  `view`, `docs`, `info`) does the same with no standing cost and is
  the default; always pass a registry, a query and a small limit.
  Since 2026-11-22 it is not registered at user scope (Claude or
  Codex): add it per project when a repo has `components.json`.
- **context7 MCP** (2 tools, cheap) — current library docs into
  context; use it before coding against any catalog library so APIs
  aren't guessed from stale memory.
- **figma MCP** — configured but DISABLED (needs interactive OAuth:
  enable in config.toml, then `codex mcp login figma`). Enable only
  when working from Figma designs.
- Claude Code mirror: the same servers live at user scope in
  `~/.claude.json` — context7 enabled, figma disabled (remove it from
  disabledMcpServers and authenticate via `/mcp`).

**Editable diagrams (on demand, no harness dependency):** write
Mermaid (`docs/diagrams/<name>.mmd`), then `npx @excalidraw/cli@1.1.2
mermaid <name>.mmd --out <name>.excalidraw` (optionally `render ... --out
<name>.svg`); the CEO opens the file in the Excalidraw web app to edit.
Never hand-write `.excalidraw` JSON; no MCP, no login.

## Ownership

a5 specifies WHICH piece and why (this check + tokens + states) · a2
installs and integrates (dependency approval first; copy-to-code lands
in a2's paths as audited product code, MIT attribution kept where the
source carries it) · a13 verifies accessibility, performance, visual
determinism · a3 audits the change package, including the UI Stack
Check line. Nobody ships UI straight to a live surface.

## Optional lenses (read on demand)
Third-party design lenses (not shipped: see `skills/THIRD_PARTY.md` for source, commit and licence). When installed, read on demand:
- `~/.agents/skills/gpt-taste/SKILL.md` - landing/marketing surfaces only.
- `~/.agents/skills/hallmark/SKILL.md` - greenfield pages, audits, redesigns.
- `~/.agents/skills/motion-craft/SKILL.md` - animation craft and review.
- `~/.agents/skills/taste-study/SKILL.md` - reverse-engineer a site's design taste.
- `~/.agents/skills/web-interface-guidelines/SKILL.md` - web UI quality checklist.
They stay out of the always-loaded skill listing (each adds a description line to every session): link one into the account's skills dir only when a task needs it.
