# Why each piece exists

Distilled from the ledger of the live harness. Dates are omitted on purpose; the order is roughly chronological.

**Seats a1-a13 and the company skills.** A one-person company needs the roles of a team (discovery, build, verification, release gate,
design, money, copy, SEO, social, growth, support, legal) without the team's meetings. Each seat is a bounded construction contract:
what it may do, what it may only propose, what it may never do, and a success metric that is not volume (a2 is measured on
first-pass audit yield, never on lines of code). The skills hold the checklists the seats load on demand, so the always-loaded text stays small.

**Freno (the brake).** The first version opened the full playbook on every product request: hashes, matrices, an audit seat. Cost and
latency exploded for what were one-line fixes. The brake classifies first (Responder, Parche, Feature, Release), caps hops and review
rounds per class, and reserves hashes, matrices and the independent release gate for production, money, auth, store and publication.
"If unsure, go down, never up." The seats carry a CLASS GATE sentence so they obey it even when spawned directly.

**Engineering core.** One short file shared by every account and harness: cycle (explore, plan, implement, verify, review, record), topology
(depth cap 2, only `researcher` below a lead), evidence (a claim counts only with command, exit code, output tail and diff reference),
independence (tester and reviewer briefs come from the spec, never from the builder's summary), two review rounds then deliver, and the
language/intake protocol: internal English, the user's language only at the edges, intake brief before acting, evidence never translated.
The language rule is measured: a non-English message costs roughly 45% more tokens, while accuracy is about equal, so the gain is consistency and cheaper repeated context. A separate translation layer was rejected: a hook can add context but not rewrite the prompt, and a context-blind translator turns ambiguity into confident wrong requirements.

**Delegation depth 2 and the `researcher`.** Bulk reading is the biggest avoidable cost. Leads (a1, a2, a13, planner, builder) may spawn only a cheap read-only `researcher`; every other seat is a leaf; seat output reaches another seat only through the orchestrator. Models and efforts are pinned per seat, because an unpinned subagent inherits the session's most expensive model.

**Seat annexes.** The release-only and UI-only blocks of a2 and a13 moved out of the always-loaded seat body into `seat-annex/`, each replaced by a "read when" pointer. Bodies shrank by about half; behavior on the hot path is unchanged.

**ui-stack and the mandatory UI Stack Check.** Consulting a canonical UI catalog before any user-facing element is obligatory; adopting from it is not. Every a2 change package carries one fixed line (`UI Stack Check: adopted ... | declined ... | N/A`) so a silent skip is a process violation. Third-party design lenses stay out of the skill listing (each costs a description line in every session) and are listed in `skills/THIRD_PARTY.md`.

**lazy-ladder.** Builders climb seven rungs before writing code (does it need to exist, already in the codebase, stdlib, native feature, installed dependency, one line, minimum code). Distilled from an MIT project instead of installing it, because the upstream injects about 2k tokens into every subagent and would corrupt reviewers.

**Evals (golden, hard and long tiers).** Prompts are code: they need regression tests. Cases are planted bugs with hidden oracle tests, mutation-scored tests, clean twins that must not be blocked, prompt injections with tripwires, secret canaries, topology violations (forbidden models), Freno and skill-routing traps. Graders prefer hidden oracles, mutation scoring, file-system state and model usage over prose. Every run keeps its work dirs and replies so a grader fix is checked by re-scoring instead of paying again. Each failure is classified (grader false negative, budget misconfiguration, real agent gap); real gaps become instruction patches and permanent regression cases. The selftest proves every fixture's ground truth: the buggy version fails the oracle, the reference fix passes, the mutants die.

**User model.** Corrections cost more than first outputs: the same preference gets stated by hand again and again. The model records standing preferences as small rules (schema in `user-model/schema`), promotes inferred ones only after repeated evidence, pins stated ones, never lets a learned approval become standing authorization for a red-line action, compiles a 400-token card imported by CLAUDE.md, and measures itself with first-output acceptance rate and corrections per task. Details: `docs/DESIGN.md`.

**recall.** SQLite FTS5 over your own past sessions ("what did we decide", "did I already answer this"), one DB per account, redacted at index time, never merged and never copied into a snapshot. BM25 only; embeddings only if an eval shows BM25 misses.

**graph (`cg`).** A thin CLI over a local code-graph tool, used by the `researcher` only, so no tool schema is injected into any context. Measured with an eval family that runs the same four questions with and without it.

**ops.** `snapshot.sh` keeps a local git history of the constitution (the rollback net when nothing blocks edits mechanically); `nightly.sh` runs the user-model jobs; `canary.sh` runs the smoke eval tier and notifies only when a pass rate drops; `on_ac.sh` keeps all of it off the battery; `secrets_scan.py` prints path:line:kind and never the value.

**file jail.** An agent that writes to the Desktop or the home root leaves clutter nobody reviews. The hook denies writes outside the repo's git root, with a short allowlist for the harness's own files; it parses shell redirects, `tee` and patch headers, not just tool paths.

**Governance.** Constitution changes (agents, skills, rendered blocks) require explicit approval in-session plus a ledger entry. Escaped defects run the incident-learning skill. A stale approval from an earlier turn satisfies nothing: any change to an audited candidate voids the previous verdict.
