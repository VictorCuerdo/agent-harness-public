# Design notes: the user model and the account layout

## Accounts and roles
Claude Code can run several accounts side by side, each with its own config dir (`CLAUDE_CONFIG_DIR`). The harness knows two **roles**:
`personal` (profile company-os) and `corporate` (profile corporate-ops). The eval suite, user model and recall are keyed by role; the first
account of each role wins. Corporate transcripts are labelled and indexed only through the corporate account; the two data sets are never merged.
Why: an employer machine may have to be returned, and corporate context must not leak into personal rules (or the other way round).

## Where things live
```
~/.agents/                       code, rendered config (harness.json), ledger (CHANGELOG.md); no data
~/.local/share/agent-harness/    evals/results, spend, snapshots, logs, dist/ (generated packs)
<config_dir>/user-model/         data of that account (local git, no remote): rules.jsonl, card.md, contexts/, people/,
                                 inbox.jsonl, tombstones.jsonl, metrics.jsonl
<config_dir>/recall/recall.db    FTS5 index (0600 in a 0700 dir)
```

## Rule schema (`user-model/schema/rule.schema.json`)
```yaml
id: comms.outbound.draft-only
scope: {account: both, contexts: [outbound-comms], projects: ["*"]}
when: "a task would send a message, email or reply to another person"
do: "write a draft and stop; name where the draft is"
autonomy: draft            # act | act-notify | draft | ask
kind: approval-default     # approval-default | rejection-default | format | priority | delegation | intervention | output-shape
source: stated             # stated | inferred
support: {for: 3, against: 0, sessions: 2, last_seen: 2026-01-01}
confidence: 0.7            # Wilson lower bound of for/(for+against)
status: candidate          # candidate | active | pinned | retired
evidence: ["<sessionId>#<turn>"]   # pointers, never copied text
expires_if_unseen_days: 120
```
- Promotion: `candidate` becomes `active` at 3 supporting observations across 2 or more sessions with confidence >= 0.7. An explicit standing statement ("always", "from now on") becomes `pinned` at once. Rules unseen for 120 days fall back to `candidate`.
- **Hard limit:** a learned approval pattern never becomes standing authorization for a red-line action (publish, money, production, auth, legal, store). There the model improves the *ask*: one batch, numbered, recommendation first, rollback named.
- Conflicts: what the user says now wins, always. A contradiction on an inferred rule proposes a narrower scope before retiring it; pinned rules change only by explicit statement; when personal and corporate rules disagree, the account in use wins.
- `forget <rule|person|topic>` writes a tombstone so the miner cannot re-learn it. A full wipe is deleting the directory; nothing depends on it.
- `people/*.yaml` profiles use an allowlist schema (unknown keys fail the linter) and a deny-term linter rejects sensitive categories (health, religion, politics, sexuality, ethnicity, finance, legal trouble, family conflict, personality typing). Profiles are empty by design: fill them only with what the person would be comfortable seeing.

## How agents consult it
| Layer | Gets | Budget |
|---|---|---|
| main session | `card.md` via `@import` in CLAUDE.md: top pinned and active rules | <= 400 tokens, always |
| main session at intake | one context pack chosen by request type (`user-model` skill) | <= 600 tokens, on demand |
| comms | one person profile, only when that person is the requester or recipient | <= 120 tokens |
| leads and seats | the 3-5 rules relevant to the brief, pasted by the orchestrator | <= 150 tokens |
| researcher, reviewer, tester | nothing (independence rule) | 0 |

## How it is built
1. `label_turns.py` (cheap model, nightly, incremental, budget-capped): labels each user turn (NEW_TASK, APPROVE, APPROVE_PARTIAL, REJECT, CORRECT with a reason, ANSWER, STATUS_CHECK, STEER, INFO). Secrets are redacted before any text reaches a model. Labels hold pointers, not text.
2. `metrics.py`: first-output acceptance rate (FOAR: share of tasks whose first deliverable is followed by APPROVE or a new task with no CORRECT) and corrections per task (CPT), per account, project and request type.
3. `digest.py`: weekly one-screen digest (promoted, new candidates, conflicts, retired); answer in your usual form ("1 yes, 2 no") with `--apply`.
4. `compile.py`: rules to `card.md` and `contexts/*.md`, rewritten only on change so the cached prompt prefix stays stable.
5. `lint.py`: schema, deny terms, credential patterns, tombstones. Exit 1 on a violation.
6. `seed.py`: optional; seeds rules from your `type: feedback` memory files using a seed table you keep in your data dir (`user-model-seeds.json`, format in `user-model/seeds.example.json`). Ships empty.

Success criterion used by the original build: FOAR up 15 points and CPT down 30% after four weeks, guard metric (reversed autonomous actions on irreversible classes) at zero; if the decision-prediction tier does not beat a majority baseline, fix the miner before shipping the card.
