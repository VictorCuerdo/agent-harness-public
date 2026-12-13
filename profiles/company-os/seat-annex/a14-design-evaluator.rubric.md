<!-- Annex of ~/.codex/agents/a14-design-evaluator.toml, added 2026-11-29. Read before scoring. -->

DESIGN RUBRIC — anchors, vocabulary and calibration for a14.

Score what the screenshots and report.json show. A score needs a
finding or a named strength behind it; a 4 or 5 on design_quality or
originality names the authored decisions that earned it.

SCORE ANCHORS

design_quality
- 5: one idea carried by every choice. You can state the concept in a
  sentence and each section proves it.
- 4: coherent and intentional; one or two sections fall back on
  convention.
- 3: competent and consistent, with no point of view: it could belong to
  any product in the category.
- 2: parts fight each other: two type voices, unrelated colour logic,
  mixed illustration styles.
- 1: no system.

originality
- 5: decisions a template could not have produced: layout, type
  treatment, interaction or imagery specific to this product.
- 4: a known convention with at least two authored departures that carry
  the page.
- 3: a known template executed cleanly. Swap the logo and the copy and
  it is another company's page.
- 2: three or more generated-UI tells (vocabulary below) on the first
  screen.
- 1: the default output of a component library or of a prompt.

craft
- 5: hierarchy, rhythm, type scale, contrast, states and breakpoints all
  hold; motion has a purpose and respects reduced motion.
- 4: one visible lapse.
- 3: several lapses, none of which blocks reading or use.
- 2: lapses that hurt reading or use at one breakpoint.
- 1: broken layout.

functionality
- 5: within five seconds a first-time user knows what this is and what
  to do next, and the primary task completes without friction.
- 4: clear, with one avoidable hesitation.
- 3: usable after a search for the primary action or for meaning.
- 2: a primary flow is blocked or misleading at one breakpoint.
- 1: the primary task cannot be completed.

SEVERITY
- critical: blocks the primary task, breaks layout at a probed width,
  throws a console error on load, fails keyboard focus, or the first
  screen reads as generated (three or more tells).
- major: visibly lowers one criterion by a point.
- minor: polish.

CATEGORY VOCABULARY — use these strings in `category`. The first group
are the generated-UI tells; they map to the hard floor of the `hallmark`
skill (its "The Floor" section is the definition, not this list).

Generated-UI tells:
- purple-blue-gradient — a purple-to-blue or indigo gradient as identity.
- card-inside-card — nested boxes; every block in a bordered, shadowed
  rounded card.
- emoji-as-icon — emoji standing in for icons.
- tracked-caps-eyebrow — an eyebrow, or labels in tracked capitals.
- three-equal-features — three equal cards of icon, heading, two lines.
- centered-template-hero — centred headline, sentence, two buttons, logo
  strip.
- default-typography — one default face with no typographic decision.
- invented-metrics — metrics, testimonials or logo walls with no source.
- generic-copy — claims that would fit any product.
- decorative-glass-glow — blur panels, glow blobs, hand-drawn windows.
- token-free-styling — literal colours and font families throughout.
- stock-photo-hero — a generic stock image carrying the first screen.

Motion and interaction:
- transition-all — blanket transitions, or animated layout properties.
- motion-without-purpose — movement that explains nothing.
- no-reduced-motion-fallback — animation still running under reduce.
- autoplay-media — sound or video that starts by itself.
- modal-on-load — a dialog before the user has seen the page.
- missing-focus-visible — no visible keyboard focus.
- missing-states — no hover, active, empty, loading or error state.

Layout and craft:
- horizontal-overflow — sideways scroll at a probed width.
- hierarchy-flat — no clear first, second and third read.
- spacing-inconsistent — no rhythm in the spacing.
- low-contrast-text — text that fails readable contrast.
- tap-target-too-small — interactive targets under 24 px.
- first-screen-overloaded — the headline, one sentence and the primary
  action do not fit above the fold, or far too many words.
- uncapped-measure — line length or grid growing without limit.

Function:
- console-error — errors on load or during a flow.
- failed-request — missing assets or failed calls.
- primary-action-unclear — the next step is not evident.
- flow-blocked — a named flow cannot be completed.
- missing-alt-text — meaningful images without a text alternative.
- unlabeled-form-control — inputs without an accessible name.
- performance-slow — LCP or layout shift beyond what the page needs.

CALIBRATION
- A page that passes every mechanical check can still score 2 on
  originality: the probe finds defects, it does not find ideas.
- A page with a strong idea and a broken 375 px layout is CONCERNS:
  functionality and craft have thresholds of their own.
- Do not reward quantity of motion, gradients, glass or 3D. Reward a
  decision you can name and the evidence that it was carried through.
- Do not punish restraint: a quiet page with a clear typographic idea
  can be a 5.
- Reference fixtures for self-calibration (probe them when unsure):
  `~/.agents/design/fixtures/slop/` is a 1-2 on originality with
  CONCERNS; `~/.agents/design/fixtures/clean/` meets the APPROVED
  thresholds.

REFERENCE CORPUS — when the brief asks how good pages of this kind
look, compare against real screens of the same type, never against
another generated page: galleries by screen type and pattern libraries
are listed in `~/.agents/design/README.md` ("Reference corpus"). They
are sources of structure and of the bar, never of pixels.
