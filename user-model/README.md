# user-model (code and schemas; no data)

Data lives in `<account config dir>/user-model/` (created empty by `install.sh`, local git, no remote). Design: `docs/DESIGN.md`.
Python 3 stdlib only.

| Tool | What |
|---|---|
| `bin/seed.py` | optional: seed rules from your feedback memories using your own seed table (`seeds.example.json`) |
| `bin/compile.py` | rules -> `card.md` (<= 1,600 chars) + `contexts/*.md` (<= 2,400 chars); writes only on change |
| `bin/lint.py` | rule/person schema, deny terms, credential patterns; exit 1 on violation |
| `bin/label_turns.py` | pass-1 labeller (cheap model through the owning account), `--validate N` against a stronger model |
| `bin/metrics.py` | FOAR and CPT per account/project/request type -> metrics.jsonl, baseline.md |
| `bin/digest.py` | evaluate inbox + promotions, weekly numbered digest, `--apply "1 yes, 2 no"` |
| `accounts.example.json` | project path prefix -> personal or corporate; `install.sh` renders a copy into `~/.agents/user-model/accounts.json` |

Corporate-classified transcripts are labelled only through the corporate account's config dir, even when they sit under the personal one.
Ops (snapshot, nightly, canary, secrets scan): `ops/`.
