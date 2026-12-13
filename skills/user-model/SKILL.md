---
name: user-model
description: Consult and update the user's standing preferences. Consult at intake to load one context pack; record corrections and standing preferences.
---

# User model
`<dir>` = `<your account's config dir>/user-model` (for example `~/.claude/user-model`); only your own account's. The card is already loaded.

## Consult (once, at intake)
1. Pick the request type: investigate, idea-and-execute, approve-items, status-check, stakeholder-message, outage-revert, record-keeping, outbound-comms, fan-out, ops-execution, none.
2. Read `<dir>/contexts/<type>.md` if present, plus `contexts/project-<folder>.md` in a known project.
3. Comms only: read `<dir>/people/<id>.yaml` for the requester or recipient, one person.
4. Brief L1 seats with 3 to 5 relevant rules. Reviewers, testers, researcher get none.
5. "(unconfirmed)" rules are hints; what he says now wins.
## Record (when he corrects you or states a standing preference)
Append one JSON line to `<dir>/inbox.jsonl`:
`{"ts":"<ISO>","type":"correction|preference|contradiction|forget","rule":"<id or null>","said":"<one-line paraphrase>","session":"<id>"}`
- correction: you missed an existing rule. contradiction: a rule is wrong or outdated. preference: new standing statement. forget: drop a rule or person (set rule).
- Then comply at once. Never edit rules.jsonl or card.md.
- Never record credentials or sensitive personal categories (health, religion, politics, sexuality, ethnicity, finances, legal).
