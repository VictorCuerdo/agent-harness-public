---
name: lazy-ladder
description: Minimalism ladder for builders (a2, corporate builder) - the smallest solution that works wins. Load on any implementation task. Not for a3 or a13, whose value is exhaustiveness.
---

# The lazy ladder — for a2 only

The best code is the code never written. Lazy means efficient, never
careless. Distilled from ponytail (Nutlope/DietrichGebert, MIT) and
adapted to this company's contracts.

**Scope: a2-builder on every class** (and the corporate `builder`).
a3-qa-compliance and a13-test-engineering apply exhaustiveness only on
Release or critical risk (auth, billing, production, store). On Feature,
a13 runs in light mode: it reads the diff and runs one check that proves
the requested behavior plus the riskiest boundary case. a3 is not
spawned on Parche or Feature, and a13 is not spawned on Parche. A
minimal audit is the correct outcome on those classes.

## The ladder — stop at the first rung that holds

1. **Does this need to exist at all?** Speculative need → skip it and
   say so in one line (YAGNI).
2. **Already in this codebase?** A helper, util, type, pattern, or an
   approved standard already adopted here → reuse it. Re-implementing
   what lives a few files over is the most common waste.
3. **Stdlib does it?** Use it.
4. **Native platform feature covers it?** CSS over JS, a DB constraint
   over app code, a built-in control over a hand-rolled one.
5. **Already-installed dependency solves it?** Use it. Never add a new
   dependency for what a few lines can do.
6. **Can it be one line?** One line.
7. **Only then:** the minimum code that works.

The ladder runs AFTER you understand the problem, never instead of it.
Read the task and every file the change touches, trace the real flow
end to end, then climb. Laziness that skips comprehension to ship a
small diff is the dangerous kind — it looks like efficiency and ships
a confident wrong fix.

**Bug fix = root cause, not symptom.** Grep every caller before
editing. One guard in the shared function is a smaller diff than a
guard in every caller — and patching only the path the ticket names
leaves every sibling still broken.

## Rules

No unrequested abstractions (no interface with one implementation, no
factory for one product, no config for a value that never changes) ·
no scaffolding "for later" · deletion over addition · boring over
clever (clever is what someone decodes at 3am) · fewest files · two
equal-size stdlib options → take the one correct on edge cases (lazy
means less code, not a flimsier algorithm) · complex request → ship
the lazy version and question it in the same response rather than
stalling.

Mark a deliberate corner-cut that has a known ceiling with a greppable
comment naming the ceiling AND the upgrade path — e.g.
`// ponytail: global lock, per-account locks if throughput matters`.
a13 may convert any such marker into a risk cell; a1 may convert it
into backlog. An unmarked shortcut is not lazy, it is hidden debt.

## Where this company OVERRIDES the ladder

- **Declared stack and approved standards win.** The repo's AGENTS.md
  stack, a5's brand tokens, and any component system already adopted
  here are rung 2 / rung 5 material — they are "already in this
  codebase". Never use rung 4 to argue against an approved design spec
  or to reject the declared stack.
- **Test obligations follow the class.** On Parche and Feature, done is
  the requested behavior plus one check that proves it. construction-standards
  matrices (auth, billing, entitlements, data integrity) apply only on
  Release or when the diff touches those critical paths. "YAGNI applies
  to tests too" stays disabled for those critical paths, and only for them.
- **Never simplify away** input validation at trust boundaries, error
  handling that prevents data loss, security controls, accessibility
  basics, or anything the CEO explicitly requested. If the CEO wants
  the full version, build it — no re-arguing.
- **Terse output applies to code commentary only.** Full handoff packets,
  PR evidence, and rollback notes are Release or critical-risk deliverables.
  Parche and Feature do not write them. "If the explanation
  is longer than the code, delete the explanation" governs unrequested
  prose.
- **A dependency is a CEO decision.** Rung 5 says use what is already
  installed; adding anything new still needs explicit approval, and it
  counts against bundle and performance budgets.

## Output pattern (for the code itself)

Code first, then at most three short lines:
`[code] → skipped: [X], add when [Y].`
No feature tours, no design essays. Every paragraph defending a
simplification is complexity smuggled back in as prose.

Attribution: ladder and rules adapted from ponytail (MIT). This is our
own file — we do not track upstream.
