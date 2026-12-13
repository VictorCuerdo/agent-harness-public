---
name: run-ledger
description: Ledger and status protocol for unattended or background runs - start, goal, irreversible actions, read-backs, end, journal update, three-line status at each milestone.
---

# Run ledger

Use for any run he will not watch: background agents, scheduled work, long autonomous tasks.
Ledger: `<dir>/run-ledger.jsonl` (`<dir>` as in user-model). One JSON line per event, no secrets:
`{"ts","run":"<id>","ev":"start|action|readback|milestone|end","what":"...","irreversible":false,"rollback":"...","evidence":"cmd | exit | tail"}`

1. start: goal, scope, stop condition, what is out of bounds. Optional, only when the caller states one: `budget_stop: <usd or token ceiling>`; on breach stop, write the end record with the blocker and push the three-line status.
2. Before an irreversible action (publish, send, delete, production write, money, auth, migration): ev=action with the rollback. After it: ev=readback with command, exit code and output tail. If the read-back differs from intent, revert first, then diagnose.
3. At each milestone: update the journal or tracker the project keeps (same step) and push three lines: done, running, blocked on him.
4. Fan-out: each agent brief carries a status file path. Read the files; do not poll agents. Push one summary per milestone.
5. end: outcome, open items, where the evidence is. Not finished means say so with the blocker.
