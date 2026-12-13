# recall: FTS5 over past Claude Code sessions

Python 3 stdlib only. One SQLite DB per account, never merged:

| Account | Transcripts read | DB |
|---|---|---|
| personal | `~/.claude/projects` (projects classified personal) | `~/.claude/recall/recall.db` |
| corporate (corporate) | `~/.config/claude-corporate/projects` plus corporate-classified projects under `~/.claude/projects` (per `user-model/accounts.json`) | `~/.config/claude-corporate/recall/recall.db` |

Files are 0600 in 0700 dirs, outside `~/.agents` so `ops/snapshot.sh` never copies them. Keep it that way.

    recall_index.py [--root HOME] [--account personal|corporate|all] [--full] [--stats]   # incremental; --full rebuilds
    recall "<fts query>" [--account personal|corporate] [--since YYYY-MM-DD] [--project substr] [--limit 10] [--root HOME] [--refresh]

- Indexed: top-level transcripts only; `user` and `assistant` text blocks. Skipped: tool calls and results, thinking, sidechains/subagents, `isMeta`, `<system-reminder>` blocks, `-private*` scratch/eval dirs.
- Redaction at index time with `user-model/bin/umlib.redact` (same patterns as the user-model lint).
- Incremental: per file `(mtime, size, byte offset)`; appended transcripts are read from the stored offset; a shrunk file is re-read. Nightly step in `ops/nightly.sh`.
- `recall` defaults to the caller's account (`CLAUDE_CONFIG_DIR` containing `claude-corporate` means corporate). It builds the DB if missing; `--refresh` runs an incremental pass first.
- `--root` is a HOME-like directory (fixtures: `evals/fixtures/G_recall`).
- Ceilings (marked `ponytail:` in code): messages are capped at 20,000 chars; BM25 only, no embeddings (add them only if an eval shows BM25 misses); a project reclassified between accounts leaves stale rows in the old DB until `--full`.
- Tests: `python3 -m unittest ~/.agents/recall/test_recall.py`.
