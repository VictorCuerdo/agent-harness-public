# Token discipline (every task, every harness)

Context is resent every turn: it is the main cost. These rules shrink context, turn count and re-reads. Follow them unless the user overrides them.

## Search and reading
- Locate code with targeted searches (`rg -n "<pattern>"`, Grep). Never list whole trees, never read whole files you only need a part of.
- Read the smallest useful range (offsets and limits, `sed -n 'A,Bp'`), about 200 lines at most; widen only when strictly necessary.
- Never load lockfiles, minified or bundled assets, generated code, vendored dependencies, data dumps or binaries into context.
- Do not re-read a file that is already in context unless it changed. Refer to code by path and symbol, not by quoting it back.
- If a semantic or graph search tool is connected, use it before broad greps; otherwise delegate bulk reading to the `researcher`.

## Command output
- Assume every byte of stdout/stderr becomes billable context. Use quiet flags and pipe long output: `cmd 2>&1 | tail -n 40`.
- Run only the tests that cover the change. Run the full suite only when asked or before a Release.
- For linters and builds, surface failures only.

## Execution
- Plan once in at most five terse bullets, then execute the whole change in one pass. No exploratory edit-run-edit loops when a targeted read answers it.
- One patch per file, not many micro-edits. Touch only files the task requires: no drive-by refactors, no reformatting of untouched code.
- Make reasonable assumptions and state them in one line instead of asking; ask only when truly blocked or the action is destructive.
- Work in short tasks. When the topic changes, suggest starting a fresh session (`/clear`) instead of dragging context along.
- Connect only the MCP servers a task needs: each one injects its tool schema into every request.

## Responses
- Do not echo diffs, file contents or the plan back in prose.
- Final message: what changed (paths), why, how it was verified. About ten lines. No tutorials, no next-steps essays.
