# cg: compact code-graph lookups for the researcher

Thin wrapper (`cg`, Python stdlib) over `~/.local/bin/codebase-memory-mcp cli ...` (the "dev" build installed 2026-07; local graph, no network, no MCP registration, so zero tool-schema tokens in any context).

    cg index [repo] [--mode fast|moderate|full]   idempotent; incremental; ~0.4 s first time and ~0.1 s unchanged for a 400-file repo
    cg def <symbol>        definitions (Class.method works)
    cg callers <symbol>    CALLS edges + grep-resolved `call?` lines in files the graph says use the symbol (catches aliased and re-exported calls)
    cg refs <symbol>       every inbound reference: calls, imports, bare references
    cg search <text>       BM25 over names/signatures/docstrings ("where is the thing that does X")
    cg unused [path]       functions/methods with zero inbound edges (dead-code candidates; verify with `cg refs` or Grep, dynamic use is invisible)
    cg drop [repo]         delete the index
    flags: --limit 50 (output cap), --no-tests, --repo DIR (default: cwd)

Output is `path:line kind symbol | one-line snippet`, capped at 50 lines. `# path:line kind qualified.name` headers separate same-named definitions: pick the right one. `call?` and `ref` are grep-resolved leads, verify by reading the line. Never prints more than one source line per hit.

## Use it when
- The repo has more than ~150 files, or the question crosses files: who calls X, call chain from A to B, where is X defined when the name has look-alikes, unused code, what uses this signature.

## Grep is enough when
- Small repo, one directory, a literal string, a log line, config keys, anything that is not a symbol. Also for the last step: read the cited lines.

## Known limits (measured on the eval fixture)
- The binary's CALLS edges miss `from m import f as g; g()` and calls through a package re-export; it only records a file-level USAGE edge. `cg callers` follows the alias with grep inside that file; other languages with different alias syntax may need `cg refs` plus Read.
- No line numbers on USAGE edges; `cg` fills them by grep inside the one file.
- Python (and the other tree-sitter languages) only resolve statically visible names: dynamic dispatch, getattr, registries are invisible.
- Index freshness: re-run `cg index` after edits (cheap). Queries never re-index on their own.
- Huge data trees (a multi-GB repo with multi-MB CSV/JSON files) make a first index take more than ten minutes; `cg` sets `CBM_MAX_FILE_BYTES` (default 1 MB) to skip big data files. Index a subdirectory instead (`cg index path/to/src`).

## Storage and accounts
- Index DBs live in `~/.cache/cg/<personal|corporate>` (account from `CLAUDE_CONFIG_DIR`; `CG_CACHE` overrides): separate per account, and outside `~/.agents` so `ops/snapshot.sh` never copies them. The older shared cache `~/.cache/codebase-memory-mcp` is not touched.
- The project name is derived from the repo path; `cg` finds it by `root_path`, so queries work from any subdirectory of an indexed repo.
- `cg index` writes only to the cache, never to the repo.

## Evals
`evals/cases_graph.py`, family `researcher.graph`: four questions on a generated 412-file repo with decoys (definition, caller count, cross-module chain, dead code), each run twice: brief says use `cg` (variant `cg`) or Grep only (variant `grep`). Cost, turns and tool-call counts per run go to `evals/results/graph_metrics.jsonl`; `python3 ~/.agents/evals/graph_report.py` prints the with/without table.

    python3 ~/.agents/evals/run.py --case researcher.graph --repeat 3
