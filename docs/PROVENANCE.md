# Provenance

This repo is generated, not hand-maintained, in the author's setup: a private tool reads the live harness, applies an allowlist and a
sanitizer (employer and personal names become placeholders or generic text, data directories are never read), applies a small set of
per-file patches, scans the result for secrets and employer terms, and commits. The files it wrote are listed in `.export-state.json`
(sorted, regenerated each run). Everything else (`lib/`, `adapters/`, `profiles/*/*.tmpl`, `tests/`, `docs/`, `README.md`,
`install.sh`, `core/hcfg.py`, `core/token-discipline.md`, `core/hooks/`) is written in this repo.

If you fork it: edit anything, ignore `.export-state.json`, and stop using the sync. If you keep the sync: edit the live harness, not
the generated files (they are overwritten).

Design notes that explain the live harness are in `docs/WHY.md` and `docs/DESIGN.md`.
