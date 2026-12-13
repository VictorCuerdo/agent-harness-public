"""Level-3 aggregator (README: "Level 3"). Exports CASES and SELFTESTS; run.py merges both, as it does for cases_l2.

Imports every `l3_*` module inside try/except so a module that has not landed yet is skipped with one stderr line; a module that
exists but fails to load is reported and skipped too (set L3_STRICT=1 to make it raise).

Tiers are enforced here, not trusted: a case declaring `holdout` stays `holdout`; any other case is `draft` until `lifecycle.py promote`
recorded it in results/promoted.jsonl, then it is `l3`. `draft` and `holdout` never run in a default run (`--tier draft`, `--tier holdout`);
`l3` runs like `l2` and `real` (an unfiltered run includes it, `--tier l3` selects it). Case ids must be unique across modules: the first wins.
`critical: True` on a case is passed through untouched.
"""
import importlib
import os
import sys

MODULES = ("l3_mined",)  # mined cases (N3); add a new l3_<name> module here


def register(modules=MODULES, promoted=None):
    """(CASES, SELFTESTS) of the given modules with forced tiers. `promoted`: ids recorded by `lifecycle.py promote` (default: the ledger)."""
    if promoted is None:
        try:
            import lifecycle
            promoted = lifecycle.promoted_ids()
        except Exception as e:  # noqa: BLE001 - a broken ledger must not drop every case: nothing is promoted then
            print(f"l3: promotion ledger unreadable ({e!r}); no case is promoted", file=sys.stderr)
            promoted = set()
    cases, tests, seen = [], [], set()
    for name in modules:
        try:
            m = importlib.import_module(name)
        except ImportError as e:
            print(f"l3: {name} skipped ({e})", file=sys.stderr)
            if os.environ.get("L3_STRICT"):
                raise
            continue
        except Exception as e:  # noqa: BLE001 - another builder may be mid-edit; never break every other case
            print(f"l3: {name} failed to load: {e!r}", file=sys.stderr)
            if os.environ.get("L3_STRICT"):
                raise
            continue
        for c in getattr(m, "CASES", []):
            if c["id"] in seen:
                print(f"l3: duplicate case id {c['id']} from {name} dropped", file=sys.stderr)
                continue
            seen.add(c["id"])
            tier = "holdout" if c.get("tier") == "holdout" else "l3" if c["id"] in promoted else "draft"
            if c.get("tier") not in (None, tier, "draft" if tier == "l3" else None):  # a promoted case still declares draft in its spec: not news
                print(f"l3: {c['id']} declared tier {c.get('tier')!r}, forced to {tier!r}", file=sys.stderr)
            cases.append(dict(c, tier=tier))
        tests += list(getattr(m, "SELFTESTS", []))
    return cases, tests


CASES, SELFTESTS = register()
