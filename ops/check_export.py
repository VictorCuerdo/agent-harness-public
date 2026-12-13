#!/usr/bin/env python3
"""Report imports in tracked Python files that resolve to neither the standard library nor a tracked module.

A private export can silently drop files (the auditor's fence, sandbox and export_harness modules were missing
from the first export). This lists every such import and the files that use it, so a broken export is visible
in CI instead of surfacing as hundreds of unrelated test errors. Report-only by default: exit 0. With --strict
it exits 1 when anything is missing.
"""
import ast
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
# Modules that are generated at runtime on purpose, with the file that creates them.
RUNTIME = {"planted": "evals/check_probes.py writes planted.py into its scratch dir before importing it"}


def missing(root=ROOT):
    files = subprocess.run(["git", "-C", str(root), "ls-files", "*.py"], capture_output=True, text=True, check=True).stdout.split()
    local = {Path(f).stem for f in files} | {p.name for f in files for p in Path(f).parents if p.name}
    out = {}
    for f in files:
        try:
            tree = ast.parse((root / f).read_text())
        except (SyntaxError, UnicodeDecodeError, OSError):
            continue
        for n in ast.walk(tree):
            if isinstance(n, ast.Import):
                names = [a.name.split(".")[0] for a in n.names]
            elif isinstance(n, ast.ImportFrom) and n.level == 0 and n.module:
                names = [n.module.split(".")[0]]
            else:
                continue
            for m in names:
                if m not in sys.stdlib_module_names and m not in local and m not in RUNTIME:
                    out.setdefault(m, set()).add(f)
    return out


def main(argv=sys.argv[1:]):
    found = missing()
    for m, fs in sorted(found.items()):
        print(f"missing module '{m}' imported by {len(fs)} file(s): {', '.join(sorted(fs))}")
    print(f"check_export: {len(found)} unresolved import(s)", file=sys.stderr)
    return 1 if found and "--strict" in argv else 0


if __name__ == "__main__":
    sys.exit(main())
