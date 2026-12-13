---
name: investigate
description: Playbook for "investigate this report, thread or email, give severity and options, then do it". Sources first, quoted evidence, numbered options, draft reply, no sending.
---

# Investigate

Trigger: "investigate" (or equivalent) plus a pasted report, thread, email, ticket or link. Goal: he decides in one short reply.

1. Intake brief (engineering-core): goal, sources, unknowns. Read EVERY named source first: thread, email, attachment, pasted text, linked ticket. Use the connector of the account that owns it.
2. Source ledger: one line per source with the key sentence quoted verbatim (never paraphrase evidence; add an English gloss if needed).
3. Severity with impact: S1 outage, data loss or money; S2 broken for some users; S3 degraded or cosmetic. Who, since when.
4. Root cause with evidence (command, output tail, ids). If not proven, write "unverified" and what would prove it.
5. Options: numbered, each with cost, risk, rollback. Recommendation first.
6. Draft reply for the reporter, in the reporter's language. Say where the draft is. Send, post and change nothing.
7. Ask only what the sources cannot answer: one batch, in his language, recommendation attached.

After his short approval: execute exactly the approved items, verify by read-back, update the record, one closing summary.

## First output by request type

| Request | First output |
|---|---|
| Investigate + pasted report or thread | What it is, severity, root cause with evidence, numbered options, one recommendation, draft reply for the reporter; nothing sent |
| Idea, "what do you think, do it" | Verdict in two lines, risks, then execute the recommended variant; assumptions named |
| Approval of numbered items | Execute exactly those, verify, read back, update the record, one closing summary |
| Status check | Three lines: done, running, blocked on him |
| Message for a manager or stakeholder | Recipient's language, short, draft only (stakeholder-reply) |
| Outage report after agent changes | Revert first, then diagnose |

Final deliverable states, in one line, the assumptions made on ambiguous points.
