# Motion API rules (React) — read before writing Motion code

Own-words rules for the `motion` package (v12/v13 share one API; v13's only break is
that styled-components/Emotion users must pass `isValidProp` to `MotionConfig` or wrap
with `motion.create()`). They cover API correctness only. When, how long and how much to
animate stays with micro-interactions (binding) and motion-craft (values). Re-check with
context7 before a major upgrade.

Adapted from motiondivision/ai-kit `plugins/motion/skills/motion/best-practices/`
(commit 1e42494; manifests declare MIT, no LICENSE file upstream). Nothing copied verbatim.

## Imports
- Client code: `import { motion } from "motion/react"`. Never `framer-motion`, and never
  both packages installed.
- Server components: `import * as motion from "motion/react-client"` (elements only).
  Hooks, `AnimatePresence` and `MotionConfig` need `"use client"` and `motion/react`.

## MotionValues
- Never call `.get()` while rendering; read inside effects/callbacks or
  `useTransform(() => ...)`. Subscribe with `.on("change", fn)`.
- `useTransform(value, inputRange, outputRange)` or the function form. The
  `useTransform(value, fn)` form is deprecated.
- A value driven through `style` ignores the `transition` prop; animate the source value.

## Presence, layout
- `AnimatePresence` stays mounted; the condition and a stable unique `key` live inside it.
  `mode="wait"` for in-place swaps; `popLayout` needs a non-static parent and a forwarded
  `ref` on custom children.
- Use `layout` instead of animating width/height/top/left. Shared element = same `layoutId`
  moved between places; make it unique per instance (`useId()`).
- Height to/from `auto`: animate `height` inside `AnimatePresence` with `overflow: hidden`.
  It runs layout every frame: small content only.
- `Reorder` is pointer-only: add a keyboard way to move items.

## shadcn exit animations (check `shadcn info --json` for the base first)
- Base UI (default): pass a `motion` element through the part's `render` prop (not
  spread props). Parts that unmount themselves (Popover, ContextMenu): hoist their
  `open` state, put `keepMounted` on `Portal`, wrap in `AnimatePresence`. Exit must
  animate opacity, transform, filter or clip-path so Base UI can detect it.
- Radix: `asChild` plus a `motion` child; hoist `open`/`value` state; render the
  part that accepts `forceMount` inside `AnimatePresence` with `forceMount` set (Radix
  parts only, never DOM elements).

## Reduced motion
- One `<MotionConfig reducedMotion="user">` at the root: transform and layout animations
  switch off, opacity and colour stay. Substitutions per micro-interactions rule 1.

## CSS or Motion
CSS when in doubt (micro-interactions rule 3). Use Motion only for what CSS cannot do:
- exit animations of removed elements; layout and shared-element moves; height `auto`;
- drag/swipe/reorder; interruptible springs and gestures; dynamic or exit staggers.
CSS covers: class-driven colour/opacity/shadow, hover/focus/press, spinners and shimmer,
mount fade via `@starting-style`/`@keyframes`, short fixed staggers (`transition-delay`).
