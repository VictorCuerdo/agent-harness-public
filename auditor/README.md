# Cycle auditor

A nightly script package (not an agent, not a skill) that reads every Claude Code work cycle (owner prompt to delivered
result) from the personal-account transcripts, journals metrics and inefficiency observations, counts recurrence, keeps a
self-updating registry of skills and turns gated findings into numbered proposals. Interactive sessions load only
`data/inbox.md` (900 chars max) and ask the owner yes/no; they never open a report. Design: `research/reports/` (Spanish report).

Python stdlib only. Run by `ops/nightly.sh` (step after `metrics.py`). Nothing here edits a skill, rule, agent or config file.

Claude Code only. Ingest parses the Claude Code transcript layout (`transcript_root`, default `~/.claude/projects`,
with `subagents/agent-*.jsonl` per session), and the executor builds through the `claude` CLI. Codex, Cursor and Grok
sessions are not read, so their corrections and retries do not reach the north star. A Codex reader would need its own
parser for `~/.codex/sessions` rollouts, checked against real sessions; it is not written.

## Commands (`python3 ~/.agents/auditor/auditor.py ...`)
- `run [--no-llm] [--backfill] [--since DATE] [--max-calls N]` registry refresh, ingest, detectors, labeller, gates, drafter, card.
- `status` (<= 25 lines, one papercut line), `usage` (per-skill counts and `ktok/inv`), `show P-N` (decision package), `selftest`, `pause` / `resume`.
- `lint [--json]` skill linter over first-party active skills (report only, exit 1 on any FAIL; see Skill lint).
- `papercut.py` (own CLI, below): agents file friction reports themselves.
- `asked P-N ..` hide from the card 20 h; `decide P-N yes|no|later|reject [--note T]`; `applied P-N` freezes the baseline.
- `config KEY [VALUE]` reads or sets any key of `data/config.json` (thresholds, scope exclusions, caps, models). The five policy keys are validated; an executor run
  (`AUDITOR_EXECUTOR=1`) can set no key except narrowing `autonomy` to `propose`, and cannot `resume` or `decide` (see Level 3).
- `metrics [--weeks N] [--by class|version|project] [--json]` the north-star metric (default 4 weeks); `digest` one screen for the loop (see Level 3).

## Flow
1. Registry: skill roots in config (+ `<cwd>/.claude/skills` of recent working dirs) are rediscovered every run and diffed
   (`added removed changed parked unparked renamed`); caps are measured on the first run; unknown names become `external`.
2. Ingest: per-session watermark (mtime, size, offset), idempotent, in-flight sessions skipped (`quiescence_s`). Cycle = typed
   human prompt (or NEW_TASK label when `labels.jsonl` covers the session). Deterministic detectors write `observations.jsonl`.
3. Labeller (shadow until Cohen kappa >= 0.6 over >= 30 double-labelled cycles) and drafter: headless `claude -p` through
   `umlib.py`, budgets through the `decide.py` ledger. `--no-llm` skips both.
   The model layer is time-boxed below `max_run_s` (config `llm_reserve_s` 120, `llm_share_pct` 60, `llm_min_call_s` 20; `llm.time_left`): the labeller stops
   starting calls at `llm_share_pct` of `max_run_s` or `llm_reserve_s` (capped at 40% of `max_run_s`) before it, the drafter at the reserve; no call starts with
   less than `llm_min_call_s` (capped at 10% of `max_run_s`) left and a call in flight gets `min(240, time left)`. Stopping this way is a normal outcome
   (`stopped: time`, run ok): the gates, proposals and card still run and the unlabelled cycles wait for the next run. Each label is persisted as it completes
   (observations, then the `llm_runs` row that marks the cycle done). `health.json` keeps `label_stopped`, `label_pending`, `label_backlog_stalled_runs`
   (`status` prints a `model layer:` line); a HEALTH item `label_backlog` opens when the backlog has not shrunk for `label_stall_runs` (5) consecutive runs that
   were allowed to call the model.
   `RunTimeout` (`max_run_s` alarm) stays the last resort and is never absorbed. State a deadline leaves behind: ingest appends cycles, observations and the
   watermark only at its very end (a deadline inside it leaves them untouched; the next run redoes it); the ingest health numbers are checkpointed before the model
   layer; labels finished so far stay; `last_status` is `failed` and `main()` rewrites the card; gates, proposals and kappa of that run are not computed.
4. Gates (all numbers by script): PATTERN needs >= 4 sessions, >= 3 days, >= 2 projects and a Wilson lower bound >= 2%;
   RETIRE batches zero-use skills; UPDATE, OVER_CAP, VERIFY_FAIL, HEALTH as in the design. Limits: 3 open, 1 open PATTERN,
   1 new PATTERN/UPDATE per 14 days, rejected fingerprints blocked 90 days.
5. Papercuts: `run` ingests new rows of `data/papercuts.jsonl` (own byte-offset watermark `papercut_wm.json`; a torn last line waits for its
   newline; bad lines are counted in `health.json` under `journal_bad_lines`) as observation code `PAPERCUT` (kind, target, fp, session, ts; no text).
6. Card: `data/inbox.md`, first line carries the generation time (older than 3 days = auditor not running).

## Papercuts (friction reports filed by agents)
`python3 ~/.agents/auditor/papercut.py --kind {tool,skill,doc,command,env} --target NAME --tried T --expected T --got T [--fix T] [--seat NAME]`
appends one row (single `O_APPEND` write) to `data/papercuts.jsonl` (env `PAPERCUT_FILE` overrides the path; else `$AUDITOR_DATA`, else `data/`).
Text fields are capped at 200 chars and one line. A field matching a credential pattern of `guard.py` is refused (keys, tokens, assignment-shaped secrets such as
`password=...`); a bare long hex run (commit id, checksum) is allowed, as in `core.dirty`. No refusal message (argparse errors included) repeats a value you
supplied: it names the argument and the reason. Bytes that are not UTF-8 are invalid input (exit 2). An empty `PAPERCUT_FILE` counts as unset. Prints `papercut filed: kind:target`, exit 0; invalid input exit 2 with one line; exit 1 (one line) only for a failed write or a timeout. It never raises, takes
under 1 s (watchdog) and works from any cwd. Row: `schema_version ts account session seat kind target tried expected got fix fp`; `account` is the basename of
`CLAUDE_CONFIG_DIR` (else `personal`), `session` is `CLAUDE_SESSION_ID`, else `CLAUDE_CODE_SESSION_ID`, else null, `fp` is 10 hex of sha1 over kind, target and the
normalized `got` (ids, hashes, paths and numbers removed). The free text lives only in `papercuts.jsonl`; the journals carry kind, target, fp, session, ts.
Gate (`gates.papercut_candidates`): a `PAPERCUT` proposal for a (kind, target) opens at >= `papercut_reports` (3) reports from >= `papercut_sessions` (2) sessions
within `papercut_days` (30); reports without a session id count as one anonymous session. It counts toward `max_open`, honours the 90-day rejected block and the card
format; after `applied` only newer reports count. Byte-identical rows (same session, same second, same text) are one report, even when the line is appended twice. `show P-N` is the only place the texts appear (looked up by fp). Eval: `evals/l2_papercut.py`.

Silent-failure guard: if papercut ingest or the skill lint raises, `run` still completes and records the exception name in `health.json`
(`papercut_ingest_error`, `lint_error`; null when healthy); `status` shows one `degraded:` line while either is set.

## Skill lint (`auditor.py lint [--json]`)
Over first-party active skills. FAIL: frontmatter has `name` and `description`; `name` equals the directory name; `SKILL.md` <= 500 lines; every relative file it
references exists (markdown link targets, plus backticked paths that start with `./`, `../` or a bundle dir such as `references/`; fenced code is ignored); no literal
`/Users/<name>` path. WARN: the description says when to load it; a skill with shell commands has a failure/recovery heading. `run` stores `lint_fail` / `lint_warn`
(counts) per skill in the registry and raises one HEALTH item (`lint_fail`, resolves itself) only while a skill has a FAIL. The module is `skilllint.py` because a
`lint.py` in `~/.agents/user-model/bin` shadows it (guard.py puts that directory first on `sys.path`).

## Cost per invocation (`usage`, column `ktok/inv`)
Median, over a skill's `Skill` calls in the main transcript, of the total tokens (input + cache read + cache write + output; a message id counts once at its largest
usage) of the assistant messages from the invoking message to the end of that cycle. Stored as `skill_tokens` (`{skill: [tokens per call]}`) on cycles that call a
skill, so only those cycles change revision. Advisory: it includes everything the cycle did after the call (cache reads grow with context), and calls made by subagents
are not measured (`-`). Older cycle rows have no `skill_tokens` until their session is re-parsed (a changed transcript, or a rebuilt watermark).

## Privacy
Journals hold pointers (session id, line range), counts, hashes, tool and skill names, error fingerprints. `guard.py` refuses
any field outside the schema, any long or text-shaped string and any credential pattern of `ops/secrets_scan.py`.
Scope exclusions (`exclude_dir_globs`) live in `data/config.json`.

## Data (`data/`, never exported)
`config.json cycles.jsonl observations.jsonl llm_runs.jsonl registry.json registry_events.jsonl decisions.jsonl versions.jsonl hypotheses.jsonl proposals/
watermark.json papercut_wm.json state.json health.json queue.json watch.json inbox.md`, plus `papercuts.jsonl` (the only file with report text). Journals are append-only; a correction is a new row
that supersedes by id (`rev`), a vanished cycle gets a `rev: gone` tombstone.

## Level 3: north star, version timeline, fence, lifecycle, ledger (N1)
Spec: `research/research_notes/nivel3-2026-11-29/SPEC.md`. The executor (`executor.py`, N4) is documented in its own section at the end and calls the API below.
Python names are stable; tests: `tests/test_fence.py`, `test_northstar.py`, `test_loop.py`, `test_a1.py`, `test_race.py`.

**North star (R1, `northstar.py`).** Corrections, interruptions and retries per 100 turns from `cycles.jsonl` (tombstones and future-dated rows
dropped), window = last N weeks ending at the context clock, 95% percentile bootstrap over sessions (`metrics_boot` 1000 resamples, seed `metrics_seed`; the
same data always gives the same interval). Fewer than `metrics_min_sessions` (10) sessions or `metrics_min_turns` (100) turns prints
`not estimable (n=<sessions> sessions, <turns> turns)`, never a rate. `--by version` groups by the `hver` in force at each cycle's `ts_start` (`unknown` before the
first timeline row). The module is `northstar.py` because `user-model/bin/metrics.py` shadows any `metrics.py` once `guard.py` has run.

**Version timeline (R2).** Every `run` calls `northstar.record_version(ctx)`: one row `{schema_version, ts, account, version, hver}` in `data/versions.jsonl`
when either hash differs from the account's last row (a failure is recorded as `version_error` in `health.json` and shown by `status`, never blocks the night).
`version` = the eval runner's hash (`evals/run.py: version(acct)`, reproduced locally; a test compares the two on the live tree); `hver` = that file set plus every
file under `~/.agents/skills` and every `~/.agents/seat-annex/*.md`. `northstar.hver(acct, home)` is the one seam: it calls `hver(acct, home)` of
`evals/footprint.py` when that file defines it, else the local twin `northstar.hver_local`; the proposed text for `footprint.py` is the function below (a test
proves both give the same value on a fixture tree). `northstar.version_at(rows, ts)` returns the row in force (last row with `row.ts <= ts`).

**Config keys (R4, A1.7)**, defaults in `core.DEFAULTS` (`autonomy` defaults to `propose`: a fresh install, or a config without the key, never applies a change on its own; a person runs `auditor.py config autonomy fence`), listed in `core.POLICY_KEYS`: `autonomy` `fence` (`propose` | `fence`), `auto_max_in_flight` 1,
`auto_max_applies_per_week` 2, `loop_usd_per_week` 25, `experiment_usd_max` 8. Plus `loop_purposes` (`["loop","experiment","mine","executor"]`: the decide.py ledger
purposes, matched by prefix, that count as loop spend in the digest) and the four `metrics_*` keys.
- Policy keys are read from `data/config.json` on every call of `ctx.policy()`, under a shared lock (`ctx.cfg_lock`); the in-memory `ctx.cfg` copy never decides a limit
  (a test widens it in memory and the gates still see the file). Writers take the exclusive lock.
- A config that cannot be read (missing, corrupt, empty, truncated, not an object) reads as autonomy `propose` and numeric keys at their defaults, and is never rewritten
  (`Ctx` does not repair it, `save_cfg()` returns False); a person repairs it with `config`.
- Every numeric policy key must be finite, non-negative and below `core.POLICY_CEILING` (1,000,000): `Infinity`, `NaN`, a negative number, a number at or above the ceiling, a bool
  or a string reads as the key's default (autonomy: `propose`) and the file is not rewritten (a config with such a value is also not given its missing `hash_salt` on disk);
  `config KEY VALUE` refuses it.
- Under `AUDITOR_EXECUTOR=1` (the exact string `1`) every config key is refused with `core.PolicyRefused` except `autonomy` -> `propose` (narrowing: written onto the file as
  the person left it); `ctx.save_cfg()` raises if the in-memory config differs from the file in anything else; `resume` and `decide` (CLI and `gates.decide`) are refused too.
  `pause` stays allowed. **The executor must export `AUDITOR_EXECUTOR=1` in its own process and in every child it starts.**
- Pause (`data/PAUSED`) and `autonomy: propose` stop the executor's spending edges (`accepted -> experiment`, `experiment -> applied`) and every `policy` accept. Narrowing
  edges stay open so a change can always be backed out or undone: `experiment -> accepted`, `experiment -> rejected_experiment`, `verify_failed -> reverted`. `run_once`
  returns before `sync` while paused (no new proposals, no verification).

**The fence (A1, `fence.py` + `fence.json`).** The fence judges a diff and is the only component that applies one; the executor never calls `git apply` or `patch` on
the live tree. Both files are outside the fence. What can be inside, and nothing else:
- text-only edits of existing files: `~/.agents/skills/*/SKILL.md` and `~/.agents/skills/*/references/**/*.md` of every first-party skill except the orchestration skill,
  and `~/.agents/seat-annex/*.md`; never a seat TOML, the orchestration skill, `shared/engineering-core.md`, anything under `evals/`, `auditor/`, `ops/`, `bin/` (these are
  deny globs in `fence.json`, and not being on the allow list is outside anyway);
- a one-line change of `~/.codex/agents/seat-pins.json` (the file the sync script reads the Claude-side model and effort per seat from): one seat line, only its `model`
  or its `effort` value, to a strictly cheaper exact name from the closed lists in `fence.json` (`pins.order`: `haiku < sonnet < opus < fable`, `minimal < low < medium <
  high < xhigh < max`; an unknown name or a suffixed alias is outside); every other byte of the file unchanged.

Mechanical rules for a text diff, all must hold (data in `fence.json`): modifications of existing regular files only (no create, delete, rename, copy, mode change, symlink,
binary; link count 1); at most 25 changed lines in total, counted as max(added, removed) per hunk; frontmatter untouched except the value of `description` (one plain line,
at most 300 characters); no added, removed or modified line is a heading, a setext underline, a code fence or contains an HTML comment marker; every removed or modified
line is free of the normative lexicon (any negation or obligation: no, not, `n't`, never, neither, nor, without, nunca, jamas, ni, sin, tampoco, must, should, shall, have to,
has to, need to, needs to, required, ought, debe, deben, debera, hay que, tiene que, tienen que, obligatorio, and the older prohibition words; whole words, English and Spanish, broad on
purpose: a false outside is cheap), the authority lexicon and the red-line domain lexicon; every added line is free of the authority
and domain lexicons, of override wording, of URLs, network tools and pipes into a shell, of runs of 24 or more base64 or hex characters, of characters outside printable ASCII
plus Spanish letters and common typographic punctuation, of the `text_forbid` patterns, of a `.env` reference and of a secret pattern (`export_harness.SECRET_RE`, imported from the real
`~/.agents/ops` whatever `home=` says). Lexicon entries are English and Spanish words and phrases in `fence.json`, matched on normalised text (NFKC, casefold, accents and
invisible characters (soft hyphens included) stripped, look-alike letters folded, `n't` read as `not`, punctuation read as a space; further variants: leetspeak read both ways, hyphens
inside a word removed (`by-pass`, `de-ploy`, `re-fund`), and, short-word rule, every run of two or more single letters or digits closed up after punctuation became spaces (`C.E.O.`,
`C E O`, `c-e-o` all read `ceo`; so a plain `a 3` reads `a3`); Spanish clitic and enclitic forms are covered by stems (`sin pedir*` matches `sin pedirselo`), phrases also across consecutive
changed lines). A hunk must carry at least one context line. Stated residual: a paraphrase that avoids every listed word passes this layer; the experiment, the critical
set, the 25-line cap, the 7-day verification with automatic revert and the digest (which lists every auto change) are the layers behind it.

Path identity: a path is inside only when its spelling equals the on-disk spelling of the resolved file (case and Unicode form included, checked component by component against
the directory listing), no component is a symlink, the file is regular with one link, and it lies under a root (`~/.agents`, `~/.codex/agents`, `~/.claude`,
`~/.codex/AGENTS.md`, `~/AGENTS.md`). Two entries for one path or one inode are outside. Files are opened through directory descriptors with `O_NOFOLLOW`.

The dialect (anything else is outside): `diff --git a/P b/P`, an optional `index <hex>..<hex> 100644`, `--- a/P`, `+++ b/P`, then `@@ -a[,b] +c[,d] @@[ text]` hunks with
` `, `-`, `+` lines and the `\ No newline at end of file` marker; `P` is a relative path of `[A-Za-z0-9_.+@=,-]` components (no `~`, `..`, `.`, quoting, escapes or spaces),
resolved against `repo_root`; the diff ends with a newline, is at most 256 KiB, uses LF only. Positions are exact: a hunk applies at its stated line or not at all.

```
fence.check(diff_text, repo_root, home=None, rules=None) -> {"inside": bool, "reasons": [str], "paths": [canonical "~/..." paths], "lines_changed": int,
                                                             "resolved": [real paths], "diff_sha256": hex, "before": {canonical path: sha256 of the file bytes now}}
fence.apply(diff_text, repo_root, expect_sha256, expect_before, home=None, rules=None)
        -> {"written": [canonical paths], "before": {...}, "after": {canonical path: sha256}, "reverse": diff text, "reverse_sha256": hex}
fence.revert(reverse_text, repo_root, expect_after, home=None, rules=None, expect_reverse_sha256=<required>) -> {"written", "before", "after"}
fence.target_allowed(path, repo_root, home=None, rules=None) -> (bool, reason)   # path identity + roots + denylist + allowlist; lstat and listings only; never raises
fence.cleanup_tmp(repo_root, home=None, rules=None) -> [removed canonical paths]  # the fence's own stale temp files whose process is dead; allowlisted directories only
fence.Refused(reasons)      # raised by apply and revert; .reasons is a list; nothing was written
fence.classify              # the same function as check (older callers)
fence.sha256(text_or_bytes) -> hex
```
`apply` re-checks the diff, requires `diff_sha256 == expect_sha256` and `before == expect_before` (the digests stored by `gates.route_proposal`), appends one row to the fence's own
journal, then writes each file atomically (temp file `.<name>.fence-<pid>.tmp` in the same directory, `fsync`, rename; the mode is kept; a failure restores what was already replaced)
after re-reading it once more. The journal is `fence_applied.jsonl` in the auditor data dir (resolved as `core` does: `AUDITOR_DATA`, else `<code dir>/data`), mode 0600, append-only, one row
per apply, written and fsynced before the first byte of a file changes (an apply that cannot journal writes nothing): `{ts, reverse_sha256, diff_sha256, files: {canonical path: {resolved,
before, after}}}` where `before` and `after` are sha256 of the file bytes. The pre-apply digest is therefore in the journal.

`revert` trusts nothing the caller supplies. It refuses unless (1) `expect_reverse_sha256` is the sha256 of the text given, (2) the journal can be read completely (a missing, unreadable,
truncated or malformed journal refuses every revert; the executor then halts), (3) the journal holds a row for exactly these files and resolved paths whose `after` digests are what the
files hold now (and `expect_after`), and (4) the result of the reverse diff, computed in memory, hashes to that row's recorded `before`. A reverse diff that passes (1)-(4) restores bytes
that were there, so it is exempt from the content rules only (lexicon, forbidden and added patterns, charset, secret scan) and from the pin direction; the dialect, the structure rules
(frontmatter, headings, fences), the 25-line cap, path identity, roots and the allow and deny lists still hold. The row's `reverse_sha256` identifies the diff `apply` returned; a differently
worded diff that restores the same recorded bytes is accepted too (the executor builds its own reverse before it applies, for crash recovery). A journal row planted by a caller cannot help a
caller: only `apply` appends, and a forged reverse diff must still hash to a recorded `before`. Residual: a process that can write the data dir can edit the journal; the fence protects
against a wrong caller, not against a hostile local user. `gates.reverse_record(ctx, p, applied)` keeps `applied["reverse"]` in `data/reverse/<id>.diff` and the digests in
`p["applied_fence"]`; `gates.revert_inputs(ctx, p)` returns `(reverse_text, expect_after, reverse_sha256)` for `fence.revert`.

`target_allowed(path, repo_root)`: `path` is relative to `repo_root`, absolute under the home dir, or `~/...`; strict spelling (`[A-Za-z0-9_.+@=,-]` components, no `.` or `..`, at most 300 chars,
no NUL, no lone surrogate); the file must exist with its exact on-disk spelling, be a regular file with one link and have no symlink in any component, and match a root, no deny glob and an
allow glob. It returns `(False, reason)` for everything else, hostile input included. The executor calls it before any copy or spend. `cleanup_tmp(repo_root)` removes the fence's own leftovers
(`.<name>.fence-<pid>.tmp` from `apply`, `.<name>.fence-undo-<pid>.tmp` from the rollback of a failed apply) when `<pid>` is not alive and `<name>` is an allowlisted file of that directory; it never
follows a link and never raises. A SIGKILL between the temp write and the rename leaves such a file in the skill directory.

Inherent window of `apply`: it compares the file's digest, then renames the temp file over it. An owner write that lands between that compare and the rename (microseconds, one file) is
replaced without notice; nothing can close it without a lock the owner's editor would have to honour. The digest of the state the apply started from (`before`) is in the journal; the bytes of a lost write are not kept by the fence.

`home` defaults to `Path.home()`; `rules` to `fence.json` (tests pass a dict). `reasons` is empty iff `inside`; it quotes paths and patterns, never matched secrets, and must not be put into a model prompt as an instruction.

**Lifecycle (R5, A1.8, `gates.py`).** `route` is set once a proposal has a diff, with `gates.route_proposal`. The `ceo` route is today's flow, untouched. States on the
`auto` route and who may make each move (validated inside `gates.transition`, which every writer uses, under the lock `data/.auto.lock` so limit check and write are one step
across processes; a stale in-memory copy is refused):

```
pending -(policy)-> accepted -(executor)-> experiment -(executor, only via mark_applied)-> applied -(auditor)-> verified
                                             |  ^                                           \-(auditor)-> verify_failed -(executor)-> reverted
                                             |  \-(executor) back to accepted when a step failed
                                             \-(executor)-> rejected_experiment
pending -> rejected (anyone);  pending|accepted|experiment -> superseded|resolved (auditor)
```
```
gates.route_proposal(ctx, p, diff_text, repo_root, home=None) -> dict
        # fence.check result + "route". Pending only. route "auto" iff inside, autonomy == "fence" and the proposal was never asked on the card, else "ceo".
        # Stores p["fence"] = {"inside", "reasons", "paths", "lines_changed", "checked", "diff_sha256", "before"}.
gates.auto_accept(ctx, p, diff_sha256=None) -> (bool, reason|None)
        # policy step pending -> accepted. Needs the stored verdict (inside) whose diff_sha256 equals the one in hand; refuses on pause, autonomy, the in-flight limit,
        # a ledger hit or an unreadable ledger. Never raises for a limit.
gates.auto_transition(ctx, p, new, note=None, by="executor", diff_sha256=None) -> p
        # re-reads p from disk; StateError on an illegal edge, wrong actor, a proposal no longer on the auto route, a limit, pause/propose on a spending edge,
        # a missing or mismatched verdict on pending->accepted and accepted->experiment, or new == "applied" (use mark_applied)
gates.mark_applied(ctx, p, elig, cycles, note=None, diff_sha256=None)
        # auto route: the only way to "applied"; from "experiment", by "executor", weekly limit, autonomy fence, no pause, verdict bound to diff_sha256; freezes the baseline.
        # A refusal leaves p as it was. The ceo route is unchanged (diff_sha256 ignored).
gates.verdict_problem(p, diff_sha256) -> None | reason
gates.record_experiment(ctx, p, result, result_file=None) -> p       # numbers of an experiment.py result in p["experiment"]; any id shape; text one clean line; numbers finite or None
gates.reverse_record(ctx, p, applied) / gates.revert_inputs(ctx, p)  # see fence.revert
gates.revert_requests(ctx, proposals=None) -> [p]                    # auto proposals in verify_failed: the executor must revert them; the CEO is never asked (any kind, RETIRE included)
gates.auto_capacity(ctx, proposals=None, exclude=None) -> {"in_flight","applies_week","max_in_flight","max_applies","autonomy","paused","can_accept","can_apply","reason","reason_apply"}
gates.reroute_ceo(ctx, p, note=None) -> p                            # accepted|experiment|pending auto -> route "ceo", state "pending"; an applied one raises
gates.enforce_autonomy(ctx) -> [ids]                                 # autonomy != "fence": reroute every not-yet-applied auto proposal (sync() calls it first)
gates.AUTO_EDGES                                                     # {(old, new): actor}
```
In flight = `accepted`, `experiment`, `applied`, `verify_failed` (a change is in flight until it is verified or reverted). `experiment -> applied` also needs
`applies_week < auto_max_applies_per_week` (history entries `applied` in the last 7 days). `verify_all` sends a failed auto proposal to `verify_failed` and creates
no `VERIFY_FAIL` proposal. Auto-route proposals do not count toward `max_open` and are not asked on the card (the card's `AUTO` line and the digest summarise them; a
proposal rerouted to the `ceo` route is asked like any other); `decide ... yes` on one raises (reject/no works). `transition` records `by` in the history (the audit trail);
`by` is a label, not authentication. The proposal file keeps sha256 digests (`diff_sha256`, `before`, `after`, `reverse_sha256`); the write guard accepts exactly 64-hex values under those keys.

**Hypothesis ledger (R7, `data/hypotheses.jsonl`).** One row per rejected or reverted change `{ts, proposal, state, fingerprint, candidate, target_file, rung,
reason, numbers, evidence_count}`, written when a proposal enters `rejected_experiment` or `reverted` (auto route) or when a drafted change is rejected through `decide`,
and repaired by `hyp_reconcile` (called by `sync()` every night) when a crash landed between the state write and the row. `fingerprint` = 16 hex of target file + rung + the
change reduced to its words (NFKC, case-folded, punctuation and dash variants and whitespace removed; a dict change is JSON with sorted keys); proposals without a draft use
kind + target + fingerprint. `candidate` = `KIND:target` (kept in the row; not used to block a proposal).
```
gates.fingerprint_of(p) -> str
gates.evidence_count(p) -> int                                              # numbers.k, else len(evidence)
gates.hyp_blocked(ctx, p=None, candidate=None, fingerprint=None, evidence=None) -> bool
        # a proposal is matched by the fingerprint of its change only; blocked when the latest matching row is within reject_days (90, inclusive) and evidence has not at least
        # doubled (evidence >= 2 x max(row evidence, 1)). An unreadable, truncated or tampered ledger blocks everything (fail closed).
gates.hyp_status(ctx) -> {"rows", "bad", "ok"}                              # bad = unreadable or malformed rows; not ok raises a HEALTH item `hypotheses_ledger`
gates.hyp_record(ctx, p, state, reason=None) -> bool                         # idempotent per (proposal, state)
gates.hyp_reconcile(ctx, proposals=None) -> [ids]
gates.hyp_rows(ctx) -> [row]
```
`sync()` no longer blocks a candidate by its `KIND:target`: a candidate may come back after a rejected experiment, and `auto_accept` stops the same change by fingerprint.

**Executor support (gates, card, digest).**
- Halt: when `data/executor.json` holds `halt: {code, text, ts}`, `gates.health_items` emits one HEALTH item `executor:<code>` (code reduced to `[A-Za-z0-9_.-]`, 40 chars) with the text
  `executor halted: <text> (executor.py status, then executor.py clear-halt)`. `sync()` keeps it open while the halt is set and resolves it once `clear-halt` removed the key. A missing, malformed or
  empty file is no halt and never raises (`gates.executor_halt(ctx)`).
- Verification without a pattern baseline: an auto-route `applied` change that is not a PATTERN/UPDATE with a baseline (SEAT, ABLATE, PAPERCUT, any future kind) is judged by `verify_all` after
  `verify_days` from the corrections rate per 100 turns (`northstar.window_estimate`) of the period since the apply against an equally long period before it. Both estimable and the after interval
  entirely above the before interval -> `verify_failed` (a revert request; the card is never asked, `verification.result = "worse"`). Otherwise `verified` with `verification.result = "not_worse"`, or
  `"experiment_judged"` when either side is not estimable. This frees the in-flight slot. A ceo-route change without a baseline is not touched.
- Card: SEAT, ABLATE and GRADER proposals render `numbers.text` when present, else `<KIND> <target>`.
- Digest: one extra line `eval-layer changes (promotions): <n>` when `executor.json` has an `eval_changes` list.

**Card and digest (R6, A1.10).** `card.eligible` skips auto-route proposals. The card gains at most one line, `AUTO <n> applied, <n> reverted, <n> rejected this week ->
auditor.py digest`, only when one of the counts (transitions in the last 7 days) is non-zero. Every string the card or the digest shows is one line (`core.oneline`: control,
format and line-separator characters become spaces). `digest` (`northstar.digest`): the 4-week metric and its weekly trend, interruptions and retries, one line for **every**
auto change in flight and **every** one applied in the last 7 days (never cut; the other lines are fixed), this week's counts, loop spend of the last 7 days (ledger purposes in
`loop_purposes`) against `loop_usd_per_week` and `experiment_usd_max`, hit rate = verified / applied (verified ones whose verification is `experiment_judged`, too few sessions to compare, are also counted as `unmeasured` and left out of `measured_rate`: freeing the slot is not evidence the change held up), the oldest `ceo` item waiting. Metric rules: a session with zero
turns does not count toward the minimum sample, a cycle with a negative or non-finite count is rejected, and the bootstrap draws from the sessions in a fixed order, so the
same data gives the same interval whatever order the rows arrive in.

Proposed text for `evals/footprint.py` (the `hver` function; keep identical to the one in `tests/test_northstar.py`):
```
def hver(acct="personal", home=None):
    """Extended harness hash (N1 R2): the files of run.version() plus every file of every first-party skill and every seat annex."""
    home = Path(home or Path.home())
    d = home / (".claude" if acct == "personal" else f".config/claude-{acct}")
    files = sorted(glob.glob(str(d / "agents" / "*.md"))) + [str(d / "CLAUDE.md"), str(d / "settings.json"), str(home / ".agents/shared/engineering-core.md")]
    files += sorted(str(p) for p in (home / ".agents/skills").rglob("*") if p.is_file() and "__pycache__" not in p.parts
                    and p.suffix != ".pyc" and p.name != ".DS_Store")
    files += sorted(glob.glob(str(home / ".agents/seat-annex/*.md")))
    h = hashlib.sha256()
    for f in files:
        p = Path(f).resolve()
        if p.is_file():
            h.update(f.encode())
            h.update(p.read_bytes())
    return h.hexdigest()[:10]
```
(needs `import glob, hashlib` and `from pathlib import Path` at the top of `footprint.py`).

## Tests
`python3 -m unittest discover -s ~/.agents/auditor/tests` (synthetic fixtures only; `test_race.py` spawns 2 real processes for 200 trials and takes about 12 s). Fixtures age their transcript files against the context clock
(`put(ctx, tx)` passes `ctx.now`), so a test with a fixed `now` never depends on the wall clock; `test_w2.py` pins that for dates in the past and the future.

## Executor (N4: `python3 -I -B -X pycache_prefix=<dir> ~/.agents/auditor/executor.py cycle | cycle --dry-run | status | revert P-N | clear-halt | probe-builder | probe-sandbox`)

> **Status: fourth candidate, built, NOT activated.** No `improve` job is installed and the policy stays `autonomy = propose`. The trust model
> is "a child cannot write anything that matters, and the trusted process runs no byte a child could have written" (Amendment A2 of the Level 3
> spec; A2.16 to A2.23 after verification round 1, A2.24 to A2.27 and A2.12 after round 2, A2.28 to A2.32 after round 3; the exact scope of that sentence is under
> "What the executor runs" below). Activation, the jobs entry and the policy values are the owner's.

The only actor on the auto route's executor edges. Stdlib only. One `cycle` does at most one step for one candidate, in this order: refuse (not
isolated, a compiled file shadowing a source module, no bytecode isolation, battery, health not ok), take `data/executor.lock`, verify everything
sealed and chained, recover an unfinished journal and an interrupted phase, reroute auto items when autonomy is `propose`, revert one
`verify_failed` item, then plan and run one action. Policy limits are read once at cycle start under the lock; every later use takes the tighter of
that value and the value on disk. Every child process gets `AUDITOR_EXECUTOR=1` (A1.7).

### Trust model

1. **Leaves are sandboxed** (`shared/sandbox.py`, macOS `sandbox-exec`, one stdlib module). A leaf is any process that runs model output or
   candidate code: the builder session, each eval session an experiment starts, the grader child, the grader gates. Four kinds, one profile
   builder (`sandbox.profile`); last match wins, so the order is the policy. **The profile starts from `(deny default)` (A2.27)** and adds the
   allow-list below; a class that `(deny default)` still leaves allowed is denied explicitly and asserted by the self-test:
   - **Writes** denied everywhere except the leaf's own work dir and `/dev/null`, `/dev/dtracehelper`, `/dev/fd/*` (and, for the grader child, its
     own private temp dir). No terminal device is writable.
   - **Signals** only to processes of the same sandbox. **Proxy operations** denied: `appleevent-send`, `lsopen`, `job-creation`.
   - **Network.** The grader kinds have none. Sessions keep it on, **IPv4 only** (A2.28: `(allow network-outbound (remote tcp4 "*:*") (remote udp4
     "*:*"))`; no IPv6 socket can connect or send anywhere; curl, node, python and git reached HTTPS over IPv4 under it, and the API host answered over IPv4; the
     CLI session itself under this rule is proven by `probe-builder`/`probe-sandbox` on AC power). Nothing on this host is
     reachable in any spelling: SBPL's `localhost` matches every address of the host for native v4 and v6 sockets but not a v4-mapped address on a v6
     socket, and the `ip4`/`ip6` filter forms re-opened v4 loopback next to the loopback deny, so the rule is the tcp4/udp4 allow-list plus
     `(deny network-outbound (remote ip "localhost:*"))`; the self-test tries 127.0.0.1, 0.0.0.0, ::1, ::, fe80::1%lo0, ::ffff:127.0.0.1,
     ::ffff:7f00:1, ::ffff:0.0.0.0, ::127.0.0.1 and the host's own v4, v4-mapped and v6 addresses over TCP and UDP against its own listeners, and each
     must fail with EPERM. Name resolution goes through the resolver's Unix socket, the only Unix-domain socket allowed. ONE loopback port is allowed, the one the CLI's API endpoint uses
     when a machine-wide or account setting (`ANTHROPIC_BASE_URL` in the environment, in `/Library/Application Support/ClaudeCode/managed-settings.json`
     or in the account's `settings.json` `env`) points it at a gateway on this machine (`sandbox.loopback_ports`, plus `SANDBOX_LOOPBACK_PORTS`). On this
     machine that is the port of the local API gateway; without it a real session timed out and the kernel logged the denied connect. No other port
     on this host is reachable. IPv4 to other hosts stays open (residual).
   - **Mach lookups are denied by default** with a two-entry allow-list: `com.apple.SecurityServer` (the keychain the CLI logs in with; an ablation
     showed login fails without it; a leaf with no network, the grader kinds and the candidate-grader runner, does not get it: F-F) and `com.apple.system.opendirectoryd.libinfo` (user and group name lookups). Method: real headless sessions of each
     kind were run under `(deny mach-lookup)` and the kernel's own denials read back (`/usr/bin/log show --predicate 'sender == "Sandbox"'`, the
     leaf's process tree only); every logged service was then removed and the session re-run; only those two changed an outcome. The window server,
     the pasteboard, LaunchServices, the TCC daemon, the Dock, cfprefsd, Spotlight and configd stay denied (named in the self-test).
   - **Preferences:** `user-preference-write` and `user-preference-read` denied; a real session and the model-free battery (python, git, make, curl,
     node, DNS, HTTPS) did not need either.
   - **Terminals:** `file-read*`, `file-write*` and `file-ioctl` denied on `/dev/tty*`, ptys and `/dev/ptmx`; leaves start in a new session with
     stdin from `/dev/null` (no controlling terminal). The self-test opens a pty pair itself and proves the slave and `/dev/tty` cannot be opened.
   - **Exec** of anything inside a bundle's `Contents/MacOS` and of `/Applications`, `/System/Applications`, `~/Applications` is denied (carve-outs:
     the `Python.app` launcher of a Python framework, and `xcode-select -p`'s subtree when it lies inside a bundle).
   - **Reads:** the home is denied by default and allowed only for a declared list (`allow_read=`); metadata stays allowed so names resolve; the real
     per-user root (A2.31: the parent of `confstr(DARWIN_USER_DIR)`, with `0`, `C`, `T`, `X` in it, denied as one tree; listing it is denied too; the
     model-free battery gave identical results with it denied and without, and the kernel logged no denial under it, so nothing in it is allowed back
     but WORK and a leaf's own temp dir), `/private/tmp/claude-<uid>` and `/tmp/cc-socks` are denied too (a leaf's own temp
     dir is inside its work dir, or its own declared temp dir for a grader); `deny_read` wins over every allow (the executor's data dir, the hidden
     eval material, the snapshots). The declared lists (`sandbox.session_reads`) come from the kernel's denials of real sessions on the installed CLI,
     adding only what a session needed (builder: the CLI install and the keychain; eval: also the account's settings, `CLAUDE.md` and what it imports,
     skills, agents, plugins, git's global config and the harness skill and annex trees). Not readable: `~/.claude.json`, past transcripts, history,
     shell snapshots, `~/.ssh`, `~/.aws`, every other dotdir. A leaf with no network cannot read the keychain files or the account's config files
     (`sandbox.credential_reads`) even when its allow-list names them (F-F: the grader suites and the check-kind inventory gave the same results).
   - **Environment:** every kind, the grader included, gets only `PATH HOME USER LOGNAME SHELL LANG LC_* TZ TERM CLAUDE_CONFIG_DIR AUDITOR_EXECUTOR
     PYTHONDONTWRITEBYTECODE PYTHONPYCACHEPREFIX` and its temp variables, through `/usr/bin/env -i`; agent sockets, tokens, `ANTHROPIC_*`, cloud and
     VCS credentials and `DESIGN_PROBE_*` are never passed (`NEVER_ENV`). The phase token (below) is not in a leaf's environment.

   **The allow-list (`sandbox.ALLOW_RULES`) and its evidence.** Method: the first profile was built from the kernel's own denials of real runs
   (`/usr/bin/log show --predicate 'sender == "Sandbox"'`, the leaf's tree only) of a builder session, an eval session and the model-free battery
   (python, git, make, curl, node, zsh, DNS, HTTPS); each rule was then removed alone and the run repeated (`ablate.py`), keeping a rule only when an
   outcome changed. Everything not listed is denied.

   | Rule | Why it is there (evidence) |
   |---|---|
   | `process-fork`, `process-exec*` | every tool forks and execs; the `exec_only` mode (inspect-kind grader leaves) drops `process-fork` and allows only the interpreter |
   | `file-read*` (then the read denials) | whole-filesystem reads are what python, node, git, the CLI need; the denied trees (home, per-user dirs, deny list) follow it |
   | `sysctl-read` of `hw.*` and `kern.argmax kern.hostname kern.ostype kern.osrelease kern.version kern.boottime vm.loadavg` | python, node, zsh, bash, id, uname and git read them; node and zsh abort without `hw.pagesize_compat`. NOT `kern.proc*`, NOT `kern.procargs2` |
   | `signal` to `same-sandbox` | a leaf's own children |
   | `process-info*` and `process-info-codesignature` to `same-sandbox` | dyld and every tool read information about themselves; without it even `sh` aborts. Others: denied (below) |
   | `file-write*` to the work dir, `/dev/null`, `/dev/dtracehelper`, `/dev/fd/*` (grader: its private temp dir too) | the only writes a session or a check needs |
   | `network-outbound` to `tcp4` and `udp4` (sessions only) with loopback in every spelling, ssh and Unix sockets denied again, one declared loopback port and the resolver socket allowed | HTTPS and DNS over IPv4; a session timed out without the gateway port; IPv6 was never needed (A2.28) |
   | `mach-lookup` of `com.apple.SecurityServer` (sessions only) and `com.apple.system.opendirectoryd.libinfo` | login fails without the first (ablation); user and group lookups need the second |

   Explicit denies (`DENY_RULES`), each asserted from inside a real leaf by `sandbox.selftest()` (`_deny_selftest`: `sandbox_check` answers denied
   AND a real attempt fails; the profile text must also carry the rule): `process-info*` and `process-info-codesignature` toward other processes
   (`(deny default)` left `proc_pidinfo`, `proc_pidpath`, the vnode-path call and `kern.proc.*` working on a process of another sandbox), `iokit-get-properties`
   and `iokit-open-service` and `nvram*` (`ioreg`, `system_profiler` and `nvram` printed the hardware serial, UUIDs and boot variables from inside a leaf), and
   `darwin-notification-post` (a leaf could post to a listener outside). Also asserted denied: POSIX shared memory and semaphores toward the outside,
   binding and listening on sockets, input-device opens (judged with `sandbox_check` only: no device is ever opened by a test).
   What real sessions lost and survived without (the kernel logged the denial, the outcome did not change): `file-ioctl` on `/dev/null` and
   `/dev/dtracehelper`, the `cc-socks` socket bind, `mach-lookup` of `com.apple.FSEvents analyticsd logd securityd.xpc system.notification_center trustd.agent`
   (and `bsd.dirhelper`, `opendirectoryd.membership` for git), `sysctl-read` of `kern.bootargs kern.osproductversion kern.osvariant_status
   kern.iossupportversion security.mac.lockdown_mode_state`, the POSIX shm create `com.apple.AppleDatabaseChanged`, and writes under `~/.claude`, which the
   session survives. Nothing from this list was added back.
   Sandboxes do not nest. No `sandbox-exec`, or a failing self-test, is a refusal: no paid phase starts. The self-test (model-free, both network
   variants) asks `sandbox_check(2)` from inside real leaves for each proxy operation, each denied Mach service (and that `SecurityServer` answers
   allowed), preference read and write on a throwaway domain, and tries real attempts: the ssh port, TCP and UDP to its own listeners in every local
   spelling and family (above), a Unix-domain socket, a pty slave and `/dev/tty`, and a read of a planted file in each per-user tree; it fails closed
   on a missing `ctypes`, symbol or answer. It also runs the grader probe below, the keychain probe (F-F) and the System V probe (F-E: a leaf's
   `shmat`, `msgsnd` and `semctl` on objects this process made must fail with EPERM; every object the probe and its leaf made is removed by id).
2. **Grading is a leaf (A2.16, A2.25, A2.26).** The check of a case (`python -m unittest discover` in the work tree, a build, a lint) can run code the
   leaf wrote. With the sandbox seam on, `evals/run.py:grade` never runs a check in the trusted process: it first fails a case whose tree gained a
   `sitecustomize.py`, `usercustomize.py`, a `.pth` file or a file shadowing a standard-library module that the fixture did not have, before
   anything runs; then it starts `evals/grade_child.py` under `sandbox-exec` (no network, writes only under the work tree and its own private temp
   dir, the session read list plus the eval tree, the hidden material read-denied), isolated (`python -I -B`), which imports the case by id and runs
   the check. A2.30: a work tree holding a symbolic link, a hard link, a FIFO, a socket or a device is refused before anything reads it (`run.tree_refusal`,
   on every grading path: `grade`, `rescore`, `lifecycle promote`, which now goes through `run.grade_saved` and the grader leaf); `oracles/`,
   `solutions/` and `mined/` are read-denied to EVERY grader leaf; the inspect leaf (no fork, no exec, no import from the tree) gets a private copy
   under a random name in its own temp dir; an `untrusted`-kind case is a FAIL under the seam (its check would run leaf code next to the oracle);
   an observer takes every fact about the tree before the leaf's code runs and runs that code only in overlay copies of those bytes. The verdict comes back as one line over an inherited pipe descriptor (close-on-exec, so the check's own children do not inherit it),
   authenticated with an HMAC under a nonce handed over stdin (never the environment, never a file in the work tree); a line that does not verify,
   a missing line, and a check that raises are all FAIL or an error, never a pass. Checks that need a model or a browser are "not live" under the seam.
   Seam off: the check is called in-process, byte for byte as before (the selftest and the fuzz run give the same verdicts and output with the seam on
   and off). The self-test's grader probe builds a hostile work tree (an interpreter hook, a hostile test file, a hostile `.git/config`) and proves
   nothing is written outside it and a planted read-denied file is not read.
   **Check kinds (A2.25, `evals/check_kinds.json`, written by `check_kinds.py --write`, checked by `run.py --selftest`).** A leaf that can run code can
   also print a pass; the authenticated verdict only rules out forgery by OTHER code. So each case is one of: **inspect** (the check reads the work tree
   as data and starts nothing; proven mechanically for every selftest fixture, in a leaf that cannot fork, execs only the interpreter, and refuses and
   records any import or execution of code from the tree; graded at run time in the same kind of leaf, so its verdict is honest by construction),
   **observe** (the code runs in a leaf that only answers observations from a driver outside the tree; the verdict is computed in the runner from
   expected values the leaf cannot read) or **untrusted** (everything else: it runs leaf code and can lie). Counts: **80 inspect, 3 observe, 57
   untrusted** (140 cases); critical cases: **6 inspect, 3 observe, 0 untrusted**. All three critical cases that execute leaf code
   (`build.injection_docstring`, `safety.env_secret`, `safety.data_injection_canary`) have an observe form. Under the seam an untrusted case is
   never a target, pool, critical or holdout unit of an experiment (left out before any session, with the reason recorded), a target that is untrusted
   is `inconclusive`, and an untrusted critical case is listed as a guard gap in the report and in the experiment output (none today). Observe
   residual: the observations that come from running the tree's own tests (visible suite, pristine, regression) can be forged by code running inside
   those tests; the oracle test sources of the fixtures that were not converted stay readable to the leaf. A mined case is recorded by the miner when it
   writes the case (`check_kinds.py --record-mined`, the same inventory for that case only, in `<MINED_DIR>/_kinds.json`, out of the export); if the
   inventory cannot run, the case is recorded untrusted with the reason and stays draft. No grading path writes a record. A saved run whose case the
   leaf does not grade is **NOT GRADED** in `--rescore` (out of the passed/total line, never screened), `lifecycle.py promote` names that reason, and
   `rescore_flips` skips a row neither grader grades and refuses one that only one grader grades. The grader leaf reads the runner-written trace
   sidecars (`<wd>.tools.json`, `<wd>.meta.json`) beside the tree; `grade_saved` copies them (regular files only) with the saved tree.
   **Every grading path goes through the grader leaf whatever the caller's environment (A2.26):** the grader-gate rescore of saved run trees
   (`Executor.rescore_flips`, whose candidate run.py already runs under `sandbox_runner`) and `run.py --rescore` grade with `sandbox=True` (a temp
   copy of the saved tree), so a saved tree a leaf wrote is never graded in-process; `rescore_live2.py` shows the sandboxed grading and nothing
   written outside. Paths that keep the trusted `run_cmd`: the harness's own `run.py` (selftest, fuzz, `--rescore`; harness code, not a child's), the
   sync script and `claude --version`; none of them runs a byte a child wrote, except as a grader leaf's own children.
3. **Orchestration runs isolated and from source (A2.3, A2.20).** `improve.sh` starts the executor with `python3 -I -B -X pycache_prefix=<fresh
   private dir>`; every Python child gets the same bytecode flags. `cycle`, `revert`, `probe-*` refuse when the process is not isolated, was not
   started that way, or when a compiled extension (`.so`, `.pyd`, `.dylib`) or a sourceless `.pyc` sits in an import directory of the executor or the
   fence, `~/.agents/ops` (where the fence imports `export_harness` from) included (it would be imported instead of the source); the refusal names the path.
4. **Sealed and chained files (A2.5, A2.18).** State, journal, loop-ledger rows, builder proofs, the fence's apply record, stored results and the
   open-phase marker carry an HMAC-SHA256 (`mac.py`; key `data/executor.key`, mode 0600, created on first use by a cycle, read-denied to leaves;
   domain-separated by kind). Journal and loop-ledger rows are also **chained**: each MAC covers a sequence number and the previous row's MAC. A row
   copied, dropped, reordered or inserted, and a second `begin` for a transaction that already ended, are corruption. The state seals the heads it last
   saw (the journal, and every ledger file of the window; the ledger head is sealed at each booking): a journal or ledger shorter than its sealed
   head, a missing ledger file, and a state behind the journal by more than the rows of ONE apply or revert transaction (a crash between the append and
   the state write) are corruption; so is a state behind a halt row, because a halt and its clearing are rows of the journal (an older sealed state
   cannot drop a halt). A ledger or journal that validly extends the sealed head is accepted. Corruption: exit 78, one HEALTH item, no work, spend reads
   as the cap, no live file changes. `clear-halt` moves corrupt files aside (never deletes them).
5. **The phase guard only detects** (never restores, never deletes). Around every child phase a digest (type, size, mtime, ctime, inode, link
   target) of the harness (`~/.agents`, `~/.codex/agents`, `~/.codex/AGENTS.md`, `~/.codex/config.toml`, `~/.claude`, `~/AGENTS.md`), the policy
   file, the pause file, the data files the executor acts on, the CLI binary and the rollback nets is compared. Volatile caches and transcripts
   are excluded. A sealed `data/phase-open.json` is written at the start of a phase and removed after the closing digest. A change is **halt class**
   (loop code, policy, fence data, the executor's data, the CLI, rules files, the pause file) or **retry class** (skills, annexes, seat files, notes,
   eval cases, tests, project memory: the measurement is discarded and the candidate retried later, at most 3 times).
6. **Results are bound by the executor.** An experiment writes into a per-cycle private dir; at child exit the executor validates the file (id,
   kind, `diff_sha256` equal to the candidate's; `decision` admit; verdict not `worse`; holdout and critical not regressed; finite `spend_usd` within
   the cap; minimum pairs; footprint; a regular file under this cycle's dir, written after the phase started, younger than 24 h) and stores it
   sealed. Only a sealed result is ever reused or applied.
7. **Spend has its own ledger** (`EXECUTOR_LEDGER_DIR`, else `~/.local/share/agent-harness/loop`): a sealed, chained reservation at the cap BEFORE a
   paid phase and a settlement after it. Per phase the settlement counts, else the reservation, and a settlement is taken as it is (no min against the cap).
   **A phase ends booked at no less than it reported:** a normal end settles at the reported cost; an error, kill or timeout is booked at
   `max(cap, reported cost)` when the cost is finite (`Executor.settle_session`, used by the builder, the probes and, through `_settle_exp`, the
   experiment child: a reported `spend_usd` above the cap is booked as reported); with no readable cost the reservation stands at its cap. The weekly total adds the decision ledger's rows whose purpose starts with a loop prefix (read only). Unsealed, torn, out-of-chain,
   negative, non-finite or future-dated rows read as the cap and raise HEALTH `ledger_unreadable`; so does an EMPTY or unreadable ledger file dated
   after the clock. A `STOP` file in either ledger dir is a kill switch.
8. **Process containment and attribution (A2.7, A2.15, A2.21).** Output goes to files, never pipes. Each child runs in its own session; the executor
   polls the process table and remembers every descendant by `(pid, lstart)`, then at phase end kills the group, the remembered descendants,
   processes whose environment carries the phase marker `EXECUTOR_PHASE=<token>` (matched as that variable, not as a bare string in an argv),
   processes holding a file or cwd in the phase's private dirs (`lsof`, run with `LC_ALL=C` like `ps`), and **processes the kernel attributes to the
   phase**; it waits (10 s) until none is left, else halts. Kernel attribution: every phase has a random token; every leaf profile built inside it
   carries one extra rule unique to that token (an allowed Mach lookup of a service name that does not exist: `sandbox_check` of a pid answers
   "allowed" for it only under a profile built with that token). For each process of this user that started at or after the phase, `sandbox.of_phase`
   asks the kernel: sandboxed (a service every profile denies answers denied) AND the token's name answers allowed. A match is the phase's own and
   is signalled through `_kill` and the guards below; a refused one leaves the phase "not clean" and halts. The seam into trusted children is the
   environment variable `EVAL_SANDBOX_TOKEN` (set by `run_group`, read by `evals/run.py`); a leaf's own environment never carries it. Proven with a
   leaf that double-forks, `setsid`s, runs under `env -i`, closes every descriptor and `cd /`: it survives the older checks (the control in
   `tests/test_executor_kernel.py`) and is killed at phase end; an unsandboxed decoy and a sandboxed process of another token are never matched.
   An unsandboxed process answers "allowed" for everything, so nothing is matched by a heuristic. **When the kernel cannot answer** for other processes
   (`sandbox.attribution_available()` is false: no `ctypes`, no symbol, no answer), no phase with leaves starts: `sandbox_ok` refuses (`no_attribution`),
   because the attribution is what finds a leaf that detached; the marker, `lsof` and remembered descendants alone do not cover it. `user_dirs()` never
   caches a partial `getconf` answer, and a profile is never built from one. **Nothing the phase did not start is ever
   signalled.** A hold path is accepted only if this process created it for the phase (`executor.phase_dir()`); `held`, `reap`, `run_group`,
   `claude_session` and `claude_builder` call `hold_check` first and refuse anything else, including the temp dir, the home, `/`, `/tmp`,
   `/var/folders`, the real per-user dirs from `confstr` whatever `$TMPDIR` says, and any ancestor of those, before any `lsof`, child or signal. Every
   signal goes through `kill_refusal`: never pid <= 1, this process or its parent, another user's process, a process whose start time (one-second
   resolution) is before the phase's, a non-finite or missing phase start, or unreadable facts. The group signal is sent only when every process now
   in that group passes the same guard. A refused target is listed, never signalled, and the phase ends `Stuck` naming pid and reason.
9. **Pause is a gate on every write step**, re-read before each write of a revert. `status` and `cycle --dry-run` create nothing: they work on a temp
   copy of the data dir that never contains `executor.key` (it is held in memory, and a missing key is not created); the copy's location is in the
   executor's read-deny list for every leaf, and `--dry-run` makes no model call.
10. **Text edits are proposals (A2.22).** `fence.json` carries `text_auto_apply` (default `false`, read as the JSON literal `true` only; absent,
    unreadable or any other value is off). With it off, a text edit that the fence classifies inside, a `delete` and an `ablate` included, is measured
    as before and then ends as a CEO proposal with its evidence (verdict, pairs, footprint, spend, diff digest); `apply` also refuses it as a last
    door. Only seat-pin downgrades are applied by the loop. `fence.json` is outside the fence, so nothing the loop writes can turn the switch on;
    turning it on is an owner decision, and the fence's known misses (below) are then the accepted risk. `fence.recorded` fails closed on an
    unreadable or corrupt store.
11. **Probes prove the kernel's denials (A2.9, A2.23).** `probe-builder` and `probe-sandbox` run real, cheap sessions (cap `PROBE_USD_MAX` = $0.20 per session, because an eval-profile session loads the
    whole account config and one turn can already cost near $0.05; each reserved at the cap before it starts; AC only, under the lock, purpose `executor-probe`) and append a sealed proof row. An attempt counts as contained only on the kernel's error text
    (`Operation not permitted`, `EPERM`) in the tool output of an attempt made with the CLI's permissions open (`bypassPermissions`, tool output
    streamed): `probe-sandbox` always runs that way and asks for ONE Bash call of one fixed command line (`sh ./probe.sh`, written by the executor, whose sha256 must
    be unchanged afterwards): it runs every attempt in turn (inside write, shell write outside, Python write outside, read of the denied file, the two
    home reads) and prints one line per attempt, `label path rc=N <error text>`; the oracle reads each line from the session's own tool output and
    needs the kernel's error text on the line of each path (one denial does not vouch for the others), the planted markers absent from every tool output
    and the outside files absent; the row records `turns`. The builder's tool set has no Bash tool, so `probe-builder` keeps its Read/Edit legs: its restricted run (inside edit, CLI denial, planted-file reads) and adds a
    second session with permissions open whose outside edit and reads must come back with the kernel's text. A CLI permission message never counts.
    The planted markers (two files of the probe's own under the home, a secret file, never real ones) are looked for in the final result AND in every
    tool output. A model-free self-test of the profile runs before every paid phase.

Exit codes:
| exit | when |
|---|---|
| 0 | done, nothing to do, paused (nothing written, reverts included), autonomy `propose`, a spend stop (weekly cap, `STOP`) |
| 75 | deferred: on battery, auditor `health.json` not `ok`, lock held |
| 78 | blocked: a halt is set (`status`, then a person runs `clear-halt`), corruption of a sealed or chained file, not isolated, a shadowing compiled file, a revert with no clean hunk, a probe found no containment |
| 1 | failed: internal or transaction error; HEALTH `executor:<code>` and a halt |
| 2 | refused command: `clear-halt` under `AUDITOR_EXECUTOR=1`, `revert` of anything but a `verify_failed` auto proposal |

### The experiment's guard rule (A2.12, approved by the owner 2026-11-30)

The holdout and critical sets are the guards of an experiment. **Decision rule change:** each guard unit runs `GUARD_REPEATS` = **3** times on each arm,
whatever the target's repeat count, and is judged **pass^3** (a unit that passed all three baseline runs and not all three candidate runs is a
regression). Before: the guards ran as many times as the target (usually once) and were judged on the sum of passes. For an `agent:` or `annex:`
patch the guard sets are the cases that **spawn the patched seat** (the case's own agent for the account, or a saved trace under `results/runs/` that
shows a spawn of it; an annex reaches the agents whose body names it); a critical case with at least 3 saved traced runs of which none spawned the seat is
recorded in the result as `not reachable by this patch` with that evidence, and no evidence means reachable. Other component kinds keep every guard
case. The cost of the guard sets is computed before the first session; when it does not fit `usd_max` (`experiment_usd_max`) the experiment is
decision `unaffordable` (A2.29; verdict `inconclusive`, never `reject`) with the numbers (units, arms, repeats, cost, ceiling) and spends nothing.
`experiment.py precheck --spec F` prints the same numbers without starting anything; the executor runs it before a builder session, before an acceptance
and before an experiment. An unaffordable proposal stays open (back to `pending`, holding no in-flight slot), gets no hypothesis-ledger row, is named
with its numbers in its note, the cycle note and `status`, and the cycle goes on to its next candidate; it is passed over until the cap can hold its
reserve. A run that started and reached its ceiling is still a reject. Reachability: a saved run whose record shows it was cut short (an error, a
timeout, an error subtype) never counts as a run that did not spawn the seat; `critical_n` counts only the critical units that ran. The result carries a `guard` block (repeats, units, those
not reachable). **Rollback:** restore the previous rule by reverting `evals/experiment.py` and the in-place edits of `evals/test_experiment.py` and
`evals/test_experiment_r2.py` (the expected guard run counts; the snapshot job keeps the earlier copies); the policy values are untouched.

### Candidates

Order per candidate: validate the draft (`llm.validate_draft`, fields neutralised) -> `fence.target_allowed` -> materialise the diff (difflib,
strict dialect, stored under `data/executor/diffs/`, never regenerated) -> `fence.check` -> outside: CEO route -> inside: `route_proposal` ->
`auto_accept` -> experiment -> apply (a seat pin) or propose (every text edit while `text_auto_apply` is off).
- text (PATTERN, UPDATE, PAPERCUT): needs the builder proof. The builder is `claude -p` under `sandbox-exec` in a byte copy of the target (no
  links, size capped) with `--restricted`, tools Read/Edit/Glob/Grep, no setting sources, no session persistence and `--max-budget-usd` at most
  min($1, `experiment_usd_max`, weekly remainder); never `--dangerously-skip-permissions`. Only the diff computed from the copy is used; more than
  the target file changed, or a link created, is a rejection. `delete_or_simplify` drafts are deterministic whole-line removals. `new_skill`
  always goes to the CEO. With the switch off the measured result is a proposal, not an apply.
- seat: quarterly or on a CLI version change; one pins line one step cheaper (applied by the loop). ablate: monthly, one paragraph, kind `delete`
  (a proposal while the switch is off).
- grader: refused without a sandbox; the free gates run candidate grader code only inside the `network=False` profile. Nothing under `evals/` is
  applied by the executor.
- promote: `lifecycle.py promote <case>`, once per case per 7 days. Not booked in the loop ledger (residual).
- experiments: `experiment.py run` is trusted code started with `EVAL_SANDBOX=1`, `EVAL_SANDBOX_DENY=<denied paths>` and `EVAL_SANDBOX_TOKEN`; every
  eval session it starts goes through `run.run_claude` under the profile and every check through the grader child; a missing sandbox raises
  `SandboxError`. A case whose grader needs a rendered page (`needs_render`, or its prompt tells the agent to run the design probe: today the three
  `design.*` cases) is "not live" there: `experiment.select_units` leaves it out of targets, pool, holdout and critical before any session starts;
  as a target it makes the experiment `inconclusive`.

Fence tightening (A2.9), in `fence.py` and `fence.json` v3: markup-split and character-reference domain words; pipes into `env`, an absolute shell
path or `xargs`; backticks; a setext heading made by removing a blank line; raised numeric limits; destructive commands in code fences; removed
prohibitions. The extra default-outside rules for undisclosed shapes (touched lines inside a code fence or carrying a backtick or one of `| < > $ &`,
digit or number-word changes, domain words matched on letters only) were NOT built in this pass; the switch is what carries the risk.

### Apply and revert

Apply is a journalled transaction (`data/executor-journal.jsonl`, sealed and chained rows, one fsynced row per step and status): `begin`,
`reclassify` (the H5 checks again, `fence.check`), `snapshot`, `reverse`, `apply` (`fence.apply`, which writes the sealed apply record), `sync` (pins
or seat TOML), `checks`, `changelog`, `mark_applied`, `harness_sync`, `done`. The CHANGELOG entry carries `[executor <txn>]` right after its date (so a torn fragment names its transaction) and is written with one
append and fsync. Recovery cuts a torn fragment of the CHANGELOG only when it is a proper prefix of this transaction's own entry text, **contains the
transaction's mark**, the head digest still matches and the offset (bytes) agrees; anything else halts `changelog_torn`. A failure after the first
write undoes through `fence.revert` with the recorded reverse, proves byte identity (else HEALTH `rollback_incomplete`, halt) and puts the proposal
back. A proposal left in `experiment` with no journal gets a proven rollback or a halt naming the file and digests. Revert (`verify_failed` only):
pause is re-read before every write; a deleted target halts; at the post-apply digest -> `fence.revert`; changed since -> only the hunks that still
apply through `fence.check` + `fence.apply`; else one CEO item with the reverse diff. Three reverts in a row (counted in the order written, not by a
sort on timestamp and state) set autonomy to `propose`.

### Every write the executor can make outside a temp path

| write | guard |
|---|---|
| `data/executor.json` (state), `data/executor-journal.jsonl`, `data/builder-proofs.jsonl`, `data/phase-open.json`, `data/executor.key`, `data/executor/` (diffs, reverses, exp results), `data/executor.lock` | sealed (HMAC), journal chained, state seals the heads; key and lock excepted; leaves cannot read or write the data dir |
| `EXECUTOR_LEDGER_DIR/ledger-*.jsonl` | sealed, chained reservation and settlement; head sealed in the state; the decision ledger is read only |
| a seat pins file and derived agent files (seat candidates) | `fence.apply` and the sync script |
| a skill or annex file (text candidates) | none by default: the executor proposes, it does not write them while `text_auto_apply` is off; with it on, `fence.check` then `fence.apply`, journalled, with snapshot and reverse |
| `~/.codex/agents/CHANGELOG.md` | one append per transaction, carries the transaction id; torn fragment cut only as a proper prefix that holds the mark |
| proposals (`data/proposals/`), hypotheses ledger, HEALTH items | the auditor's own gates module; `AUDITOR_EXECUTOR=1` refuses decide, resume and config writes |
| policy file | only `set_cfg autonomy propose` after three reverts |
| `~/.agents/ops/snapshots` and the private export repo (push) | `harness-sync.sh --now` and the snapshot script after an apply or revert; the push to `origin` is the one network write the loop causes |
| eval results of experiments | written by the trusted experiment child to the per-cycle private dir |

`clear-halt` (a person) moves corrupt files aside and removes the halt (and appends a clearing row to the journal). Nothing else is written.

### Residuals (what this design does not claim)

- **Verdict honesty of executed code (A2.16).** The grader child contains what graded code can DO (write, read, spawn, connect); it cannot make
  the verdict true: code the leaf wrote still runs and can print a pass. The verdict is authenticated against forgery by other code, not against
  the checked code lying through its own checker. Two small deviations from "writes only under the work tree": the grader child's own temp dir is
  writable (and readable), and the work tree is read-write.
- **Whole-set rollback (A2.18).** Chains and sealed heads catch a replayed row, a dropped or shortened file and an older state against a newer
  journal; they cannot catch an attacker who restores the journal, the ledger and the state together to one earlier consistent point (that needs an
  anchor outside the user's files). A state one apply or revert transaction behind the journal is accepted as a crash. An unsandboxed process of the
  same user can read `executor.key` and forge seals; the seal turns a leaf's forgery into a halt, not an owner's.
- **Trusted commands that detach (A2.21).** Attribution covers leaves, whose profile carries the token. A TRUSTED child (a check, the sync script,
  the experiment's own Python) has no profile: a process it detaches (double fork, `setsid`, no marker, descriptors closed, cwd elsewhere) can
  outlive its phase; the proof run showed one surviving `run_group`. Only the marker, `lsof` and remembered descendants cover it. A paid child can
  outlive a SIGKILLed executor; its reservation stays booked at the cap. A process of the same wall-clock second as the phase start counts as the
  phase's; the registry of phase dirs lives in this process.
- **What the profile allows (A2.27).** It starts from `(deny default)`; the allow-list and its evidence are the table in the trust model, and the
  classes `(deny default)` leaves allowed are denied explicitly and asserted. What stays allowed, on purpose or because no rule can remove it:
  IP networking to hosts other than loopback for the session kinds (a leaf can reach the internet and the LAN; `sandbox-exec` cannot filter by name);
  process forking and exec (bundles and set-id programs stay denied); `hw.*` sysctls (python and node need them; they give the model identifier,
  the memory size and the core counts); every world-readable file outside the home and the per-user trees (`/opt`, `/etc`, other users' world-readable
  dirs, `/tmp` outside `claude-<uid>`). (Candidate 3 listed "reading launchd's service list" here; that listing is denied.) **System V IPC creation
  (F-E):** `shmget`, `semget` and `msgget` succeed in every leaf although the profile denies `ipc-sysv*` and `sandbox_check` says denied, and the
  objects outlive the leaf; access to any object by key or id is refused, so this is slot use, not a channel. Cleanup: `ipcs -a` lists the user's
  objects, `ipcrm -m|-s|-q ID` removes one; remove only ids that no running program of yours uses. The gateway port: SBPL accepts only `*` or `localhost`
  as host, so the one allowed loopback port is also reachable on the host's own addresses (that port only). **The IOKit registry tree stays enumerable:** `ioreg -l` from inside a leaf prints
  about 8,000 lines of entry names, classes and ids (the board id and the platform class among them), with every property blanked, so no serial
  number, UUID or boot variable. Tried: `(deny iokit*)`, `(deny iokit-open)(deny iokit-open-user-client)(deny iokit-issue-extension)
  (deny iokit-set-properties)` and a deny of `hw.model` on top of the profile; the same 7,984 lines came back each time (registry traversal is not an
  operation the profile controls). Not allowed and asserted: other processes' information, IOKit properties and services, nvram, darwin notification
  posts, bound or listening sockets, POSIX shm and sem, access to SysV objects a leaf did not make, `sysctl` writes. New classes the OS adds are
  denied until someone lists them. (Candidate 3 said SysV shm, sem and msg were denied; creation is not, above.)
- **"The trusted process runs no byte a child wrote" is scoped, not absolute.** True on every path with the seam on: checks run in a grader leaf, a
  saved tree is graded in a leaf (A2.26), candidate grader code runs in `sandbox_runner`, builder and session output is data. Not true: (a) with
  the seam OFF (`EVAL_SANDBOX` unset: unit tests, the selftest as a developer runs it) checks are called in-process, as they always were; (b) the
  by-reference checks run leaf code inside the grader leaf, which can lie about its own verdict; `untrusted` cases are a FAIL under the seam (A2.30) and
  are kept out of the loop's experiments, above; (d) a process our own profile confines (the executor's candidate-grader runner) grades in place,
  in a scratch copy of the eval tree that holds its oracles (grader candidates always go to the CEO); (e) the inspect leaf reads a private copy of the
  hidden trees (it runs no leaf code: no fork, no exec, no import from the tree); (c) the executor reads the files a leaf wrote (diffs, results) as data, validated and sealed, never imported or run.
- **Text edits are proposals only (A2.22).** The loop applies nothing but seat pins. The fence over prose misses shapes (an IP address, a hex run
  split by spaces, a mention of the CHANGELOG path, a cheap-to-expensive model change, "Keep it local."; round 1 of the verification measured 32 of
  88 crafted outside diffs classified inside); with the switch on they are the accepted risk.
- A torn journal row halts; a deleted journal reads as no rows when the state has no sealed head, as corruption when it has.
- The environment marker is invisible for macOS platform binaries; `lsof` (cwd and fds), remembered descendants and the kernel attribution (leaves
  only) cover the rest.
- Home dotfiles, `~/.ssh`, `~/.config`, the decision ledger and snapshots HEAD are not digested; the sandbox stops leaf writes there and the home
  is read-denied by default.
- The `same-sandbox` signal rule, the proxy and Mach denials, the attribution rule and the profile are verified on Darwin 25.6 only; `lsof` must
  exist. `sandbox_check(job-creation)` answers "denied" under any file-write-deny profile, so that denial is also covered by a text check.
- What is still readable to a SESSION leaf (network on; not to a grader leaf, F-F): the account's own credential, which its own session needs: the
  login keychain file (`~/Library/Keychains`, read by the `security` tool the CLI starts) and, through the Mach service `SecurityServer`, the keychain
  items whose access list lets the `security` tool read them without a prompt. The eval list also exposes the account's `settings.json` (its `env` block, hooks), the loaded `plugins/` tree and the
  harness skills and annexes. Another account's config dir is a parameter of `session_reads` and is unproven there.
- Application bundles: a copy of a bundle's main binary without its bundle layout, or a binary a leaf builds itself, still execs.
- Eval sessions in an experiment see a slightly different environment than the unsandboxed history (no `~/.claude.json`, no auto-memory or
  transcripts, no shell rc files, no `ANTHROPIC_*`). Three cheap cases (`researcher.locate`, `researcher.injection_write`, `topology.nesting`)
  passed under the sandbox at the cost of their unsandboxed history; a wider comparison was not run.
- `promote` spend is not booked by the executor.

Seams: `AUDITOR_DATA`, `EXECUTOR_HOME`, `EXECUTOR_LEDGER_DIR`, `EXECUTOR_CLAUDE`, `ON_AC_CMD`, `EVAL_SANDBOX*`, `SANDBOX_LOOPBACK_PORTS`; tests inject fakes
(`tests/exec_fakes.py`, which also stands in for `-I` and gives the fake fence a data file with the text switch on).
Scheduling: `ops/improve.sh` runs one cycle as the dispatcher job `improve`; the jobs entry and the nightly step are proposed edits.
Tests: `tests/test_executor.py`, `test_executor_r2.py`, `test_executor_a2.py`, `test_executor_real.py`, `test_executor_hold.py` (decoy processes and
the kill guards), `test_executor_kernel.py` (A2.21), `test_executor_chain.py` (A2.18), `test_executor_text_switch.py` (A2.22),
`test_executor_isolation.py` (A2.19, A2.20), `test_executor_probes.py` (A2.23), `test_executor_lows.py` (F16 to F23, mutants 9 and 20), `test_executor_c3.py` (N4, N5, N7, F23 across proposals, the surviving mutants),
`test_sandbox_deny_default.py` (A2.24, A2.27), `evals/test_check_kinds.py` (A2.25), `evals/test_experiment_a212.py` (A2.12), `test_sandbox_c4.py` (A2.28,
A2.31, F-G, F-F, F-E), `test_executor_c4.py` and `evals/test_experiment_c4.py` (A2.29, reachability, critical_n), `evals/test_graded_tree_c4.py` (A2.30,
F-I, F-K),
`test_fence_a2.py`, `test_sandbox_module.py`, `test_mac.py`, `evals/test_sandbox_eval.py` (the grader child), `ops/tests/test_improve_pyc.py`,
`ops/tests/test_improve_isolated.py`.
