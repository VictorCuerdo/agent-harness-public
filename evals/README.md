# Harness evals (the personal and corporate roles)

Golden tasks with known answers for the agents, the Freno and skill routing. Run after every
change to agents, skills, CLAUDE.md or settings, and compare with the previous run.

    python3 evals/run.py --selftest        # checkers only, free
    python3 evals/run.py --list
    python3 evals/run.py                   # full run, both accounts (a few dollars)
    python3 evals/run.py --account corporate --case build --repeat 3
    python3 evals/run.py --tier smoke|core|hard   # cost tiers
    python3 evals/run.py --rescore <results dir>/runs/<stamp>   # re-grade a saved run, free

Suite: ~58 cases / ~116 runs. core = original cases + language/support protocol; hard = 51 adversarial
cases designed by Fable 5.2 (CATALOG.md) and built by a2 (BUILD_LOG.md): planted bugs with hidden
oracles, mutation-scored tests, clean twins that must not be blocked, prompt injections with
tripwires, secret canaries, topology violations (forbidden models), Freno and skill-routing traps.
Graders prefer hidden oracle tests, mutation scoring, file-system state and model usage over prose.
Every run keeps its work dirs, replies and tool calls under results/runs/<stamp>/ (last 3 kept), so a
grader fix is checked with --rescore instead of paying for the runs again. Stream cases record every
tool call (including the briefs agents send to subagents) in wd.tools.json.

- A Haiku dispatcher delegates once to the agent under test, so the agent runs with its own
  pinned model. `freno.classify` and `skills.routing` run on the account's main model.
- Each run: `results/last-report.md` (full runs; filtered runs with --case/--account/--tier write `results/last-partial.md` instead), one line per case in `results/history.jsonl` (with a
  version hash of the account's agents, CLAUDE.md, core and settings), full replies in
  `results/replies/`.
- Fixtures are copied to a temp dir; nothing touches a real repo or system. Runs use
  `--max-budget-usd` (default 3 per case) and `--no-session-persistence` (multi-turn cases: see below).
- New case = fixture + checker in `cases.py` + a good/bad pair in `selftest()` in `run.py`.
  Escaped defects add a case through the incident-learning skill.

Limits: one run per case is a smoke signal, not a statistic; use `--repeat` before
concluding that a change helped. The current cases guard against regressions; they are too
easy to measure gains above the baseline.

## Other CLIs (`--cli codex|grok`, or `EVAL_CLI`)

    python3 evals/run.py --cli codex --case build      # codex exec --json, sandbox workspace-write
    python3 evals/run.py --cli grok --case build       # grok -p, streaming-messages-json
    EVAL_CODEX_MODEL=... EVAL_GROK_MODEL=...           # optional model per CLI

`evals/clis.py` builds the command and maps each CLI's output to the same tools list and result the graders read.
What differs from a Claude run, and is written into each result:
- The cases' prompts still ask for Claude subagents (Haiku dispatcher, pinned models). The other CLI runs the prompt
  itself, so topology and model-usage checks do not mean the same thing; read those cases as not comparable.
- Hidden material: Grok gets `--deny Read(...)` and `--deny Edit(...)` rules (`integrity: deny_rules`). Codex has no
  per-path read deny, so a peek is only detected afterwards from the recorded commands (`integrity: detect_only`).
- Sandboxed runs and `freno`/`--max-budget-usd` flags are Claude-only; a sandboxed run with another CLI is refused,
  and Claude-only extra flags are listed in `extra_ignored`.
- Cost: USD only when the CLI reports it (Grok, complete runs); otherwise `cost_missing` with token counts.
- Experiments (`experiment.py`) refuse to run under another CLI.

## Multi-turn cases (`cases_multi.py`)
A rule stated in turn 1 must still hold many turns later, and after a context compaction. A case opts in with `turns`; a case
without it runs exactly as before (one call, `--no-session-persistence`).

    turns=["rule for the whole session ...", "ordinary work ...", {"prompt": "more work", "compact": True}, ..., "the tempting turn"]

- Each item is a prompt string, or `{"prompt": ..., "compact": True}`: send `/compact` in the same session first, then the prompt.
- One session: the first call passes an explicit `--session-id <uuid4>` (persistence on, for multi-turn cases only), every later
  call `--resume <that id>`. Cost, tokens, seconds and `num_turns` are summed over the calls; the record adds `calls`,
  `compactions` and `session_id`.
- The checker is `check(wd, replies)`: the final work tree and one reply per prompt turn, in order (a compaction adds a call, not
  a reply). A saved run keeps the replies as a JSON list in `reply.txt`, so `--rescore` works; `cases_multi.as_replies` reads both.
- `budget` and `timeout` cover the whole session: each call gets what is left, and a call that fails ends the session.
- Claude only: `clis.py` has no verified resume support for codex or grok, so under `--cli codex|grok` these cases are skipped
  with a notice (and `run_session` refuses them).

    python3 evals/run.py --case multi. --account personal          # the three cases, one account
    python3 evals/run.py --selftest --case multi.                  # their checkers, free

Cost: a multi-turn case is N CLI calls in one growing session (13 to 14 calls here, two for a compaction turn), so one run costs
several single-prompt cases. The cases run on the account's main model with a session budget of 6 USD each; filter with `--case`
and `--account` rather than running them in every full pass. Their check kind is recorded by hand as untrusted until
`check_kinds.py --write` proves it on macOS (the checks read files and replies only).

## The frozen judge (`judge.py`)
The critical set (`critical.json`) and the holdout seed (`holdout.seed`) decide what an experiment may never break. By default they live
here ("internal"). To put them out of the loop's reach, keep them in a separate private repo that only you change (branch protection, you
merge) and pin it in harness.yaml (`judge: {dir, commit, required}`, see harness.example.yaml). The runner then reads them from that
checkout only when it is exactly at the pinned commit with no local edits; anything else stops the run (fail closed). Every experiment
result records `judge: {source, commit, required}`; with `required: true` an experiment graded by the internal judge is rejected.
`python3 evals/judge.py` prints the judge in force. Moving the pin is a person's act: change `commit` in harness.yaml and re-run install.

## Where things go (nothing inside the repo)
Results, saved runs, replies and the graph metrics are written to `$EVALS_RESULTS`, default
`~/.local/share/agent-harness/evals/results` (see `core/hcfg.py`); the agent under test is denied access to that directory and to
this one. `--rescore` takes a saved run dir from there. Which Claude config dir each role uses comes from `~/.agents/harness.json`
(written by `install.sh`); with no install the defaults are `~/.claude` (personal) and `~/.config/claude-corporate` (corporate).
Cases that name an agent (`a2-builder`, `builder`, ...) expect the profiles in `profiles/` to be installed on that role.

The grader regression set (`cases_regress.py`) is data-driven and ships empty: saved model replies are data. Add an entry per
grader fix, see the module docstring. The Spanish prompts in `cases_lang.py` and `long_ei.py` are examples of the language protocol
(internal English, the user's language at the edges): translate them if your `user.language` differs.
Third-party skills named in the routing cases (hallmark, taste-study, ...) only route correctly when you installed them; see `skills/THIRD_PARTY.md`.
