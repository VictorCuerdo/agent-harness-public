# agent-harness

A portable, company-agnostic operating harness for AI coding agents: the doctrine (how work is planned, built, verified and reviewed),
the agents and skills that carry it, a user model that learns your standing preferences, a regression suite that proves the agents
still behave, and the installer that wires it into **Claude Code, Codex, Cursor and ChatGPT**. It is the same system that ran a
one-person company, with every employer, product and personal detail removed and replaced by `{{placeholders}}`.

**Data never lives here.** No memory, transcripts, user-model rules, eval results, indexes, logs or secrets: the installer creates
empty data directories under your home. Code and doctrine only.

```
core/                engineering core (cycle, topology, evidence, language/intake), token discipline, 6 generic agents,
                     status line, secret-protect hook, hcfg.py (where things live)
profiles/
  company-os/        your own work: Freno brake + 13 seats (a1-a13, Codex TOMLs, seat annexes, sync script) + CLAUDE/AGENTS templates
  corporate-ops/     an employer account: lean manual + researcher / planner / builder / tester / reviewer
skills/              27 first-party skills (+ THIRD_PARTY.md: sources and licences of the ones not copied)
evals/               golden + adversarial cases, fixtures, hidden oracles, mutation checks, runner (selftest needs no model calls)
user-model/          schemas + miner/compile/lint/digest code (empty data skeleton is created by the installer)
ops/                 snapshot, nightly, canary, secrets scan, on-AC guard; launchd + cron templates
graph/  recall/      code-graph lookups for the researcher; FTS5 search over your past sessions
adapters/            claude-code, codex, cursor, chatgpt, grok (what each one generates)
lib/                 installer engine (stdlib only); install.sh / doctor.sh / uninstall.sh wrap it
harness.example.yaml the one file you edit
```

## 5-minute quickstart

Needs `python3` (3.11+ for the seat sync), `git`, `rsync`. Claude Code (`claude`) is only needed for evals and the nightly labeller.

```bash
git clone <your private repo> ~/agent-harness && cd ~/agent-harness
cp harness.example.yaml harness.yaml        # org, your name, language, accounts and their profile, red lines
./install.sh --dry-run                      # prints every action, writes nothing
./install.sh                                # idempotent; backs up anything it would overwrite
./doctor.sh                                 # 40+ checks; exit 1 on a failure
python3 evals/run.py --selftest             # proves the graders (no model calls, about 8 minutes)
```

Try it in a scratch home first: `./install.sh --prefix "$(mktemp -d)"` treats that directory as `$HOME`.

What the installer does (and promises):

- Copies the code to `~/.agents` (`--link` symlinks it to this clone for development). It refuses to touch an existing `~/.agents` it did not create unless you pass `--adopt` (which moves it to `~/.agents.bak-<stamp>`).
- For each account in `harness.yaml`: adds a **managed block** to `<config_dir>/CLAUDE.md` (your own text is kept), links the profile's skills and agents, **merges** `settings.json` (your values win, lists are unioned; `--override-settings` flips that).
- Codex: `~/.codex/agents/*.toml` and a managed block in `~/.codex/AGENTS.md`. Cursor and ChatGPT: generated packs (below).
- Creates empty data dirs (`~/.local/share/agent-harness`, `<config_dir>/user-model`), each user-model dir a local git repo with no remote.
- Schedules (snapshot, nightly, canary) only if `schedules.enabled: true`; macOS gets launchd plists, other systems a rendered cron file. Under `--prefix` nothing is ever loaded.
- Every overwrite of an existing file first writes `<file>.bak-<UTC stamp>`; a second run changes nothing. `./uninstall.sh` removes blocks, links and files it created (restoring backups where it replaced something), and never deletes data or backups.

## Two profiles

| | company-os | corporate-ops |
|---|---|---|
| For | your own products and projects | an account an employer owns or audits |
| Shape | orchestrator A0 + 13 seats; a **brake** (Freno) classifies every request as Responder / Parche / Feature / Release and caps how much machinery it may open | lean manual; researcher, planner, builder, tester, reviewer; approvals before any production write |
| Heavy machinery (hashes, matrices, an independent release gate) | only for Release (production, money, auth, store, publication) | n/a |
| Rendered into | `CLAUDE.md`, `~/.codex/AGENTS.md`, Cursor rules, ChatGPT pack | `CLAUDE.md`, Cursor rules, ChatGPT pack |

The human is called "the CEO" in the company-os texts; `user.name` fills in who that is. Keep employer knowledge out of both profiles: put it in that employer's project repos.

## Use it from other tools

- **Codex**: `./install.sh` writes `~/.codex/agents/*.toml` and the AGENTS.md block; skills are read from `~/.agents/skills`. After editing a TOML, run `python3 ~/.agents/bin/sync-agents-to-claude.py` to mirror it to Claude.
- **Cursor**: the installer generates `.cursor/rules/*.mdc` into `~/.local/share/agent-harness/dist/cursor/` and, for each path in `adapters.cursor.projects`, into `<project>/.cursor/rules/`. The engineering core is `alwaysApply: true` (small); the rest is agent-requested so an idle constitution costs nothing. `dist/cursor/user-rules.md` is for Cursor's global User Rules (a settings screen, not a file).
- **ChatGPT**: `dist/chatgpt/` holds paste-ready Custom-instructions boxes (<= 1500 chars each), a Project/Custom GPT instruction file (<= 8000 chars; sizes are checked at build) and a user-card template. ChatGPT carries the doctrine only; skills, evals and ops need Claude Code or Codex.
- **A cloud Claude Code session**: use `scripts/cloud-bootstrap.sh [company-os|corporate-ops]` as the environment setup script (see its header; the clone token comes from the provider's secret store, never from the repo). It writes a minimal one-account config into the sandbox home, installs and runs `doctor.sh`. A repo-level `.claude/` is not generated on purpose: the rendered CLAUDE.md imports `~/.agents/...`, which only exists after an install.

- **Every machine (laptops and the server)**: `python3 scripts/harness_update.py schedule` installs a daily job (launchd, cron or a
  systemd user timer, Task Scheduler) that runs `harness_update.py run`: it installs only the newest `harness-v*` tag (only signed
  ones with `HARNESS_REQUIRE_SIGNED=1`), never `main`, refuses a checkout with local edits, snapshots the machine before
  installing and verifies afterwards that nothing local was lost. `scripts/server-update.sh` calls the same code.
  The whole cycle, in Spanish and on one page: `docs/GUIA.md`. The public copy: `ops/PUBLIC_EXPORT.md`.
  A server keeps its own permission settings; the base deny list (`adapters/claude-code/settings.base.json`) is merged into them on install.

## Bring an existing machine under the harness

The harness is the shared layer; what a laptop already has (its own skills, agents, rules, memory, project
`CLAUDE.md` files, conversations) is its local layer and stays there. On each machine, from this clone:

```bash
python3 ops/machine_merge.py snapshot       # read-only: backup + inventory + report.md, under ~/.local/share/agent-harness/machine-merge/<stamp>/
./install.sh --dry-run && ./install.sh      # after deciding the blockers and same-name items in report.md
python3 ops/machine_merge.py verify ~/.local/share/agent-harness/machine-merge/<stamp>/inventory.json
python3 ops/machine_merge.py promote ~/.claude/skills/<name> --as skill   # dry run; --yes copies it into this checkout
```

- The report sorts every item into: kept, merged (your text and hooks stay), **shadowed** (a real skill or agent with
  the same name as a harness one: install leaves yours, so the harness one is not active there), replaced with a
  `.bak-*` (Codex roles and seat files of the same name, a link that pointed elsewhere), **blocker** (an existing
  `~/.agents` that this installer did not create: `--adopt` moves it away, and Grok or Codex stop seeing its skills)
  and outside (memory, transcripts, MCP servers, project layers: never touched).
- `verify` exits 1 if any local item is missing or changed after install, and says where the backup is.
- `promote` refuses a credential pattern, a target that already exists or a link out of the item; it never runs git.
  What it copies goes up like any change: a branch, review, a PR. Adding it to a profile's `skills` or `core_agents`
  is what makes every machine get it.
- The backup leaves out credential files and transcripts (`--with-transcripts` to include them) and stays on the machine.
- Nothing merges memory or conversations between machines: they stay local. (`share_memory` only joins the two
  accounts of one machine, off by default and never with an employer-owned account.)

## Adapt it to a new company or project

1. `harness.yaml`: new `org.name`, `user`, `red_lines`. Rendered files pick it up on the next `./install.sh`.
2. A new employer = a new account entry with `profile: corporate-ops` and its own `config_dir`. Employer facts go in that employer's repos (`AGENTS.md`, `memory/`), never here.
3. A new product repo: run the `company-bootstrap` skill once (creates `memory/`, `PROTECTED_PATHS.md`, the pre-commit guard from `skills/company-bootstrap/templates/pre-commit`).
4. Change behavior: edit a skill or a seat TOML, add an entry to `~/.agents/CHANGELOG.md` (the governance ledger), re-run `./install.sh`, then `python3 evals/run.py --case <family>` (costs a little) to see whether the change helped. Escaped defects go through the `incident-learning` skill: fix, find the failed control, patch the agent, add an eval case.
5. Add an eval case: a fixture under `evals/fixtures/`, a case and checker in `evals/cases*.py`, a good/bad pair in the selftest. See `evals/README.md` and the case catalogs `evals/CATALOG*.md`.

More: `docs/WHY.md` (why each piece exists), `docs/DESIGN.md` (user model and architecture), `docs/ADAPT.md`.

## Security notes

- **Data never in the repo**: results, runs, transcripts, memory, indexes, spend, snapshots live in `~/.local/share/agent-harness` or in your config dirs. `.gitignore` also blocks `harness.yaml`, `dist/` and `*.bak-*`.
- Rendered files contain your name and org name (and nothing secret): the generated Cursor/ChatGPT packs are written to the data dir, not the repo, for that reason.
- `settings.json` gets deny rules for `.env`, `sudo`, force-push and keychain dumps, plus an optional `protect_secrets` hook; it never sets `bypassPermissions` and carries no pre-approved production permissions.
- Secret redaction: transcripts are redacted at index time (`user-model/bin/umlib.py` patterns) and `ops/secrets_scan.py` sweeps memory and user-model dirs nightly (prints path:line:kind, never the value).
- The corporate-ops profile never shares data with the personal one. `ops/share_memory.py` (one memory pool for two accounts) exists but is off; do not turn it on when one account is employer-owned.
- Scheduled jobs skip themselves on battery (`ops/on_ac.sh`); the canary and the nightly labeller spend real money, so the canary is off by default.
- Evals run `claude -p` with `--max-budget-usd` per case and deny the agent under test access to oracles and past results.

## Tests

    python3 -m unittest discover -s tests -v   # installer, doctor, uninstall, templates, brake text, file jail, pre-commit template
    python3 -m unittest recall/test_recall.py  # indexer
    python3 evals/run.py --selftest            # grader proofs (about 1500 checks)
    python3 ops/scan_tracked.py                # credential patterns in tracked files; prints kind and line, never the value
    python3 ops/check_export.py                # imports that resolve to no tracked module (a file the export dropped)

CI (`.github/workflows/ci.yml`) runs the deterministic part on every push and pull request: no model, no API key.
Blocking: the credential scan, `tests/`, and the evals and auditor modules that pass on a clean runner. Report-only:
the full suites and the export check, because this export is missing `sandbox`, `export_harness` and `auditor/fence.json`
(about 470 auditor errors and the `--selftest` failure on `logs/web.log` come from that, on main as well). Move a module
into the blocking list once it passes; never move one out to turn a run green. Exceptions to the scan live in
`ops/scan_allow.txt`, one path and one pattern kind each, so every one shows up in review. A second layer,
gitleaks 8.30.1 (pinned, checksum verified), scans the whole git history with `.gitleaks.toml`; its exceptions
follow the same rule and were checked by hand.

Provenance and how this repo is generated from a live harness: `docs/PROVENANCE.md`.
