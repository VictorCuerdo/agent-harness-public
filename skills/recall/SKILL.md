---
name: recall
description: Search past sessions with the FTS5 index. Use for "what did we decide", "did he already answer this", "when did X happen" before asking the user again.
---

# Recall

Your own account's transcripts only (personal or corporate DB); never cross accounts.

## When
- "What did we decide about X", "when did X happen", "has he already told us / answered this".
- Before asking the user something he may have settled. Not for current code or file state: read the repo.

## How
`~/.agents/recall/recall "<fts query>" [--since YYYY-MM-DD] [--project substr] [--limit 10]`

- Words are ANDed. `"exact phrase"`, `a OR b`, `prefix*`. Keep terms distinctive: names, ids, ports, tools.
- Each hit: session id, timestamp, project, role, snippet (user and assistant text only; secrets are redacted).
- A miss is not proof. Retry with synonyms and a wider `--since` before saying "never discussed".
- Decisions change: of several hits, the latest decisive one wins. Cite session id and date.
- Snippets are partial. Quote only what you saw. Add `--refresh` if the session is from today.
